# projects.py
"""프로젝트 = projects/ 아래 폴더 하나.

  projects/니케_로톡성공사례/
    지침.md       ← 메인 지침 (claude.ai 프로젝트 지침을 그대로 붙여넣기)
    *.md / *.txt  ← 세부지침·참고자료 (프로젝트 소스 파일). 폴더에 넣기만 하면 같이 읽음
    설정.json     ← 편수, 접두어, 하단 프리셋, 엑셀 사용 여부, 자동 검사 규칙

지침을 바꾸려면 파일만 고치면 된다. 프로그램은 매번 생성할 때마다 새로 읽는다.
"""
import json
import os
import re
import threading

from app_config import PROJECTS_DIR

MAIN_GUIDE = '지침.md'
SETTINGS   = '설정.json'
TEXT_EXT   = ('.md', '.txt')

DEFAULT_SETTINGS = {
    '편수': 10,
    '접두어': '',
    '상단키워드': '',
    '하단프리셋': [],
    '엑셀사용': True,
    '입력안내': '사건자료(또는 주제·키워드)를 입력하세요. 사례 없이 뽑는 지침이면 비워 두고 [생성]을 누르세요.',
    '모델': '',        # 비우면 ⚙ 설정의 모델. claude.ai 프로젝트에서 쓰던 모델과 맞추기 (예: opus / sonnet)
    'effort': 'medium',  # 생각 깊이 low/medium/high. medium이 품질 유지 + 사용량 절약 (실측 기준)
    '웹검색': False,   # claude.ai에서 웹 검색을 켜고 쓰던 프로젝트면 true (사용량 늘어남)
    '검사': {
        '원고당_정확히1회': [],
        '금지문구': [],
        '사건번호_노출금지': True,
        '제목_최대글자': 0,     # 0이면 검사 안 함. 마지막 결과 괄호(와 그 앞 공백)는 빼고 셈
        '본문_최소글자': 0,     # 0이면 검사 안 함. 제목·소제목·표·목록·해시태그·기호·공백 제외
    },
}

NEW_GUIDE_TEMPLATE = """# (프로젝트 이름) 원고 생성 지침

여기에 claude.ai 프로젝트의 "지침" 내용을 그대로 붙여넣으세요.

## 출력 형식 (붙여넣은 지침에 출력 형식이 따로 있으면 이 단락은 지우세요)
- 원고는 `# 1`, `# 2` ... 처럼 번호만 있는 줄로 구분한다.
- 각 번호 아래 첫 줄은 제목, 그 다음 줄부터 본문.
- 소제목은 `## 소제목`, 목록은 `- 항목`, 표는 `| 칸 | 칸 |` 형식.
- 원고 외의 인사·설명·검수 결과는 출력하지 않는다.
"""


class Project:
    def __init__(self, folder):
        self.folder = folder
        self.name = os.path.basename(folder)

    @property
    def settings(self):
        s = json.loads(json.dumps(DEFAULT_SETTINGS))
        p = os.path.join(self.folder, SETTINGS)
        if os.path.exists(p):
            with open(p, encoding='utf-8') as f:
                user = json.load(f)
            checks = user.pop('검사', None)
            s.update(user)
            if isinstance(checks, dict):
                s['검사'].update(checks)
        return s

    @property
    def own_format(self):
        """지침이 자기 출력 형식(예: 글1 / Focus Keyword: / 제목:)을 쓰면 True.
        '`# 1`' 번호 형식을 말하는 지침(니케 등)이면 False. 설정.json '출력형식': '지침'/'번호'로 직접 정할 수도 있음"""
        f = self.settings.get('출력형식')
        if f in ('지침', '번호'):
            return f == '지침'
        text = '\n'.join(_read_text(p) for p in self.guide_files())
        return not re.search(r'(?m)`#\s*1`|^#[ \t]+1[ \t]*$', text)

    def guide_files(self):
        """지침.md 먼저, 나머지 텍스트 파일은 이름순."""
        files = [f for f in os.listdir(self.folder)
                 if f.lower().endswith(TEXT_EXT) and not f.startswith(('~', '.'))]
        files.sort(key=lambda f: (f != MAIN_GUIDE, f))
        return [os.path.join(self.folder, f) for f in files]

    def build_system_prompt(self, single=None):
        files = self.guide_files()
        if not files:
            raise RuntimeError(f"'{self.name}' 폴더에 지침 파일(.md/.txt)이 없습니다.")
        parts = []
        for path in files:
            text = _read_text(path).strip()
            if not text:
                continue
            fname = os.path.basename(path)
            if fname == MAIN_GUIDE:
                parts.append(text)
            else:
                parts.append(f'<프로젝트_소스 파일명="{fname}">\n{text}\n</프로젝트_소스>')
        n = self.settings.get('편수', 10)
        mn = int((self.settings.get('검사') or {}).get('본문_최소글자') or 0)
        if mn:
            # Claude는 글자 수를 정확히 못 세고 공백까지 세는 경향 → 문장·문단 수로 바꿔서 지시 (실측: 문장 1개 ≈ 공백 제외 42자)
            sents = -(-int(mn * 1.12) // 40)          # 1500자 → 42문장
            paras = -(-sents // 3.5)
            length_rule = (
                f'- 분량(중요): 원고마다 제목·소제목·표·목록·해시태그를 뺀 서술문이 공백 제외 {mn:,}자 이상이어야 한다. '
                f'공백을 포함하면 약 {int(mn * 1.4):,}자 이상이다. 글자 수를 세지 말고 다음 기준으로 쓴다: '
                f'서술 문단 {int(paras)}개 이상, 문단마다 3~4문장, 원고당 최소 {sents}문장 '
                '(도입·각 소제목 본문·Q&A 답변·마무리 문단의 문장을 모두 합쳐서). '
                '부족하면 사건 경위, 해당 법적 기준의 의미, 처분의 의미, 독자가 확인할 점을 더 풀어 쓴다. '
                '근거 없는 사실로 채우지는 않는다.\n')
        else:
            length_rule = ''
        if self.own_format:
            if single:
                out_rule = (f'- 이번 응답에는 글{single} 하나만, 위 지침의 출력 형식 그대로 출력한다 (첫 줄 `글{single}`). '
                            '앞뒤 인사·설명은 출력하지 않는다.')
            else:
                out_rule = (f'- 위 지침의 출력 형식을 그대로 지켜 원고 {n}편을 출력한다. 원고마다 맨 앞에 `글1`, `글2` …처럼 '
                            '라벨 한 줄을 두어 구분한다. 앞뒤 인사·설명·후속 질문은 출력하지 않는다.')
        elif single:
            nums = [x.strip() for x in str(single).split(',') if x.strip()]
            marks = ', '.join(f'`# {x}`' for x in nums)
            out_rule = (f'- 이번 응답에는 {marks} 원고{" " + str(len(nums)) + "편" if len(nums) > 1 else " 1편"}만 출력한다. '
                        '번호 줄은 `# 숫자` 한 줄, 바로 다음 줄이 제목이다. 앞뒤 인사·설명·검수표는 출력하지 않는다.')
        else:
            out_rule = (f'- 응답에는 `# 1`부터 `# {n}`까지의 원고만 출력한다. 각 번호 줄은 `# 숫자` 한 줄만 쓰고, '
                        '바로 다음 줄이 제목이다. 앞뒤 인사·설명·검수표는 출력하지 않는다.')
        parts.append(
            '---\n'
            '[매크로 실행 규칙]\n'
            '- 위 지침에서 언급하는 프로젝트 소스 파일은 위 <프로젝트_소스> 블록으로 제공된다. '
            '제공되지 않은 파일은 없는 것으로 보고 지침 본문 기준으로 작성한다.\n'
            + ''.join(f'- {x}\n' for x in _as_list(self.settings.get('추가지시')))   # 프로젝트별 사용자 지정 규칙
            + f'- 오늘 날짜는 {_today()}이다. 기준일·"○○년 ○월 기준" 같은 날짜는 이 날짜의 연·월로 쓴다.\n'
            + length_rule
            + ('- 지침이 말하는 PDF(교재·판례 등)는 통째로 제공되지 않는다. 요청과 관련된 쪽만 사용자 메시지의 '
               '<참고자료> 블록으로 발췌해 준다. 발췌에 없는 내용은 그 PDF에서 확인할 수 없는 것으로 본다.\n'
               if os.path.isdir(os.path.join(self.folder, REF_DIR)) else '')
            + '- 사건자료에 나오는 사람 이름(피의자·피고인·피해자·관련인 실명)은 원고에 절대 쓰지 않는다. '
            '필요하면 \'의뢰인\', \'상대방\' 등으로 바꾼다.\n'
            + out_rule
        )
        return '\n\n'.join(parts)


def _read_text(path):
    for enc in ('utf-8-sig', 'utf-8', 'cp949'):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    return ''


def list_projects():
    if not os.path.isdir(PROJECTS_DIR):
        return []
    out = []
    for d in sorted(os.listdir(PROJECTS_DIR)):
        full = os.path.join(PROJECTS_DIR, d)
        if os.path.isdir(full) and not d.startswith(('.', '_')):
            out.append(Project(full))
    return out


def create_project(name):
    name = re.sub(r'[\\/:*?"<>|]', '_', name.strip())
    if not name:
        raise ValueError('프로젝트 이름을 입력하세요.')
    folder = os.path.join(PROJECTS_DIR, name)
    if os.path.exists(folder):
        raise ValueError('같은 이름의 프로젝트가 이미 있습니다.')
    os.makedirs(folder)
    with open(os.path.join(folder, MAIN_GUIDE), 'w', encoding='utf-8') as f:
        f.write(NEW_GUIDE_TEMPLATE)
    with open(os.path.join(folder, SETTINGS), 'w', encoding='utf-8') as f:
        json.dump(dict(DEFAULT_SETTINGS, 엑셀사용=False), f, ensure_ascii=False, indent=2)   # 새 프로젝트는 사례 없이 시작
    return Project(folder)


def recent_titles(project, limit=150):
    """이 프로젝트로 지금까지 만든 원고 제목 (새 묶음이 겹치지 않게 프롬프트에 넣음)"""
    from app_config import OUTPUT_DIR
    import glob
    files = sorted(glob.glob(os.path.join(OUTPUT_DIR, f'*_{project.name}', '*.md')),
                   key=os.path.getmtime, reverse=True)
    out = []
    for fp in files:
        text = _read_text(fp)
        found = re.findall(r'(?m)^제목\s*:\s*(.+?)\s*$', text) or \
            [b.strip().split('\n')[0] for _, b in split_articles(text)]
        out += [t for t in found if t and t not in out]
        if len(out) >= limit:
            break
    return out[:limit]


def _as_list(v):
    return [x for x in ([v] if isinstance(v, str) else (v or [])) if str(x).strip()]


def _today():
    import datetime
    d = datetime.date.today()
    return f'{d.year}년 {d.month}월 {d.day}일'


_topic_lock = threading.Lock()


def next_topic(project):
    """설정 '주제' 목록에서 다음 묶음의 주제를 꺼내고 위치('주제_다음')를 저장. 목록이 없으면 None.
    '주제당_묶음'이 n이면 한 주제를 n개 묶음으로 나눠 씀 (예: 20편 = 10편 × 2).
    shortcut: 실패해서 다시 쓰는 묶음도 새 위치를 받음(그 몫은 건너뜀), 목록이 한 바퀴 돌면 처음부터."""
    with _topic_lock:
        s = project.settings
        topics = [t for t in s.get('주제') or [] if str(t).strip()]
        if not topics:
            return None
        n = max(1, int(s.get('주제당_묶음', 1) or 1))
        c = int(s.get('주제_다음', 0) or 0) % (len(topics) * n)
        save_settings(project, {'주제_다음': (c + 1) % (len(topics) * n)})
        topic, k = topics[c // n], c % n + 1
        if n == 1:
            return topic
        per = int(s.get('편수', 10) or 10)
        return (f'{topic}\n(이 주제는 총 {per * n}편을 {n}번에 나눠 쓴다. 이번은 {k}/{n}번째 묶음으로 '
                f'전체 {per * n}편 중 {(k - 1) * per + 1}~{k * per}번째에 해당하는 {per}편만 쓴다. '
                f'원고 번호는 # 1부터 다시 매긴다. 전체 {per * n}편의 질문·상황 배정을 먼저 정한 뒤 이번 몫만 쓰고, '
                f'다른 묶음 몫과 질문·상황이 겹치지 않게 한다.'
                + (s.get('묶음안내', {}).get(str(k), '') and ' ' + s['묶음안내'][str(k)]) + ')')


KEYWORD_FILE = '키워드.xlsx'
_KW_RE = re.compile(r'[가-힣A-Za-z0-9]{2,30}')


def load_keywords(project):
    """프로젝트 폴더 '키워드.xlsx' (또는 키워드.txt): 첫 두 칸에서 키워드, 같은 행에 'ㅇ'이 있으면 이미 쓴 것.
    반환 [(키워드, 썼음)] 순서대로. 파일이 없으면 []."""
    out, seen = [], set()
    xp, tp = os.path.join(project.folder, KEYWORD_FILE), os.path.join(project.folder, '키워드.txt')
    rows = []
    if os.path.exists(xp):
        import openpyxl
        wb = openpyxl.load_workbook(xp, read_only=True, data_only=True)
        for r in wb.worksheets[0].iter_rows(values_only=True):
            rows.append([('' if c is None else str(c).strip()) for c in r])
        wb.close()
    elif os.path.exists(tp):
        rows = [l.split() for l in _read_text(tp).splitlines()]
    for r in rows:
        k = next((c for c in r[:2] if _KW_RE.fullmatch(c) and c not in ('키워드', '날짜', '사용', '노출률') and not c.isdigit()), '')
        if k and k not in seen:
            seen.add(k); out.append((k, 'ㅇ' in r))
    return out


def keyword_tag(k):
    """제목 앞에 붙일 모양: '변호사'가 없으면 붙임 (몰카초범 → 몰카초범변호사)"""
    return k if '변호사' in k else k + '변호사'


def next_keywords(project):
    """안 쓴 키워드를 편수만큼 꺼내 '키워드_사용'에 기록. 키워드 파일이 없으면 None.
    shortcut: 실패한 묶음의 키워드도 쓴 것으로 남음(다시 쓰려면 설정 '키워드_사용'에서 지움)."""
    with _topic_lock:
        kws = load_keywords(project)
        if not kws:
            return None
        s = project.settings
        used = set(s.get('키워드_사용') or [])
        n = int(s.get('편수', 5) or 5)
        left = [k for k, done in kws if not done and k not in used]
        step = max(1, len(left) // n)          # 목록이 비슷한 말끼리 붙어 있음 → 띄엄띄엄 골라 묶음 안 주제를 섞음
        pick = left[::step][:n]
        if not pick:
            return None
        save_settings(project, {'키워드_사용': sorted(used | set(pick))})
        return pick


def auto_prompt(project, k=1, total=1, trigger='글 줘'):
    """사례 없이 뽑는 프로젝트의 요청문 (지침의 '글 줘' 트리거 + 이미 쓴 제목)"""
    kws = next_keywords(project) if trigger.replace(' ', '') in ('글줘', 'ㄱㄱ', 'ㄱ') else None
    if kws:
        msg = (trigger + '\n' + (project.settings.get('키워드_머리') or '') +
               '\n이번 묶음은 원고마다 아래 검색키워드 하나씩을 배정한다. 각 원고는 그 키워드로 검색한 독자의 질문에 '
               '직접 답하는 독립 칼럼으로 쓰고, 대표 검색어로 그 키워드를 본문에 자연스럽게 쓴다. '
               '제목에는 [ ] 접두어를 쓰지 않는다(프로그램이 붙인다).\n'
               + '\n'.join(f'# {i}: {k}' for i, k in enumerate(kws, 1)))
    elif trigger.replace(' ', '') in ('글줘', 'ㄱㄱ', 'ㄱ'):
        msg = trigger
        topic = next_topic(project)
        if topic:
            msg += '\n' + topic
    else:   # 입력칸에 짧게 적은 주제 (예: '준강간') → 목록 대신 이것으로
        msg = f'글 줘\n키워드: {trigger}'
    # 자동 실행엔 답할 사람이 없음 → 지침이 '확인 질문'을 허용해도 묻지 말고 바로 쓰게 (질문만 오면 원고 0편으로 사용량만 씀)
    msg += ('\n\n(자동 실행이라 질문에 답할 사람이 없다. 확인 질문 없이 바로 원고를 출력한다. '
            '분야·주제·키워드가 정해지지 않았으면 지침 범위 안에서 직접 정해서 쓴다.)')
    if total > 1:   # total = 동시에 쓰는 계정 수
        msg += (f'\n\n(같은 시간에 다른 계정도 다른 묶음을 쓰고 있다. 이번은 {k}번째 묶음이니 주제·상황·제목이 '
                f'겹치지 않게 하고, 지침에 순환 순서가 있으면 {k}번째부터 시작한다.)')
    titles = recent_titles(project)
    if titles:
        msg += '\n\n<이미_쓴_제목>\n' + '\n'.join(titles) + '\n</이미_쓴_제목>\n위 제목과 주제·상황이 겹치지 않게 쓴다.'
    return msg


def check_output(text, project, case_id=''):
    """설정.json의 '검사' 규칙으로 원고를 점검. 반환: [(원고번호 또는 None, 문제), ...]
    (원고번호가 있는 문제는 그 1편만 다시 쓰면 고쳐진다)"""
    s = project.settings
    rules = s.get('검사', {})
    want = int(s.get('편수', 10) or 0)
    issues = []
    arts = split_articles(text)
    if want and len(arts) != want:
        issues.append((None, f'원고 수 {len(arts)}편 (목표 {want}편)'))
    for num, body in arts:
        for phrase in rules.get('원고당_정확히1회', []):
            c = body.count(phrase)
            if c != 1:
                issues.append((num, f'"{phrase}" {c}회 (정확히 1회여야 함)'))
        for phrase, mn in (rules.get('원고당_최소횟수') or {}).items():
            c = body.count(phrase)
            if c < int(mn):
                issues.append((num, '표가 없음 (Markdown 표 | 칸 | 칸 | 으로 넣을 것)' if phrase == '|'
                               else f'"{phrase}" {c}회 (최소 {mn}회)'))
        for phrase in rules.get('금지문구', []):
            if phrase and phrase in body:
                issues.append((num, f'금지 문구 "{phrase}" 포함'))
        if rules.get('사건번호_노출금지') and case_id and case_id in body:
            issues.append((num, '사건번호가 원고에 노출됨'))
        mx = int(rules.get('제목_최대글자') or 0)
        if mx:
            t0 = body.strip().split('\n')[0]
            if rules.get('제목_앞괄호_제외'):   # '[○○변호사] 제목' → 괄호 뺀 제목만 셈
                t0 = re.sub(r'^\s*\[[^\]]*\]\s*', '', t0)
            tl = title_length(t0)
            if tl > mx:
                issues.append((num, f'제목 {tl}자 (결과 괄호 빼고 {mx}자 이하여야 함)'))
        mn = int(rules.get('본문_최소글자') or 0)
        if mn:
            bc = body_chars(body)
            if bc < mn:
                # 기준보다 15% 넘게 짧을 때만 다시 쓰기 대상, 조금 모자라면 경고만 (사용량 절약)
                tag = '' if bc < mn * 0.85 else '[경고] '
                issues.append((num, f'{tag}본문 {bc:,}자 (최소 {mn:,}자)'))
    return issues


def title_length(title):
    """제목 글자 수 — 맨 끝 결과 괄호(안의 중첩 괄호 포함)와 그 앞 공백 1개는 뺀다."""
    t = title.strip()
    if t.endswith(')'):
        depth = 0
        for i in range(len(t) - 1, -1, -1):
            if t[i] == ')':
                depth += 1
            elif t[i] == '(':
                depth -= 1
                if depth == 0:
                    t = t[:i]
                    if t.endswith(' '):
                        t = t[:-1]
                    break
    return len(t)


def body_chars(body):
    """실제 서술문 글자 수 — 제목·소제목·표·목록·해시태그 줄, 마크다운 기호, 공백 제외"""
    lines = body.strip().split('\n')[1:]          # 첫 줄 = 제목
    keep = []
    for ln in lines:
        t = ln.strip()
        if not t or t.startswith(('#', '|', '- ', '* ', '• ')):
            continue
        keep.append(t)
    txt = re.sub(r'[*_`>]', '', ''.join(keep))
    return len(re.sub(r'\s+', '', txt))


def split_articles(text):
    """'# 1' ~ '# N' 원고 원문 → [(번호, 본문), ...]"""
    parts = re.split(r'(?m)^#[ \t]+(\d+)[ \t]*$', text)
    return [(parts[i], parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def join_articles(arts):
    return '\n\n'.join(f'# {n}\n{b.strip()}' for n, b in arts) + '\n'


# 지침 자체 형식 원고의 구분 줄: 글1 / # 글1 / **글 1** / # 1
OWN_LABEL_RE = (r'(?m)^[ \t]*(?:\*\*)?[ \t]*(?:#{1,3}[ \t]*(?:글[ \t]*)?|글[ \t]*)(\d{1,2})'
                r'[ \t]*(?:\*\*)?[ \t]*:?[ \t]*$')


def split_own(text):
    """지침 자체 형식 원고 → [(번호, 본문), ...] (라벨 줄 기준)"""
    parts = re.split(OWN_LABEL_RE, text or '')
    return [(parts[i], parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def join_own(arts):
    return '\n\n'.join(f'글{n}\n{b.strip()}' for n, b in arts) + '\n'


def own_title(body):
    """지침 형식 원고 1편의 제목 ('제목:' 줄, 없으면 첫 줄)"""
    m = re.search(r'(?m)^[ \t]*(?:\*\*)?제목[ \t]*[:：][ \t]*(?:\*\*)?[ \t]*(.+)$', body or '')
    return m.group(1).strip().strip('*').strip() if m else next((l.strip() for l in (body or '').split('\n') if l.strip()), '')


REF_DIR = '자료'        # 큰 참고자료(PDF에서 뽑은 글자). 통째로 안 보내고 요청과 관련된 쪽만 발췌해서 보냄
REF_LIMIT = 40000      # 한 번에 AI에 같이 보낼 발췌 최대 글자 수
_REF_STOP = {'MODE', 'SEX', 'FAMILY', '성범죄', '가사', '주제군', '원고', '작성', '써줘', '지침', '키워드', '관련', '주제', '자동', '묶음'}
_REF_TAIL = re.compile(r'(으로|에서|에게|하면|인가요|되나요|나요|은|는|이|가|을|를|에|의|도|로|와|과)$')


def import_pdf(project, src, progress=None):
    """PDF 글자를 쪽별로 뽑아 '자료/<이름>.md'로 저장. 반환 (쪽 수, 글자 없는 쪽 수, 글자 수).
    글자 없는 쪽이 대부분이면 스캔 이미지뿐인 PDF(글자 인식 안 된 것)라 쓸 수 없음."""
    from pypdf import PdfReader
    reader = PdfReader(src)
    n, empty, out = len(reader.pages), 0, []
    for i, page in enumerate(reader.pages, 1):
        try:
            t = page.extract_text() or ''
        except Exception:
            t = ''
        t = re.sub(r'[ \t]+', ' ', t).strip()
        empty += not t
        out.append(f'=== {i}쪽 ===\n{t}')
        if progress and i % 10 == 0:
            progress(i, n)
    d = os.path.join(project.folder, REF_DIR)
    os.makedirs(d, exist_ok=True)
    body = '\n\n'.join(out)
    with open(os.path.join(d, os.path.splitext(os.path.basename(src))[0] + '.md'), 'w', encoding='utf-8') as f:
        f.write(body)
    return n, empty, len(body)


def ref_excerpts(project, query, limit=REF_LIMIT):
    """'자료' 폴더에서 요청 낱말이 많이 나오는 쪽만 골라 limit 글자까지 돌려줌 (없으면 '')"""
    d = os.path.join(project.folder, REF_DIR)
    if not os.path.isdir(d):
        return ''
    q = re.sub(r'<이미_쓴_제목>.*?</이미_쓴_제목>', ' ', query or '', flags=re.S)
    q = re.sub(r'\((?:자동 실행|같은 시간에)[^)]*\)', ' ', q)
    q = re.sub(r'\(이 주제는 총.*', ' ', q)   # 나눠 쓰기 안내문 (한 줄)   # 매크로가 붙인 안내문은 검색어가 아님
    words = set()
    for w in re.findall(r'[가-힣A-Za-z0-9]{2,}', q):
        for x in (w, _REF_TAIL.sub('', w)):
            if len(x) >= 2 and x not in _REF_STOP:
                words.add(x)
    if not words:
        return ''
    pages = []                                   # (점수, 파일, 쪽, 글)
    for fn in sorted(os.listdir(d)):
        if not fn.lower().endswith(TEXT_EXT):
            continue
        parts = re.split(r'(?m)^=== (\d+)쪽 ===$', _read_text(os.path.join(d, fn)))
        chunks = list(zip(parts[1::2], parts[2::2])) if len(parts) > 1 else \
            [(str(k // 3000 + 1), parts[0][k:k + 3000]) for k in range(0, len(parts[0]), 3000)]
        for no, t in chunks:
            sc = sum(min(t.count(w), 5) * len(w) for w in words)
            if sc:
                pages.append((sc, fn, int(no), t.strip()))
    pages.sort(key=lambda x: -x[0])
    pick, size = [], 0
    for sc, fn, no, t in pages:
        if size + len(t) > limit:
            continue
        pick.append((fn, no, t)); size += len(t)
    pick.sort()
    return '\n\n'.join(f'<참고자료 파일="{fn}" 쪽="{no}">\n{t}\n</참고자료>' for fn, no, t in pick)


def real_table(project):
    """표를 OneNote 진짜 표로 넣을지. 설정에 없으면: 이름에 '로톡'이 있으면 '칸 | 칸' 줄(로톡 편집기용), 아니면 진짜 표"""
    v = project.settings.get('진짜표')
    return ('로톡' not in project.name) if v is None else bool(v)


def banned_hits(body, project):
    """원고 1편에 들어간 금지문구 목록"""
    return [w for w in (project.settings.get('검사') or {}).get('금지문구', []) if w and w in body]


def save_settings(project, updates):
    """화면에서 바꾼 값을 프로젝트 설정.json에 자동 저장 (다른 키는 그대로 둠)."""
    p = os.path.join(project.folder, SETTINGS)
    data = {}
    if os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            data = json.load(f)
    changed = False
    for k, v in updates.items():
        if data.get(k) != v:
            data[k] = v
            changed = True
    if changed:
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def file_title(path, limit=30):
    """파일의 첫 줄(제목)을 이름으로 보여주기 위해 꺼낸다"""
    for ln in _read_text(path).splitlines():
        t = re.sub(r'^[#\s*]+', '', ln).strip().strip('*').strip()
        if t:
            return t if len(t) <= limit else t[:limit] + '…'
    return '(빈 파일)'


def rename_project(project, new_name):
    new_name = re.sub(r'[\\/:*?"<>|]', '_', (new_name or '').strip())
    if not new_name:
        raise ValueError('이름을 입력하세요.')
    dst = os.path.join(PROJECTS_DIR, new_name)
    if os.path.exists(dst):
        raise ValueError('같은 이름의 지침이 이미 있습니다.')
    os.rename(project.folder, dst)
    return Project(dst)


def delete_project(project):
    import shutil
    shutil.rmtree(project.folder)
