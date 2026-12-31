# onenote_com.py
import html, os, re, shutil, subprocess, tempfile, xml.etree.ElementTree as ET
from pathlib import Path

_DEFAULT_TIMEOUT = 300
_PAGE_TIMEOUT    = 300
_MAX_RETRY       = 2

# ──────────────────────────────────────────────────────────────
# 서식 설정 (마크다운형 원고용) — 복붙 시 네이버 블로그 글자크기에 맞춘 값
#   11pt ≈ 15px(기본) / 14pt ≈ 19px / 18pt ≈ 24px / 21pt ≈ 28px
#   크기를 바꾸고 싶으면 여기 숫자만 고치면 됩니다.
# ──────────────────────────────────────────────────────────────
SIZE_BODY    = 11                              # 본문
SIZE_HEADING = {1: 21, 2: 18, 3: 14, 4: 12, 5: 11, 6: 11}   # # ~ ###### 소제목
SIZE_KEYWORD = 12                              # 상단 키워드 (굵게)
SIZE_FOOTER  = 20                              # 하단 문구 (기존과 동일)
TABLE_ALIGN  = 'center'
# 로톡 대제목/소제목: OneNote '제목' 스타일(h2/h3)로 넣어서 복사할 때 제목으로 넘어가게 함
#   # ## → 대제목(h2), ### 이하 → 소제목(h3). 하단 문구는 제목이 아님(굵은 글씨만)
HEADING_STYLE = {1: 'h2', 2: 'h2', 3: 'h3', 4: 'h3', 5: 'h3', 6: 'h3'}
HEADING_FONT_PT = {'h2': 18, 'h3': 14}                        # 표(텍스트 줄) 정렬: 'center' / 'left' / 'right'

TITLE_CHARS_PER_LINE = 28    # 제목 한 줄에 들어가는 한글 글자 수 (실제 화면은 약 30자). 겹치면 줄이고, 공백이 크면 늘리세요.
TITLE_LINE_HEIGHT    = 34    # 제목 한 줄 높이(pt)
BODY_TOP_Y           = 86.4  # 제목이 한 줄일 때 본문 시작 위치(pt)
TITLE_GAP            = 18    # 제목과 본문 사이 여유(pt)


def _body_top_y(title):
    """제목이 여러 줄로 꺾이면 그만큼 본문 시작 위치를 아래로 내려 겹침을 막는다."""
    import math
    # 한글·전각 글자는 1칸, 영문·숫자·공백·기호는 반 칸으로 계산
    width = sum(1.0 if ord(ch) > 0x2E7F else 0.55 for ch in (title or ''))
    lines = max(1, math.ceil(width / float(TITLE_CHARS_PER_LINE)))
    return round(BODY_TOP_Y + TITLE_LINE_HEIGHT * (lines - 1) + TITLE_GAP, 1)


_ONE_NS = 'http://schemas.microsoft.com/office/onenote/2013/onenote'
# 본문 속 마크다운 출처 링크 [글자](https://…) — OneNote가 주소를 <a>로 바꿔 놓았어도 잡힘. 작은따옴표 없이 (PowerShell 문자열에 넣음)
LINK_MD_RE = r'[ \t]?\[[^\[\]]*\]\([^)]*https?://[^)]*\)'
_INLINE_TOKEN = re.compile(r'\*\*|\*')


def _esc(t):
    return t.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _cdata(s):
    return '<![CDATA[' + s.replace(']]>', ']]]]><![CDATA[>') + ']]>'


def _inline_runs(text, force_bold=False):
    """한 문단의 인라인 표기를 (글자, 볼드, 이탤릭, 색없음) 조각으로 분해.
    **볼드**, *이탤릭* 지원. ([BLUE] 표시는 체크용이라 건드리지 않고 글자 그대로 둔다) 짝이 안 맞는 기호는 화면에 남지 않게 버린다."""
    tokens, pos = [], 0
    for m in _INLINE_TOKEN.finditer(text):
        if m.start() > pos:
            tokens.append(('t', text[pos:m.start()]))
        v = m.group()
        tokens.append(('m', v))
        pos = m.end()
    if pos < len(text):
        tokens.append(('t', text[pos:]))
    drop_b = sum(1 for k, v in tokens if k == 'm' and v == '**') % 2 == 1
    drop_i = sum(1 for k, v in tokens if k == 'm' and v == '*') % 2 == 1
    bold = ital = blue = False
    runs = []
    for k, v in tokens:
        if k == 't':
            if v:
                runs.append((v, bold or force_bold, ital, blue))
        elif v == '**':
            if not drop_b: bold = not bold
        elif v == '*':
            if not drop_i: ital = not ital
    return runs


def _run_html(text, size, bold, ital, blue):
    st = [f'font-size:{size:.1f}pt']
    if bold: st.append('font-weight:bold')
    if ital: st.append('font-style:italic')
    return f"<span style='{';'.join(st)}'>{_esc(text)}</span>"


def _oe_para(text, size=SIZE_BODY, bold=False, align=None, qs=None):
    """문단 1개 → <one:OE>. 모든 글자에 크기/볼드를 명시해서 복붙해도 서식이 유지되게 한다.
    qs='h2'/'h3' 이면 OneNote 제목 스타일 자리표시를 단다 (페이지 만들 때 실제 번호로 바뀜)."""
    html = ''.join(_run_html(t, size, b, i, c)
                   for t, b, i, c in _inline_runs(text, force_bold=bold))
    st = [f'font-size:{size:.1f}pt']
    if bold: st.append('font-weight:bold')
    al = f' alignment="{align}"' if align else ''
    q = f' quickStyleIndex="__QS_{qs}__"' if qs else ''
    return f"<one:OE{q}{al} style='{';'.join(st)}'><one:T>{_cdata(html)}</one:T></one:OE>"


def _oe_blank(size=SIZE_BODY):
    return f"<one:OE style='font-size:{size:.1f}pt'><one:T><![CDATA[]]></one:T></one:OE>"


def _table_lines(tbl):
    """표를 진짜 OneNote 표로 만들지 않고, 한 행 = 한 줄 ("칸1 | 칸2") 텍스트로 만든다.
    TABLE_ALIGN 으로 줄 정렬, 제목 행은 볼드."""
    out = []
    for ri, row in enumerate(tbl['rows']):
        cells = [re.sub(r'\s*<br\s*/?>\s*', ' ', c, flags=re.I).strip() for c in row]
        out.append(_oe_para(' | '.join(cells), SIZE_BODY,
                            bold=(tbl['header'] and ri == 0), align=TABLE_ALIGN))
    return ''.join(out)


TABLE_WIDTH = 460   # 진짜 표 전체 너비(pt) — 칸 글자 수에 비례해 나눔


def _table_real(tbl):
    """표를 OneNote 진짜 표(<one:Table>)로. 칸마다 글자 크기·볼드를 명시해 복붙해도 서식이 남게 함."""
    rows = [[re.sub(r'\s*<br\s*/?>\s*', ' ', c, flags=re.I).strip() for c in r] for r in tbl['rows']]
    n = max(len(r) for r in rows)
    rows = [r + [''] * (n - len(r)) for r in rows]
    need = [max(4, max(len(r[i]) for r in rows)) for i in range(n)]
    widths = [max(60.0, TABLE_WIDTH * w / sum(need)) for w in need]
    cols = ''.join(f'<one:Column index="{i}" width="{w:.1f}" isLocked="true"/>' for i, w in enumerate(widths))
    body = ''.join('<one:Row>' + ''.join(
        f'<one:Cell><one:OEChildren>{_oe_para(c, SIZE_BODY, bold=(tbl["header"] and ri == 0))}</one:OEChildren></one:Cell>'
        for c in r) + '</one:Row>' for ri, r in enumerate(rows))
    return f'<one:OE><one:Table bordersVisible="true"><one:Columns>{cols}</one:Columns>{body}</one:Table></one:OE>'


def _oe_image(img):
    b64, w, h, fmt = img
    return (f'<one:OE><one:Image format="{fmt}"><one:Size width="{w}" height="{h}" isSetByUser="true"/>'
            f'<one:Data>{b64}</one:Data></one:Image></one:OE>')


def build_md_body_xml(article, top_keyword='', footer_presets=None, images=None):
    """마크다운형 원고(blocks)를 OneNote <one:OE> 목록 XML 문자열로 만든다.
    표가 없는 글이면 표 부분이 그냥 생략된다.
    images: 1번은 맨 위, 마지막은 본문 끝, 나머지는 소제목 앞에 고르게."""
    images = list(images or [])
    blocks = article.get('blocks') or []
    heads = [i for i, b in enumerate(blocks) if b.get('type') == 'heading'][1:]   # 첫 소제목 앞은 1번 자리
    mid = images[1:-1] if len(images) > 2 else []
    at = {}
    for k, img in enumerate(mid):
        if heads:
            at.setdefault(heads[(k + 1) * len(heads) // (len(mid) + 1)], []).append(img)
    parts = []
    if top_keyword and top_keyword.strip():
        for kw in top_keyword.strip().splitlines():   # 여러 줄 키워드는 한 줄씩
            if kw.strip():
                parts.append(_oe_para(kw.strip(), SIZE_KEYWORD, bold=True))
        parts.append(_oe_blank())
    if images:
        parts.append(_oe_image(images[0]))
    for i, b in enumerate(blocks):
        parts += [_oe_image(img) for img in at.get(i, [])]
        t = b.get('type')
        if t == 'blank':
            parts.append(_oe_blank())
        elif t == 'heading':
            lv = b.get('level', 2)
            qs = HEADING_STYLE.get(lv)
            parts.append(_oe_para(b['text'], HEADING_FONT_PT.get(qs, SIZE_HEADING.get(lv, SIZE_BODY)),
                                  bold=True, qs=qs))
        elif t == 'bullet':
            parts.append(_oe_para('• ' + b['text']))
        elif t == 'table':
            parts.append(_table_real(b) if article.get('real_table') else _table_lines(b))
        else:                                   # para, quote
            parts.append(_oe_para(b.get('text', '')))
    if len(images) > 1:
        parts.append(_oe_image(images[-1]))
    if footer_presets:
        parts.append(_oe_blank())
        for preset_lines in footer_presets:
            parts.append(_oe_blank())
            for text, is_bold in preset_lines:
                parts.append(_oe_para(text, SIZE_FOOTER, bold=is_bold))
    return ''.join(parts)


# 페이지에 OneNote 제목 스타일(h2=대제목, h3=소제목)을 등록하고 본문의 자리표시를 실제 번호로 바꾸는 PowerShell
#  - 이미 같은 이름(h2/h3) 스타일이 있으면 그 번호를 쓰되 크기·굵기·색을 우리 값으로 맞춤 (OneNote 기본 제목색 파랑 방지)
#  - 새로 만들 때는 기존 QuickStyleDef 뒤(없으면 TagDef 뒤, 그것도 없으면 맨 앞)에 끼움 (OneNote XML 순서 규칙)
QUICKSTYLE_PS = (
    "$qsDefs=@(@('h2','" + str(HEADING_FONT_PT['h2']) + ".0'),@('h3','" + str(HEADING_FONT_PT['h3']) + ".0'))\n"
    "$qsAll=@($doc.DocumentElement.SelectNodes('one:QuickStyleDef',$mgr))\n"
    "$qsMax=-1; $qsFont='Malgun Gothic'\n"
    "foreach($q in $qsAll){ $i=[int]$q.GetAttribute('index'); if($i -gt $qsMax){$qsMax=$i}; "
    "if($q.GetAttribute('name') -eq 'p' -and $q.GetAttribute('font')){$qsFont=$q.GetAttribute('font')} }\n"
    "foreach($d in $qsDefs){\n"
    "  $hit=$null; foreach($q in $qsAll){ if($q.GetAttribute('name') -eq $d[0]){$hit=$q} }\n"
    "  if(-not $hit){\n"
    "    $qsMax++; $hit=$doc.CreateElement('one:QuickStyleDef',$ns); $hit.SetAttribute('index',[string]$qsMax)\n"
    "    $hit.SetAttribute('name',$d[0])\n"
    "    $last=$doc.DocumentElement.SelectSingleNode('one:QuickStyleDef[last()]',$mgr)\n"
    "    if(-not $last){ $last=$doc.DocumentElement.SelectSingleNode('one:TagDef[last()]',$mgr) }\n"
    "    if($last){ $doc.DocumentElement.InsertAfter($hit,$last)|Out-Null } else { $doc.DocumentElement.PrependChild($hit)|Out-Null }\n"
    "    $qsAll=@($doc.DocumentElement.SelectNodes('one:QuickStyleDef',$mgr))\n"
    "  }\n"
    "  $hit.SetAttribute('fontColor','automatic'); $hit.SetAttribute('highlightColor','automatic')\n"
    "  $hit.SetAttribute('font',$qsFont); $hit.SetAttribute('fontSize',$d[1]); $hit.SetAttribute('bold','true')\n"
    "  $hit.SetAttribute('spaceBefore','0.0'); $hit.SetAttribute('spaceAfter','0.0')\n"
    "  $bodyXml=$bodyXml.Replace('__QS_'+$d[0]+'__',$hit.GetAttribute('index'))\n"
    "}\n"
)


# 제목 맨 앞의 'ㅡ' 표시(업로드 전 표시)를 지움. 제목 안의 서식 태그는 그대로 둠
TITLE_DASH_RE = r'^((?:<[^>]+>)*)\s*[ㅡ—–\-]+\s*'
TITLE_DASH_PS = (
    "$tt=$doc.SelectSingleNode('//one:Title/one:OE/one:T',$mgr)\n"
    "if($tt){\n"
    "  $tv=$tt.InnerText\n"
    "  $nv=[regex]::Replace($tv,'" + TITLE_DASH_RE + "','$1')\n"
    "  if($nv -ne $tv){ $tt.InnerXml=''; $tt.AppendChild($doc.CreateCDataSection($nv))|Out-Null }\n"
    "}\n"
)


def strip_title_dash(title):
    """TITLE_DASH_PS 와 같은 규칙 (화면 표시·테스트용)"""
    return re.sub(TITLE_DASH_RE, r'\1', title or '')


# 섹션의 페이지마다: ID, 제목, 만든 시각, 본문 텍스트 앞부분(사건번호·로톡 링크 찾기용)을 JSON으로 저장.
# 지난번에 읽은 뒤 안 바뀐 페이지(lastModifiedTime 같음)는 본문을 다시 읽지 않음(cached=1) → 두 번째부터 빠름.
# 진행 상황은 __PROG__ 파일에 'i/n'으로 남김 (화면에 몇 개째인지 표시)
PAGES_PS = (
    "$ErrorActionPreference='Stop'\n"
    "$sid=[System.IO.File]::ReadAllText(__SID__,[System.Text.Encoding]::UTF8).Trim()\n"
    "$known=@{}\n"
    "foreach($ln in [System.IO.File]::ReadAllLines(__CACHE__,[System.Text.Encoding]::UTF8)){ $p=$ln.Split([char]9); if($p.Length -eq 2){ $known[$p[0]]=$p[1] } }\n"
    "$skip=@([System.IO.File]::ReadAllLines(__SKIP__,[System.Text.Encoding]::UTF8) | Where-Object { $_ -ne '' })\n"
    "$on=New-Object -ComObject OneNote.Application\n"
    "[string]$h=''\n"
    "$on.GetHierarchy($sid,4,[ref]$h)\n"
    "$hd=[xml]$h\n"
    "$m=New-Object System.Xml.XmlNamespaceManager($hd.NameTable)\n"
    "$m.AddNamespace('one',$hd.DocumentElement.NamespaceURI)\n"
    "$pages=@($hd.SelectNodes('//one:Page',$m))\n"
    "$n=$pages.Count; $i=0\n"
    "$rows=New-Object System.Collections.Generic.List[object]\n"
    "foreach($pg in $pages){\n"
    "  $i++\n"
    "  if($i % 5 -eq 0 -or $i -eq $n){ [System.IO.File]::WriteAllText(__PROG__,\"$i/$n\") }\n"
    "  $id=$pg.GetAttribute('ID'); $lm=$pg.GetAttribute('lastModifiedTime')\n"
    "  $row=[pscustomobject]@{id=$id;title=$pg.GetAttribute('name');time=$pg.GetAttribute('dateTime');lm=$lm;head='';links='';cached=0;skipped=0}\n"
    # ㅡㅡㅡ 구분선은 본문을 안 읽음. 숨길 제목('사용…' = 링크 넣은 글)은 목록에서만 숨기고 본문은 읽음(링크 내려받기에 필요, 두 번째부터는 캐시)
    "  $t=$row.title.TrimStart()\n"
    "  if($t -match '^[ㅡ\\-─ ]*$'){ $row.skipped=1; $rows.Add($row); continue }\n"
    "  if(@($skip | Where-Object { $t.StartsWith($_) }).Count -gt 0){ $row.skipped=1 }\n"
    # 수정 시각과 제목이 둘 다 같아야 캐시 사용 (다른 프로그램·컴퓨터가 링크 넣고 제목만 바꾼 경우도 다시 읽음)
    "  if($known.ContainsKey($id) -and $known[$id] -eq ($lm + [string][char]31 + $row.title)){ $row.cached=1; $rows.Add($row); continue }\n"
    "  [string]$x=''\n"
    "  try{ $on.GetPageContent($id,[ref]$x,0) }catch{ continue }\n"
    "  $d=[xml]$x\n"
    "  $m2=New-Object System.Xml.XmlNamespaceManager($d.NameTable)\n"
    "  $m2.AddNamespace('one',$d.DocumentElement.NamespaceURI)\n"
    "  $ts=@($d.SelectNodes('//one:Outline//one:T',$m2) | Select-Object -First 6 | ForEach-Object { $_.InnerText })\n"
    "  $row.head=($ts -join [string][char]30)\n"
    # 본문 어디든 주소가 들어 있는 줄 (다른 링크 검사용)
    "  $row.links=(@($d.SelectNodes('//one:Outline//one:T',$m2) | ForEach-Object { $_.InnerText } | Where-Object { $_ -match 'https?://' } | Select-Object -First 40) -join [string][char]30)\n"
    "  $rows.Add($row)\n"
    "}\n"
    "$json=ConvertTo-Json -InputObject @($rows.ToArray()) -Depth 3\n"
    "[System.IO.File]::WriteAllText(__OUT__,$json,[System.Text.Encoding]::UTF8)\n"
)

PAGE_CACHE_STALL = 180   # 이 시간 동안 한 페이지도 못 읽으면 멈춘 것으로 보고 끊음 (전체 시간 제한은 없음)


_URL_HREF = re.compile(r'href\s*=\s*["\']?(https?://[^"\'\s>]+)', re.I)
_URL_TEXT = re.compile(r'https?://[^\s<>"\']+', re.I)


def _find_link(seg):
    """한 줄(OneNote T의 HTML)에서 링크 주소 찾기: <a href> 우선, 없으면 글자로 적힌 주소"""
    import html
    m = _URL_HREF.search(seg or '')
    if not m:
        m = _URL_TEXT.search(re.sub(r'<[^>]+>', ' ', seg or ''))
    if not m:
        return ''
    return html.unescape(m.group(1) if m.lastindex else m.group(0)).rstrip('.,)')


def all_links(text):
    """본문 줄(HTML)들에서 주소를 모두 뽑기 (<a href>와 글자로 적힌 주소, 중복 제거)"""
    import html
    out = []
    for seg in (text or '').split('\x1e'):
        found = _URL_HREF.findall(seg) + _URL_TEXT.findall(re.sub(r'<[^>]+>', ' ', seg))
        for u in found:
            u = html.unescape(u).rstrip('.,)')
            if u not in out:
                out.append(u)
    return out


def parse_page_rows(data):
    """PAGES_PS 결과 → 사건번호·링크를 뽑아 정리 (OneNote 순서 그대로).
    링크는 본문 맨 위쪽(사건번호 줄 위, 또는 처음 세 줄)에 있는 주소 — 매크로로 넣었든, 직접 붙여넣었든,
    다른 컴퓨터에서 넣었든 상관없이 읽는다."""
    rows = []
    for r in data or []:
        head = r.get('head') or ''
        segs = head.split('\x1e') if '\x1e' in head else head.split('\n')
        text = re.sub(r'<[^>]+>', ' ', head)
        cm = re.search(r'사건번호\s*[:：]\s*([0-9]{2,4}\s*[가-힣]{1,4}\s*[0-9]{1,7}(?:호)?)', text)
        link = ''
        for k, seg in enumerate(segs[:3]):
            plain = re.sub(r'<[^>]+>', ' ', seg)
            link = _find_link(seg)
            if link or '사건번호' in plain:
                break                            # 사건번호 줄까지 왔는데 없으면 링크 없음
        if not link and '로톡 링크' in head:
            link = _find_link(head)
        if not link:   # 링크를 따로 붙여넣어 본문 앞 몇 줄 밖(다른 개요 상자 등)에 있을 때: 로앤굿·로톡 글 주소만 한 줄로 있는 것
            for seg in (r.get('links') or '').split('\x1e'):
                u = _find_link(seg)
                if re.search(r'lawandgood\.com/posts/|lawtalk\.co\.kr/', u) and \
                        re.sub(r'<[^>]+>|\s', '', html.unescape(seg)) == u.replace(' ', ''):
                    link = u; break
        rows.append({'id': r.get('id', ''), 'title': (r.get('title') or '').strip(),
                     'time': r.get('time') or '',
                     'case_no': cm.group(1).replace(' ', '') if cm else '',
                     'link': link, 'skipped': bool(r.get('skipped')),
                     'urls': [u for u in all_links(r.get('links') or '') if u != link]})
    return rows   # OneNote 페이지 목록과 같은 순서 (한 번에 붙여넣기가 위에서부터 맞게 들어가도록)


class SectionInfo:
    def __init__(self, sid, name, notebook):
        self.id = sid; self.name = name; self.notebook = notebook
    def display_name(self):
        return f"{self.notebook} > {self.name}"


class OneNoteManager:
    def __init__(self):
        self.section_id = ''; self.connected = False; self._sections = []
        self.last_page_id = ''   # 마지막으로 만든 페이지 ID (다시 쓰기 때 옛 페이지 교체용)

    def connect(self):
        try:
            self._get_hierarchy_root(); self.connected = True; return True
        except Exception as e:
            print(f"[OneNote] 연결 실패: {e}"); self.connected = False; return False

    def get_all_sections(self):
        root = self._get_hierarchy_root(); sections = []
        def _walk(node, nb=''):
            for child in node:
                tag = re.sub(r'\{.*?\}', '', child.tag)
                if tag == 'Notebook':   _walk(child, child.get('name','?'))
                elif tag == 'SectionGroup': _walk(child, nb)
                elif tag == 'Section':
                    s = child.get('ID','')
                    if s: sections.append(SectionInfo(s, child.get('name','?'), nb))
        _walk(root); self._sections = sections; return sections

    def set_section(self, sid): self.section_id = sid

    def get_first_section_id(self):
        return self._find_section_id(self._get_hierarchy_root())

    def create_page(self, article, title_prefix='', add_footer=False, footer_presets=None, top_keyword='', retry=_MAX_RETRY, images=None):
        if not self.section_id:
            self.section_id = self.get_first_section_id()
        for attempt in range(1, retry + 2):
            try:
                prefix = (title_prefix.strip() + ' ') if title_prefix.strip() else ''
                title  = f"{prefix}{article['title']}"
                self._create_page_all(title, article, footer_presets=footer_presets or [], top_keyword=top_keyword, images=images)
                return True
            except Exception as e:
                print(f"[OneNote] 페이지 생성 실패 (시도 {attempt}/{retry+1}): {e}")
                if attempt > retry:
                    import traceback; traceback.print_exc(); return False
        return False

    def batch_create_pages(self, articles, title_prefix='', progress_cb=None, add_footer=False, footer_presets=None, top_keyword=''):
        result = {'success': 0, 'fail': 0, 'failed_nums': []}
        footer_presets = footer_presets or []
        for i, art in enumerate(articles, 1):
            if progress_cb: progress_cb(i, len(articles), art)
            if self.create_page(art, title_prefix=title_prefix, add_footer=add_footer, footer_presets=footer_presets, top_keyword=top_keyword):
                result['success'] += 1
            else:
                result['fail'] += 1; result['failed_nums'].append(art.get('number','?'))
        if add_footer:
            try:
                self.create_page({'number': '0', 'title': 'ㅡ' * 20,
                                   'focus_keyword': '', 'sub_keywords': '',
                                   'toc': [], 'summary': '', 'sections': [],
                                   'raw_content': ''}, title_prefix='')
            except Exception:
                pass
        return result

    # ── PowerShell ────────────────────────────────────────────

    def _run_ps_file(self, path, timeout=_DEFAULT_TIMEOUT):
        r = subprocess.run(
            ['powershell','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File', path],
            capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW)
        out = self._dec(r.stdout); err = self._dec(r.stderr)
        if r.returncode != 0:
            raise RuntimeError(f"PowerShell 실행 실패 (코드 {r.returncode}): {(err or out).strip()}")
        return out

    @staticmethod
    def _dec(b):
        for enc in ('utf-8','cp949','euc-kr'):
            try: return b.decode(enc)
            except: pass
        return b.decode('utf-8', errors='replace')

    @staticmethod
    def _q(s): return "'" + s.replace("'","''") + "'"

    # ── 계층 조회 ─────────────────────────────────────────────

    def _get_hierarchy_root(self):
        tmp = tempfile.mkdtemp(prefix='on_hier_')
        try:
            hf  = os.path.join(tmp,'h.xml')
            ps1 = os.path.join(tmp,'h.ps1')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$xml=''\n"
                "$on.GetHierarchy('',4,[ref]$xml)\n"
                "[System.IO.File]::WriteAllText("+self._q(hf)+","
                "$xml,[System.Text.Encoding]::UTF8)\n", encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_DEFAULT_TIMEOUT)
            return ET.fromstring(Path(hf).read_text(encoding='utf-8-sig'))
        finally: shutil.rmtree(tmp, ignore_errors=True)

    @staticmethod
    def _find_section_id(root):
        def _s(node):
            for c in node:
                tag = re.sub(r'\{.*?\}','',c.tag)
                if tag=='Section':
                    v=c.get('ID','')
                    if v: return v
                elif tag in ('Notebook','SectionGroup'):
                    r=_s(c)
                    if r: return r
            return ''
        sid=_s(root)
        if not sid: raise RuntimeError('섹션을 찾을 수 없습니다.')
        return sid

    # ── 페이지 단계 ───────────────────────────────────────────

    def _create_page_all(self, title, article, footer_presets=None, top_keyword='', images=None):
        """페이지 생성 + 제목 + 본문을 단일 PowerShell 세션에서 처리"""
        if article.get('blocks') is not None:      # 마크다운형 원고("# 1" 형식)
            return self._create_page_md(title, article, footer_presets=footer_presets,
                                        top_keyword=top_keyword, images=images)
        from parser import strip_markdown, to_onenote_richtext
        tmp = tempfile.mkdtemp(prefix='on_page_')
        try:
            sf   = os.path.join(tmp,'sid.txt')
            tf   = os.path.join(tmp,'title.txt')
            ps1  = os.path.join(tmp,'p.ps1')
            Path(sf).write_text(self.section_id, encoding='utf-8')
            Path(tf).write_text(title, encoding='utf-8')

            # 본문 라인 구성
            lines = []
            def add(text, h=False, size=None): lines.append((text, h, size))
            # 상단 키워드 삽입 (본문 맨 위, 굵게)
            if top_keyword and top_keyword.strip():
                for kw in top_keyword.strip().splitlines():   # 여러 줄 키워드는 한 줄씩
                    if kw.strip():
                        add(to_onenote_richtext(kw.strip()), h=True, size=12)
                add('')
            if article.get('focus_keyword'):
                add(to_onenote_richtext("Focus Keyword: " + article['focus_keyword']))
            if article.get('sub_keywords'):
                add(to_onenote_richtext("보조 키워드: " + article['sub_keywords']))
            if article.get('focus_keyword') or article.get('sub_keywords'):
                add('')
            has_toc = bool(article.get('toc'))
            has_sum = bool(article.get('summary','').strip())
            has_sec = bool(article.get('sections'))
            if has_toc:
                add('목차', h=True)
                for item in article['toc']:
                    rich = to_onenote_richtext(item)
                    add(f"  {rich}" if re.match(r'^\d+[\.\)]', item) else f"  • {rich}")
                add('')
            if has_sum:
                add('요약문', h=True)
                for p in re.split(r'\n\s*\n', article['summary'].strip()):
                    p = p.strip()
                    if p:
                        add(to_onenote_richtext(p))
                add('')
            if has_sec:
                for st, sb in article['sections']:
                    parts = sb.strip().split('\n\n')
                    # 본문 첫 줄이 단독 숫자면 섹션 제목 위에 먼저 출력
                    if parts and re.match(r'^\d+$', parts[0].strip()):
                        add(parts[0].strip()); add('')
                        parts = parts[1:]
                    add(to_onenote_richtext(strip_markdown(st)), h=True); add('')
                    for p in parts:
                        p = p.strip()
                        if not p:
                            continue
                        if re.match(r'^\d+$', p):
                            add(p); add('')
                        else:
                            add(to_onenote_richtext(p)); add('')
            if not has_toc and not has_sum and not has_sec:
                add('본문', h=True); add('')
                for ln in re.split(r'\n\s*\n', article.get('raw_content','').strip()):
                    ln = ln.strip()
                    if ln:
                        add(to_onenote_richtext(ln)); add('')
            if footer_presets:
                add('')
                for preset_lines in footer_presets:
                    add('')
                    for text, is_bold in preset_lines:
                        add(to_onenote_richtext(text), h=is_bold, size=20)

            # 라인 파일 저장
            meta = []
            for i,(t,h,sz) in enumerate(lines):
                lf = os.path.join(tmp,f'l{i}.txt')
                Path(lf).write_text(t, encoding='utf-8')
                meta.append((lf, h, sz))

            # 단일 PS 스크립트: 생성 + 제목 + 본문
            ps = (
                "$ErrorActionPreference='Stop'\n"
                "$sectionId=[System.IO.File]::ReadAllText("+self._q(sf)+","
                "[System.Text.Encoding]::UTF8).Trim()\n"
                "$newTitle=[System.IO.File]::ReadAllText("+self._q(tf)+","
                "[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                # 페이지 생성
                "[string]$pageId=''\n"
                "$on.CreateNewPage($sectionId,[ref]$pageId,0)\n"
                # 제목 설정
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$ns=$doc.DocumentElement.NamespaceURI\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$ns)\n"
                "$tn=$doc.SelectSingleNode('//one:Title/one:OE/one:T',$mgr)\n"
                "if($tn){$tn.InnerText=$newTitle}\n"
                # Outline 준비
                "$outline=$doc.SelectSingleNode('//one:Outline',$mgr)\n"
                "if(-not $outline){\n"
                "  $outline=$doc.CreateElement('one:Outline',$ns)\n"
                "  $pos=$doc.CreateElement('one:Position',$ns)\n"
                "  $pos.SetAttribute('x','36');$pos.SetAttribute('y','"+str(_body_top_y(title))+"');$pos.SetAttribute('z','0')\n"
                "  $outline.AppendChild($pos)|Out-Null\n"
                "  $sz=$doc.CreateElement('one:Size',$ns)\n"
                "  $sz.SetAttribute('width','720');$sz.SetAttribute('height','100')\n"
                "  $outline.AppendChild($sz)|Out-Null\n"
                "  $doc.DocumentElement.AppendChild($outline)|Out-Null\n"
                "}else{\n"
                "  $op=$outline.SelectSingleNode('one:Position',$mgr)\n"
                "  if($op){$op.SetAttribute('y','"+str(_body_top_y(title))+"')}\n"
                "}\n"
                "$oec=$outline.SelectSingleNode('one:OEChildren',$mgr)\n"
                "if(-not $oec){\n"
                "  $oec=$doc.CreateElement('one:OEChildren',$ns)\n"
                "  $outline.AppendChild($oec)|Out-Null\n"
                "}\n"
            )
            for lf, is_h, sz in meta:
                ps += (
                    "$lineText=[System.IO.File]::ReadAllText("+self._q(lf)+","
                    "[System.Text.Encoding]::UTF8)\n"
                    "$oe=$doc.CreateElement('one:OE',$ns)\n"
                    "$tNode=$doc.CreateElement('one:T',$ns)\n"
                    # 줄 텍스트는 이미 to_onenote_richtext()에서 &/</> 이스케이프 + <b>/<i> 태그로 변환되어 있음.
                    # CDATA로 감싸 InnerXml에 넣어야 OneNote가 <b>/<i>를 서식으로 인식한다
                    # (InnerText를 쓰면 태그가 그대로 이스케이프되어 화면에 문자로 노출됨)
                    "$tNode.InnerXml=('<![CDATA[' + $lineText + ']]>')\n"
                )
                style_parts = []
                if is_h:
                    style_parts.append('font-weight:bold')
                if sz:
                    style_parts.append(f'font-size:{sz}.0pt')
                if style_parts:
                    ps += f"$oe.SetAttribute('style','{';'.join(style_parts)}')\n"
                ps += "$oe.AppendChild($tNode)|Out-Null\n$oec.AppendChild($oe)|Out-Null\n"
            ps += "$on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue)\n"

            Path(ps1).write_text(ps, encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=300)
        finally: shutil.rmtree(tmp, ignore_errors=True)

    def _create_page_md(self, title, article, footer_presets=None, top_keyword='', images=None):
        """마크다운형 원고 전용: 본문 XML을 파이썬에서 완성해 한 번에 넣는다.
        (표/볼드/글자크기/색을 모두 XML로 만들고, OneNote 호출 전에 XML 문법을 먼저 검증)"""
        body_xml = build_md_body_xml(article, top_keyword=top_keyword,
                                     footer_presets=footer_presets, images=images)
        # OneNote를 건드리기 전에 XML이 올바른지 검증 → 문제 있으면 빈 페이지가 생기기 전에 실패
        ET.fromstring(f'<root xmlns:one="{_ONE_NS}">{body_xml}</root>')

        tmp = tempfile.mkdtemp(prefix='on_md_')
        try:
            sf  = os.path.join(tmp, 'sid.txt')
            tf  = os.path.join(tmp, 'title.txt')
            bf  = os.path.join(tmp, 'body.xml')
            pf  = os.path.join(tmp, 'pid.txt')
            ps1 = os.path.join(tmp, 'p.ps1')
            Path(sf).write_text(self.section_id, encoding='utf-8')
            Path(tf).write_text(title, encoding='utf-8')
            Path(bf).write_text(body_xml, encoding='utf-8')

            ps = (
                "$ErrorActionPreference='Stop'\n"
                "$sectionId=[System.IO.File]::ReadAllText("+self._q(sf)+",[System.Text.Encoding]::UTF8).Trim()\n"
                "$newTitle=[System.IO.File]::ReadAllText("+self._q(tf)+",[System.Text.Encoding]::UTF8).Trim()\n"
                "$bodyXml=[System.IO.File]::ReadAllText("+self._q(bf)+",[System.Text.Encoding]::UTF8)\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$pageId=''\n"
                "$on.CreateNewPage($sectionId,[ref]$pageId,0)\n"
                "[System.IO.File]::WriteAllText("+self._q(pf)+",$pageId,[System.Text.Encoding]::UTF8)\n"
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$ns=$doc.DocumentElement.NamespaceURI\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$ns)\n"
                "$tn=$doc.SelectSingleNode('//one:Title/one:OE/one:T',$mgr)\n"
                "if($tn){$tn.InnerText=$newTitle}\n"
                "$outline=$doc.SelectSingleNode('//one:Outline',$mgr)\n"
                "if(-not $outline){\n"
                "  $outline=$doc.CreateElement('one:Outline',$ns)\n"
                "  $pos=$doc.CreateElement('one:Position',$ns)\n"
                "  $pos.SetAttribute('x','36');$pos.SetAttribute('y','"+str(_body_top_y(title))+"');$pos.SetAttribute('z','0')\n"
                "  $outline.AppendChild($pos)|Out-Null\n"
                "  $sz=$doc.CreateElement('one:Size',$ns)\n"
                "  $sz.SetAttribute('width','720');$sz.SetAttribute('height','100')\n"
                "  $outline.AppendChild($sz)|Out-Null\n"
                "  $doc.DocumentElement.AppendChild($outline)|Out-Null\n"
                "}else{\n"
                "  $op=$outline.SelectSingleNode('one:Position',$mgr)\n"
                "  if($op){$op.SetAttribute('y','"+str(_body_top_y(title))+"')}\n"
                "}\n"
                "$oec=$outline.SelectSingleNode('one:OEChildren',$mgr)\n"
                "if(-not $oec){\n"
                "  $oec=$doc.CreateElement('one:OEChildren',$ns)\n"
                "  $outline.AppendChild($oec)|Out-Null\n"
                "}\n"
                + QUICKSTYLE_PS +
                # 본문 XML을 별도 문서로 읽은 뒤 페이지 문서로 옮겨 붙임 (네임스페이스 안전)
                "$frag=New-Object System.Xml.XmlDocument\n"
                "$frag.LoadXml('<root xmlns:one=\"'+$ns+'\">'+$bodyXml+'</root>')\n"
                "foreach($n in @($frag.DocumentElement.ChildNodes)){\n"
                "  $imp=$doc.ImportNode($n,$true)\n"
                "  $oec.AppendChild($imp)|Out-Null\n"
                "}\n"
                "$on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue)\n"
            )
            Path(ps1).write_text(ps, encoding='utf-8-sig')
            self.last_page_id = ''
            self._run_ps_file(ps1, timeout=300)
            if os.path.exists(pf):
                self.last_page_id = Path(pf).read_text(encoding='utf-8-sig').strip()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def list_pages(self, section_id, progress=None, skip_prefixes=()):
        """섹션의 페이지 목록 + 각 페이지의 사건번호·로톡 링크를 OneNote에서 직접 읽는다.
        매크로를 껐다 켜도, 예전에 만든 페이지여도 언제든 쓸 수 있게 하기 위함.
        안 바뀐 페이지는 page_cache.json에 남겨 둔 본문 앞부분을 씀. progress(i, n) 으로 진행 알림.
        반환: [{'id','title','time','case_no','link'}] (OneNote 페이지 목록과 같은 순서)"""
        import json, time as _t
        from app_config import APP_DIR
        if not section_id:
            section_id = self.section_id or self.get_first_section_id()
        cache_path = os.path.join(APP_DIR, 'page_cache.json')
        try:
            cache = json.loads(Path(cache_path).read_text(encoding='utf-8'))
        except Exception:
            cache = {}
        tmp = tempfile.mkdtemp(prefix='on_pages_')
        try:
            sf = os.path.join(tmp, 'sid.txt'); of = os.path.join(tmp, 'out.json'); ps1 = os.path.join(tmp, 'l.ps1')
            cf = os.path.join(tmp, 'cache.txt'); pf = os.path.join(tmp, 'prog.txt'); kf = os.path.join(tmp, 'skip.txt')
            Path(kf).write_text('\n'.join(x.strip() for x in skip_prefixes if x.strip()), encoding='utf-8')
            Path(sf).write_text(section_id, encoding='utf-8')
            # 'links'가 없는 옛 캐시는 다시 읽게 함
            Path(cf).write_text('\n'.join(f"{k}\t{v.get('lm', '')}\x1f{v['title']}" for k, v in cache.items()
                                          if 'links' in v and 'title' in v and not re.search(r'[\t\r\n]', v['title'])),
                                encoding='utf-8')
            Path(ps1).write_text(PAGES_PS.replace('__SID__', self._q(sf)).replace('__OUT__', self._q(of))
                                 .replace('__CACHE__', self._q(cf)).replace('__PROG__', self._q(pf))
                                 .replace('__SKIP__', self._q(kf)),
                                 encoding='utf-8-sig')
            proc = subprocess.Popen(
                ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', ps1],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            last, last_t = '', _t.time()
            while True:
                try:
                    out, err = proc.communicate(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    pass
                try:
                    cur = Path(pf).read_text(encoding='utf-8').strip()
                except Exception:
                    cur = ''
                if cur != last:
                    last, last_t = cur, _t.time()
                    if progress and '/' in cur:
                        try:
                            progress(*map(int, cur.split('/')))
                        except Exception:
                            pass
                elif _t.time() - last_t > PAGE_CACHE_STALL:
                    proc.kill()
                    raise RuntimeError(f'OneNote가 {PAGE_CACHE_STALL // 60}분 동안 응답이 없습니다 '
                                       f'({last or "시작 전"}에서 멈춤). OneNote를 한 번 열어 둔 뒤 다시 불러오세요.')
            if proc.returncode != 0:
                raise RuntimeError(f"PowerShell 실행 실패 (코드 {proc.returncode}): {(self._dec(err) or self._dec(out)).strip()[:300]}")
            raw = Path(of).read_text(encoding='utf-8-sig').strip()
            data = json.loads(raw) if raw else []
            if isinstance(data, dict):
                data = [data]
            for r in data:
                if r.get('skipped') and not r.get('lm'):
                    continue
                if r.get('cached') and r.get('id') in cache:
                    r['head'] = cache[r['id']].get('head', '')
                    r['links'] = cache[r['id']].get('links', '')
                else:
                    cache[r.get('id', '')] = {'lm': r.get('lm', ''), 'title': r.get('title') or '', 'head': r.get('head', ''),
                                              'links': r.get('links', '')}
            try:
                Path(cache_path).write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
            except Exception:
                pass
            return parse_page_rows(data)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def list_titles(self, section_id):
        """페이지 제목만 빠르게 (본문은 안 읽음) → [{'id','title','time','case_no':'','link':''}]"""
        tmp = tempfile.mkdtemp(prefix='on_titles_')
        try:
            sf = os.path.join(tmp, 'sid.txt'); of = os.path.join(tmp, 'out.json'); ps1 = os.path.join(tmp, 't.ps1')
            Path(sf).write_text(section_id, encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$sid=[System.IO.File]::ReadAllText(" + self._q(sf) + ",[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$h=''\n"
                "$on.GetHierarchy($sid,4,[ref]$h)\n"
                "$hd=[xml]$h\n"
                "$m=New-Object System.Xml.XmlNamespaceManager($hd.NameTable)\n"
                "$m.AddNamespace('one',$hd.DocumentElement.NamespaceURI)\n"
                "$rows=@(foreach($pg in $hd.SelectNodes('//one:Page',$m)){ [pscustomobject]@{id=$pg.GetAttribute('ID');"
                "title=$pg.GetAttribute('name');time=$pg.GetAttribute('dateTime');head=''} })\n"
                "$json=ConvertTo-Json -InputObject @($rows) -Depth 3\n"
                "[System.IO.File]::WriteAllText(" + self._q(of) + ",$json,[System.Text.Encoding]::UTF8)\n",
                encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_DEFAULT_TIMEOUT)
            import json
            raw = Path(of).read_text(encoding='utf-8-sig').strip()
            data = json.loads(raw) if raw else []
            if isinstance(data, dict):
                data = [data]
            return parse_page_rows(data)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def add_link(self, page_id, url, label='', strip_dash=False, new_title=None):
        """페이지 본문 맨 위에 주소 한 줄을 넣는다 (누르면 열리는 링크).
        strip_dash=True 면 제목 맨 앞의 'ㅡ'(업로드 전 표시)도 지운다.
        new_title 을 주면 제목을 그 글자로 바꾼다 (날짜 없는 글에 '사용 날짜 로톡' 붙일 때)."""
        if not page_id or not url:
            return False
        tmp = tempfile.mkdtemp(prefix='on_link_')
        try:
            pgf = os.path.join(tmp, 'pg.txt'); lf = os.path.join(tmp, 'l.txt'); ps1 = os.path.join(tmp, 'k.ps1')
            tf = os.path.join(tmp, 't.txt')
            Path(pgf).write_text(page_id, encoding='utf-8')
            Path(tf).write_text(_esc(new_title or ''), encoding='utf-8')
            u = _esc(url).replace('"', '&quot;')
            lab = f"<span style='font-size:{SIZE_BODY:.1f}pt;font-weight:bold'>{_esc(label)}: </span>" if label else ''
            Path(lf).write_text(lab + f"<a href=\"{u}\"><span style='font-size:{SIZE_BODY:.1f}pt'>{_esc(url)}</span></a>",
                                encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$pageId=[System.IO.File]::ReadAllText("+self._q(pgf)+",[System.Text.Encoding]::UTF8).Trim()\n"
                "$line=[System.IO.File]::ReadAllText("+self._q(lf)+",[System.Text.Encoding]::UTF8)\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$ns=$doc.DocumentElement.NamespaceURI\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$ns)\n"
                "$oec=$doc.SelectSingleNode('//one:Outline/one:OEChildren',$mgr)\n"
                "if(-not $oec){ throw 'no outline' }\n"
                "$oe=$doc.CreateElement('one:OE',$ns)\n"
                "$t=$doc.CreateElement('one:T',$ns)\n"
                "$t.AppendChild($doc.CreateCDataSection($line))|Out-Null\n"
                "$oe.AppendChild($t)|Out-Null\n"
                "$oec.PrependChild($oe)|Out-Null\n"
                + (("$nt=[System.IO.File]::ReadAllText(" + self._q(tf) + ",[System.Text.Encoding]::UTF8)\n"
                    "$tt=$doc.SelectSingleNode('//one:Title/one:OE/one:T',$mgr)\n"
                    "if($tt -and $nt){ $tt.InnerXml=''; $tt.AppendChild($doc.CreateCDataSection($nt))|Out-Null }\n")
                   if new_title else (TITLE_DASH_PS if strip_dash else '')) +
                "$on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue)\n", encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_PAGE_TIMEOUT)
            return True
        except Exception as e:
            print(f"[OneNote] 링크 넣기 실패: {e}")
            return False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def set_title(self, page_id, title):
        """페이지 제목을 바꾼다 (제목 일괄 변경용). 성공하면 True"""
        if not page_id or not (title or '').strip():
            return False
        tmp = tempfile.mkdtemp(prefix='on_ttl_')
        try:
            pgf = os.path.join(tmp, 'pg.txt'); tf = os.path.join(tmp, 't.txt'); ps1 = os.path.join(tmp, 't.ps1')
            Path(pgf).write_text(page_id, encoding='utf-8')
            Path(tf).write_text(_esc(title.strip()), encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$pageId=[System.IO.File]::ReadAllText("+self._q(pgf)+",[System.Text.Encoding]::UTF8).Trim()\n"
                "$nt=[System.IO.File]::ReadAllText("+self._q(tf)+",[System.Text.Encoding]::UTF8)\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$doc.DocumentElement.NamespaceURI)\n"
                "$tt=$doc.SelectSingleNode('//one:Title/one:OE/one:T',$mgr)\n"
                "if(-not $tt){ throw 'no title' }\n"
                "$tt.InnerXml=''; $tt.AppendChild($doc.CreateCDataSection($nt))|Out-Null\n"
                "$on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue)\n", encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_PAGE_TIMEOUT)
            return True
        except Exception as e:
            print(f"[OneNote] 제목 바꾸기 실패: {e}")
            return False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def fix_page(self, page_id, title):
        """이미 넣은 페이지 정리: [국가법령정보센터 …](https://…) 같은 출처 링크 지우기 +
        긴 제목 아래 공백(본문 위치) 맞추기. 반환: 지운 링크 수 (실패하면 None)"""
        if not page_id:
            return None
        tmp = tempfile.mkdtemp(prefix='on_fix_')
        try:
            pgf = os.path.join(tmp, 'pg.txt'); ps1 = os.path.join(tmp, 'f.ps1')
            Path(pgf).write_text(page_id, encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$pageId=[System.IO.File]::ReadAllText("+self._q(pgf)+",[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$doc.DocumentElement.NamespaceURI)\n"
                "$re='" + LINK_MD_RE + "'\n"
                "$n=0\n"
                "foreach($t in @($doc.SelectNodes('//one:Outline//one:T',$mgr))){\n"
                "  $h=$t.InnerText\n"
                "  $c=[regex]::Matches($h,$re).Count\n"
                "  if($c -eq 0){continue}\n"
                "  $n+=$c; $h=[regex]::Replace($h,$re,'')\n"
                "  $oe=$t.ParentNode\n"
                "  if(($h -replace '<[^>]+>','').Trim() -eq '' -and $oe.LocalName -eq 'OE' -and -not $oe.SelectSingleNode('one:OEChildren',$mgr)){ $oe.ParentNode.RemoveChild($oe)|Out-Null; continue }\n"
                "  $t.InnerXml=''; $t.AppendChild($doc.CreateCDataSection($h))|Out-Null\n"
                "}\n"
                "$op=$doc.SelectSingleNode('//one:Outline/one:Position',$mgr)\n"
                "$y='" + str(_body_top_y(title)) + "'\n"
                "$moved=$false\n"
                "if($op -and [double]$op.GetAttribute('y') -gt [double]$y){ $op.SetAttribute('y',$y); $moved=$true }\n"
                "if($n -gt 0 -or $moved){ $on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue) }\n"
                "Write-Output \"FIX:$n\"\n", encoding='utf-8-sig')
            out = self._run_ps_file(ps1, timeout=_PAGE_TIMEOUT)
            m = re.search(r'FIX:(\d+)', out)
            return int(m.group(1)) if m else 0
        except Exception as e:
            print(f"[OneNote] 페이지 정리 실패: {e}")
            return None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def delete_page(self, page_id):
        """페이지 삭제 (OneNote '삭제된 페이지'로 이동 — 필요하면 복구 가능)"""
        if not page_id:
            return False
        tmp = tempfile.mkdtemp(prefix='on_del_')
        try:
            pgf = os.path.join(tmp, 'pg.txt')
            ps1 = os.path.join(tmp, 'd.ps1')
            Path(pgf).write_text(page_id, encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$pageId=[System.IO.File]::ReadAllText("+self._q(pgf)+",[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "$on.DeleteHierarchy($pageId,[DateTime]::MinValue,$false)\n", encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_PAGE_TIMEOUT)
            return True
        except Exception as e:
            print(f"[OneNote] 페이지 삭제 실패: {e}")
            return False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _create_empty_page(self):
        tmp = tempfile.mkdtemp(prefix='on_new_')
        try:
            sf   = os.path.join(tmp,'sid.txt')
            pgf  = os.path.join(tmp,'pgid.txt')
            ps1  = os.path.join(tmp,'c.ps1')
            Path(sf).write_text(self.section_id, encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$sectionId=[System.IO.File]::ReadAllText("+self._q(sf)+","
                "[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$newPageId=''\n"
                "$on.CreateNewPage($sectionId,[ref]$newPageId,0)\n"
                "[System.IO.File]::WriteAllText("+self._q(pgf)+","
                "$newPageId,[System.Text.Encoding]::UTF8)\n", encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_PAGE_TIMEOUT)
            return Path(pgf).read_text(encoding='utf-8').strip()
        finally: shutil.rmtree(tmp, ignore_errors=True)

    def _set_page_title(self, page_id, title):
        tmp = tempfile.mkdtemp(prefix='on_title_')
        try:
            pgf  = os.path.join(tmp,'pg.txt')
            tf   = os.path.join(tmp,'t.txt')
            ps1  = os.path.join(tmp,'t.ps1')
            Path(pgf).write_text(page_id, encoding='utf-8')
            Path(tf).write_text(title, encoding='utf-8')
            Path(ps1).write_text(
                "$ErrorActionPreference='Stop'\n"
                "$pageId=[System.IO.File]::ReadAllText("+self._q(pgf)+","
                "[System.Text.Encoding]::UTF8).Trim()\n"
                "$newTitle=[System.IO.File]::ReadAllText("+self._q(tf)+","
                "[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$ns=$doc.DocumentElement.NamespaceURI\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$ns)\n"
                "$tn=$doc.SelectSingleNode('//one:Title/one:OE/one:T',$mgr)\n"
                "if($tn){$tn.InnerText=$newTitle;$on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue)}\n",
                encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=_PAGE_TIMEOUT)
        finally: shutil.rmtree(tmp, ignore_errors=True)

    def _add_page_content(self, page_id, article):
        tmp = tempfile.mkdtemp(prefix='on_body_')
        try:
            pgf = os.path.join(tmp,'pg.txt')
            ps1 = os.path.join(tmp,'b.ps1')
            Path(pgf).write_text(page_id, encoding='utf-8')

            lines = []
            def add(text, h=False): lines.append((text, h))

            from parser import strip_markdown, to_onenote_richtext
            if article.get('focus_keyword'):
                add(to_onenote_richtext("Focus Keyword: " + article['focus_keyword']))
            if article.get('sub_keywords'):
                add(to_onenote_richtext("보조 키워드: " + article['sub_keywords']))
            if article.get('focus_keyword') or article.get('sub_keywords'):
                add('')

            has_toc  = bool(article.get('toc'))
            has_sum  = bool(article.get('summary','').strip())
            has_sec  = bool(article.get('sections'))

            if has_toc:
                add('목차', h=True)
                for item in article['toc']:
                    rich = to_onenote_richtext(item)
                    add(f"  {rich}" if re.match(r'^\d+[\.\)]', item) else f"  • {rich}")
                add('')
            if has_sum:
                add('요약문', h=True)
                for p in re.split(r'\n\s*\n', article['summary'].strip()):
                    p = p.strip()
                    if p:
                        add(to_onenote_richtext(p))
                add('')
            if has_sec:
                for st, sb in article['sections']:
                    parts = sb.strip().split('\n\n')
                    if parts and re.match(r'^\d+$', parts[0].strip()):
                        add(parts[0].strip()); add('')
                        parts = parts[1:]
                    add(to_onenote_richtext(strip_markdown(st)), h=True); add('')
                    for p in parts:
                        p = p.strip()
                        if not p:
                            continue
                        if re.match(r'^\d+$', p):
                            add(p); add('')
                        else:
                            add(to_onenote_richtext(p)); add('')
            if not has_toc and not has_sum and not has_sec:
                add('본문', h=True); add('')
                for ln in re.split(r'\n\s*\n', article.get('raw_content','').strip()):
                    ln = ln.strip()
                    if ln:
                        add(to_onenote_richtext(ln)); add('')

            # 줄 파일 저장
            meta = []
            for i,(t,h) in enumerate(lines):
                lf = os.path.join(tmp,f'l{i}.txt')
                Path(lf).write_text(t, encoding='utf-8')
                meta.append((lf, h))

            ps = (
                "$ErrorActionPreference='Stop'\n"
                "$pageId=[System.IO.File]::ReadAllText("+self._q(pgf)+","
                "[System.Text.Encoding]::UTF8).Trim()\n"
                "$on=New-Object -ComObject OneNote.Application\n"
                "[string]$xml=''\n"
                "$on.GetPageContent($pageId,[ref]$xml,0)\n"
                "$doc=[xml]$xml\n"
                "$ns=$doc.DocumentElement.NamespaceURI\n"
                "$mgr=New-Object System.Xml.XmlNamespaceManager($doc.NameTable)\n"
                "$mgr.AddNamespace('one',$ns)\n"
                "$outline=$doc.SelectSingleNode('//one:Outline',$mgr)\n"
                "if(-not $outline){\n"
                "  $outline=$doc.CreateElement('one:Outline',$ns)\n"
                "  $pos=$doc.CreateElement('one:Position',$ns)\n"
                "  $pos.SetAttribute('x','36');$pos.SetAttribute('y','86.4');$pos.SetAttribute('z','0')\n"
                "  $outline.AppendChild($pos)|Out-Null\n"
                "  $sz=$doc.CreateElement('one:Size',$ns)\n"
                "  $sz.SetAttribute('width','720');$sz.SetAttribute('height','100')\n"
                "  $outline.AppendChild($sz)|Out-Null\n"
                "  $doc.DocumentElement.AppendChild($outline)|Out-Null\n"
                "}\n"
                "$oec=$outline.SelectSingleNode('one:OEChildren',$mgr)\n"
                "if(-not $oec){\n"
                "  $oec=$doc.CreateElement('one:OEChildren',$ns)\n"
                "  $outline.AppendChild($oec)|Out-Null\n"
                "}\n"
            )
            for lf, is_h in meta:
                ps += (
                    "$lineText=[System.IO.File]::ReadAllText("+self._q(lf)+","
                    "[System.Text.Encoding]::UTF8)\n"
                    "$oe=$doc.CreateElement('one:OE',$ns)\n"
                    "$tNode=$doc.CreateElement('one:T',$ns)\n"
                    "$tNode.InnerXml=('<![CDATA[' + $lineText + ']]>')\n"
                )
                if is_h:
                    ps += "$oe.SetAttribute('style','font-weight:bold')\n"
                ps += "$oe.AppendChild($tNode)|Out-Null\n$oec.AppendChild($oe)|Out-Null\n"
            ps += "$on.UpdatePageContent($doc.OuterXml,[DateTime]::MinValue)\n"

            Path(ps1).write_text(ps, encoding='utf-8-sig')
            self._run_ps_file(ps1, timeout=300)
        finally: shutil.rmtree(tmp, ignore_errors=True)
