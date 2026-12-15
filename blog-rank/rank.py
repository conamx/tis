"""
네이버 블로그 순위 체크 (개인용, 첫 페이지만)

알려 주는 것:
  - 블로그탭 첫 페이지(1~30위) 안에서 몇 위인지
  - 통합검색 첫 화면: 블로그·카페 글 카드 중 몇 번째인지
  - 통합검색 이미지 칸: 몇 번째 사진인지 (사진 주소로도 찾을 수 있어요)

명령 창에서 바로 쓰기:
  python rank.py 내아이디 "검색어1" "검색어2"
화면으로 쓰기:
  실행.bat 더블클릭 (server.py)

개인 확인용이에요. 너무 자주, 많이 돌리면 네이버가 잠시 막을 수 있어요.
"""

import random
import re
import sys
import time
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
BLOG_RE = re.compile(r"blog\.naver\.com\\?/([A-Za-z0-9_.-]+)\\?/(\d{9,15})")
CAFE_RE = re.compile(r"cafe\.naver\.com\\?/([A-Za-z0-9_.-]+)\\?/(\d+)")
# 결과 칸마다 있는 '저장' 버튼의 data-url = 그 칸의 글 주소
KEEP_RE = re.compile(r'data-url="https?://(?:m\.)?blog\.naver\.com/([A-Za-z0-9_.-]+)/(\d{9,15})"')
BLOCK_RE = re.compile(r'data-block-id="([^"]+)"')
# 네이버 블로그 사진 주소 안의 고유값 (예: MDAxNzY2NzQyMTI1ODQ2.s2lC....)
PHOTO_RE = re.compile(r"(MDAx[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)")


def fetch(params: dict) -> str:
    url = "https://search.naver.com/search.naver?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Language": "ko-KR,ko;q=0.9",
            "Referer": "https://www.naver.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace")


def photo_key(text: str):
    m = PHOTO_RE.search(urllib.parse.unquote(text or ""))
    return m.group(1) if m else None


def blog_tab(query: str):
    """블로그탭 첫 페이지 결과를 순서대로 [(아이디, 글번호), ...]"""
    html = fetch({"ssc": "tab.blog.all", "query": query})
    items = [(b.lower(), n) for b, n in KEEP_RE.findall(html)]
    if not items:  # 화면 구조가 바뀌었을 때 대비: 링크 순서로 대신 세기
        items = [(b.lower(), n) for b, n in BLOG_RE.findall(html)]
    return list(dict.fromkeys(items))


def main_page(query: str):
    """
    통합검색 첫 화면.
    posts : 글 카드 순서대로 [{"kind": "blog"|"cafe", "id":..., "no":...}, ...]
    images: 이미지 칸 사진 순서대로 [{"id":..., "no":..., "photo": 고유값}, ...]
    """
    html = fetch({"where": "nexearch", "query": query})
    starts = [(m.start(), m.group(1)) for m in BLOCK_RE.finditer(html)] + [(len(html), "")]
    posts, images = [], []
    for (p, block), (q, _) in zip(starts, starts[1:]):
        seg = html[p:q]
        kind = block.split("/")[0]
        if kind == "image":
            for part in seg.split('\\"type\\":\\"image\\"')[1:]:
                link = re.search(r'\\"link\\":\\"([^\\"]+)', part)
                thumb = re.search(r'\\"viewerThumb\\":\\"([^\\"]+)', part)
                b = BLOG_RE.search(link.group(1)) if link else None
                images.append({
                    "id": b.group(1).lower() if b else None,
                    "no": b.group(2) if b else None,
                    "photo": photo_key(thumb.group(1)) if thumb else None,
                })
        elif kind == "review":
            b, c = BLOG_RE.search(seg), CAFE_RE.search(seg)
            first = min([x for x in (b, c) if x], key=lambda x: x.start(), default=None)
            if first is b and b:
                posts.append({"kind": "blog", "id": b.group(1).lower(), "no": b.group(2)})
            elif first is c and c:
                posts.append({"kind": "cafe", "id": c.group(1).lower(), "no": c.group(2)})
    return {"posts": posts, "images": images}


def summarize(blog_id: str, items, main, photos=()):
    """아이디 하나에 대한 결과 정리"""
    tab = [(n, k) for n, k in enumerate(items, 1) if k[0] == blog_id]
    blog_only = [p for p in main["posts"] if p["kind"] == "blog"]
    main_hits = [
        {"pos": i, "blog_pos": blog_only.index(p) + 1, "url": f"https://blog.naver.com/{p['id']}/{p['no']}"}
        for i, p in enumerate(main["posts"], 1) if p["kind"] == "blog" and p["id"] == blog_id
    ]
    img_hits = [
        {"pos": i, "url": f"https://blog.naver.com/{im['id']}/{im['no']}"}
        for i, im in enumerate(main["images"], 1) if im["id"] == blog_id
    ]
    url = (f"https://blog.naver.com/{tab[0][1][0]}/{tab[0][1][1]}" if tab
           else (main_hits[0]["url"] if main_hits else (img_hits[0]["url"] if img_hits else None)))
    return {
        "id": blog_id,
        "rank": tab[0][0] if tab else None,
        "more": [n for n, _ in tab[1:]],
        "url": url,
        "main": main_hits,
        "images": img_hits,
    }


def find_photos(photo_urls, main):
    out = []
    keys = [im["photo"] for im in main["images"]]
    for u in photo_urls:
        k = photo_key(u)
        pos = keys.index(k) + 1 if k and k in keys else None
        out.append({"photo": u, "valid": bool(k), "pos": pos, "total": len(keys)})
    return out


def describe(r):
    parts = [f"블로그탭 {r['rank']}위" if r["rank"] else "블로그탭 30위 밖"]
    if r["main"]:
        parts.append("통합검색 " + ", ".join(f"{h['pos']}번째 글(블로그 {h['blog_pos']}번째)" for h in r["main"]))
    if r["images"]:
        parts.append("이미지 칸 " + ", ".join(f"{h['pos']}번째" for h in r["images"]))
    return " | ".join(parts)


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    m = re.search(r"blog\.naver\.com/([A-Za-z0-9_.-]+)", sys.argv[1])
    blog_id = (m.group(1) if m else sys.argv[1]).strip().lower()
    for i, q in enumerate(sys.argv[2:]):
        if i:
            time.sleep(random.uniform(1.5, 3.0))
        try:
            items = blog_tab(q)
            time.sleep(random.uniform(0.8, 1.5))
            print(f"[{q}] {describe(summarize(blog_id, items, main_page(q)))}")
        except Exception as e:
            print(f"[{q}] 확인 실패 ({e})")


if __name__ == "__main__":
    main()
