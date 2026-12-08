"""상품 페이지 가격 추출 + Keepa API."""
import json
import re
import os
from bs4 import BeautifulSoup
import requests
from common import safe_fetch, parse_price, parse_currency, session

# 사이트별 (현재가 셀렉터들, 정가 셀렉터들)
SITE_SELECTORS = {
    "amazon.": (["#corePrice_feature_div .a-offscreen", "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
                 ".priceToPay .a-offscreen", "#priceblock_ourprice", "#priceblock_dealprice", ".a-price .a-offscreen"],
                [".basisPrice .a-offscreen", ".a-price.a-text-price .a-offscreen"]),
    "coupang.com": ([".total-price strong", ".prod-sale-price .total-price", ".final-price-amount"],
                    [".origin-price", ".base-price", ".original-price-amount"]),
    "11st.co.kr": ([".price_block .value", "dd.price strong"], [".price_regular .value", "del"]),
    "gmarket.co.kr": (["strong.price_real"], [".price_original"]),
    "auction.co.kr": (["strong.price_real"], [".price_original"]),
    "ebay.": ([".x-price-primary span", "#prcIsum"], [".x-additional-info__textual-display del", ".x-price-transparency--strikethrough"]),
    "rakuten.co.jp": ([".price2", "[class*=price--]"], [".price1"]),
    "newegg.com": ([".price-current"], [".price-was-data"]),
    "aliexpress.": (["[class*=price--current]", ".product-price-value"], ["[class*=price--original]"]),
}


def _jsonld_price(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
                continue
            if not isinstance(d, dict):
                continue
            if "@graph" in d:
                stack.extend(d["@graph"])
            offers = d.get("offers")
            if offers:
                for o in offers if isinstance(offers, list) else [offers]:
                    p = parse_price(o.get("price") or o.get("lowPrice"))
                    if p:
                        return p, d.get("name")
    return None, None


def _meta_price(soup):
    for attr, key in [("property", "product:price:amount"), ("property", "og:price:amount"),
                      ("itemprop", "price")]:
        t = soup.find(attrs={attr: key})
        if t:
            p = parse_price(t.get("content") or t.get_text())
            if p:
                return p
    return None


def _select(soup, sels, with_text=False):
    for s in sels:
        t = soup.select_one(s)
        if t:
            p = parse_price(t.get_text())
            if p:
                return (p, t.get_text()) if with_text else p
    return (None, "") if with_text else None


def _jsonld_currency(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        m = re.search(r'"priceCurrency"\s*:\s*"([A-Z]{3})"', tag.string or "")
        if m:
            return parse_currency(m.group(1))
    return ""


def scrape_product(url):
    """{'price', 'list_price', 'title'} 반환. 실패하면 예외."""
    # 사용자가 준 링크라 내부망 주소·과대 응답을 막는 safe_fetch 사용
    soup = BeautifulSoup(safe_fetch(url).text, "lxml")
    cur_sels, list_sels = [], []
    for k, (c, l) in SITE_SELECTORS.items():
        if k in url:
            cur_sels, list_sels = c, l
            break
    price, price_text = _select(soup, cur_sels, with_text=True)
    ld_price, ld_name = _jsonld_price(soup)
    # 접속 위치에 따라 같은 상품도 통화가 달라짐 (예: 한국 IP로 아마존 → KRW)
    currency = parse_currency(price_text) if price else _jsonld_currency(soup)
    price = price or ld_price or _meta_price(soup)
    list_price = _select(soup, list_sels)
    title = ld_name
    if not title:
        og = soup.find("meta", property="og:title")
        title = og.get("content") if og else (soup.title.get_text(strip=True) if soup.title else url)
    if not price:
        raise ValueError("가격을 찾지 못함 (봇 차단 또는 페이지 구조 변경)")
    if list_price and list_price <= price:
        list_price = None
    return {"price": price, "list_price": list_price, "title": (title or url)[:120], "currency": currency}


# ── Keepa ──
KEEPA_DOMAINS = {"com": 1, "co.uk": 2, "de": 3, "fr": 4, "co.jp": 5, "ca": 6, "it": 8, "es": 9, "in": 10, "com.mx": 11}
CURRENCY = {"com": "$", "co.uk": "£", "de": "€", "fr": "€", "it": "€", "es": "€", "co.jp": "¥", "ca": "C$", "in": "₹", "com.mx": "MX$"}


def keepa_product(asin, domain="com"):
    """{'price','avg90','title','url','currency'} (가격 단위 변환 완료)."""
    key = os.environ.get("KEEPA_KEY")
    if not key:
        raise RuntimeError("KEEPA_KEY 없음")
    try:
        r = session.get("https://api.keepa.com/product", timeout=30, params={
            "key": key, "domain": KEEPA_DOMAINS.get(domain, 1), "asin": asin, "stats": 90})
        r.raise_for_status()
    except requests.RequestException as e:
        # requests 오류 메시지엔 ?key=<키> 가 든 URL이 들어가므로 키 없이 다시 던짐
        code = getattr(getattr(e, "response", None), "status_code", "")
        raise RuntimeError(f"Keepa 요청 실패: {type(e).__name__} {code}".strip()) from None
    prods = r.json().get("products") or []
    if not prods:
        raise ValueError("Keepa에 상품 없음")
    p = prods[0]
    st = p.get("stats") or {}
    cur, avg = st.get("current") or [], st.get("avg90") or []
    div = 1 if domain == "co.jp" else 100  # Keepa는 센트 단위(엔화는 그대로)
    best_cur, best_avg = None, None
    for i in (0, 1):  # 0=아마존 직판, 1=신품 최저가
        if i < len(cur) and cur[i] and cur[i] > 0:
            if best_cur is None or cur[i] < best_cur:
                best_cur = cur[i]
                best_avg = avg[i] if i < len(avg) and avg[i] and avg[i] > 0 else None
    if not best_cur:
        raise ValueError("현재 판매가 없음")
    return {"price": best_cur / div, "avg90": (best_avg / div) if best_avg else None,
            "title": (p.get("title") or asin)[:120], "currency": CURRENCY.get(domain, "$"),
            "url": f"https://www.amazon.{domain}/dp/{asin}"}
