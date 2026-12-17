"""핫딜 알림 메인.

  python main.py            # 한 번 확인하고 종료 (GitHub Actions용)
  python main.py --loop     # 계속 돌기 (서버/PC용, config의 loop_interval_sec 간격)
"""
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone, timedelta

import yaml

import telegram as tg
from common import categorize, threshold_for, excluded, discount_from_title, price_from_title, scrub
from sources_community import SOURCES
from sources_price import scrape_product, keepa_product

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "state.json")
KST = timezone(timedelta(hours=9))
MAX_SEEN = 1500          # 소스별로 기억할 글 수
HISTORY_DAYS = 60        # 가격 이력 보관 기간
# GitHub Actions 로그는 공개 저장소면 누구나 볼 수 있어서, 거기선 등록 상품 링크를 로그에 안 남김
PUBLIC_LOG = bool(os.environ.get("GITHUB_ACTIONS"))
INACTIVE_WARN_DAYS = 50  # 공개 저장소 예약 실행은 커밋 없이 60일 지나면 꺼짐 → 그 전에 경고


def _label(item, idx):
    """로그용 상품 이름. 공개 로그에선 번호만."""
    if PUBLIC_LOG:
        return f"추적상품 {idx}번"
    return item.get("url") or item.get("asin")


def _err(e):
    """예외 메시지에 URL·키가 들어갈 수 있음. 공개 로그에선 종류만, 그 외엔 비밀값을 가린 메시지."""
    return type(e).__name__ if PUBLIC_LOG else scrub(e)


def load_config():
    with open(os.path.join(BASE, "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


# ── 1) 커뮤니티 ──
def check_community(config, state, alerts):
    cc = config.get("community") or {}
    margin = float((config.get("top_summary") or {}).get("margin", 15))
    if not cc.get("enabled", True):
        return
    seen_all = state.setdefault("seen", {})
    ov = state.get("overrides", {})
    for key, on in (cc.get("sources") or {}).items():
        if not on or key not in SOURCES:
            continue
        try:
            posts = SOURCES[key]()
        except Exception as e:
            print(f"[{key}] 수집 실패: {_err(e)}")
            continue
        first_run = key not in seen_all
        seen = seen_all.setdefault(key, [])
        seen_set = set(seen)
        for p in posts:
            if p["id"] in seen_set:
                continue
            seen.append(p["id"])
            seen_set.add(p["id"])
            if first_run:
                continue  # 처음 돌 때 기존 글로 알림 폭탄 방지
            title = p["title"]
            if excluded(title, config):
                continue
            cat, th = categorize(title, config, ov)
            if cat is None and not config.get("alert_uncategorized"):
                continue
            disc = discount_from_title(title)
            if disc is not None:
                if disc < th:
                    continue
            elif not cc.get("alert_without_discount", True):
                continue
            price = price_from_title(title)
            big = disc is not None and disc >= th + margin
            if big:
                tag = f"💥 <b>{disc:g}% 할인</b>"
            elif disc is not None:
                tag = f"🔥 {disc:g}% 할인"
            else:
                tag = "🔔 새 핫딜"
            alerts.append(dict(
                cat=cat or "기타", disc=disc, top=big,
                body=(f"{tag} · {tg.esc(p['source'])}\n"
                      + (f"<b>{tg.esc(title)}</b>" if big else tg.esc(title)) + "\n"
                      + (f"💰 {tg.esc(price)} · " if price else "")
                      + f"<a href=\"{tg.esc(p['url'])}\">글 보기</a>"),
                short=_short(f"<b>{disc:g}%</b>" if disc is not None else "🔔", title, price, p["url"])))
        seen_all[key] = seen[-MAX_SEEN:]
        if first_run:
            print(f"[{key}] 첫 실행: {len(posts)}개 기록만 함")


# ── 2) 등록 상품 + Keepa ──
def fmt(v):
    return f"{v:,.0f}" if float(v).is_integer() or v >= 1000 else f"{v:,.2f}"


def _tracked_items(config, state):
    items = []
    tcfg, kcfg = config.get("tracked") or {}, config.get("keepa") or {}
    if tcfg.get("enabled", True):
        items += [dict(type="url", **i) for i in (tcfg.get("items") or [])]
    if kcfg.get("enabled", True) and os.environ.get("KEEPA_KEY"):
        items += [dict(type="keepa", **i) for i in (kcfg.get("items") or [])]
    for i in state.get("tracked", []):
        if i["type"] == "keepa" and not os.environ.get("KEEPA_KEY"):
            continue
        items.append(i)
    return items


def check_prices(config, state, alerts):
    prices = state.setdefault("prices", {})
    drops_top = (config.get("top_summary") or {}).get("include_price_drops", True)
    ov = state.get("overrides", {})
    now = time.time()
    for idx, item in enumerate(_tracked_items(config, state), 1):
        try:
            if item["type"] == "keepa":
                key = f"keepa:{item['asin']}"
                d = keepa_product(item["asin"], item.get("domain", "com"))
                ref_hint, cur_sym = d["avg90"], d["currency"]
            else:
                key = item["url"]
                d = scrape_product(item["url"])
                d["url"] = item["url"]
                ref_hint, cur_sym = d["list_price"], d.get("currency", "")
        except Exception as e:
            print(f"[가격] {_label(item, idx)}: {_err(e)}")
            continue

        rec = prices.setdefault(key, {"history": []})
        rec["title"] = d["title"]
        # 통화가 바뀌면(예: PC에선 원화, GitHub 서버에선 달러) 예전 기록과 비교하면 안 되므로 초기화
        if cur_sym and rec.get("currency") and rec["currency"] != cur_sym:
            print(f"[가격] {_label(item, idx)}: 통화 변경 {rec['currency']} → {cur_sym}, 기록 초기화")
            rec["history"] = []
            rec.pop("alerted_price", None)
        if cur_sym:
            rec["currency"] = cur_sym
        hist = [h for h in rec["history"] if h[0] > now - HISTORY_DAYS * 86400]
        past = [h[1] for h in hist]
        hist.append([now, d["price"]])
        rec["history"] = hist[-500:]

        # 기준가 = max(페이지 정가 or Keepa 90일 평균, 내가 기록한 평소가(중앙값))
        refs = [r for r in (ref_hint, statistics.median(past) if len(past) >= 3 else None) if r]
        ref = max(refs) if refs else None
        cur = d["price"]
        disc = round((1 - cur / ref) * 100, 1) if ref and ref > cur else 0.0
        th = threshold_for(item.get("category"), config, ov)
        target = item.get("target_price")
        hit = disc >= th or (target and cur <= float(target))

        last_alert = rec.get("alerted_price")
        if hit and (last_alert is None or cur < last_alert):
            rec["alerted_price"] = cur
            low = min(past + [cur])
            reached = bool(target and cur <= float(target))
            alerts.append(dict(
                cat=item.get("category") or "기타", disc=disc, top=bool(drops_top),
                body=(f"📉 <b>가격 하락 {disc:g}%</b>\n"
                      f"<b>{tg.esc(d['title'])}</b>\n"
                      f"💰 {cur_sym}{fmt(cur)}" +
                      (f"  (기준 {cur_sym}{fmt(ref)})" if ref else "") +
                      (f"\n🎯 목표가 {target:,.0f} 도달" if reached else "") +
                      (f"\n📊 기록상 최저가" if cur <= low else "") +
                      f"\n<a href=\"{tg.esc(d['url'])}\">상품 보기</a>"),
                short=_short(f"📉<b>{disc:g}%</b>" + (" 🎯" if reached else ""), d["title"],
                             f"{cur_sym}{fmt(cur)}", d["url"])))
        elif not hit and last_alert is not None and cur > last_alert * 1.05:
            rec.pop("alerted_price", None)  # 가격이 다시 오르면 다음 할인 때 또 알림


# ── 3) 알림 보내기: 카테고리별 묶음 + 맨 끝 TOP 요약 ──
SHORT_TITLE = 40


def _short(label, title, price, url):
    """TOP 요약용 한 줄 (이모지·번호는 보낼 때 붙임)."""
    t = title if len(title) <= SHORT_TITLE else title[:SHORT_TITLE - 1] + "…"
    show_price = price and price not in t  # 제목에 가격이 보이면 또 안 붙임
    return (f"{label} {tg.esc(t)}" + (f" · {tg.esc(price)}" if show_price else "")
            + f" · <a href=\"{tg.esc(url)}\">보기</a>")


def _emoji(cat, config):
    c = (config.get("categories") or {}).get(cat) or {}
    return c.get("emoji") or config.get("uncategorized_emoji") or "🏷️"


def _rank(a):
    """할인율 높은 순, 할인율 모르는 글은 뒤로."""
    return -(a["disc"] if a["disc"] is not None else -1)


def send_alerts(alerts, config):
    order = list((config.get("categories") or {}).keys())
    groups = {}
    for a in alerts:
        groups.setdefault(a["cat"], []).append(a)
    cats = sorted(groups, key=lambda c: (c == "기타", order.index(c) if c in order else len(order)))
    for cat in cats:
        items = sorted(groups[cat], key=_rank)
        head = f"{_emoji(cat, config)} <b>{tg.esc(cat)}</b> ({len(items)}건)"
        tg.send_long([head] + [a["body"] for a in items], sep="\n\n")
        time.sleep(0.5)

    ts = config.get("top_summary") or {}
    tops = sorted((a for a in alerts if a["top"]), key=_rank)
    if not ts.get("enabled", True) or not tops or len(alerts) < int(ts.get("min_alerts", 4)):
        return
    n = int(ts.get("max_items", 5))
    lines = ["━━━━━━━━━━", f"⭐ <b>이번 TOP</b> ({min(len(tops), n)}건)"]
    lines += [f"{i}. {_emoji(a['cat'], config)} {a['short']}" for i, a in enumerate(tops[:n], 1)]
    if len(tops) > n:
        lines.append(f"…큰 딜 {len(tops) - n}건 더 (위 카테고리 메시지 참고)")
    tg.send_long(lines)


DEMO_DEALS = [  # (카테고리 순번, 할인율, 제목, 가격) — 할인율 None은 할인율 표시 없는 글
    (0, 48, "[예시] 인기 게임 타이틀 한정판", "29,800원"),
    (0, 22, "[예시] 무선 컨트롤러", "59,000원"),
    (0, None, "[예시] 주말 디지털 세일 시작", None),
    (1, 25, "[예시] NVMe SSD 2TB", "139,000원"),
]


def send_demo(state, config):
    """/demo 요청이 있으면 가짜 딜로 실제와 같은 모양의 알림을 보냄. 기록(본 글·가격)엔 손대지 않음."""
    if not state.pop("demo_requested", False):
        return
    cats = list((config.get("categories") or {}).keys()) or ["기타"]
    ov = state.get("overrides", {})
    margin = float((config.get("top_summary") or {}).get("margin", 15))
    alerts = []
    for ci, disc, title, price in DEMO_DEALS:
        cat = cats[min(ci, len(cats) - 1)]
        big = disc is not None and disc >= threshold_for(cat, config, ov) + margin
        tag = (f"💥 <b>{disc:g}% 할인</b>" if big else f"🔥 {disc:g}% 할인") if disc is not None else "🔔 새 핫딜"
        alerts.append(dict(
            cat=cat, disc=disc, top=big,
            body=(f"{tag} · 예시\n" + (f"<b>{tg.esc(title)}</b>" if big else tg.esc(title)) + "\n"
                  + (f"💰 {tg.esc(price)}" if price else "")).rstrip(),
            short=_short(f"<b>{disc:g}%</b>" if disc is not None else "🔔", title, price, "https://example.com")))
    cat = cats[min(1, len(cats) - 1)]
    alerts.append(dict(
        cat=cat, disc=31.0, top=True,
        body="📉 <b>가격 하락 31%</b>\n<b>[예시] 내가 등록한 그래픽카드</b>\n💰 690,000  (기준 1,000,000)\n🎯 목표가 700,000 도달",
        short=_short("📉<b>31%</b> 🎯", "[예시] 내가 등록한 그래픽카드", "690,000", "https://example.com")))
    tg.send("🧪 <b>알림 미리보기</b> — 아래는 가짜 딜로 만든 예시예요. 실제 알림도 이렇게 와요.")
    time.sleep(0.5)
    # 예시에선 요약 최소 건수와 상관없이 TOP을 꼭 보여줌
    cfg = dict(config, top_summary=dict(config.get("top_summary") or {}, enabled=True, min_alerts=0))
    send_alerts(alerts, cfg)


def warn_inactive(state):
    """공개 저장소의 예약 실행은 커밋 없이 60일이 지나면 GitHub가 꺼 버림. 50일쯤 한 번 알려줌."""
    ts = os.environ.get("LAST_COMMIT_TS")
    if not ts or not ts.isdigit():
        return
    days = (time.time() - int(ts)) / 86400
    if days < INACTIVE_WARN_DAYS:
        state.pop("inactive_warned", None)
        return
    if state.get("inactive_warned") == ts:
        return
    state["inactive_warned"] = ts
    tg.send(f"⚠️ 저장소에 {days:.0f}일째 커밋이 없어요. 60일이 되면 GitHub가 자동 실행을 멈춥니다.\n"
            "GitHub 저장소에서 아무 파일이나 조금 고쳐 커밋해 주세요 (예: README 한 줄 수정).\n"
            "이미 멈췄다면 Actions 탭에서 'Enable workflow'를 누르면 다시 켜져요.")


def run_once():
    config = load_config()
    state = load_state()
    alerts = []
    # 중간에 오류가 나도 기록(명령 처리 위치·본 글)은 꼭 저장 → 같은 /add 가 두 번 처리되는 일 방지
    try:
        tg.check_connection()
        tg.handle_commands(state, config)
        send_demo(state, config)
        save_state(state)
        check_community(config, state, alerts)
        check_prices(config, state, alerts)
        state["last_run"] = datetime.now(KST).isoformat(timespec="seconds")
        warn_inactive(state)
        if state.get("paused"):
            print(f"일시정지 중 — 알림 {len(alerts)}건 생략")
        else:
            send_alerts(alerts, config)
    finally:
        save_state(state)
    print(f"{state['last_run']} 완료: 알림 {len(alerts)}건")


if __name__ == "__main__":
    if "--loop" in sys.argv:
        interval = int(load_config().get("loop_interval_sec", 300))
        tg.send("🟢 핫딜 알림 시작")
        while True:
            try:
                run_once()
            except Exception as e:
                print("오류:", _err(e))
            # 기다리는 동안에도 명령어에 빨리 반응하도록 30초마다 확인
            for _ in range(max(1, interval // 30)):
                time.sleep(30)
                try:
                    st, cf = load_state(), load_config()
                    tg.handle_commands(st, cf)
                    send_demo(st, cf)
                    save_state(st)
                except Exception as e:
                    print("명령 처리 오류:", _err(e))
    else:
        try:
            run_once()
        except Exception as e:
            # 그대로 두면 traceback 전체가 공개 로그에 찍히므로 가린 메시지만 남기고 실패 처리
            print("오류:", _err(e))
            sys.exit(1)
