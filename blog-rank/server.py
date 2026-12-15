"""
내 블로그 순위 체크 - 로컬 화면 서버

실행:  python server.py   (또는 실행.bat 더블클릭)
브라우저에서 http://127.0.0.1:8765 가 자동으로 열려요.
내 PC 안에서만 열리고, 바깥에서는 접속할 수 없어요.
"""

import json
import random
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import rank

HOST, PORT = "127.0.0.1", 8765
HERE = Path(__file__).resolve().parent
LOCK = threading.Lock()  # 네이버에 동시에 여러 요청이 가지 않도록
_last = [0.0]


def polite_wait():
    gap = time.time() - _last[0]
    need = random.uniform(1.2, 2.2)
    if gap < need:
        time.sleep(need - gap)
    _last[0] = time.time()


def check_keyword(ids, keyword, photos=()):
    ids = [i.strip().lower() for i in ids if i.strip()]
    with LOCK:
        polite_wait()
        items = rank.blog_tab(keyword)
        polite_wait()
        main = rank.main_page(keyword)
    return {
        "keyword": keyword,
        "total": len(items),
        "main_total": len(main["posts"]),
        "image_total": len(main["images"]),
        "results": [rank.summarize(b, items, main) for b in ids],
        "photos": rank.find_photos(photos, main),
    }


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        if self.path != "/api/check":
            return self._send(404, "{}", "application/json")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n) or b"{}")
            kw = str(req.get("keyword", "")).strip()[:40]
            ids = [str(x) for x in req.get("ids", [])][:20]
            photos = [str(x)[:600] for x in req.get("photos", [])][:10]
            if not kw or not (ids or photos):
                raise ValueError("아이디와 검색어를 넣어 주세요")
            res = {"ok": True, **check_keyword(ids, kw, photos)}
        except Exception as e:
            res = {"ok": False, "error": str(e)}
        self._send(200, json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")


def main():
    srv = ThreadingHTTPServer((HOST, PORT), H)
    url = f"http://{HOST}:{PORT}"
    print(f"순위 체크 화면: {url}  (이 창을 닫으면 꺼져요)")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
