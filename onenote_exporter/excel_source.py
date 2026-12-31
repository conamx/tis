# excel_source.py
"""사례 엑셀 읽기 → 지침 입력 형식(라벨형)으로 변환.

- 시트마다 열 순서가 달라도 머리글 이름(사건번호/범죄명/결과/결과2/요약/처분이유…)으로 찾는다.
- '이름'(실명), '범죄명 분류', '사용체크', '비고', '순' 열은 AI에 보내지 않는다.
- 이미 쓴 사례는 사용기록.csv(프로젝트별) + 엑셀 '사용체크' 표시로 판별한다.
- 원본 엑셀은 읽기만 하고 절대 수정하지 않는다.
"""
import csv
import re
import os
from datetime import datetime

from app_config import USAGE_LOG


def _s(v):
    if v is None:
        return ''
    return str(v).replace('\r\n', '\n').replace('\r', '\n').strip()


class Case:
    def __init__(self, sheet, row_no, data):
        self.sheet = sheet
        self.row_no = row_no
        self.case_id = data.get('사건번호', '')
        self.crime = data.get('범죄명', '')
        self.category = data.get('범죄명 분류', '')
        self.result1 = data.get('결과', '')
        self.result2 = data.get('결과2', '')
        self.summary = data.get('요약', '')
        self.reason = data.get('처분이유', '')
        self.reason2 = data.get('처분이유2', '')
        self.bad = data.get('처분이유(불리한점)', '')
        self.good = data.get('처분이유(유리한점)', '')
        self.used_mark = data.get('사용체크', '')

    @property
    def key(self):
        return self.case_id or f'{self.sheet}#{self.row_no}'

    def is_usable(self):
        empty = ('', '(내용없음)')
        return bool(self.crime) and self.summary not in empty

    def to_prompt(self):
        """지침의 라벨형 입력. 6항목(불리/유리 분리) 또는 5항목(종합 처분이유)."""
        lines = []
        if self.case_id:
            lines.append(f'사건번호: {self.case_id}')
        lines.append(f'범죄명: {self.crime}')
        lines.append(f'결과1: {self.result1}')
        lines.append(f'결과2: {self.result2}')
        lines.append(f'사건 요약: {self.summary}')
        if self.bad or self.good:
            lines.append(f'불리한 점: {self.bad}')
            lines.append(f'유리한 점: {self.good}')
        else:
            reason = self.reason
            if self.reason2:
                reason = (reason + '\n' + self.reason2).strip()
            lines.append(f'종합 처분이유: {reason}')
        return '\n'.join(lines)

    def short(self):
        return self.summary.replace('\n', ' ')[:60]


def _find_header(ws, max_scan=10):
    for r in range(1, max_scan + 1):
        vals = [_s(c.value) for c in ws[r]]
        if '사건번호' in vals and '요약' in vals:
            return r, vals
    return None, None


def load_cases(path):
    """{시트명: [Case, ...]}"""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = {}
    try:
        for ws in wb.worksheets:
            hr, header = _find_header(ws)
            if not hr:
                continue
            idx = {}
            for i, h in enumerate(header):
                h = h.replace(' ', '') if h.startswith('처분이유') else h
                if h and h not in idx:
                    idx[h] = i
            cases = []
            for r_no, row in enumerate(ws.iter_rows(min_row=hr + 1, values_only=True), start=hr + 1):
                data = {k: _s(row[i]) if i < len(row) else '' for k, i in idx.items()}
                c = Case(ws.title, r_no, data)
                if c.is_usable():
                    cases.append(c)
            out[ws.title] = cases
    finally:
        wb.close()
    return out


# ── 사용기록 ────────────────────────────────────────────────

def load_usage(project_name):
    used = set()
    if not os.path.exists(USAGE_LOG):
        return used
    with open(USAGE_LOG, encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            if row.get('프로젝트') == project_name:
                used.add(row.get('사례키', ''))
    return used


def record_usage(project_name, case):
    new = not os.path.exists(USAGE_LOG)
    with open(USAGE_LOG, 'a', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['날짜', '프로젝트', '시트', '사례키', '범죄명'])
        if new:
            w.writeheader()
        w.writerow({'날짜': datetime.now().strftime('%Y-%m-%d %H:%M'),
                    '프로젝트': project_name, '시트': case.sheet,
                    '사례키': case.key, '범죄명': case.crime.replace('\n', ' ')})


# ── 로톡 업로드 기록 (새 엑셀, 사례 엑셀 원본은 건드리지 않음) ─────────────

UPLOAD_HEADER = ['날짜', '아이디', '사건번호', '제목', 'url']
_WEEK = '월화수목금토일'


def title_date(title, today=None):
    """제목 앞부분('[' 앞)에 적힌 날짜 → '11/25 수'. 요일이 없으면 계산해서 붙임. 날짜가 없으면 ''"""
    head = (title or '').split('[', 1)[0]
    m = re.search(r'(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)(?:\s*\(?\s*([월화수목금토일])\s*\)?)?', head)
    if not m:
        return ''
    mon, day, wd = int(m.group(1)), int(m.group(2)), m.group(3)
    if not (1 <= mon <= 12 and 1 <= day <= 31):
        return ''
    if not wd:
        today = today or datetime.now()
        try:
            d = datetime(today.year, mon, day)
            if (d - today).days > 31:          # 미래 날짜면 작년 글
                d = datetime(today.year - 1, mon, day)
            wd = _WEEK[d.weekday()]
        except ValueError:
            return f'{mon}/{day}'
    return f'{mon}/{day} {wd}'


def parse_date_label(text, today=None):
    """'11/25', '11/25 수', '11.25' 같은 입력 → '11/25 수' (요일 자동). 잘못된 입력이면 ''"""
    t = (text or '').strip().replace('.', '/').replace('-', '/')
    lab = title_date(t + ' [', today)
    m = re.match(r'\s*(\d{1,2})\s*/\s*(\d{1,2})', t)
    if lab and m and ' ' in lab:               # 입력한 모양 그대로 (12/01 → '12/01 화', 12/1 → '12/1 화')
        lab = f'{m.group(1)}/{m.group(2)} ' + lab.split(' ', 1)[1]
    return lab


def upload_title(title, date_label):
    """업로드 후 OneNote 제목: 앞의 'ㅡ'를 지우고, 날짜가 없으면 맨 앞에 '사용 {날짜}'를 붙인다 (나머지는 그대로).
    예) 'ㅡ 로톡 [강제추행변호사 성공사례] …' → '사용 11/25 수 로톡 [강제추행변호사 성공사례] …'
        'ㅡ [강간변호사 성공사례] …'      → '사용 11/25 수 [강간변호사 성공사례] …'
    반환: (새 제목, 날짜를 새로 붙였는지)"""
    t = re.sub(r'^\s*[ㅡ—–\-]+\s*', '', title or '')
    head = t.split('[', 1)[0]
    if title_date(head) or not date_label:
        return t, False                       # 이미 날짜가 있으면 ㅡ만 지움
    rest = t.strip()
    if rest.startswith('사용'):
        rest = rest[2:].strip()
    return (f'사용 {date_label} ' + rest).strip(), True


_DATE_RE = re.compile(r'(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)(?:\s*\(?\s*([월화수목금토일])(?:\s*\))?)?')


def replace_title_date(title, old_label, new_label):
    """제목 앞부분('[' 앞)의 날짜가 old_label(예 '11/25')과 같으면 new_label('11/26 목')로 바꾼다.
    old_label 이 비어 있으면 날짜가 무엇이든 바꾼다. 날짜가 없거나 다르면 None"""
    t = title or ''
    cut = t.find('[')
    head = t if cut < 0 else t[:cut]
    m = _DATE_RE.search(head)
    if not m or not new_label:
        return None
    if old_label:
        om = _DATE_RE.search(old_label)
        if not om or (int(om.group(1)), int(om.group(2))) != (int(m.group(1)), int(m.group(2))):
            return None
    return t[:m.start()] + new_label + t[m.end():]


def page_time_label(iso):
    """OneNote 페이지 만든 시각('2026-11-25T03:12:00.000Z') → '11/25 수' (제목에 날짜가 없을 때 대신 씀)"""
    m = re.match(r'(\d{4})-(\d{2})-(\d{2})', iso or '')
    if not m:
        return ''
    try:
        d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return ''
    return f'{d.month}/{d.day} {_WEEK[d.weekday()]}'


def label_to_date(label, ref=None):
    """'11/25 수' → datetime (연도는 ref 기준, ref보다 한 달 넘게 미래면 작년). 못 읽으면 None"""
    m = _DATE_RE.search(label or '')
    if not m:
        return None
    ref = ref or datetime.now()
    try:
        d = datetime(ref.year, int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None
    if (d - ref).days > 31:
        d = d.replace(year=d.year - 1)
    return d


def page_date(title, iso=''):
    """페이지 날짜: 제목에 적힌 날짜(연도는 페이지 만든 날 기준), 없으면 만든 날. (datetime 또는 None, 표시용 글자)"""
    ref = None
    m = re.match(r'(\d{4})-(\d{2})-(\d{2})', iso or '')
    if m:
        try:
            ref = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            ref = None
    lab = title_date(title, ref)
    if lab:
        return label_to_date(lab, ref), lab
    return ref, page_time_label(iso)


def clean_title(title, exclude=(), strip_result=False):
    """기록용 제목: 첫 '[' 부터 시작, 뺄 단어 제거, (선택) 끝의 결과 괄호 제거"""
    t = re.sub(r'^\s*[ㅡ—–\-]+\s*', '', title or '')
    i = t.find('[')
    if i > 0:
        t = t[i:]
    for w in exclude:
        if w:
            t = t.replace(w, '')
    t = t.strip()
    if strip_result and t.endswith(')'):
        depth = 0
        for k in range(len(t) - 1, -1, -1):
            if t[k] == ')':
                depth += 1
            elif t[k] == '(':
                depth -= 1
                if depth == 0:
                    t = t[:k]
                    break
    return re.sub(r'\s{2,}', ' ', t).strip()


def record_upload(path, rows):
    """rows: [{'날짜'(없으면 오늘),'아이디','사건번호','제목','url'}, ...] → 기록 엑셀 맨 아래에 '이어서' 추가 (같은 url은 건너뜀).
    형식: 날짜(11/26 목) | 아이디 | 사건번호 | 제목 | url. 기존 엑셀의 서식·링크는 그대로 두고 행만 붙임.
    반환: 추가한 행 수"""
    import openpyxl
    from openpyxl.styles import Font
    import xlsx_append
    if not os.path.exists(path):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Sheet1'
        ws.append(UPLOAD_HEADER)
        for c in ws[1]:
            c.font = Font(bold=True)
        for col, w in zip('ABCDE', (11.25, 11.25, 15.1, 65, 42)):
            ws.column_dimensions[col].width = w
        ws.auto_filter.ref = 'A1:E1'
        wb.save(path)
    # 이미 있는 url (읽기 전용으로 열면 한셀 파일도 읽힘)
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        head = [str(v or '').strip().lower() for v in next(it, [])]
        url_col = next((i for i, h in enumerate(head) if 'url' in h or '링크' in h), 4)
        have = {str(r[url_col]).strip() for r in it if r and len(r) > url_col and r[url_col]}
        wb.close()
    except PermissionError:
        raise
    except Exception as e:
        raise ValueError(f'엑셀을 읽지 못했습니다: {e}')
    now = datetime.now()
    day = f'{now.month}/{now.day} {_WEEK[now.weekday()]}'
    def pick(h, r, url):   # 엑셀 머리글 이름대로 칸을 채움 (사건번호 열이 없는 엑셀도 그대로)
        if 'url' in h or '링크' in h: return url
        if '날짜' in h: return r.get('날짜') or day
        for k in ('아이디', '사건번호', '제목'):
            if k in h: return re.sub(r'<[^>]+>', '', str(r.get(k) or '')).strip()
        return ''
    cols = head if any(head) else [h.lower() for h in UPLOAD_HEADER]
    new = []
    for r in rows:
        url = (r.get('url') or '').strip()
        if url and url not in have:
            new.append([pick(h, r, url) for h in cols])
            have.add(url)
    if new:
        xlsx_append.append_rows(path, new, link_col=url_col + 1)
    return len(new)
