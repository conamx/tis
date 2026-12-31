"""OneNote에서 복사한 페이지(클립보드 HTML) → 로앤굿 편집기 HTML 소스.
소제목은 <h2> + 노란 형광펜, 붙어 있는 줄은 <br>로 한 문단, 글꼴·크기 지정과 빈 줄은 뺀다."""
import base64
import html
import mimetypes
import re
from urllib.parse import urlparse
from urllib.request import url2pathname
from html.parser import HTMLParser

HILITE = '#f1c40f'


class _P(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []          # ('h', text) / ('p', html) / ('img', src) / ('gap', '')
        self.cur = None           # 지금 모으는 블록 종류
        self.buf = []
        self.bold = []            # span마다 굵게 열었는지

    def _end(self):
        if self.cur is None:
            return
        s = ''.join(self.buf).replace('\xa0', ' ')
        s = re.sub(r'<strong>(\s*)</strong>', r'\1', s).strip()
        if self.cur in ('h', 'h3'):
            s = re.sub(r'</?strong>', '', s).strip()
        self.blocks.append((self.cur, s) if s else ('gap', ''))
        self.cur, self.buf = None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if re.fullmatch(r'h[1-6]', tag):
            self._end(); self.cur = 'h' if tag in ('h1', 'h2') else 'h3'
        elif tag in ('p', 'li'):
            self._end(); self.cur = 'p'
        elif tag == 'div':      # OneNote 개요 상자: 문단을 감싸기만 함
            self._end()
        elif tag == 'img':
            src = a.get('src') or ''
            if src.startswith(('http://', 'https://', 'data:', 'file:')):
                self._end(); self.blocks.append(('img', src))
        elif tag == 'br' and self.cur:
            self.buf.append('<br>')
        elif tag in ('span', 'b', 'strong'):
            b = tag != 'span' or 'bold' in (a.get('style') or '').replace(' ', '')
            self.bold.append(b)
            if b and self.cur: self.buf.append('<strong>')

    def handle_endtag(self, tag):
        if re.fullmatch(r'h[1-6]', tag) or tag in ('p', 'li', 'div'):
            self._end()
        elif tag in ('span', 'b', 'strong') and self.bold:
            if self.bold.pop() and self.cur: self.buf.append('</strong>')

    def handle_data(self, data):
        if self.cur is None:
            if not data.strip(): return
            self.cur = 'p'
        self.buf.append(html.escape(data.replace('\r', '').replace('\n', ' '), quote=False))


def _img_src(src):
    """OneNote가 복사한 그림(임시 파일 file:///…clip_image001.png) → 소스 코드 창에 붙여도 보이게 data: 로 바꿈"""
    if not src.startswith('file:'):
        return src
    u = urlparse(src)
    path = url2pathname((('//' + u.netloc) if u.netloc else '') + u.path)
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return ''
    mime = mimetypes.guess_type(path)[0] or 'image/png'
    return f'data:{mime};base64,' + base64.b64encode(data).decode()


def convert(src, inline_images=False):
    """inline_images=False: 그림 주소는 OneNote가 준 그대로 (편집 화면 붙여넣기는 OneNote 원본처럼 그림이 들어감)
    True: 그림을 data: 로 넣음 (소스 코드 창에 붙일 글자용)"""
    p = _P(); p.feed(src); p.close(); p._end()
    out, lines = [], []
    def flush():
        if lines: out.append('<p>' + '<br>'.join(lines) + '</p>')
        lines.clear()
    for kind, s in p.blocks:
        if kind == 'h3' or (kind == 'h' and re.match(r'Q[.\s]', s)):   # Q. 질문 소제목은 h3 (형광펜 없음)
            flush(); out.append(f'<h3>{s}</h3>')
        elif kind == 'h':
            flush()
            if out: out.append('<p>&nbsp;</p>')   # 소제목 앞 빈 줄(첫 소제목 제외)
            out.append(f'<h2><span style="background-color: {HILITE};">{s}</span></h2>')
        elif kind == 'p':
            lines.append(s)
        elif kind == 'img':
            s = _img_src(s) if inline_images else s
            if not s: continue
            flush(); out.append(f'<p><img src="{html.escape(s)}"></p>')
        else:
            flush()
    flush()
    return '\n'.join(out)


def clipboard_html(only_onenote=False, hwnd=None):
    """Windows 클립보드의 'HTML Format' 조각. 없으면(only_onenote면 OneNote가 복사한 게 아니면) None.
    클립보드를 다른 프로그램이 잡고 있으면 OSError"""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = wintypes.HANDLE
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [wintypes.HANDLE]
    k.GlobalSize.argtypes = [wintypes.HANDLE]
    k.GlobalUnlock.argtypes = [wintypes.HANDLE]
    fmt = u.RegisterClipboardFormatW('HTML Format')
    u.OpenClipboard.argtypes = [wintypes.HWND]
    if not u.OpenClipboard(hwnd):
        raise OSError('클립보드 사용 중')
    try:
        h = u.GetClipboardData(fmt)
        if not h:
            return None
        ptr = k.GlobalLock(h)
        try:
            raw = ctypes.string_at(ptr, k.GlobalSize(h))
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()
    raw = raw.split(b'\0', 1)[0]
    if only_onenote and b'OneNote' not in raw:   # OneNote는 <meta name=Generator content="Microsoft OneNote 15"> 를 붙임
        return None
    m1, m2 = re.search(rb'StartFragment:(\d+)', raw), re.search(rb'EndFragment:(\d+)', raw)
    frag = raw[int(m1.group(1)):int(m2.group(1))] if m1 and m2 else raw
    return frag.decode('utf-8', 'replace')



def clipboard_text(hwnd=None):
    """클립보드의 일반 글자 (없으면 ''). 사용 중이면 OSError"""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = wintypes.HANDLE
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = [wintypes.HANDLE]
    u.OpenClipboard.argtypes = [wintypes.HWND]
    if not u.OpenClipboard(hwnd):
        raise OSError('클립보드 사용 중')
    try:
        h = u.GetClipboardData(13)
        if not h:
            return ''
        try:
            return ctypes.wstring_at(k.GlobalLock(h))
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def add_hilite(src):
    """로앤굿 소스 코드 창에서 복사한 HTML: 형광펜 없는 <h2>에 노란 형광펜을 씌움. 바꿀 게 없으면 ''"""
    if '<h2' not in src or HILITE in src:
        return ''
    out = re.sub(r'<h2>(?!<span)(.*?)</h2>', lambda m: f'<h2><span style="background-color: {HILITE};">{m.group(1)}</span></h2>',
                 src, flags=re.S)
    return out if out != src else ''


def _cf_html(frag):
    """Windows 'HTML Format' 바이트 (머리말의 위치값은 UTF-8 바이트 기준)"""
    head = 'Version:0.9\r\nStartHTML:{:010d}\r\nEndHTML:{:010d}\r\nStartFragment:{:010d}\r\nEndFragment:{:010d}\r\n'
    pre, post = b'<html><body><!--StartFragment-->', b'<!--EndFragment--></body></html>'
    body = frag.encode('utf-8')
    n = len(head.format(0, 0, 0, 0))
    return head.format(n, n + len(pre) + len(body) + len(post), n + len(pre), n + len(pre) + len(body)).encode() + pre + body + post


def set_clipboard(frag, hwnd=None, text=None, text_only=False):
    """편집 화면에 붙이면 서식(HTML)으로, 소스 코드 창에 붙이면 HTML 글자로 들어가게 둘 다 넣는다."""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    k.GlobalAlloc.restype = wintypes.HGLOBAL
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    def put(fmt, data):
        h = k.GlobalAlloc(0x0002, len(data))
        ctypes.memmove(k.GlobalLock(h), data, len(data)); k.GlobalUnlock(h)
        if not u.SetClipboardData(fmt, h):
            raise OSError(f'클립보드에 넣기 실패 (오류 {k.GetLastError()})')
    u.OpenClipboard.argtypes = [wintypes.HWND]
    if not u.OpenClipboard(hwnd):   # 창 없이(None) 열면 EmptyClipboard 뒤 SetClipboardData가 실패할 수 있음
        raise OSError('클립보드를 열 수 없습니다')
    try:
        u.EmptyClipboard()
        if not text_only:
            put(u.RegisterClipboardFormatW('HTML Format'), _cf_html(frag) + b'\0')
        put(13, ((text or frag) + '\0').encode('utf-16-le'))   # CF_UNICODETEXT
    finally:
        u.CloseClipboard()

if __name__ == '__main__':   # 간단 자체 점검
    from pathlib import Path
    src = ("<div><h2>첫</h2><p style=\"font-size:11pt\">&nbsp;</p><h3 style='font-size:14pt'><span style='font-weight:bold'>Q. 질문?</span></h3>"
           "<p>&bull; 하나</p><p>&bull; 둘</p><p>&nbsp;</p><p>본문 <span style='font-weight: bold'>굵게</span> &amp; 끝</p></div>")
    want = ('<h2><span style="background-color: #f1c40f;">첫</span></h2>\n<h3>Q. 질문?</h3>\n'
            '<p>• 하나<br>• 둘</p>\n<p>본문 <strong>굵게</strong> &amp; 끝</p>')
    assert convert(src) == want, convert(src)
    assert convert('<p>a</p><h3>소제목</h3><h2>큰 제목</h2>') == \
        '<p>a</p>\n<h3>소제목</h3>\n<p>&nbsp;</p>\n<h2><span style="background-color: #f1c40f;">큰 제목</span></h2>'
    import os, tempfile
    fp = os.path.join(tempfile.mkdtemp(), 'clip_image001.png'); open(fp, 'wb').write(b'\x89PNG')
    h = f'<p>글</p><p><img src="{Path(fp).as_uri()}" width=300></p><p>끝</p>'
    assert convert(h) == f'<p>글</p>\n<p><img src="{Path(fp).as_uri()}"></p>\n<p>끝</p>', convert(h)
    got = convert(h, inline_images=True)
    assert got == '<p>글</p>\n<p><img src="data:image/png;base64,iVBORw=="></p>\n<p>끝</p>', got
    b = _cf_html('<p>한글</p>')
    sf, ef = (int(re.search(rb'%s:(\d+)' % t, b).group(1)) for t in (b'StartFragment', b'EndFragment'))
    assert b[sf:ef] == '<p>한글</p>'.encode('utf-8') and b.endswith(b'</html>')
    assert add_hilite('<p>a</p>\n<h2>제목</h2>\n<h3>Q. x</h3>') == \
        '<p>a</p>\n<h2><span style="background-color: #f1c40f;">제목</span></h2>\n<h3>Q. x</h3>'
    assert add_hilite(add_hilite('<h2>a</h2>')) == '' and add_hilite('<p>a</p>') == ''
    print('ok')
