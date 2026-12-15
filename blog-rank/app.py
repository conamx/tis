"""
블로그 순위 체크 (개인용 프로그램)

- 내 블로그 아이디를 저장해 두고, 검색어만 넣으면 네이버 첫 화면 순위를 보여 줘요.
  · 블로그탭 첫 페이지(1~30위) 몇 위인지
  · 통합검색 첫 화면에서 블로그·카페 글 중 몇 번째인지
  · 통합검색 이미지 칸에서 몇 번째 사진인지
  · AI 브리핑·관련질문·메이트 추천 같은 다른 칸에 나왔는지
- 내 컴퓨터의 사진 파일을 넣으면, 그 사진이 이미지 칸 몇 번째에 있는지도 찾아 줘요.

필요한 것: 파이썬 3.9 이상, Pillow (실행.bat가 처음 한 번 자동으로 설치해요)
"""

import csv
import io
import json
import os
import queue
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image
except ImportError:  # 사진 찾기만 못 쓰고 나머지는 동작
    Image = None

APP_NAME = "블로그 순위 체크"
SETTINGS = Path.home() / ".blog_rank_settings.json"

# ───────────────────────── 네이버 읽기 ─────────────────────────

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
BLOG_RE = re.compile(r"blog\.naver\.com\\?/([A-Za-z0-9_.-]+)\\?/(\d{9,15})")
CAFE_RE = re.compile(r"cafe\.naver\.com\\?/([A-Za-z0-9_.-]+)\\?/(\d+)")
KEEP_RE = re.compile(r'data-url="https?://(?:m\.)?blog\.naver\.com/([A-Za-z0-9_.-]+)/(\d{9,15})"')
BLOCK_RE = re.compile(r'data-block-id="([^"]+)"')


def _get(url: str, referer="https://www.naver.com/") -> bytes:
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9", "Referer": referer}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def _search(params: dict) -> str:
    url = "https://search.naver.com/search.naver?" + urllib.parse.urlencode(params)
    return _get(url).decode("utf-8", errors="replace")


def _unescape_json(s: str) -> str:
    try:
        return json.loads('"' + s + '"')
    except Exception:
        return s.replace("\\/", "/")


THUMB_RE = re.compile(r'<img[^>]*?src="(https://search\.pstatic\.net/common/\?[^"]+)"')


def _thumbs(seg: str):
    """글 카드 안의 사진 주소들 (프로필 같은 작은 사진은 빼고)"""
    out = []
    for u in THUMB_RE.findall(seg):
        u = u.replace("&amp;", "&")
        m = re.search(r"type=f+(\d+)_(\d+)", u)
        if m and int(m.group(1)) < 100:  # 프로필 사진
            continue
        if u not in out:
            out.append(u)
    return out


def blog_tab(query: str):
    """블로그탭 첫 페이지 결과 순서대로 [{"id","no","thumbs"}, ...]"""
    html = _search({"ssc": "tab.blog.all", "query": query})
    marks = [(m.start(), m.group(1).lower(), m.group(2)) for m in KEEP_RE.finditer(html)]
    if not marks:  # 화면 구조가 바뀌었을 때 대비
        marks = [(m.start(), m.group(1).lower(), m.group(2)) for m in BLOG_RE.finditer(html)]
    items, seen = [], set()
    bounds = [p for p, _, _ in marks] + [len(html)]
    for k, (p, bid, no) in enumerate(marks):
        if (bid, no) in seen:
            continue
        seen.add((bid, no))
        items.append({"id": bid, "no": no, "thumbs": _thumbs(html[p:bounds[k + 1]])})
    return items


def main_page(query: str):
    """통합검색 첫 화면: 글 카드 순서(사진 포함), 이미지 칸 사진 순서, 그 밖의 칸(AI 브리핑 등)의 블로그 글"""
    html = _search({"where": "nexearch", "query": query})
    starts = [(m.start(), m.group(1)) for m in BLOCK_RE.finditer(html)] + [(len(html), "")]
    posts, images, others = [], [], []
    for (p, block), (q, _) in zip(starts, starts[1:]):
        seg = html[p:q]
        kind = block.split("/")[0]
        if kind == "image":
            for part in seg.split('\\"type\\":\\"image\\"')[1:]:
                link = re.search(r'\\"link\\":\\"([^\\"]+)', part)
                thumb = re.search(r'\\"viewerThumb\\":\\"([^\\"]+)', part) or re.search(
                    r'\\"thumb\\":\\"([^\\"]+)', part)
                b = BLOG_RE.search(link.group(1)) if link else None
                images.append({
                    "id": b.group(1).lower() if b else None,
                    "no": b.group(2) if b else None,
                    "link": _unescape_json(link.group(1)) if link else None,
                    "thumb": _unescape_json(thumb.group(1)) if thumb else None,
                })
        elif kind == "review":
            b, c = BLOG_RE.search(seg), CAFE_RE.search(seg)
            first = min([x for x in (b, c) if x], key=lambda x: x.start(), default=None)
            if first is not None:
                kind2 = "blog" if first is b else "cafe"
                posts.append({
                    "kind": kind2,
                    "id": first.group(1).lower(),
                    "no": first.group(2),
                    "url": f"https://{kind2}.naver.com/{first.group(1)}/{first.group(2)}",
                    "thumbs": _thumbs(seg),
                })
        else:
            found = list(dict.fromkeys((b.lower(), n) for b, n in BLOG_RE.findall(seg)))
            if found:
                h2 = re.search(r"<h2[^>]*>(.*?)</h2>", seg, re.S)
                name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h2.group(1))).strip() if h2 else kind
                others.append({"name": name or kind, "posts": found})
    return {"posts": posts, "images": images, "others": others}


def summarize(blog_id, items, main):
    tab = [n for n, k in enumerate(items, 1) if k["id"] == blog_id]
    tab_url = next((f"https://blog.naver.com/{k['id']}/{k['no']}" for k in items if k["id"] == blog_id), None)
    blogs = [p for p in main["posts"] if p["kind"] == "blog"]
    main_pos = [(i, blogs.index(p) + 1, f"https://blog.naver.com/{p['id']}/{p['no']}")
                for i, p in enumerate(main["posts"], 1) if p["kind"] == "blog" and p["id"] == blog_id]
    img_pos = [(i, f"https://blog.naver.com/{im['id']}/{im['no']}")
               for i, im in enumerate(main["images"], 1) if im["id"] == blog_id]
    etc = [(o["name"], i, f"https://blog.naver.com/{b}/{n}")
           for o in main.get("others", []) for i, (b, n) in enumerate(o["posts"], 1) if b == blog_id]
    return {
        "tab": tab,
        "main": main_pos,
        "images": img_pos,
        "etc": etc,
        "url": tab_url or (main_pos[0][2] if main_pos else (img_pos[0][1] if img_pos else (etc[0][2] if etc else ""))),
    }


def friendly(e) -> str:
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (403, 429):
            return "네이버가 잠시 막았어요. 10~30분 뒤에 다시 해 보세요"
        return f"네이버 응답 오류 ({e.code})"
    if isinstance(e, (TimeoutError, OSError)) and "timed out" in str(e):
        return "응답이 너무 늦어요. 잠시 뒤 다시 해 보세요"
    if isinstance(e, urllib.error.URLError):
        return "인터넷 연결을 확인해 주세요"
    return str(e)[:80]


def rank_change(prev, now) -> str:
    """지난번 블로그탭 순위와 비교 (0 = 30위 밖, None = 처음 확인)"""
    if prev is None or prev == now:
        return ""
    if not prev:
        return " (새로 진입)"
    if not now:
        return " (▼ 밖으로)"
    return f" (▲{prev - now})" if now < prev else f" (▼{now - prev})"


# ───────────────────────── 사진 비교 ─────────────────────────

def dhash(img, size=8) -> int:
    """사진 모양 지문 (크기가 달라지거나 다시 저장돼도 거의 같게 나옴)"""
    g = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for y in range(size):
        row = px[y * (size + 1):(y + 1) * (size + 1)]
        for x in range(size):
            bits = (bits << 1) | (1 if row[x] > row[x + 1] else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


class PhotoPrint:
    """내 사진 하나. 네이버가 사진을 자르는 모양마다 지문을 만들어 비교해요."""

    def __init__(self, path):
        from PIL import ImageOps
        with Image.open(path) as im:
            try:  # 휴대폰 사진 회전 정보 반영
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            im = im.convert("RGB")
            im.thumbnail((900, 900), Image.LANCZOS)
            self.img = im
        self.path = path
        self.name = os.path.basename(path)
        self.full = dhash(self.img)
        self._crops = {}

    def hash_for(self, thumb_url):
        """thumb 주소의 type=f250_208 같은 값을 보고 같은 모양으로 잘라 비교"""
        from PIL import ImageOps
        m = re.search(r"type=f+(\d+)_(\d+)", thumb_url or "")
        if not m:
            return self.full
        key = (int(m.group(1)), int(m.group(2)))
        if key not in self._crops:
            self._crops[key] = dhash(ImageOps.fit(self.img, key, Image.LANCZOS))
        return self._crops[key]


MATCH_LIMIT = 10  # 64칸 중 다른 칸이 이 숫자 이하면 같은 사진으로 봐요


class ThumbCache:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def _one(self, url):
        try:
            data = _get(url, referer="https://search.naver.com/")
            with Image.open(io.BytesIO(data)) as im:
                return dhash(im)
        except Exception:
            return None

    def fetch_all(self, urls):
        """사진 서버에서 여러 장을 동시에 받아 지문 만들기"""
        from concurrent.futures import ThreadPoolExecutor
        todo = [u for u in dict.fromkeys(urls) if u and u not in self.cache]
        with ThreadPoolExecutor(max_workers=6) as ex:
            for u, h in zip(todo, ex.map(self._one, todo)):
                self.cache[u] = h

    def get(self, url):
        return self.cache.get(url)


def find_photo(photo, items, main, thumbs):
    """사진 하나가 블로그탭/통합검색 글/이미지 칸 어디에 있는지 전부 찾기"""
    def hit(urls):
        for u in urls:
            h = thumbs.get(u)
            if h is not None and hamming(photo.hash_for(u), h) <= MATCH_LIMIT:
                return True
        return False

    tab = [(n, f"https://blog.naver.com/{it['id']}/{it['no']}") for n, it in enumerate(items, 1)
           if hit(it["thumbs"])]
    post = [(n, p["url"]) for n, p in enumerate(main["posts"], 1) if hit(p["thumbs"])]
    img = [(n, im.get("link") or "") for n, im in enumerate(main["images"], 1)
           if im.get("thumb") and hit([im["thumb"]])]
    url = (post or tab or img or [(0, "")])[0][1]
    return {"tab": tab, "main": post, "images": img, "url": url}


# ───────────────────────── 화면 ─────────────────────────

C = {
    "bg": "#F3F5F8", "card": "#FFFFFF", "ink": "#16191F", "sub": "#5B6472", "mute": "#8A93A0",
    "line": "#E6E9EE", "pri": "#2F6FED", "pri_d": "#1E57C8", "pri_bg": "#EAF1FE",
    "ok": "#E6F6EE", "ok_t": "#0B7F57", "no_t": "#8A93A0",
}


def pick_font():
    import tkinter.font as tkf
    fams = set(tkf.families())
    for f in ("Pretendard", "맑은 고딕", "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans CJK KR",
              "Noto Sans KR", "NanumGothic"):
        if f in fams:
            return f
    return "TkDefaultFont"


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.rows = []
        self.running = False
        self.photos = []  # [PhotoPrint]
        self.last = {}  # "검색어\t아이디" -> 지난번 블로그탭 순위 (0 = 30위 밖)
        self.thumbs = ThumbCache() if Image else None
        self.font = pick_font()
        self._style()
        self._build()
        self._load()
        self.root.after(100, self._poll)

    # 모양
    def _style(self):
        r, f = self.root, self.font
        r.title(APP_NAME)
        r.geometry("1080x720")
        r.minsize(900, 600)
        r.configure(bg=C["bg"])
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", font=(f, 10), background=C["bg"], foreground=C["ink"])
        s.configure("Card.TFrame", background=C["card"])
        s.configure("Bg.TFrame", background=C["bg"])
        s.configure("Card.TLabel", background=C["card"], foreground=C["ink"], font=(f, 11, "bold"))
        s.configure("Hint.TLabel", background=C["card"], foreground=C["mute"], font=(f, 9))
        s.configure("Title.TLabel", background=C["bg"], foreground=C["ink"], font=(f, 17, "bold"))
        s.configure("Sub.TLabel", background=C["bg"], foreground=C["sub"], font=(f, 10))
        s.configure("Status.TLabel", background=C["bg"], foreground=C["sub"], font=(f, 10))
        s.configure("Go.TButton", font=(f, 12, "bold"), foreground="#fff", background=C["pri"],
                    borderwidth=0, padding=(16, 10))
        s.map("Go.TButton", background=[("disabled", "#9DB8F2"), ("active", C["pri_d"])])
        s.configure("Soft.TButton", font=(f, 10, "bold"), foreground=C["pri_d"], background=C["pri_bg"],
                    borderwidth=0, padding=(12, 6))
        s.map("Soft.TButton", background=[("active", "#DCE7FD")])
        s.configure("TEntry", fieldbackground="#F8FAFC", bordercolor=C["line"], lightcolor=C["line"],
                    darkcolor=C["line"], padding=6)
        s.configure("Treeview", font=(f, 10), rowheight=30, background="#fff", fieldbackground="#fff",
                    bordercolor=C["line"], borderwidth=0)
        s.configure("Treeview.Heading", font=(f, 10, "bold"), background="#F6F8FB", foreground=C["sub"],
                    borderwidth=0, relief="flat", padding=(6, 6))
        s.map("Treeview", background=[("selected", C["pri_bg"])], foreground=[("selected", C["ink"])])
        s.configure("Horizontal.TProgressbar", troughcolor=C["line"], background=C["pri"], borderwidth=0,
                    lightcolor=C["pri"], darkcolor=C["pri"], thickness=6)

    def _card(self, parent, title, hint=""):
        outer = ttk.Frame(parent, style="Card.TFrame", padding=14)
        head = ttk.Frame(outer, style="Card.TFrame")
        head.pack(fill="x", pady=(0, 8))
        ttk.Label(head, text=title, style="Card.TLabel").pack(side="left")
        if hint:
            ttk.Label(head, text=hint, style="Hint.TLabel").pack(side="right")
        return outer

    def _text(self, parent, h):
        t = tk.Text(parent, height=h, font=(self.font, 11), relief="flat", bg="#F8FAFC", fg=C["ink"],
                    highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["pri"],
                    insertbackground=C["ink"], padx=8, pady=6, wrap="none")
        return t

    def _list(self, parent, h):
        lb = tk.Listbox(parent, height=h, font=(self.font, 11), relief="flat", bg="#F8FAFC",
                        fg=C["pri_d"], selectbackground=C["pri_bg"], selectforeground=C["ink"],
                        highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["pri"],
                        activestyle="none", selectmode="extended")
        return lb

    def _build(self):
        r = self.root
        top = ttk.Frame(r, style="Bg.TFrame", padding=(20, 16, 20, 6))
        top.pack(fill="x")
        ttk.Label(top, text="블로그 순위 체크", style="Title.TLabel").pack(anchor="w")
        ttk.Label(top, text="검색어만 넣으면 내 블로그가 네이버 첫 화면 어디에 있는지 보여 드려요",
                  style="Sub.TLabel").pack(anchor="w", pady=(2, 0))

        body = ttk.Frame(r, style="Bg.TFrame", padding=(20, 8, 20, 8))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, style="Bg.TFrame", width=350)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = ttk.Frame(body, style="Bg.TFrame")
        right.pack(side="left", fill="both", expand=True, padx=(14, 0))

        # 블로그 아이디
        c1 = self._card(left, "내 블로그 아이디", "자동 저장돼요")
        c1.pack(fill="x")
        self.id_list = self._list(c1, 4)
        self.id_list.pack(fill="x")
        row = ttk.Frame(c1, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="삭제", style="Soft.TButton", width=5, command=self.del_id).pack(side="right", padx=(6, 0))
        ttk.Button(row, text="추가", style="Soft.TButton", width=5, command=self.add_id).pack(side="right", padx=(6, 0))
        self.id_in = ttk.Entry(row, font=(self.font, 11), width=10)
        self.id_in.pack(side="left", fill="x", expand=True)
        self.id_in.bind("<Return>", lambda e: self.add_id())

        # 검색어
        c2 = self._card(left, "검색어", "한 줄에 하나씩")
        c2.pack(fill="both", expand=True, pady=(12, 0))
        self.kw = self._text(c2, 6)
        self.kw.pack(fill="both", expand=True)

        # 사진
        c3 = self._card(left, "사진으로 찾기", "선택")
        c3.pack(fill="x", pady=(12, 0))
        self.ph_list = self._list(c3, 3)
        self.ph_list.configure(fg=C["ink"])
        self.ph_list.pack(fill="x")
        row = ttk.Frame(c3, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="사진 파일 추가", style="Soft.TButton", command=self.add_photos).pack(side="left")
        ttk.Button(row, text="빼기", style="Soft.TButton", command=self.del_photo).pack(side="left", padx=(6, 0))

        # 결과
        c4 = self._card(right, "결과", "줄을 두 번 누르면 글이 열려요")
        c4.pack(fill="both", expand=True)
        cols = ("kw", "who", "tab", "main", "img", "etc", "url")
        heads = ("검색어", "대상", "블로그탭", "통합검색 글", "이미지 칸", "다른 칸", "주소")
        widths = (110, 120, 110, 100, 80, 150, 160)
        wrap = ttk.Frame(c4, style="Card.TFrame")
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="w" if c in ("kw", "who", "url") else "center",
                             stretch=(c == "url"))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.tag_configure("top", foreground=C["ok_t"])
        self.tree.tag_configure("none", foreground=C["no_t"])
        self.tree.tag_configure("err", foreground="#C4242F")
        self.tree.tag_configure("img", foreground="#6B3FD1")
        self.tree.bind("<Double-1>", self.open_row)
        self.tree.bind("<<TreeviewSelect>>", self.show_detail)
        self.detail = tk.Label(c4, text="줄을 누르면 자세한 위치가 여기 나와요", anchor="w", justify="left",
                               bg=C["card"], fg=C["sub"], font=(self.font, 10), wraplength=600)
        self.detail.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(c4, style="Card.TFrame")
        row.pack(fill="x", pady=(10, 0))
        ttk.Button(row, text="엑셀로 저장", style="Soft.TButton", command=self.save_csv).pack(side="right")
        ttk.Button(row, text="결과 지우기", style="Soft.TButton", command=self.clear).pack(side="right", padx=6)

        # 아래
        bottom = ttk.Frame(r, style="Bg.TFrame", padding=(20, 4, 20, 16))
        bottom.pack(fill="x")
        self.go = ttk.Button(bottom, text="순위 확인", style="Go.TButton", command=self.start)
        self.go.pack(side="right")
        mid = ttk.Frame(bottom, style="Bg.TFrame")
        mid.pack(side="left", fill="x", expand=True, padx=(0, 14))
        self.status = ttk.Label(mid, text="준비됐어요", style="Status.TLabel")
        self.status.pack(anchor="w")
        self.bar = ttk.Progressbar(mid, mode="determinate", style="Horizontal.TProgressbar")
        self.bar.pack(fill="x", pady=(6, 0))

    # 저장/불러오기
    def _load(self):
        try:
            d = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        for i in d.get("ids", []):
            self.id_list.insert("end", i)
        self.kw.insert("1.0", d.get("keywords", ""))
        self.last = d.get("last", {})

    def _save(self):
        d = {"ids": list(self.id_list.get(0, "end")), "keywords": self.kw.get("1.0", "end").strip(),
             "last": self.last}
        try:
            SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    # 아이디
    def add_id(self):
        v = self.id_in.get().strip()
        m = re.search(r"blog\.naver\.com/([A-Za-z0-9_.-]+)", v) or re.search(r"blogId=([A-Za-z0-9_.-]+)", v)
        v = (m.group(1) if m else v).lower()
        if not re.fullmatch(r"[a-z0-9_.-]{2,40}", v):
            messagebox.showinfo(APP_NAME, "블로그 아이디나 블로그 주소를 넣어 주세요")
            return
        if v not in self.id_list.get(0, "end"):
            self.id_list.insert("end", v)
        self.id_in.delete(0, "end")
        self._save()

    def del_id(self):
        for i in reversed(self.id_list.curselection()):
            self.id_list.delete(i)
        self._save()

    # 사진
    def add_photos(self):
        if Image is None:
            messagebox.showinfo(APP_NAME, "사진 찾기에는 Pillow가 필요해요.\n실행.bat로 실행하면 자동으로 설치돼요.")
            return
        paths = filedialog.askopenfilenames(
            title="찾을 사진 고르기",
            filetypes=[("사진", "*.jpg *.jpeg *.png *.webp *.gif *.bmp"), ("모든 파일", "*.*")])
        for p in paths:
            if any(p == x.path for x in self.photos):
                continue
            try:
                pp = PhotoPrint(p)
            except Exception:
                messagebox.showinfo(APP_NAME, f"이 사진은 열 수 없어요:\n{os.path.basename(p)}")
                continue
            self.photos.append(pp)
            self.ph_list.insert("end", os.path.basename(p))

    def del_photo(self):
        for i in reversed(self.ph_list.curselection()):
            self.ph_list.delete(i)
            del self.photos[i]

    # 실행
    def start(self):
        if self.running:
            return
        ids = list(self.id_list.get(0, "end"))
        kws = [k.strip() for k in self.kw.get("1.0", "end").splitlines() if k.strip()]
        kws = list(dict.fromkeys(kws))
        if len(kws) > 30:
            messagebox.showinfo(APP_NAME, f"검색어가 {len(kws)}개예요. 네이버가 막지 않도록 앞의 30개만 확인할게요")
            kws = kws[:30]
        if not ids and not self.photos:
            messagebox.showinfo(APP_NAME, "블로그 아이디를 추가하거나 사진을 넣어 주세요")
            return
        if not kws:
            messagebox.showinfo(APP_NAME, "검색어를 넣어 주세요")
            return
        self._save()
        self.running = True
        self.go.state(["disabled"])
        self.bar.configure(maximum=len(kws), value=0)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        photos = list(self.photos)
        threading.Thread(target=self._work, args=(ids, kws, photos, stamp, dict(self.last)), daemon=True).start()

    def _work(self, ids, kws, photos, stamp, prev):
        last = 0.0
        cur = {}

        def wait():
            nonlocal last
            gap = time.time() - last
            need = random.uniform(1.2, 2.2)
            if gap < need:
                time.sleep(need - gap)
            last = time.time()

        for n, kw in enumerate(kws, 1):
            self.q.put(("status", f'"{kw}" 확인 중… ({n}/{len(kws)})'))
            try:
                wait()
                items = blog_tab(kw)
                wait()
                main = main_page(kw)
                rows = []
                for bid in ids:
                    s = summarize(bid, items, main)
                    now = s["tab"][0] if s["tab"] else 0
                    cur[f"{kw}\t{bid}"] = now
                    tab = f"{now}위" + (f" 외 {len(s['tab']) - 1}" if len(s["tab"]) > 1 else "") \
                        if now else "30위 밖"
                    tab += rank_change(prev.get(f"{kw}\t{bid}"), now)
                    mp = (", ".join(str(a) for a, _, _ in s["main"]) + "번째") if s["main"] else "-"
                    ip = (", ".join(str(a) for a, _ in s["images"]) + "번째") if s["images"] else "-"
                    etc = ", ".join(f"{name} {i}번째" for name, i, _ in s["etc"]) or "-"
                    tag = "top" if s["tab"] and s["tab"][0] <= 10 else (
                        "none" if not (s["tab"] or s["main"] or s["images"] or s["etc"]) else
                        ("img" if s["images"] and not s["tab"] else ""))
                    rows.append((stamp, kw, bid, tab, mp, ip, etc, s["url"], tag))
                self.q.put(("rows", rows))
                rows = []
                if photos and self.thumbs:
                    self.q.put(("status", f'"{kw}" 사진 비교 중… ({n}/{len(kws)})'))
                    urls = [u for it in items for u in it["thumbs"]] + \
                           [u for p in main["posts"] for u in p["thumbs"]] + \
                           [im["thumb"] for im in main["images"] if im.get("thumb")]
                    self.thumbs.fetch_all(urls)
                    for ph in photos:
                        f = find_photo(ph, items, main, self.thumbs)
                        tab = (", ".join(str(a) for a, _ in f["tab"]) + "위") if f["tab"] else "-"
                        mp = (", ".join(str(a) for a, _ in f["main"]) + "번째") if f["main"] else "-"
                        ip = (", ".join(str(a) for a, _ in f["images"]) + "번째") if f["images"] else "-"
                        found = f["tab"] or f["main"] or f["images"]
                        tag = "top" if (f["tab"] and f["tab"][0][0] <= 10) or f["main"] else ("img" if found else "none")
                        if not found:
                            tab = "없음"
                        rows.append((stamp, kw, "📷 " + ph.name, tab, mp, ip, "-", f["url"], tag))
                self.q.put(("rows", rows))
            except Exception as e:
                self.q.put(("rows", [(stamp, kw, "", "확인 실패", "-", "-", "-", friendly(e), "err")]))
                if isinstance(e, urllib.error.HTTPError) and e.code in (403, 429):
                    self.q.put(("bar", n))
                    self.q.put(("done", (stamp, cur, "네이버가 잠시 막아서 멈췄어요")))
                    return
            self.q.put(("bar", n))
        self.q.put(("done", (stamp, cur, "")))

    def _poll(self):
        try:
            while True:
                kind, v = self.q.get_nowait()
                if kind == "status":
                    self.status.configure(text=v)
                elif kind == "bar":
                    self.bar.configure(value=v)
                elif kind == "rows":
                    for r in v:
                        self.rows.append(r[:8])
                        self.tree.insert("", "end", values=r[1:8], tags=(r[8],) if r[8] else ())
                    kids = self.tree.get_children()
                    if kids:
                        self.tree.see(kids[-1])
                elif kind == "done":
                    stamp, cur, why = v
                    self.running = False
                    self.go.state(["!disabled"])
                    self.last.update(cur)
                    self._save()
                    self.status.configure(text=f"{why or '다 확인했어요'} · {stamp}")
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    # 결과
    def open_row(self, _e=None):
        sel = self.tree.selection()
        if sel:
            url = self.tree.item(sel[0], "values")[6]
            if url.startswith("http"):
                webbrowser.open(url)

    def show_detail(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        kw, who, tab, mp, ip, etc, url = self.tree.item(sel[0], "values")
        self.detail.configure(
            text=f"[{kw}] {who}\n블로그탭: {tab}   ·   통합검색 글: {mp}   ·   이미지 칸: {ip}   ·   다른 칸: {etc}" +
                 (f"\n{url}" if url else ""), fg=C["ink"])

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self.rows = []

    def save_csv(self):
        if not self.rows:
            messagebox.showinfo(APP_NAME, "저장할 결과가 없어요")
            return
        name = f"블로그순위_{datetime.now():%Y-%m-%d}.csv"
        path = filedialog.asksaveasfilename(title="엑셀로 저장", initialfile=name, defaultextension=".csv",
                                            filetypes=[("엑셀에서 열 수 있는 파일", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["확인 시각", "검색어", "대상", "블로그탭", "통합검색 글", "이미지 칸", "다른 칸", "주소"])
            w.writerows(self.rows)
        self.status.configure(text=f"저장했어요 · {os.path.basename(path)}")


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
