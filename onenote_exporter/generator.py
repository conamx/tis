# generator.py
"""PC에 설치·로그인된 Claude Code(`claude -p`)로 원고 생성. (티스토리 매크로와 같은 방식)

계정 2개: 계정 1은 Claude Code 기본 로그인, 계정 2는 claude_account2 폴더에 따로 로그인.
"""
import json
import os
import shutil
import subprocess
import tempfile
import re
import time

from app_config import CONFIG, ACCOUNT2_DIR, account_dir


STALL_SEC = 300   # Claude가 이 시간 동안 아무 출력도 없으면 멈춘 것으로 보고 끊음 (정상일 땐 몇 초마다 뭔가 옴)


class AIError(Exception):
    def __init__(self, msg, partial=''):
        super().__init__(msg)
        self.partial = partial   # 실패 전까지 써진 글 (버리지 않고 저장용)


class LimitError(AIError):
    """사용량 한도. resets_at = 한도가 풀리는 시각(유닉스 초), 모르면 None"""
    def __init__(self, msg, resets_at=None, partial=''):
        super().__init__(msg, partial)
        self.resets_at = resets_at


# 계정별 마지막 사용량 정보 (Claude Code가 알려주는 값)
#   {'five_hour': (사용률 0~1, 초기화 시각), 'seven_day': (...), 'status': 'allowed'/'rejected', 'resetsAt': ...}
USAGE = {}

# 마지막 호출 결과 정보 (작업자 스레드별) — 원고가 덜 왔을 때 원인 기록용
import threading as _th
_last = _th.local()


def last_info():
    return getattr(_last, 'info', {}) or {}


def find_claude_cli():
    """설치된 Claude Code 실행 파일 경로 (없으면 None)"""
    custom = (CONFIG.get('claude_cli_path') or '').strip()
    if custom:
        return custom if os.path.exists(custom) else None
    found = shutil.which('claude')
    if found:
        return found
    home = os.path.expanduser('~')
    for p in [os.path.join(home, '.local', 'bin', 'claude.exe'),
              os.path.join(home, '.local', 'bin', 'claude'),
              os.path.join(os.environ.get('APPDATA', ''), 'npm', 'claude.cmd'),
              os.path.join(home, '.claude', 'local', 'claude')]:
        if os.path.exists(p):
            return p
    return None


def looks_like_limit(out):
    """짧은 답변인데 '한도 도달' 문구면 True (원고가 아니라 한도 안내)"""
    t = (out or '').strip()
    if not t or len(t) > 600 or re.search(r'(?m)^#\s*1\s*$', t):
        return False
    low = t.lower()
    return bool(re.search(r'usage limit|limit reached|hit your limit|rate limit|resets?\s+(at\s+)?\d|사용량 한도|한도에 도달', low)
                or re.search(r'\|\d{10}\b', t) and 'limit' in low)


def parse_reset_time(out):
    """한도 안내 문구에서 풀리는 시각 → 유닉스 초 (모르면 None)
    예) 'Claude AI usage limit reached|1764633600', '... resets 8:30pm', '... resets 3am (Asia/Seoul)'"""
    t = out or ''
    m = re.search(r'\|(\d{10})\b', t)
    if m:
        return int(m.group(1))
    import datetime as _dt
    now = _dt.datetime.now()
    # ChatGPT(Codex): 'try again in 2 hours 27 minutes' / 'in 3 days 2 hours'
    m = re.search(r'\bin\s+((?:\d+\s*(?:days?|hours?|hrs?|minutes?|mins?|[dhm])\b[\s,]*(?:and\s+)?)+)', t, re.I)
    if m:
        secs = 0
        for n, u in re.findall(r'(\d+)\s*([a-z]+)', m.group(1), re.I):
            u = u.lower()
            secs += int(n) * (86400 if u.startswith('d') else 3600 if u.startswith('h') else 60)
        return int(now.timestamp()) + secs
    # ChatGPT(Codex): 'try again at Dec 9th, 2026 6:42 PM'
    m = re.search(r'([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4}),?\s+(\d{1,2}):(\d{2})\s*([AP]M)',
                  t, re.I)
    if m:
        try:
            at = _dt.datetime.strptime(f'{m.group(1)[:3].title()} {m.group(2)} {m.group(3)} {m.group(4)}:'
                                       f'{m.group(5)} {m.group(6).upper()}', '%b %d %Y %I:%M %p')
            return int(at.timestamp())
        except ValueError:
            pass
    m = re.search(r'(?:resets?|again)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?', t, re.I)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or '').lower()
    if ap == 'pm' and h < 12:
        h += 12
    if ap == 'am' and h == 12:
        h = 0
    at = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
    if at <= now:
        at += _dt.timedelta(days=1)
    return int(at.timestamp())


def _account_env(account):
    env = os.environ.copy()
    # API 키가 환경변수에 있으면 구독 대신 API로 과금되므로 제거
    env.pop('ANTHROPIC_API_KEY', None)
    env.pop('ANTHROPIC_AUTH_TOKEN', None)
    n = '2' if str(account or 1) == '2' else '1'
    token = get_token(n)
    if token:
        # 장기 토큰: 계정마다 자기 토큰 + 자기 폴더 → 서로 로그아웃시키는 일이 없음
        env['CLAUDE_CODE_OAUTH_TOKEN'] = token
        d = account_dir(n)
        os.makedirs(d, exist_ok=True)
        env['CLAUDE_CONFIG_DIR'] = d
        return env
    env.pop('CLAUDE_CODE_OAUTH_TOKEN', None)
    # (토큰 없을 때 예전 방식) 계정 2: 로그인 정보를 별도 폴더에 두고 그 폴더로 실행
    if n == '2':
        os.makedirs(ACCOUNT2_DIR, exist_ok=True)
        env['CLAUDE_CONFIG_DIR'] = ACCOUNT2_DIR
    else:
        env.pop('CLAUDE_CONFIG_DIR', None)
    return env


def get_token(n):
    return (CONFIG.get(f'token_{n}') or '').strip()


# ── ChatGPT (OpenAI Codex CLI, ChatGPT 유료 계정 로그인 → API 비용 없음) = 계정 3 ──

def find_codex_cli():
    found = shutil.which('codex')
    if found:
        return found
    p = os.path.join(os.environ.get('APPDATA', ''), 'npm', 'codex.cmd')
    return p if os.path.exists(p) else None


def call_codex(prompt, stop_flag=None, timeout=None, system_file=None, progress=None, web_search=False):
    """`codex exec` 로 글 쓰기. 지침(system_file)은 프롬프트 앞에 붙여 보냄 (Codex엔 시스템 프롬프트 교체 옵션이 없음)"""
    exe = find_codex_cli()
    if not exe:
        raise AIError('ChatGPT(Codex)가 설치되어 있지 않습니다. 계정 줄의 ChatGPT [연결]을 누르세요.')
    if timeout is None:
        timeout = int(CONFIG.get('claude_timeout_min') or 30) * 60
    guide = ''
    if system_file:
        with open(system_file, encoding='utf-8') as f:
            guide = f.read()
    # 분량 규칙은 짧게 쓰는 Claude에 맞춘 '최소' 기준이라 ChatGPT는 그대로 따르면 너무 길어짐 → 위쪽 한도를 붙임
    # 매크로가 설정(검사.본문_최소글자)으로 붙인 문장만 봄 — 지침 본문의 '공백 제외 N자'는 분야별(가사 메인 등)일 수 있음
    m = re.search(r'서술문이 공백 제외 ([\d,]+)자 이상', guide + prompt)
    cap = ''
    if m:
        mn = int(m.group(1).replace(',', ''))
        cap = (f' 분량은 원고마다 서술문 공백 제외 {mn:,}~{int(mn * 1.45):,}자로 맞추고 그보다 길게 쓰지 마세요.'
               ' 문단 수·문장 수 기준보다 이 글자 수가 우선입니다. 같은 뜻을 돌려 말하지 말고 문장은 짧게 쓰세요.')
    full = (guide + '\n\n---\n\n' if guide else '') + prompt + \
        '\n\n(파일을 읽거나 명령을 실행하지 말고(법령·판례 확인용 웹검색은 가능), 위 지침대로 원고 본문만 답하세요. 출처 링크·URL은 넣지 마세요.' + cap + ')'
    fd, out_file = tempfile.mkstemp(suffix='.txt'); os.close(fd)
    cmd = [exe, 'exec', '--skip-git-repo-check', '--sandbox', 'read-only', '--color', 'never',
           '-o', out_file, '-']
    if web_search:   # Codex 설정 덮어쓰기: 실시간 웹검색 (모르는 옛 버전은 무시)
        cmd[2:2] = ['-c', 'web_search=live']   # 따옴표 없이: .cmd 경유 시 따옴표가 깨질 수 있음(codex는 TOML 실패 시 문자열로 받음)
    model = (CONFIG.get('codex_model') or '').strip()
    if model:
        cmd[2:2] = ['-m', model]
    env = os.environ.copy()
    env.pop('OPENAI_API_KEY', None)   # API 키가 있으면 유료 API로 나가므로 제거 → ChatGPT 구독으로만
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding='utf-8', errors='replace', cwd=tempfile.gettempdir(),
                            env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    log = []
    import threading
    threading.Thread(target=lambda: log.extend(proc.stdout), daemon=True).start()
    try:
        proc.stdin.write(full); proc.stdin.close()
    except OSError:
        pass
    started = time.time()
    try:
        while proc.poll() is None:
            if stop_flag and stop_flag.is_set():
                proc.kill(); raise AIError('사용자 중지')
            if time.time() - started > timeout:
                proc.kill(); raise AIError(f'ChatGPT 응답 시간 초과 ({timeout // 60}분)')
            if progress:
                try:
                    progress('think', '')
                except Exception:
                    pass
            time.sleep(1)
        time.sleep(0.3)
        with open(out_file, encoding='utf-8', errors='replace') as f:
            out = f.read()
    finally:
        try:
            os.remove(out_file)
        except OSError:
            pass
    tail = ''.join(log)[-500:]
    low = (tail + out[:300]).lower()
    if 'usage limit' in low or 'rate limit' in low or "you've hit" in low:
        raise LimitError('ChatGPT 사용량 한도에 걸렸습니다', parse_reset_time(tail + '\n' + out[:300]), '')
    if not out.strip():
        hint = ' → ChatGPT [연결]로 로그인하세요' if ('login' in low or 'auth' in low) else ''
        raise AIError(f'ChatGPT(Codex) 실행 실패 (코드 {proc.returncode}): {tail.strip()[-200:] or "출력 없음"}{hint}')
    # ChatGPT는 법령 출처를 [국가법령정보센터 ...](https://...) 링크로 붙이는 버릇이 있어서 지움
    out = re.sub(r'[ \t]*\[[^\]\n]*\]\(https?://[^)\s]*\)', '', out)
    _last.info = {'stop': 'codex', 'out_tokens': None, 'chars': len(out)}
    return out


def open_codex_login():
    """ChatGPT(Codex CLI) 설치(없으면) + ChatGPT 계정 로그인 창"""
    import sys
    if not sys.platform.startswith('win'):
        raise AIError('Windows에서만 지원합니다.')
    script = (
        "if (-not (Get-Command codex -ErrorAction SilentlyContinue)) { "
        "  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { "
        "    Write-Host 'Node.js가 필요합니다. 설치 중... (끝나면 이 창을 닫고 [연결]을 한 번 더 누르세요)' -ForegroundColor Cyan; "
        "    winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements; return }; "
        "  Write-Host 'ChatGPT(Codex) 설치 중... (1~2분)' -ForegroundColor Cyan; npm install -g @openai/codex }; "
        "Write-Host ''; "
        "Write-Host '브라우저가 열리면 [Sign in with ChatGPT] → ChatGPT 유료 계정으로 로그인하세요.' -ForegroundColor Green; "
        "codex login; "
        "Write-Host '끝났으면 이 창을 닫고 매크로에서 [다시 확인]을 누르세요.' -ForegroundColor Green"
    )
    subprocess.Popen(['powershell', '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', script],
                     creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0))


def check_login(account):
    """사용량을 쓰지 않고 로그인 상태만 확인. (로그인됨 여부, 표시용 문구)"""
    if str(account) == '3':
        exe = find_codex_cli()
        if not exe:
            return False, 'ChatGPT 미설치'
        try:
            r = subprocess.run([exe, 'login', 'status'], capture_output=True, text=True, encoding='utf-8',
                               errors='replace', timeout=30, cwd=tempfile.gettempdir(),
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except Exception:
            return False, '확인 실패'
        return (True, 'ChatGPT 로그인됨') if r.returncode == 0 else (False, '로그인 필요')
    exe = find_claude_cli()
    if not exe:
        return False, 'Claude Code 없음'
    if get_token('2' if str(account) == '2' else '1'):
        return True, '토큰 연결됨'
    try:
        r = subprocess.run([exe, 'auth', 'status', '--json'], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=30,
                           env=_account_env(account), cwd=tempfile.gettempdir(),
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        data = json.loads(r.stdout or '{}')
    except Exception:
        return False, '확인 실패'
    if not data.get('loggedIn'):
        return False, '로그인 필요'
    acc = data.get('account') if isinstance(data.get('account'), dict) else {}
    who = data.get('email') or acc.get('email')
    return True, (who or '로그인됨')


def call_claude_cli(prompt, stop_flag=None, timeout=None, system_file=None,
                    model=None, effort=None, web_search=False, account=None, progress=None):
    """`claude -p` 호출. 프롬프트는 stdin으로 전달(명령줄 길이 제한 회피).
    --tools "" : 파일 읽기/명령 실행 없이 글만 쓰게 함.
    system_file: Claude Code 기본(코딩용) 시스템 프롬프트를 이 파일 내용(지침)으로 교체
    progress(stage, text): 작성 중인 글을 실시간으로 받는 함수 (stage: 'think' / 'write')"""
    if str(account) == '3':
        return call_codex(prompt, stop_flag, timeout, system_file, progress, web_search)
    import queue
    import threading
    exe = find_claude_cli()
    if not exe:
        raise AIError('Claude Code를 찾지 못했습니다. 설정 → [Claude Code 설치하기]를 누르세요.')
    if timeout is None:
        timeout = int(CONFIG.get('claude_timeout_min') or 30) * 60
    cmd = [exe, '-p', '--output-format', 'stream-json', '--verbose',
           '--include-partial-messages', '--no-session-persistence',
           '--strict-mcp-config']   # PC에 깔린 MCP 서버 도구 설명이 따라붙지 않게
    if web_search:
        cmd += ['--tools', 'WebSearch', '--allowedTools', 'WebSearch']
    else:
        cmd += ['--tools', '']
    model = (model or CONFIG.get('claude_model') or '').strip()
    if model:
        cmd += ['--model', model]
    if effort:
        cmd += ['--effort', effort]
    if system_file:
        cmd += ['--system-prompt-file', system_file]

    env = _account_env(account)
    # 원고 10편은 길어서 기본 출력 한도에 잘릴 수 있음 → 한도를 넉넉히
    env.setdefault('CLAUDE_CODE_MAX_OUTPUT_TOKENS', '64000')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)  # 윈도우에서 검은 창 안 뜨게

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding='utf-8',
                            errors='replace', cwd=tempfile.gettempdir(), env=env,
                            creationflags=flags)
    lines, err_buf = queue.Queue(), []

    def _read_out():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)
    threading.Thread(target=_read_out, daemon=True).start()
    threading.Thread(target=lambda: err_buf.append(proc.stderr.read()), daemon=True).start()
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
    except OSError:
        pass

    started = last_cb = last_line = time.time()
    think_chars = 0
    text, result, stage, raw_tail, limit = [], None, 'think', [], {}
    while True:
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            line = ''
        if stop_flag and stop_flag.is_set():
            proc.kill()
            raise AIError('사용자 중지', ''.join(text))
        if time.time() - started > timeout:
            proc.kill()
            raise AIError(f'Claude Code 응답 시간 초과 ({timeout // 60}분)', ''.join(text))
        # 연결이 끊겨 아무것도 안 오는데 프로세스만 살아 있는 경우 → 끊고 다시 시도
        if time.time() - last_line > STALL_SEC:
            proc.kill()
            raise AIError(f'Claude Code 응답이 {STALL_SEC // 60}분 동안 없음 (연결 끊김)', ''.join(text))
        if line is None:
            break
        if line:
            last_line = time.time()
            raw_tail = (raw_tail + [line])[-5:]
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get('type')
            if t == 'stream_event':
                e = ev.get('event', {})
                if e.get('type') == 'content_block_delta':
                    d = e.get('delta', {})
                    if d.get('type') == 'text_delta':
                        text.append(d.get('text', ''))
                        stage = 'write'
                    elif d.get('type') == 'thinking_delta':
                        think_chars += len(d.get('thinking', ''))
            elif t == 'result':
                result = ev
            elif t == 'rate_limit_event':
                limit = ev.get('rate_limit_info') or {}
                win = limit.get('unifiedWindows') or {}
                USAGE[str(account or 1)] = {
                    'status': limit.get('status'), 'resetsAt': limit.get('resetsAt'),
                    **{k: (v.get('utilization'), v.get('resetsAt')) for k, v in win.items()
                       if isinstance(v, dict)}}
        if progress and time.time() - last_cb >= 1:
            last_cb = time.time()
            try:
                progress(stage, ''.join(text), {'idle': int(time.time() - last_line), 'think': think_chars,
                                                'stall': STALL_SEC, 'timeout': timeout,
                                                'elapsed': int(time.time() - started)})
            except Exception:
                pass
    proc.wait(timeout=10)

    rejected = limit.get('status') == 'rejected'
    if result is None:
        msg = ((err_buf[0] if err_buf else '') or ''.join(raw_tail)).strip()[:300]
        if rejected or 'limit' in msg.lower():
            raise LimitError(f'사용량 한도에 걸렸습니다', limit.get('resetsAt'), ''.join(text))
        raise AIError(f'Claude Code 실행 실패 (코드 {proc.returncode}): {msg or "출력 없음"}',
                      ''.join(text))
    out = result.get('result') or ''.join(text)
    u = result.get('usage') or {}
    _last.info = {'stop': result.get('stop_reason') or result.get('subtype'),
                  'out_tokens': u.get('output_tokens'), 'chars': len(out)}
    # 한도에 걸리면 Claude Code가 '한도 도달' 문구를 정상 답변처럼 돌려줄 때가 있음 → 한도로 처리
    if looks_like_limit(out) or (rejected and len(out) < 800):
        raise LimitError('사용량 한도에 걸렸습니다', limit.get('resetsAt') or parse_reset_time(out),
                         ''.join(text))
    if result.get('is_error') or result.get('subtype') != 'success' or not out.strip():
        hint = ''
        low = out.lower()
        if rejected or ('limit' in low and ('usage' in low or 'reset' in low or 'hit' in low)):
            raise LimitError('사용량 한도에 걸렸습니다', limit.get('resetsAt') or parse_reset_time(out),
                             ''.join(text))
        if 'login' in low or 'auth' in low:
            hint = ' → 로그인이 필요합니다'
        elif 'limit' in low:
            hint = ' → 사용량 한도에 걸렸습니다. 나중에 다시 시도하세요'
        raise AIError(f'Claude Code 오류: {out[:200] or result.get("subtype")}{hint}',
                      ''.join(text))
    return out


def generate(project, case_text, stop_flag=None, account=None, progress=None, single=None,
             extra=''):
    """프로젝트 지침 + 사건자료 → 원고 원문(`# 1` ~ `# N`).

    claude.ai 프로젝트와 같은 구조로 보낸다:
      시스템 프롬프트 = 지침 + 프로젝트 소스 파일 (Claude Code 기본 프롬프트는 쓰지 않음)
      사용자 메시지   = 사건자료만 (프로젝트 채팅창에 붙여넣던 그대로)"""
    system = project.build_system_prompt(single=single)
    s = project.settings
    opts = dict(model=(s.get('모델') or '').strip() or None,
                effort='medium',   # 항상 기본 모드 (품질 유지 + 사용량 절약, 실측 기준)
                web_search=bool(s.get('웹검색')), account=account, progress=progress)
    fd, sys_path = tempfile.mkstemp(prefix='onenote_guide_', suffix='.md')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(system)
        try:
            from projects import ref_excerpts   # 함수 안 import: 순환 import 방지
            ref = ref_excerpts(project, case_text)
            msg = case_text.strip() + (('\n\n' + extra.strip()) if extra else '') + \
                (('\n\n<참고자료_발췌>\n' + ref + '\n</참고자료_발췌>') if ref else '')
            text = call_claude_cli(msg, stop_flag=stop_flag, system_file=sys_path, **opts)
        except AIError as e:
            # 아주 오래된 Claude Code라 옵션을 모르면 예전 방식(지침을 메시지에 같이)으로 재시도
            if 'unknown option' not in str(e).lower():
                raise
            prompt = ('<지침>\n' + system + '\n</지침>\n\n'
                      '아래 사건자료로 위 지침에 따라 원고를 작성하라.\n\n'
                      '<사건자료>\n' + case_text.strip() + '\n</사건자료>')
            text = call_claude_cli(prompt, stop_flag=stop_flag, **opts)
    finally:
        try:
            os.remove(sys_path)
        except OSError:
            pass
    # 혹시 원고 앞에 설명이 붙으면 첫 '# 1' 앞부분은 버린다
    m = re.search(r'(?m)^#[ \t]+1[ \t]*$', text)
    return text[m.start():] if m else text


def clean_token(raw):
    """복사해 온 토큰 정리 (공백·줄바꿈 제거). 형식이 아니면 ''"""
    t = re.sub(r'\s+', '', raw or '')
    m = re.search(r'sk-ant-oat\d*-[A-Za-z0-9_\-]+', t)
    return m.group() if m else ''


def verify_account(account):
    """아주 짧은 요청으로 실제로 글을 쓸 수 있는지 확인 (사용량 거의 안 씀)"""
    fd, path = tempfile.mkstemp(suffix='.md')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('한 단어로만 답하라.')
    try:
        call_claude_cli('확인', timeout=120, system_file=path, effort='low', account=account)
        return True, '연결 확인됨'
    except LimitError:
        return True, '연결됨 (지금은 한도 도달)'
    except Exception as e:
        return False, str(e)[:120]
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def open_token_setup(account):
    """장기 토큰 발급 창 (claude setup-token). 브라우저에서 그 계정으로 로그인하면 토큰이 화면에 나온다."""
    import sys
    if not sys.platform.startswith('win'):
        raise AIError('Windows에서만 지원합니다.')
    exe = find_claude_cli()
    if not exe:
        raise AIError('Claude Code가 설치되어 있지 않습니다. 먼저 설정 → [Claude Code 설치하기]를 누르세요.')
    d = account_dir(account)
    os.makedirs(d, exist_ok=True)
    script = (
        "$env:CLAUDE_CONFIG_DIR = '" + d.replace("'", "''") + "'; "
        "Remove-Item Env:CLAUDE_CODE_OAUTH_TOKEN -ErrorAction SilentlyContinue; "
        f"Write-Host '[계정 {account}] 브라우저가 열리면 계정 {account}로 로그인하고 승인하세요.' -ForegroundColor Green; "
        "Write-Host '브라우저가 다른 계정으로 로그인돼 있으면, 아래에 나오는 주소를 복사해 시크릿 창에 붙여넣으세요.' -ForegroundColor Yellow; "
        "Write-Host '끝나면 sk-ant-oat 로 시작하는 토큰이 나옵니다. 그 토큰을 드래그해 복사(Ctrl+C) → 매크로에 붙여넣기' -ForegroundColor Green; "
        "Write-Host ''; "
        "& '" + exe.replace("'", "''") + "' setup-token")
    subprocess.Popen(['powershell', '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', script],
                     creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0))


def open_login(account):
    """해당 계정으로 Claude Code 로그인 창을 띄운다."""
    import sys
    if not sys.platform.startswith('win'):
        raise AIError('Windows에서만 지원합니다.')
    exe = find_claude_cli()
    if not exe:
        raise AIError('Claude Code가 설치되어 있지 않습니다. 먼저 [Claude Code 설치하기]를 누르세요.')
    pre = ''
    if int(account) == 2:
        os.makedirs(ACCOUNT2_DIR, exist_ok=True)
        pre = "$env:CLAUDE_CONFIG_DIR = '" + ACCOUNT2_DIR.replace("'", "''") + "'; "
    script = (pre +
              f"Write-Host '계정 {account} 로그인: 브라우저가 열리면 계정 {account}로 로그인하세요.' -ForegroundColor Green; "
              "Write-Host '이미 로그인된 상태면 /login 을 입력해 계정을 바꿀 수 있습니다. 끝나면 창을 닫으세요.' -ForegroundColor Green; "
              "& '" + exe.replace("'", "''") + "'")
    subprocess.Popen(['powershell', '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', script],
                     creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0))


def open_installer():
    """Claude Code 설치 + 로그인 창을 띄운다 (Windows PowerShell).
    설치가 끝나면 같은 창에서 claude 가 실행되어 브라우저 로그인 화면이 열린다."""
    import sys
    if not sys.platform.startswith('win'):
        raise AIError('Windows에서만 자동 설치를 지원합니다.')
    script = (
        "Write-Host 'Claude Code 설치 중... (1~2분)' -ForegroundColor Cyan; "
        "irm https://claude.ai/install.ps1 | iex; "
        "$exe = Join-Path $env:USERPROFILE '.local\\bin\\claude.exe'; "
        "if (-not (Test-Path $exe)) { $exe = 'claude' }; "
        "Write-Host ''; "
        "Write-Host '설치 완료! 이어서 로그인합니다. 브라우저가 열리면 Claude 계정으로 로그인하세요.' -ForegroundColor Green; "
        "Write-Host '로그인 후 이 창은 닫아도 됩니다. 매크로에서 [Claude 연결 테스트]를 눌러 확인하세요.' -ForegroundColor Green; "
        "& $exe"
    )
    subprocess.Popen(['powershell', '-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', script],
                     creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0))


def label():
    model = (CONFIG.get('claude_model') or '').strip()
    return f'Claude Code ({model})' if model else 'Claude Code'


def rewrite_one(project, case_text, num, old_article, other_titles, problems=None,
                stop_flag=None, account=None, progress=None):
    """원고 1편만 다시 쓰기. 같은 사건의 다른 원고 제목을 알려줘서 겹치지 않게 한다.
    10편을 통째로 다시 쓰는 것보다 사용량이 약 1/10."""
    own = project.own_format
    lab = f'글{num}' if own else f'# {num}'
    if own:
        from projects import own_title
        old_title = own_title(old_article)
    else:
        old_title = (old_article or '').strip().split('\n')[0]
    extra = [f'[다시 쓰기 요청] 위 지시로 이미 원고 {project.settings.get("편수", 10)}편을 썼다. '
             f'그중 {lab} 원고 1편만 새로 써라. 출력은 `{lab}` 줄로 시작하는 원고 1편뿐이다.',
             f'- 기존 {lab} 제목: {old_title}']
    if not own:
        extra.append('- 제목 접두어 종류(전문변호사/변호사)와 원고 유형은 기존 # {0}과 같게 유지하고, '
                     '내용·구성·표현은 새로 쓴다.'.format(num))
    else:
        extra.append(f'- 주제·키워드는 기존 {lab}과 같게 유지하고, 내용·구성·표현은 새로 쓴다.')
    if problems:
        extra.append('- 기존 원고의 문제(반드시 고칠 것): ' + ' / '.join(problems))
    if other_titles:
        extra.append('- 다른 원고 제목(겹치지 않게): ' + ' | '.join(other_titles))
    text = generate(project, case_text, stop_flag=stop_flag, account=account,
                    progress=progress, single=num, extra='\n'.join(extra))
    if own:
        from projects import OWN_LABEL_RE   # 함수 안 import: 순환 import 방지
        m = re.search(OWN_LABEL_RE, text)
        body = text[m.end():] if m else text
        return f'글{num}\n' + body.strip() + '\n'
    m = re.search(r'(?m)^#[ \t]+\d+[ \t]*$', text)
    body = text[m.end():] if m else text
    return f'# {num}\n' + body.strip() + '\n'


def extract_rules(project, account=1):
    """지침을 읽고 기계적으로 검사할 수 있는 규칙만 뽑는다 (지침 바꿀 때 1번, 사용량 적게)"""
    guide = project.build_system_prompt()
    fd, path = tempfile.mkstemp(suffix='.md')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(
            '너는 원고 작성 지침에서 "프로그램이 글자 그대로 검사할 수 있는 규칙"만 뽑아 JSON으로 출력한다.\n'
            '출력은 JSON 객체 하나뿐이다. 설명·코드블록 표시 금지.\n'
            '{"원고당_정확히1회": [..], "금지문구": [..], "제목_최대글자": 숫자, "본문_최소글자": 숫자}\n'
            '- 원고당_정확히1회: 원고 1편에 정확히 1번 나와야 한다고 지침이 명시한 고정 문자열. '
            '{CASE_CRIME} 같은 변수가 들어간 문구는 변수 앞의 고정 부분만 (예: "법률사무소 니케의").\n'
            '- 금지문구: 원고에 나오면 안 된다고 지침이 명시한 고정 문자열 (광고 금지어, 내부 라벨, 금지 표식 등). '
            '평범한 단어라 정상 문장에도 자주 나올 것은 빼라. 최대 25개.\n'
            '- 제목_최대글자: 제목 글자 수 상한 (끝의 결과 괄호를 빼고 센다는 기준이 있으면 그 숫자). 없으면 0.\n'
            '- 본문_최소글자: 본문 최소 글자 수. 없으면 0.\n'
            '- 지침에 명시되지 않은 규칙은 만들지 마라.')
    try:
        out = call_claude_cli('<지침>\n' + guide + '\n</지침>', timeout=600, system_file=path,
                              effort='low', account=account)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    m = re.search(r'\{[\s\S]*\}', out)
    if not m:
        raise AIError('규칙을 읽지 못했습니다')
    data = json.loads(m.group())
    clean = lambda xs: [str(x).strip() for x in (xs or []) if str(x).strip()][:30]
    num = lambda v: max(0, int(v)) if str(v).strip().isdigit() else 0
    return {'원고당_정확히1회': clean(data.get('원고당_정확히1회')),
            '금지문구': clean(data.get('금지문구')),
            '제목_최대글자': num(data.get('제목_최대글자', 0)),
            '본문_최소글자': num(data.get('본문_최소글자', 0))}


def write_missing(project, case_text, missing, existing_titles, stop_flag=None, account=None,
                  progress=None):
    """원고가 일부만 왔을 때(예: 7편) 빠진 번호만 이어서 쓴다. 10편을 다시 쓰는 것보다 훨씬 적게 듦."""
    nums = ', '.join(missing)
    extra = (f'[이어 쓰기 요청] 위 사건으로 원고를 쓰다가 중간에 끊겼다. 빠진 {nums}번 원고만 써라. '
             f'출력은 해당 번호 줄(`# 숫자`)로 시작하는 원고들뿐이다.\n'
             '- 이미 쓴 원고와 제목·구성·질문 각도가 겹치지 않게 한다. 제목 접두어 5:5 등 전체 배분이 맞도록 고른다.\n'
             '- 이미 쓴 원고 제목: ' + ' | '.join(existing_titles))
    return generate(project, case_text, stop_flag=stop_flag, account=account, progress=progress,
                    single=nums, extra=extra)
