"""공통 유틸: HTTP, 가격/할인율 파싱, 카테고리 판정."""
import re
import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

session = requests.Session()
session.headers.update({
    "User-Agent": UA,
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
})


def fetch(url, timeout=20, **kw):
    r = session.get(url, timeout=timeout, **kw)
    r.raise_for_status()
    return r


# ── 가격 파싱 ──
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def parse_price(text):
    """'₩39,900' '$1,299.99' '39900원' → float. 실패 시 None."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    m = _NUM.search(str(text).replace(" ", " "))
    if not m:
        return None
    try:
        return float(m.group().replace(",", ""))
    except ValueError:
        return None


# 가격 문자열 속 통화 표시 → 알림에 붙일 기호 (긴 것부터 검사)
_CURRENCIES = [("KRW", "₩"), ("USD", "$"), ("US$", "$"), ("JPY", "¥"), ("EUR", "€"), ("GBP", "£"),
               ("CAD", "C$"), ("C$", "C$"), ("원", "₩"), ("₩", "₩"), ("円", "¥"), ("¥", "¥"),
               ("€", "€"), ("£", "£"), ("$", "$")]


def parse_currency(text):
    """'KRW643,769' → '₩', '$1,299' → '$'. 모르면 ''."""
    s = str(text or "")
    for code, sym in _CURRENCIES:
        if code in s:
            return sym
    return ""


_PCT = re.compile(r"(\d{1,2}(?:\.\d)?)\s*%")
_ARROW = re.compile(r"(\d[\d,]*)\s*원?\s*(?:→|->|=>|▶)\s*(\d[\d,]*)\s*원?")
_DOLLAR_OFF = re.compile(r"(\d{1,2})\s*%\s*off", re.I)


def discount_from_title(title):
    """제목에서 할인율 추정. '30%', '50% off', '39,900→19,900' 형태. 없으면 None."""
    best = None
    for m in _PCT.finditer(title):
        v = float(m.group(1))
        if 0 < v < 100:
            best = max(best or 0, v)
    m = _ARROW.search(title)
    if m:
        a, b = parse_price(m.group(1)), parse_price(m.group(2))
        if a and b and a > b:
            best = max(best or 0, round((1 - b / a) * 100, 1))
    return best


def price_from_title(title):
    """제목 속 가격 문자열(표시용)."""
    m = re.search(r"(\d[\d,]{2,})\s*원", title) or re.search(r"\$\s?\d[\d,]*(?:\.\d+)?", title)
    return m.group(0) if m else None


# ── 카테고리 ──
def _has_kw(low, kw):
    """키워드 포함 여부. 영문·숫자 키워드는 단어 단위로만 맞춤
    ('TV'가 'TVING'에, 'Monitor'가 'Monitoring'에 걸리지 않게). 한글은 그냥 포함 검사."""
    kw = str(kw).lower()
    if re.fullmatch(r"[a-z0-9 .+\-]+", kw):
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", low) is not None
    return kw in low


def categorize(title, config, overrides):
    """(카테고리명 or None, 기준 할인율).
    카테고리 순서대로 보고, 그 카테고리의 exclude 단어가 있으면 다음 카테고리로 넘어감."""
    low = title.lower()
    for name, c in (config.get("categories") or {}).items():
        if any(_has_kw(low, x) for x in c.get("exclude", [])):
            continue
        if any(_has_kw(low, kw) for kw in c.get("keywords", [])):
            th = overrides.get(name, c.get("min_discount", config["default_min_discount"]))
            return name, float(th)
    return None, float(overrides.get("_default", config["default_min_discount"]))


def threshold_for(category, config, overrides):
    if category and category in overrides:
        return float(overrides[category])
    c = (config.get("categories") or {}).get(category or "", {})
    return float(c.get("min_discount", overrides.get("_default", config["default_min_discount"])))


def excluded(title, config):
    low = title.lower()
    return any(k.lower() in low for k in config.get("exclude_keywords", []))
