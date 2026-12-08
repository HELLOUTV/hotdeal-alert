"""텔레그램 알림 보내기 + 명령어 처리."""
import html
import os
import re
from common import session

TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = str(os.environ.get("TELEGRAM_CHAT_ID", ""))
API = f"https://api.telegram.org/bot{TOKEN}"

HELP = """<b>핫딜 알림봇 명령어</b>
/add 상품URL [카테고리] [목표가] — 가격 추적 등록
/keepa ASIN [com|co.jp|de..] [카테고리] — Keepa 추적
/list — 추적 목록
/del 번호 — 추적 삭제
/cat — 카테고리별 할인 기준 보기
/setcat 카테고리 퍼센트 — 기준 변경 (예: /setcat 게임 25)
/setcat 기본 퍼센트 — 기본 기준 변경
/pause, /resume — 알림 일시정지/재개
/test — 연결 테스트"""


def send(text, preview=False):
    if not TOKEN or not CHAT_ID:
        if os.environ.get("GITHUB_ACTIONS"):
            # 공개 로그에 등록 상품 링크가 남지 않도록 내용은 생략
            print("[telegram 미설정] 알림 1건 (공개 로그라 내용 생략)")
        else:
            print("[telegram 미설정]\n" + text)
        return
    try:
        r = session.post(f"{API}/sendMessage", timeout=20, data={
            "chat_id": CHAT_ID, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "false" if preview else "true"})
        res = r.json()
        if not res.get("ok"):
            # 401 Unauthorized = 토큰 틀림, 400 chat not found = 채팅 ID 틀림(또는 봇에게 먼저 말 안 걸었음)
            print(f"텔레그램 전송 실패: {res.get('error_code')} {res.get('description')}")
    except Exception as e:
        # 예외 메시지엔 토큰이 든 URL이 섞일 수 있어 종류만 출력
        print("텔레그램 전송 실패:", type(e).__name__)


def check_connection():
    """토큰·채팅 ID가 맞는지 확인해 로그에 남김 (메시지는 안 보냄)."""
    if not TOKEN or not CHAT_ID:
        print("텔레그램: 토큰 또는 채팅 ID 없음")
        return
    try:
        me = session.get(f"{API}/getMe", timeout=20).json()
        if not me.get("ok"):
            print(f"텔레그램 토큰 오류: {me.get('error_code')} {me.get('description')}")
            return
        chat = session.get(f"{API}/getChat", timeout=20, params={"chat_id": CHAT_ID}).json()
        if chat.get("ok"):
            print("텔레그램 연결 정상 (토큰·채팅 ID 확인됨)")
        else:
            print(f"텔레그램 채팅 ID 오류: {chat.get('error_code')} {chat.get('description')}")
    except Exception as e:
        print("텔레그램 확인 실패:", type(e).__name__)


def esc(s):
    return html.escape(str(s))


def handle_commands(state, config):
    """쌓인 명령어를 읽어서 처리. Actions처럼 한 번씩 실행돼도 동작함."""
    if not TOKEN:
        return
    try:
        r = session.get(f"{API}/getUpdates", timeout=20,
                        params={"offset": state.get("tg_offset", 0), "timeout": 0})
        res = r.json()
        if not res.get("ok"):
            print(f"getUpdates 실패: {res.get('error_code')} {res.get('description')}")
            return
        updates = res.get("result", [])
    except Exception as e:
        print("getUpdates 실패:", type(e).__name__)
        return
    for u in updates:
        state["tg_offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != CHAT_ID:
            continue  # 내 채팅 말고는 무시
        text = (msg.get("text") or "").strip()
        if text.startswith("/"):
            try:
                _run(text, state, config)
            except Exception as e:
                send(f"⚠️ 명령 처리 오류: {esc(e)}")


def _run(text, state, config):
    parts = text.split()
    cmd = parts[0].split("@")[0].lower()
    args = parts[1:]
    tracked = state.setdefault("tracked", [])
    ov = state.setdefault("overrides", {})

    if cmd in ("/start", "/help"):
        send(HELP)
    elif cmd == "/test":
        send("✅ 연결 정상! 핫딜 감시 중입니다.")
    elif cmd == "/add":
        url = next((a for a in args if a.startswith("http")), None)
        if not url:
            return send("사용법: /add 상품URL [카테고리] [목표가]")
        rest = [a for a in args if a != url]
        target = next((float(a.replace(",", "")) for a in rest if re.fullmatch(r"[\d,.]+", a)), None)
        cat = next((a for a in rest if not re.fullmatch(r"[\d,.]+", a)), None)
        tracked.append({"type": "url", "url": url, "category": cat, "target_price": target})
        send(f"➕ 추적 등록 ({len(tracked)}번)\n{esc(url)}\n카테고리: {esc(cat or '기본')}"
             + (f"\n목표가: {target:,.0f}" if target else "") + "\n다음 확인 때 첫 가격을 기록합니다.")
    elif cmd == "/keepa":
        if not args:
            return send("사용법: /keepa ASIN [com|co.jp|de] [카테고리]")
        asin = args[0].upper()
        dom = next((a for a in args[1:] if a in ("com", "co.jp", "de", "co.uk", "fr", "it", "es", "ca")), "com")
        cat = next((a for a in args[1:] if a != dom), None)
        tracked.append({"type": "keepa", "asin": asin, "domain": dom, "category": cat})
        send(f"➕ Keepa 추적 등록 ({len(tracked)}번): {asin} (amazon.{dom})")
    elif cmd == "/list":
        if not tracked:
            return send("추적 중인 상품이 없어요. /add 로 등록하세요.")
        hist = state.get("prices", {})
        lines = ["<b>추적 목록</b>"]
        for i, t in enumerate(tracked, 1):
            key = t.get("url") or f"keepa:{t.get('asin')}"
            h = hist.get(key, {})
            last = h.get("history", [[None, None]])[-1][1] if h.get("history") else None
            name = h.get("title") or key
            lines.append(f"{i}. {esc(name[:50])}\n   현재 {esc(h.get('currency', ''))}{last:,.0f} / {esc(t.get('category') or '기본')}"
                         if last else f"{i}. {esc(name[:60])} (아직 미확인)")
        send("\n".join(lines))
    elif cmd == "/del":
        try:
            i = int(args[0]) - 1
            t = tracked.pop(i)
            send(f"🗑 삭제: {esc(t.get('url') or t.get('asin'))}")
        except Exception:
            send("사용법: /del 번호  (/list 로 번호 확인)")
    elif cmd == "/cat":
        lines = ["<b>카테고리별 할인 기준</b>"]
        for name, c in (config.get("categories") or {}).items():
            lines.append(f"• {esc(name)}: {float(ov.get(name, c.get('min_discount', config['default_min_discount']))):g}%")
        lines.append(f"• 기본: {float(ov.get('_default', config['default_min_discount'])):g}%")
        send("\n".join(lines))
    elif cmd == "/setcat":
        if len(args) < 2:
            return send("사용법: /setcat 카테고리 퍼센트")
        name, pct = " ".join(args[:-1]), float(args[-1].rstrip("%"))
        key = "_default" if name in ("기본", "default") else name
        if key != "_default" and name not in (config.get("categories") or {}):
            return send(f"'{esc(name)}' 카테고리가 없어요. 새 카테고리는 config.yaml 에서 추가하세요.")
        ov[key] = pct
        send(f"✏️ {esc(name)} 기준 → {pct:g}%")
    elif cmd == "/pause":
        state["paused"] = True
        send("⏸ 알림 일시정지")
    elif cmd == "/resume":
        state["paused"] = False
        send("▶️ 알림 재개")
    else:
        send(HELP)
