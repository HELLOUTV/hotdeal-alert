"""핫딜 커뮤니티 수집기. 각 함수는 [{id, title, url, source}] 를 돌려줌."""
import re
from bs4 import BeautifulSoup
from common import fetch


def _rss(url, source):
    r = fetch(url)
    content = r.content
    # 서버가 밝힌 인코딩(헤더 또는 XML 선언)을 따름. 뽐뿌는 예전 EUC-KR에서 UTF-8로 바뀜.
    head = content[:200].decode("ascii", errors="ignore").lower()
    ctype = (r.headers.get("content-type") or "").lower()
    encoding = None
    for enc in ("euc-kr", "cp949", "ks_c_5601"):
        if enc in ctype or f'encoding="{enc}' in head:
            encoding = "cp949"
            break
    if encoding:
        content = content.decode(encoding, errors="replace").encode("utf-8")
        content = re.sub(rb'encoding="[^"]+"', b'encoding="utf-8"', content, count=1)
    soup = BeautifulSoup(content, "xml")
    out = []
    for it in soup.find_all("item"):
        title = (it.title.get_text(strip=True) if it.title else "").strip()
        link = (it.link.get_text(strip=True) if it.link else "").strip()
        guid = it.guid.get_text(strip=True) if it.guid else link
        if title and link:
            out.append({"id": f"{source}:{guid}", "title": title, "url": link, "source": source})
    return out


def _html_links(url, source, href_re, base):
    """목록 페이지에서 글 링크를 뽑는 범용 파서 (사이트 구조가 바뀌어도 잘 버팀)."""
    soup = BeautifulSoup(fetch(url).text, "lxml")
    pat = re.compile(href_re)
    posts = {}
    for a in soup.find_all("a", href=True):
        m = pat.search(a["href"])
        if not m:
            continue
        pid = m.group(1)
        text = " ".join(a.get_text(" ", strip=True).split())
        text = re.sub(r"\s*\[\d+\]\s*$", "", text)  # 끝의 댓글수 제거
        if len(text) < 4:
            continue
        if pid not in posts or len(text) > len(posts[pid]["title"]):
            href = a["href"] if a["href"].startswith("http") else base + a["href"]
            posts[pid] = {"id": f"{source}:{pid}", "title": text, "url": href, "source": source}
    return list(posts.values())


def ppomppu():
    return _rss("https://www.ppomppu.co.kr/rss.php?id=ppomppu", "뽐뿌")


def ppomppu_overseas():
    return _rss("https://www.ppomppu.co.kr/rss.php?id=ppomppu4", "해외뽐뿌")


def ruliweb():
    return _rss("https://bbs.ruliweb.com/market/board/1020/rss", "루리웹")


def quasarzone():
    return _html_links("https://quasarzone.com/bbs/qb_saleinfo", "퀘이사존",
                       r"/bbs/qb_saleinfo/views/(\d+)", "https://quasarzone.com")


def clien():
    return _html_links("https://www.clien.net/service/board/jirum", "클리앙",
                       r"/service/board/jirum/(\d+)", "https://www.clien.net")


def slickdeals():
    return _rss("https://slickdeals.net/newsearch.php?mode=frontpage&searcharea=deals"
                "&searchin=first&rss=1", "Slickdeals")


SOURCES = {
    "ppomppu": ppomppu,
    "ppomppu_overseas": ppomppu_overseas,
    "ruliweb": ruliweb,
    "quasarzone": quasarzone,
    "clien": clien,
    "slickdeals": slickdeals,
}
