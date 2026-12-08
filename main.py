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
from common import categorize, threshold_for, excluded, discount_from_title, price_from_title
from sources_community import SOURCES
from sources_price import scrape_product, keepa_product

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "state.json")
KST = timezone(timedelta(hours=9))
MAX_SEEN = 1500          # 소스별로 기억할 글 수
HISTORY_DAYS = 60        # 가격 이력 보관 기간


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
            print(f"[{key}] 수집 실패: {e}")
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
            tag = f"🔥 {disc:g}% 할인" if disc is not None else "🔔 새 핫딜"
            alerts.append(
                f"{tag} · <b>{tg.esc(cat or '기타')}</b> · {tg.esc(p['source'])}\n"
                f"{tg.esc(title)}\n" + (f"💰 {tg.esc(price)}\n" if price else "") +
                f"<a href=\"{tg.esc(p['url'])}\">글 보기</a>")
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
    ov = state.get("overrides", {})
    now = time.time()
    for item in _tracked_items(config, state):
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
            print(f"[가격] {item.get('url') or item.get('asin')}: {e}")
            continue

        rec = prices.setdefault(key, {"history": []})
        rec["title"] = d["title"]
        # 통화가 바뀌면(예: PC에선 원화, GitHub 서버에선 달러) 예전 기록과 비교하면 안 되므로 초기화
        if cur_sym and rec.get("currency") and rec["currency"] != cur_sym:
            print(f"[가격] {key}: 통화 변경 {rec['currency']} → {cur_sym}, 기록 초기화")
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
            alerts.append(
                f"📉 <b>가격 하락 {disc:g}%</b> · {tg.esc(item.get('category') or '기본')}\n"
                f"{tg.esc(d['title'])}\n"
                f"💰 {cur_sym}{fmt(cur)}" +
                (f"  (기준 {cur_sym}{fmt(ref)})" if ref else "") +
                (f"\n🎯 목표가 {target:,.0f} 도달" if target and cur <= float(target) else "") +
                (f"\n📊 기록상 최저가" if cur <= low else "") +
                f"\n<a href=\"{tg.esc(d['url'])}\">상품 보기</a>")
        elif not hit and last_alert is not None and cur > last_alert * 1.05:
            rec.pop("alerted_price", None)  # 가격이 다시 오르면 다음 할인 때 또 알림


def run_once():
    config = load_config()
    state = load_state()
    tg.handle_commands(state, config)
    alerts = []
    check_community(config, state, alerts)
    check_prices(config, state, alerts)
    state["last_run"] = datetime.now(KST).isoformat(timespec="seconds")
    if state.get("paused"):
        print(f"일시정지 중 — 알림 {len(alerts)}건 생략")
    else:
        for a in alerts[:30]:  # 한 번에 너무 많이 보내지 않기
            tg.send(a)
            time.sleep(0.5)
        if len(alerts) > 30:
            tg.send(f"…외 {len(alerts) - 30}건 더 있음")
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
                print("오류:", e)
            # 기다리는 동안에도 명령어에 빨리 반응하도록 30초마다 확인
            for _ in range(max(1, interval // 30)):
                time.sleep(30)
                try:
                    st, cf = load_state(), load_config()
                    tg.handle_commands(st, cf)
                    save_state(st)
                except Exception as e:
                    print("명령 처리 오류:", e)
    else:
        run_once()
