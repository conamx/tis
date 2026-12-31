"""OneNote에서 복사한 페이지(클립보드 HTML) → 로앤굿 편집기 HTML 소스.
소제목은 <h2> + 노란 형광펜, 붙어 있는 줄은 <br>로 한 문단, 글꼴·크기 지정과 빈 줄은 뺀다."""
import html
import re
from html.parser import HTMLParser

HILITE = '#f1c40f'


class _P(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []          # ('h', text) / ('p', html) / ('gap', '')
        self.cur = None           # 지금 모으는 블록 종류
        self.buf = []
        self.bold = []            # span마다 굵게 열었는지

    def _end(self):
        if self.cur is None:
            return
        s = ''.join(self.buf).replace('\xa0', ' ')
        s = re.sub(r'<strong>(\s*)</strong>', r'\1', s).strip()
        if self.cur == 'h':
            s = re.sub(r'</?strong>', '', s).strip()
        self.blocks.append((self.cur, s) if s else ('gap', ''))
        self.cur, self.buf = None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if re.fullmatch(r'h[1-6]', tag):
            self._end(); self.cur = 'h'
        elif tag in ('p', 'li'):
            self._end(); self.cur = 'p'
        elif tag == 'div':      # OneNote 개요 상자: 문단을 감싸기만 함
            self._end()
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


def convert(src):
    p = _P(); p.feed(src); p.close(); p._end()
    out, lines = [], []
    def flush():
        if lines: out.append('<p>' + '<br>'.join(lines) + '</p>')
        lines.clear()
    for kind, s in p.blocks:
        if kind == 'h':
            flush(); out.append(f'<h2><span style="background-color: {HILITE};">{s}</span></h2>')
        elif kind == 'p':
            lines.append(s)
        else:
            flush()
    flush()
    return '\n'.join(out)


def clipboard_html():
    """Windows 클립보드의 'HTML Format' 조각. 없으면 None"""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = wintypes.HANDLE
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [wintypes.HANDLE]
    k.GlobalSize.argtypes = [wintypes.HANDLE]
    k.GlobalUnlock.argtypes = [wintypes.HANDLE]
    fmt = u.RegisterClipboardFormatW('HTML Format')
    if not u.OpenClipboard(None):
        return None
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
    m1, m2 = re.search(rb'StartFragment:(\d+)', raw), re.search(rb'EndFragment:(\d+)', raw)
    frag = raw[int(m1.group(1)):int(m2.group(1))] if m1 and m2 else raw
    return frag.decode('utf-8', 'replace')


if __name__ == '__main__':   # 간단 자체 점검
    src = ("<div><p style=\"font-size:11pt\">&nbsp;</p><h3 style='font-size:14pt'><span style='font-weight:bold'>Q. 질문?</span></h3>"
           "<p>&bull; 하나</p><p>&bull; 둘</p><p>&nbsp;</p><p>본문 <span style='font-weight: bold'>굵게</span> &amp; 끝</p></div>")
    want = ('<h2><span style="background-color: #f1c40f;">Q. 질문?</span></h2>\n'
            '<p>• 하나<br>• 둘</p>\n<p>본문 <strong>굵게</strong> &amp; 끝</p>')
    assert convert(src) == want, convert(src)
    print('ok')
