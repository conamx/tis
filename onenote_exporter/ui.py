# ui.py
import tkinter as tk
from tkinter import scrolledtext, messagebox, filedialog, ttk
import os
import queue
import json
import re
import threading
import time
from datetime import datetime, timedelta
from parser import ArticleParser
import onenote_com
from onenote_com import OneNoteManager, SectionInfo
import app_config
from app_config import CONFIG
import projects as proj
import generator
import excel_source
import image_wash

FOOTER_PRESETS = [
    ('오토트러스트', [
        ('(오토트러스트 사진 1)', True),
        ('(오토트러스트 사진 2)', True),
        ('(오토트러스트 사진 3)', True),
        ('https://m.site.naver.com/1hhgJ', False),
        ('(오토트러스트 사진 4)', True),
        ('tel:042-623-5800', False),
    ]),
    ('대덕블로그', [
        ('지도', True),
        ('대덕자동차직업전문학교', False),
        ('http://www.dcaredu.com/', False),
    ]),
    ('진잠골프', [
        ('지도', True),
        ('진잠실내골프연습장', False),
        ('(12번 사진 삽입)', True),
        ('tel:0425439991', False),
    ]),
    ('니케임대차', [
        ('니케 임대차소송센터', True),
        ('https://lknike.com/rent/', False),
        ('전화연결 바로하기', True),
        ('tel:1544-5943', False),
    ]),
    ('니케부동산', [
        ('전화연결 바로가기', True),
        ('tel:02-6953-6936', False),
    ]),
    ('니케성범죄', [
        ('법률사무소니케 메인홈페이지 (성범죄, 학폭)', True),
        ('https://m.site.naver.com/1OUY4', False),
        ('전화연결 바로가기', True),
        ('tel: 1644-5468', False),
    ]),
    ('성지성범죄', [
        ('성지파트너스 홈페이지', True),
        ('https://szpcrime.com/', False),
        ('형사전화연결 바로가기 ', True),
        ('tel:1551-7501', False),
        ('성공사례 확인하러 가기', True),
        ('https://blog.naver.com/sjpcrime', False),
    ]),
    ('오엔블로그', [
        ('전화연결 바로가기', True),
        ('tel:1660-2241', False),
        ('카카오톡 바로가기', True),
        ('https://pf.kakao.com/_vxjeRG', False),
        ('법률사무소오엔 홈페이지', True),
        ('https://onlaw.co.kr/onlaw/counsel/index.html', False),
    ]),
]

C = {
    'bg':      '#f4f5f7',
    'white':   '#ffffff',
    'header':  '#1e293b',
    'accent':  '#2563eb',
    'green':   '#16a34a',
    'red':     '#dc2626',
    'orange':  '#ea580c',
    'gray':    '#64748b',
    'light':   '#e2e8f0',
    'text':    '#0f172a',
    'subtext': '#475569',
    'log_bg':  '#1e293b',
    'log_fg':  '#94a3b8',
    'log_ok':  '#4ade80',
    'log_err': '#f87171',
    'log_inf': '#7dd3fc',
}
F = '맑은 고딕'


# 접두어·키워드에 쓸 수 있는 자리표시 → 글마다 자동으로 채워짐
#   {사건번호} {범죄명} {결과1} {결과2} {시트} {날짜}(예: 11/24) {키워드}(주제 목록·짧은 입력)
_CASE_NO_RE = re.compile(r'\d{2,4}\s*[가-힣]{1,4}\s*\d{1,7}(?:호)?')


PREFIX_MAX = 60


def clean_field(v, limit):
    """접두어·키워드: 여러 줄이거나 너무 길면 잘못 들어간 값(원고 붙여넣기 등)으로 보고 비움"""
    v = (v or '').strip()
    return '' if ('\n' in v or '\r' in v or len(v) > limit) else v


def clean_keyword(v):
    """키워드: 여러 줄 그대로 (빈 줄만 뺌) — 페이지 맨 위에 한 줄씩 들어감"""
    return '\n'.join(l.strip() for l in (v or '').splitlines() if l.strip())


def case_meta(case=None, text=''):
    """엑셀 사례(또는 직접 입력한 사건자료)에서 자리표시 값을 만든다."""
    if case is not None:
        return {'사건번호': case.case_id.split('\n')[0].strip(), '범죄명': case.crime.split('\n')[0],
                '결과1': case.result1.replace('\n', ' '), '결과2': case.result2.replace('\n', ' '),
                '시트': case.sheet}
    m = _CASE_NO_RE.search(text or '')
    k = re.search(r'(?:키워드|주제군):[ \t]*([^\n(]+)', text or '')   # 주제 목록·짧은 입력의 키워드 → {키워드}
    return {'사건번호': m.group().replace(' ', '') if m else '', '키워드': proj.keyword_tag(k.group(1).strip()) if k else ''}


def fill_template(tpl, meta=None):
    """'사건번호 : {사건번호}' → '사건번호 : 2021형제55'. 값이 없는 자리표시가 있으면 빈 문자열."""
    if not tpl or '{' not in tpl:
        return tpl or ''
    now = datetime.now()
    vals = dict(meta or {})
    vals.setdefault('날짜', f'{now.month}/{now.day}')
    missing = False

    def sub(m):
        nonlocal missing
        v = (vals.get(m.group(1)) or '').strip()
        if not v:
            missing = True
        return v
    out = re.sub(r'\{([^{}]+)\}', sub, tpl)
    return '' if missing else out


def _write_log_file(msg, level='inf'):
    """logs/날짜.log 에 한 줄씩 남김 (밤새 돌린 결과를 아침에 확인)"""
    try:
        os.makedirs(app_config.LOG_DIR, exist_ok=True)
        now = datetime.now()
        mark = {'err': '[오류]', 'warn': '[경고]', 'ok': '[완료]'}.get(level, '')
        with open(os.path.join(app_config.LOG_DIR, now.strftime('%Y-%m-%d') + '.log'), 'a', encoding='utf-8') as f:
            f.write(f'{now:%H:%M:%S} {mark} {msg}\n')
    except Exception:
        pass


LIMIT_MAX_WAIT_H = 8 * 24   # 한도가 풀릴 때까지 최대 기다리는 시간 (7일 한도도 기다렸다가 이어서)
CONTINUE_SEC = 60   # 계속 돌리기: 한 묶음 끝나고 다음 묶음 시작까지
LIMIT_GRACE = 60   # 한도 초기화 시각 + 1분 뒤에 다시 시작
RETRY_DELAYS = (60, 300, 900)   # 한도가 아닌 실패(네트워크·서버 혼잡·시간 초과): 1분 → 5분 → 15분 뒤 다시
SCHEDULE_RETRY_SEC = 300        # 예약 시작 실패 시 다시 시도 간격
STUCK_SEC = 180          # 진행 줄이 이만큼 안 바뀌면 멈춘 것으로 보고 원인 기록을 남김
AUTO_RETRY_SEC = 1200           # 작업이 실패를 남기고 끝나면 이만큼 뒤 실패한 것만 자동으로 다시
AUTO_RETRY_ROUNDS = 2


def _keep_awake(on):
    """Windows: 작업·예약 중 PC가 절전 모드로 들어가지 않게 한다."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


def _acc_name(n):
    return 'ChatGPT' if str(n) == '3' else f'계정{n}'


def _btn(p, text, cmd, bg, fg='white', fs=10, px=16, py=8, **kw):
    b = tk.Button(p, text=text, command=cmd, bg=bg, fg=fg,
                  font=(F, fs, 'bold'), padx=px, pady=py,
                  relief=tk.FLAT, bd=0, cursor='hand2',
                  activebackground=bg, activeforeground=fg, **kw)
    return b


class OneNoteExporterGUI:
    def __init__(self, root):
        self.root = root
        self._uiq = queue.Queue()
        self.root.after(100, self._pump_ui)
        self.lawgood_auto_var = tk.BooleanVar(value=CONFIG.get('lawgood_auto', True))
        self._clip_seq = None
        if os.name == 'nt':
            self.root.after(1000, self._lawgood_watch)
        self.root.title('OneNote 글 내보내기  ·  v3.3')
        self.root.geometry('860x760')
        self.root.minsize(640, 500)
        self.root.configure(bg=C['bg'])
        self.root.resizable(True, True)
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)

        self.articles     = []
        self.check_vars   = []  
        self.footer_var   = tk.BooleanVar(value=False) 
        self.footer_preset_vars = []  
        self._loading_job  = None  
        self.onenote      = OneNoteManager()
        self.is_connected = False
        self._section_map = {}

        app_config.load_config()
        app_config.ensure_projects_dir()
        self.ai_win       = None
        self._acc_login   = {}
        self._pending_section = None
        self._loaded_project  = None
        self.schedule     = None    # 예약 실행 정보
        self.continuous   = None    # 계속 돌리기: 한 번에 가져올 안 쓴 사례 수 (끄면 None)
        self.failed_jobs  = []      # 마지막 작업에서 실패했거나 남은 사례
        self._auto_round  = 0       # 실패한 것 자동 다시 시도 횟수
        self._auto_retry_job = None
        self.projects     = []
        self.cases        = {}
        self.case_rows    = {}
        self.gen_stop     = threading.Event()
        self.gen_soft     = threading.Event()   # [중지] '지금 것까지만': 새 사례를 안 잡음
        self.generating   = False

        self._build()
        self._guard_field(self.prefix_var, '접두어', PREFIX_MAX)
        self.keyword_var.trace_add('write', lambda *_: '\n' in self.keyword_var.get() and self._set_status(
            f'키워드 {len(clean_keyword(self.keyword_var.get()).splitlines())}줄 — 페이지 맨 위에 한 줄씩 들어갑니다', C['green']))
        self._shortcuts()
        self.root.after(600, self._auto_connect)

    # ── 빌드 ──────────────────────────────────────────────────

    def _build(self):
        # 헤더
        hdr = tk.Frame(self.root, bg=C['header'])
        hdr.pack(fill=tk.X)

        tk.Label(hdr, text='📝', font=('Segoe UI Emoji', 13),
                 bg=C['header'], fg='white').pack(side=tk.LEFT, padx=(16,4), pady=0)
        tk.Label(hdr, text='OneNote 글 내보내기',
                 font=(F, 14, 'bold'), bg=C['header'], fg='white'
                 ).pack(side=tk.LEFT, padx=20, pady=12)

        self.conn_dot = tk.Label(hdr, text='● 연결 대기',
                                  font=(F, 9), bg=C['header'], fg='#f59e0b')
        self.conn_dot.pack(side=tk.RIGHT, padx=16)
        tk.Button(hdr, text='설정', command=self._open_settings, font=(F, 9),
                  bg=C['header'], fg='#cbd5e1', activebackground=C['header'],
                  activeforeground='white', relief=tk.FLAT, bd=0, cursor='hand2'
                  ).pack(side=tk.RIGHT, padx=(0, 4))


        cfg = tk.Frame(self.root, bg=C['white'],
                       highlightbackground=C['light'], highlightthickness=1)
        cfg.pack(fill=tk.X, padx=12, pady=(8, 0))

        tk.Label(cfg, text='섹션', font=(F, 9, 'bold'),
                 bg=C['white'], fg=C['subtext']).grid(row=0, column=0, padx=(12,4), pady=6, sticky='w')
        self.section_var = tk.StringVar(value='(자동)')
        self.section_var.trace_add('write', lambda *_: self._refresh_section_pickers())
        self._sec_pickers = []
        self._section_picker(cfg).grid(row=0, column=1, padx=(0,3), pady=6)

        tk.Frame(cfg, bg=C['light'], width=1).grid(row=0, column=2, sticky='ns', pady=4)

        tk.Checkbutton(cfg, text='하단 구분선', variable=self.footer_var,
                      font=(F, 9), bg=C['white'], fg=C['subtext'],
                      activebackground=C['white'], selectcolor=C['white']
                      ).grid(row=0, column=3, padx=(10,6), pady=6)
        tk.Label(cfg, text='접두어', font=(F, 9, 'bold'),
                 bg=C['white'], fg=C['subtext']).grid(row=0, column=4, padx=(4,4), pady=6)
        self.prefix_var = tk.StringVar()
        tk.Entry(cfg, textvariable=self.prefix_var, font=(F, 9),
                 width=18, relief=tk.FLAT, bg=C['bg'], insertbackground=C['text']
                 ).grid(row=0, column=5, padx=(0,3), pady=6, ipady=4)

        cfg.columnconfigure(7, weight=1)
        self.export_btn = _btn(cfg, 'OneNote로 내보내기', self._export,
             bg=C['red'], fs=10, px=16, py=6)
        self.export_btn.grid(row=0, column=8, padx=(4,12), pady=6)

        tk.Frame(cfg, bg=C['light'], height=1).grid(
            row=1, column=0, columnspan=9, sticky='ew', padx=8, pady=(0,4))
        tk.Label(cfg, text='키워드', font=(F, 9, 'bold'),
                 bg=C['white'], fg=C['subtext']).grid(row=2, column=0, padx=(12,4), pady=(0,8), sticky='w')
        self.keyword_var = tk.StringVar()
        tk.Entry(cfg, textvariable=self.keyword_var, font=(F, 9),
                 width=22, relief=tk.FLAT, bg=C['bg'], insertbackground=C['text']
                 ).grid(row=2, column=1, padx=(0,3), pady=(0,8), ipady=4, sticky='w')
        tk.Label(cfg, text='이미지 폴더', font=(F, 9, 'bold'),
                 bg=C['white'], fg=C['subtext']).grid(row=2, column=3, padx=(10,4), pady=(0,8), sticky='e')
        self.image_dir_var = tk.StringVar(value=CONFIG.get('image_dir', ''))
        tk.Entry(cfg, textvariable=self.image_dir_var, font=(F, 9), width=22, relief=tk.FLAT,
                 bg=C['bg'], insertbackground=C['text']
                 ).grid(row=2, column=4, columnspan=2, padx=(0,3), pady=(0,8), ipady=4, sticky='w')
        tk.Button(cfg, text='선택', command=self._pick_img_dir, font=(F, 8), relief=tk.FLAT,
                  bg=C['light'], fg=C['text'], cursor='hand2').grid(row=2, column=6, pady=(0,8), sticky='w')
        tk.Checkbutton(cfg, text='OneNote 복사 → 로앤굿 서식', variable=self.lawgood_auto_var,
                       command=lambda: (CONFIG.__setitem__('lawgood_auto', bool(self.lawgood_auto_var.get())),
                                        app_config.save_config()),
                       font=(F, 9), bg=C['white'], activebackground=C['white'], selectcolor=C['white']
                       ).grid(row=2, column=7, pady=(0, 8), padx=(10, 0), sticky='w')
        def _save_img_dir(*_):
            CONFIG['image_dir'] = self.image_dir_var.get().strip(); app_config.save_config()
        self.image_dir_var.trace_add('write', _save_img_dir)


        inp = tk.Frame(self.root, bg=C['white'],
                       highlightbackground=C['light'], highlightthickness=1)
        inp.pack(fill=tk.X, padx=12, pady=(8, 0))

        inp_top = tk.Frame(inp, bg=C['bg'])
        inp_top.pack(fill=tk.X, padx=1, pady=1)
        tk.Label(inp_top, text='Claude 응답 붙여넣기',
                 font=(F, 9, 'bold'), bg=C['bg'], fg=C['subtext']
                 ).pack(side=tk.LEFT, padx=12, pady=6)

        self.input_txt = scrolledtext.ScrolledText(
            inp, font=(F, 9), wrap=tk.WORD, bg=C['white'], fg=C['subtext'],
            relief=tk.FLAT, padx=12, pady=8, height=4,
            highlightthickness=0)
        self.input_txt.pack(fill=tk.X, padx=1, pady=(0,1))
        self._ph = "여기에 Claude 응답을 붙여넣으세요...\n\n예시:\n# 글 201\n**Focus Keyword:** 강제추행"
        self.input_txt.insert('1.0', self._ph)
        self.input_txt.bind('<FocusIn>',  self._ph_in)
        self.input_txt.bind('<FocusOut>', self._ph_out)

        inp_bot = tk.Frame(inp, bg=C['bg'])
        inp_bot.pack(fill=tk.X, padx=1, pady=1)
        self.status_lbl = tk.Label(inp_bot, text='응답을 붙여넣고 파싱하세요',
                                    font=(F, 9), bg=C['bg'], fg=C['subtext'])
        self.status_lbl.pack(side=tk.LEFT, padx=12, pady=6)
        _btn(inp_bot, '🔍  파싱  (F5)', self._parse,
             bg=C['green'], fs=10, px=24, py=7
             ).pack(side=tk.RIGHT, padx=8, pady=6)
        _btn(inp_bot, '✨  AI 원고 생성', self._open_ai_window,
             bg=C['accent'], fs=10, px=18, py=7
             ).pack(side=tk.RIGHT, padx=0, pady=6)

        lst = tk.Frame(self.root, bg=C['white'],
                       highlightbackground=C['light'], highlightthickness=1)
        lst.pack(fill=tk.BOTH, expand=True, padx=12, pady=(8,0))

        lst_hdr = tk.Frame(lst, bg=C['bg'])
        lst_hdr.pack(fill=tk.X, padx=1)
        tk.Label(lst_hdr, text='글 목록', font=(F, 10, 'bold'),
                 bg=C['bg'], fg=C['text']).pack(side=tk.LEFT, padx=12, pady=5)
        self.count_lbl = tk.Label(lst_hdr, text='0개',
                                   font=(F, 9), bg=C['bg'], fg=C['subtext'])
        self.count_lbl.pack(side=tk.LEFT, padx=4, pady=4)

        lw = tk.Frame(lst, bg=C['white'])
        lw.pack(fill=tk.BOTH, expand=True, padx=1, pady=0)
        sb = tk.Scrollbar(lw)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.check_canvas = tk.Canvas(lw, bg=C['white'],
                                       yscrollcommand=sb.set,
                                       highlightthickness=0)
        self.check_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.check_canvas.yview)
        self.check_frame = tk.Frame(self.check_canvas, bg=C['white'])
        self.check_canvas_window = self.check_canvas.create_window(
            (0, 0), window=self.check_frame, anchor='nw')
        self.check_frame.bind('<Configure>', self._on_check_frame_configure)
        self.check_canvas.bind('<Configure>', self._on_canvas_configure)

        self.check_canvas.bind('<MouseWheel>',
            lambda e: self.check_canvas.yview_scroll(-1*(e.delta//120), 'units'))

        lst_bot = tk.Frame(lst, bg=C['bg'])
        lst_bot.pack(fill=tk.X, padx=1, pady=1)
        for t, cmd in [('✓ 전체', self._sel_all),
                        ('✗ 해제',  self._desel),
                        ('🗑 삭제',  self._delete),
                        ('🔗 링크 기록', self._link_dialog),
                        ('✏ 제목 일괄 변경', self._title_bulk_main)]:
            tk.Button(lst_bot, text=t, command=cmd,
                      font=(F, 9), bg=C['light'], fg=C['text'],
                      relief=tk.FLAT, padx=12, pady=5, cursor='hand2'
                      ).pack(side=tk.LEFT, padx=(8,0), pady=6)

 
        footer_frame = tk.Frame(self.root, bg=C['white'],
                                highlightbackground=C['light'], highlightthickness=1)
        footer_frame.pack(fill=tk.X, padx=12, pady=(4, 0))

        self.footer_preset_vars = []
        boxes = []
        for name, _ in FOOTER_PRESETS:
            var = tk.BooleanVar(value=False)
            self.footer_preset_vars.append(var)
            boxes.append(tk.Checkbutton(footer_frame, text=name, variable=var,
                                        font=(F, 9), bg=C['white'], fg=C['text'],
                                        activebackground=C['white'], selectcolor=C['white']))

        def _reflow(e=None):
            # 창 너비에 들어가는 만큼 한 줄에 놓고, 넘치면 다음 줄로
            width = max(footer_frame.winfo_width(), 200) - 24
            x = row = col = 0
            for b in boxes:
                w = b.winfo_reqwidth() + 4
                if x and x + w > width:
                    row += 1; col = 0; x = 0
                b.grid(row=row, column=col, sticky='w', padx=(12 if col == 0 else 0, 4), pady=3)
                col += 1; x += w
        footer_frame.bind('<Configure>', _reflow)
        footer_frame.after(50, _reflow)



        pb_area = tk.Frame(self.root, bg=C['bg'])
        pb_area.pack(fill=tk.X, padx=12, pady=(4, 2))
        self.prog_status = tk.Label(pb_area, text='', font=(F, 8),
                                     bg=C['bg'], fg=C['gray'])
        self.prog_status.pack(side=tk.RIGHT)
        pb_wrap = tk.Frame(pb_area, bg=C['light'], height=6)
        pb_wrap.pack(fill=tk.X, side=tk.LEFT, expand=True, pady=6)
        pb_wrap.pack_propagate(False)
        self.pb_fill = tk.Frame(pb_wrap, bg=C['accent'], height=6)
        self.pb_fill.place(x=0, y=0, relwidth=0.0, height=6)

  
        self.log_txt = scrolledtext.ScrolledText(
            self.root, font=('Consolas', 8), bg=C['log_bg'], fg=C['log_fg'],
            relief=tk.FLAT, padx=8, pady=4, state=tk.DISABLED, height=1)

        bot = tk.Frame(self.root, bg=C['bg'], height=28)
        bot.pack(fill=tk.X, padx=12, pady=(0, 6))
        bot.pack_propagate(False)
        self.prog_lbl = tk.Label(bot, text='', font=(F, 9),
                                  bg=C['bg'], fg=C['green'])
        self.prog_lbl.pack(side=tk.LEFT, padx=4)

    def _rebuild_checks(self):
        """체크박스 목록 재생성"""
        for w in self.check_frame.winfo_children():
            w.destroy()
        self.check_vars = []
        for a in self.articles:
            var = tk.BooleanVar(value=True)
            self.check_vars.append(var)
            t = ('🔗 ' if a.get('lawtalk_url') else '') + a['title'][:60] + ('…' if len(a['title']) > 60 else '')
            tk.Checkbutton(
                self.check_frame, text=t,
                variable=var,
                font=(F, 9), bg=C['white'], fg=C['text'],
                activebackground=C['white'],
                selectcolor=C['white'],
                anchor='w', padx=8, pady=2,
            ).pack(fill=tk.X, padx=4, pady=0)
        self.check_frame.update_idletasks()
        self.check_canvas.config(scrollregion=self.check_canvas.bbox('all'))


    def _start_loading(self):
        dots = ['', '.', '..', '...']
        idx = [0]
        def tick():
            self.export_btn.config(text='내보내는 중' + dots[idx[0] % 4])
            idx[0] += 1
            self._loading_job = self.root.after(400, tick)
        tick()

    def _stop_loading(self):
        if self._loading_job:
            self.root.after_cancel(self._loading_job)
            self._loading_job = None
        self.export_btn.config(text='OneNote로 내보내기', state=tk.NORMAL)

    def _on_check_frame_configure(self, _):
        self.check_canvas.config(scrollregion=self.check_canvas.bbox('all'))

    def _on_canvas_configure(self, e):
        self.check_canvas.itemconfig(self.check_canvas_window, width=e.width)


    def _guard_field(self, var, name, limit):
        """한 줄짜리 칸에 원고 같은 긴 글이 붙여넣어지면 첫 줄만 남기고 길이를 자름"""
        good = {'v': clean_field(var.get(), limit)}

        def check(*_):
            v = var.get()
            if '\n' in v or '\r' in v or len(v) > limit:
                var.set(good['v'])        # 붙여넣기 전 값으로 되돌림
                self._set_status(f'{name} 칸에 원고 같은 긴 글이 들어와서 취소했습니다 — 원고는 아래 큰 칸에 붙여넣으세요',
                                 C['orange'])
            else:
                good['v'] = v
        var.trace_add('write', check)

    def _shortcuts(self):
        self.root.bind('<F5>',        lambda e: self._parse())
        self.root.bind('<Control-a>', lambda e: self._sel_all())
        self.root.bind('<Control-A>', lambda e: self._sel_all())


    def _ph_in(self, _):
        if self.input_txt.get('1.0', tk.END).strip() == self._ph.strip():
            self.input_txt.delete('1.0', tk.END)
            self.input_txt.config(fg=C['text'])

    def _ph_out(self, _):
        if not self.input_txt.get('1.0', tk.END).strip():
            self.input_txt.insert('1.0', self._ph)
            self.input_txt.config(fg=C['subtext'])


    def _log(self, msg, level='inf'):
        from datetime import datetime
        ts = datetime.now().strftime('%H:%M:%S')
        self.log_txt.config(state=tk.NORMAL)
        self.log_txt.insert(tk.END, f"[{ts}] {msg}\n", level)
        self.log_txt.see(tk.END)
        self.log_txt.config(state=tk.DISABLED)
        _write_log_file(msg, level)


    def _auto_connect(self):
        self.conn_dot.config(text='● 연결 중...', fg='#f59e0b')
        self.export_btn.config(state=tk.DISABLED)
        import threading
        def _auto():
            ok = self.onenote.connect()
            self._ui(lambda: self._connect_done(ok))
        threading.Thread(target=_auto, daemon=True).start()



    def _connect_done(self, ok):
        self._set_conn(ok)
        if ok:
            self._refresh_sections()
            self.export_btn.config(state=tk.NORMAL)
        else:
            messagebox.showerror('오류', 'OneNote 연결 실패.\nOneNote가 실행 중인지 확인 후 앱을 재시작하세요.')

    def _set_conn(self, ok):
        self.is_connected = ok
        if ok:
            self.conn_dot.config(text='● 연결됨', fg='#4ade80')
            self._log('연결 성공', 'ok')
        else:
            self.conn_dot.config(text='● 연결 실패', fg='#f87171')
            self._log('연결 실패', 'err')


    def _refresh_sections(self):
        if not self.is_connected:
            return
        try:
            secs = self.onenote.get_all_sections()
            self._section_map = {s.display_name(): s for s in secs}
            self.section_var.set('(자동)')
            self._sync_ai_sections()
            self._log(f"섹션 {len(secs)}개 로드", 'ok')
        except Exception as e:
            self._log(f"섹션 오류: {e}", 'err')

    def _section_picker(self, parent):
        """OneNote처럼 노트북(대구분) ▾ + 섹션(소구분) ▾ 두 칸. 메인 창·AI 창이 같은 section_var를 씀"""
        fr = tk.Frame(parent, bg=parent['bg'])
        nb_var, sec_var = tk.StringVar(), tk.StringVar()

        def on_nb():
            nb = nb_var.get()
            if nb == '(자동)':
                self.section_var.set('(자동)'); self._on_section(None); return
            secs = [x.name for x in (getattr(self, '_section_map', {}) or {}).values() if x.notebook == nb]
            sec_dd.set_values(secs)
            cur = self._section_map.get(self.section_var.get())
            if cur is None or cur.notebook != nb:
                sec_var.set('섹션 고르기')     # 노트북만 바꾸면 섹션을 바로 고르게 메뉴를 펼침
                fr.after(50, lambda: sec_dd.nametowidget(sec_dd['menu']).post(
                    sec_dd.winfo_rootx(), sec_dd.winfo_rooty() + sec_dd.winfo_height()))

        def on_sec():
            self.section_var.set(f'{nb_var.get()} > {sec_var.get()}')
            self._on_section(None)
        nb_dd = self._dropdown(fr, width=12, var=nb_var, command=on_nb)
        sec_dd = self._dropdown(fr, width=18, var=sec_var, command=on_sec)
        nb_dd.pack(side=tk.LEFT)
        tk.Label(fr, text='›', font=(F, 11), bg=fr['bg'], fg=C['subtext']).pack(side=tk.LEFT, padx=4)
        sec_dd.pack(side=tk.LEFT)
        self._sec_pickers.append((fr, nb_var, sec_var, nb_dd, sec_dd))
        self._refresh_section_pickers()
        return fr

    def _refresh_section_pickers(self):
        """섹션 목록이 바뀌거나 다른 곳에서 섹션을 바꾸면 두 칸 표시를 맞춤"""
        smap = getattr(self, '_section_map', {}) or {}
        nbs = list(dict.fromkeys(x.notebook for x in smap.values()))
        cur = smap.get(self.section_var.get())
        for item in list(getattr(self, '_sec_pickers', [])):
            fr, nb_var, sec_var, nb_dd, sec_dd = item
            if not fr.winfo_exists():
                self._sec_pickers.remove(item); continue
            nb_dd.set_values(['(자동)'] + nbs)
            if cur:
                nb_var.set(cur.notebook); sec_var.set(cur.name)
                sec_dd.set_values([x.name for x in smap.values() if x.notebook == cur.notebook])
            else:
                nb_var.set('(자동)'); sec_var.set('—'); sec_dd.set_values([])

    def _on_section(self, _):
        val = self.section_var.get()
        if val == '(자동)':
            self.onenote.section_id = ''
        elif val in self._section_map:
            self.onenote.set_section(self._section_map[val].id)
            self._log(f"섹션: {val}", 'ok')

    def _open_file(self):
        path = filedialog.askopenfilename(
            title='파일 열기',
            filetypes=[('글 파일', '*.txt *.md *.html *.htm *.pdf'), ('전체', '*.*')])
        if path:
            self._open_file_path(path)

    def _open_file_path(self, path):
        """--input 옵션 / 파일 열기 공통"""
        try:
            arts = ArticleParser.parse_from_file(path)
            if not arts:
                messagebox.showwarning('경고', '파싱 실패'); return
            self._load(arts)
            self._log(f"파일: {path} ({len(arts)}개)", 'ok')
        except Exception as e:
            messagebox.showerror('오류', f'파일 오류:\n{e}')


    def _parse(self):
        content = self.input_txt.get('1.0', tk.END).strip()
        if not content or content == self._ph.strip():
            messagebox.showwarning('경고', '응답을 먼저 붙여넣으세요.')
            return
        # 최소 내용 있는지만 확인
        if len(content) < 10:
            messagebox.showwarning('경고', '내용이 너무 짧습니다. Claude 응답을 붙여넣으세요.')
            return
        self._set_status('파싱 중…', C['orange'])
        arts = ArticleParser.parse(content)
        if not arts:
            messagebox.showerror('오류', '파싱 실패. 형식을 확인하세요.')
            self._set_status('파싱 실패', C['red'])
            return
        self._load(arts)

    def _load(self, arts):
        self.articles = arts
        self._rebuild_checks()
        self.count_lbl.config(text=f"{len(arts)}개")
        self._set_status(f"✅ {len(arts)}개 로드 완료", C['green'])
        self._log(f"파싱 완료: {len(arts)}개", 'ok')

    def _sel_all(self):
        for v in self.check_vars:
            v.set(True)

    def _desel(self):
        for v in self.check_vars:
            v.set(False)

    def _delete(self):
        sel = [i for i, v in enumerate(self.check_vars) if v.get()]
        if not sel:
            messagebox.showwarning('경고', '삭제할 글을 체크하세요.')
            return
        if not messagebox.askyesno('확인', f"{len(sel)}개 삭제?"):
            return
        self.articles = [a for i, a in enumerate(self.articles) if i not in sel]
        self._rebuild_checks()
        self.count_lbl.config(text=f"{len(self.articles)}개")


    def _export(self):
        if not self.is_connected:
            messagebox.showwarning('경고', 'OneNote 연결 필요')
            return
        sel = [i for i, v in enumerate(self.check_vars) if v.get()]
        if not sel:
            messagebox.showwarning('경고', '내보낼 글을 체크하세요.')
            return
        selected = [self.articles[i] for i in sel]
        prefix   = self.prefix_var.get().strip()
        keyword  = self.keyword_var.get().strip()
        msg = f"💾 {len(selected)}개 글을 내보낼까요?\n섹션: {self.section_var.get()}"
        short = lambda t: t if len(t) <= 40 else t[:40] + '…'
        if prefix:
            msg += f"\n접두어: {short(prefix)}"
        if keyword:
            msg += f"\n키워드(상단삽입): {short(keyword.replace(chr(10), ' / '))}"
        if not messagebox.askyesno('확인', msg):
            return
        self._log(f"내보내기 시작: {len(selected)}개", 'inf')
        self.export_btn.config(state=tk.DISABLED)


        selected_footers = [
            lines
            for var, (_, lines) in zip(self.footer_preset_vars, FOOTER_PRESETS)
            if var.get()
        ]

        threading.Thread(
            target=self._export_thread,
            args=(selected, prefix, selected_footers, keyword),
            daemon=True).start()


    def _reviewer_for_notebook(self, art):
        """같은 원고라도 넣는 노트북에 따라 감수 변호사 이름을 바꿈 (설정 '노트북별_감수': {"이현권": "이현권 변호사"})
        노트북·섹션 이름에 키가 들어 있으면 '작성·감수 변호사:' 뒤를 그 값으로 바꿈. (자동) 섹션이면 그대로."""
        pname = (art.get('gen') or {}).get('project')
        sec = (getattr(self, '_section_map', {}) or {}).get(self.section_var.get())
        if not sec:
            return art
        projs = proj.list_projects()
        p = next((x for x in projs if x.name == pname), None)
        rules = (p.settings.get('노트북별_감수') if p else None) or {}
        if not rules:   # 이 프로젝트에 규칙이 없으면(설정 안 바꿈·예전 원고) 다른 프로젝트 규칙을 씀
            for x in projs:
                rules = {**(x.settings.get('노트북별_감수') or {}), **rules}
        rule = next((v for k, v in rules.items() if k and k in sec.display_name()), None)   # 노트북 또는 섹션 이름
        if not rule:
            return art
        j = re.sub(r'(작성·감수 변호사\s*:\s*)[^"\\\n]+', lambda m: m.group(1) + rule,
                   json.dumps(art, ensure_ascii=False))
        return json.loads(j)

    def _export_articles(self, arts, prefix, keyword, footer_presets, add_footer, progress_cb=None):
        """글마다 자리표시({사건번호} 등)를 채워서 OneNote에 넣는다."""
        result = {'success': 0, 'fail': 0, 'failed_nums': []}
        for i, art in enumerate(arts, 1):
            if progress_cb:
                progress_cb(i, len(arts), art)
            meta = art.get('meta') or {}
            if 'real_table' not in art and getattr(self, 'realtable_var', None) is not None:
                art['real_table'] = bool(self.realtable_var.get())
            imgs = image_wash.wash_folder(self.image_dir_var.get().strip())   # 글마다 새로 세탁
            ok = self.onenote.create_page(self._reviewer_for_notebook(art), title_prefix=fill_template(prefix, meta),
                                          footer_presets=footer_presets, images=imgs,
                                          top_keyword=fill_template(keyword, meta))
            if ok:
                art['page_id'] = getattr(self.onenote, 'last_page_id', '')
                result['success'] += 1
            else:
                result['fail'] += 1; result['failed_nums'].append(art.get('number', '?'))
        if add_footer:
            try:
                self.onenote.create_page({'number': '0', 'title': 'ㅡ' * 20, 'focus_keyword': '',
                                          'sub_keywords': '', 'toc': [], 'summary': '',
                                          'sections': [], 'raw_content': ''}, title_prefix='')
            except Exception:
                pass
        return result

    def _export_thread(self, selected, prefix, footer_presets, keyword=''):
        def cb(i, total, art):
            pct = i / total
            self._ui(lambda p=pct: self.pb_fill.place(
                x=0, y=0, relwidth=p, height=5))
            self._ui(lambda: self.prog_status.config(
                text=f"{i}/{total}"))
            self._ui(lambda: self._log(
                f"({i}/{total}) 글 {art['number']}: {art['title'][:30]}"))
        add_footer = self.footer_var.get()
        result = self._export_articles(selected, prefix, keyword, footer_presets,
                                       add_footer, progress_cb=cb)
        self._ui(lambda: self._export_done(result, len(selected)))

    def _export_done(self, result, total):
        self.export_btn.config(state=tk.NORMAL)
        self.prog_lbl.config(text='')
        self.pb_fill.place(x=0, y=0, relwidth=0.0, height=5)
        self.prog_status.config(text='')
        s, f = result['success'], result['fail']
        if f == 0:
            self._set_status(f"✅ {s}개 내보내기 완료", C['green'])
            self._log(f"완료: {s}개", 'ok')
        else:
            failed = ', '.join(result['failed_nums'])
            self._set_status(f"⚠️ {s}/{total} 성공  /  {f}개 실패: {failed}", C['orange'])
            self._log(f"{s}개 성공 / {f}개 실패 ({failed})", 'err')

    def _set_status(self, text, color=None):
        self.status_lbl.config(text=text, fg=color or C['subtext'])

    # ══════════════════════════════════════════════════════════
    # AI 원고 생성 창
    # ══════════════════════════════════════════════════════════

    def _card(self, parent, title=None, side=tk.TOP):
        f = tk.Frame(parent, bg=C['white'], highlightbackground=C['light'], highlightthickness=1)
        f.pack(fill=tk.X, padx=12, pady=(8, 0), side=side)
        if title:
            top = tk.Frame(f, bg=C['bg'])
            top.pack(fill=tk.X, padx=1, pady=1)
            tk.Label(top, text=title, font=(F, 9, 'bold'), bg=C['bg'],
                     fg=C['subtext']).pack(side=tk.LEFT, padx=12, pady=6)
            f._top = top
        return f

    def _small_btn(self, parent, text, cmd):
        return tk.Button(parent, text=text, command=cmd, font=(F, 9), bg=C['light'],
                         fg=C['text'], relief=tk.FLAT, padx=12, pady=4, cursor='hand2')

    def _dropdown(self, parent, width=14, command=None, var=None):
        """ttk 콤보박스 대신 쓰는 깔끔한 드롭다운 (설정창과 같은 납작한 스타일)"""
        var = var or tk.StringVar()
        mb = tk.Menubutton(parent, text='', font=(F, 9), bg=C['bg'], fg=C['text'],
                           activebackground=C['light'], activeforeground=C['text'],
                           relief=tk.FLAT, bd=0, padx=10, pady=5, width=width, anchor='w',
                           cursor='hand2', highlightthickness=0, direction='below')
        menu = tk.Menu(mb, tearoff=0, font=(F, 9), bg=C['white'], fg=C['text'], bd=0,
                       activebackground=C['accent'], activeforeground='white')
        mb['menu'] = menu

        def _show(*_):
            mb.config(text=f'{var.get()}  ▾')
        var.trace_add('write', _show)

        def set_values(values):
            menu.delete(0, tk.END)
            for v in values:
                menu.add_command(label=v, command=lambda v=v: (var.set(v), command and command()))
        mb.var, mb.set_values = var, set_values
        _show()
        return mb

    def _segment(self, parent, var, options, command=None):
        """버튼처럼 생긴 라디오 (선택된 칸만 연한 파랑)"""
        f = tk.Frame(parent, bg=C['light'], padx=1, pady=1)
        for val, text in options:
            tk.Radiobutton(f, text=text, variable=var, value=val, command=command,
                           indicatoron=0, font=(F, 9), bg=C['white'], fg=C['subtext'],
                           selectcolor='#dbeafe', activebackground=C['bg'], relief=tk.FLAT,
                           bd=0, offrelief=tk.FLAT, padx=14, pady=4, cursor='hand2'
                           ).pack(side=tk.LEFT, padx=(0, 1))
        return f

    def _pick_img_dir(self):
        d = filedialog.askdirectory(title='넣을 원본 이미지 폴더 (파일 이름순으로 위→아래)',
                                    parent=self.ai_win if self.ai_win and self.ai_win.winfo_exists() else self.root)
        if d: self.image_dir_var.set(d)

    def _accounts(self):
        """선택한 계정 번호 목록. account_var는 '1,2' 형식 (예전 'both' = 전부)"""
        v = self.account_var.get()
        return [1, 2, 3] if v == 'both' else [int(x) for x in v.split(',') if x in ('1', '2', '3')]

    def _acc_toggles(self, parent):
        """계정 1 / 계정 2 / ChatGPT — 누르는 대로 켜고 끔 (여러 개면 동시에 나눠 돌림)"""
        f = tk.Frame(parent, bg=C['light'], padx=1, pady=1)
        bvs = {n: tk.BooleanVar() for n in (1, 2, 3)}
        def from_var(*_):
            on = self._accounts() or [1]
            for n, bv in bvs.items(): bv.set(n in on)
        def to_var(n):
            on = [k for k, bv in bvs.items() if bv.get()]
            if not on:          # 하나는 남김
                bvs[n].set(True); on = [n]
            self.account_var.set(','.join(map(str, on)))
        for n, text in ((1, '계정 1'), (2, '계정 2'), (3, 'ChatGPT')):
            tk.Checkbutton(f, text=text, variable=bvs[n], command=lambda n=n: to_var(n),
                           indicatoron=0, font=(F, 9), bg=C['white'], fg=C['subtext'],
                           selectcolor='#dbeafe', activebackground=C['bg'], relief=tk.FLAT,
                           bd=0, offrelief=tk.FLAT, padx=14, pady=4, cursor='hand2'
                           ).pack(side=tk.LEFT, padx=(0, 1))
        self.account_var.trace_add('write', from_var)
        from_var()
        return f

    def _open_ai_window(self):
        if self.ai_win and self.ai_win.winfo_exists():
            self.ai_win.deiconify(); self.ai_win.lift(); return
        win = tk.Toplevel(self.root)
        self.ai_win = win
        win.title('AI 원고 생성  ·  v3.3')
        win.geometry('860x880')
        win.minsize(640, 540)
        win.configure(bg=C['bg'])
        win.protocol('WM_DELETE_WINDOW', lambda: (self._save_project_ui(), win.withdraw()))

        # ── 프로젝트 / 입력 / 계정 ──
        card = self._card(win, '프로젝트')
        for t, cmd in [('새로고침', self._refresh_projects), ('새 프로젝트', self._new_project),
                       ('지침 폴더', self._open_project_folder), ('✎ 지침 관리', self._guide_manager)]:
            tk.Button(card._top, text=t, command=cmd, font=(F, 8), bg=C['bg'], fg=C['subtext'],
                      activebackground=C['light'], relief=tk.FLAT, bd=0, padx=8,
                      cursor='hand2').pack(side=tk.RIGHT, padx=(0, 6))
        body = tk.Frame(card, bg=C['white'])
        body.pack(fill=tk.X, padx=12, pady=(6, 10))

        def label(r, text):
            tk.Label(body, text=text, font=(F, 9), bg=C['white'], fg=C['subtext'], width=7,
                     anchor='w').grid(row=r, column=0, sticky='w', pady=3)

        label(0, '프로젝트')
        self.project_dd = self._dropdown(body, width=26, command=self._on_project)
        self.project_var = self.project_dd.var
        self.project_dd.grid(row=0, column=1, sticky='w', pady=3)
        self.project_info = tk.Label(body, text='', font=(F, 8), bg=C['white'], fg='#94a3b8')
        self.project_info.grid(row=0, column=2, sticky='w', padx=10)

        label(1, '입력')
        self.source_var = tk.StringVar(value='excel')
        self._segment(body, self.source_var, [('excel', '엑셀 사례'), ('direct', '직접 입력')],
                      self._on_source).grid(row=1, column=1, sticky='w', pady=3)
        qf = tk.Frame(body, bg=C['white'])
        qf.grid(row=1, column=2, sticky='w', padx=10)
        tk.Label(qf, text='사례당', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        self.count_var = tk.StringVar(value='10')
        tk.Entry(qf, textvariable=self.count_var, width=3, font=(F, 9), relief=tk.FLAT,
                 bg=C['bg'], justify='center').pack(side=tk.LEFT, padx=4, ipady=3)
        tk.Label(qf, text='편', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)

        label(2, '계정')
        acc = CONFIG.get('account') or 1
        self.account_var = tk.StringVar(value=str(acc))
        self._acc_toggles(body).grid(row=2, column=1, sticky='w', pady=3)
        st = tk.Frame(body, bg=C['white'])
        st.grid(row=3, column=1, columnspan=2, sticky='w', pady=(2, 0))
        self.acc_status = {}
        for n in (1, 2, 3):
            tk.Label(st, text='ChatGPT' if n == 3 else f'계정 {n}', font=(F, 8, 'bold'), bg=C['white'],
                     fg=C['subtext']).pack(side=tk.LEFT)
            lb = tk.Label(st, text='● 확인 중', font=(F, 8), bg=C['white'], fg='#94a3b8')
            lb.pack(side=tk.LEFT, padx=(4, 4))
            self.acc_status[n] = lb
            tk.Button(st, text='연결', command=(lambda n=n: self._token_dialog(n)) if n < 3 else self._codex_login,
                      font=(F, 8),
                      bg=C['bg'], fg=C['subtext'], activebackground=C['light'], relief=tk.FLAT,
                      bd=0, padx=6, cursor='hand2').pack(side=tk.LEFT, padx=(0, 14))
        tk.Button(st, text='↻ 다시 확인', command=self._check_accounts, font=(F, 8),
                  bg=C['white'], fg=C['accent'], activebackground=C['white'], relief=tk.FLAT,
                  bd=0, cursor='hand2').pack(side=tk.LEFT)

        # ── OneNote (메인 화면과 같은 값 공유) ──
        oc = self._card(win, 'OneNote')
        self.auto_export_var = tk.BooleanVar(value=CONFIG.get('auto_export', True))
        tk.Checkbutton(oc._top, text='생성 후 바로 내보내기', variable=self.auto_export_var,
                       font=(F, 8), bg=C['bg'], fg=C['subtext'], activebackground=C['bg'],
                       selectcolor=C['white']).pack(side=tk.RIGHT, padx=8)
        ob = tk.Frame(oc, bg=C['white'])
        ob.pack(fill=tk.X, padx=12, pady=(6, 10))
        tk.Label(ob, text='섹션', font=(F, 9), bg=C['white'], fg=C['subtext'], width=7,
                 anchor='w').grid(row=0, column=0, sticky='w', pady=3)
        self._section_picker(ob).grid(row=0, column=1, columnspan=3, sticky='w', pady=3)
        self._sync_ai_sections()
        tk.Checkbutton(ob, text='하단 구분선', variable=self.footer_var, font=(F, 9),
                       bg=C['white'], fg=C['subtext'], activebackground=C['white'],
                       selectcolor=C['white']).grid(row=0, column=4, sticky='w', padx=10)
        tk.Label(ob, text='접두어', font=(F, 9), bg=C['white'], fg=C['subtext'], width=7,
                 anchor='w').grid(row=1, column=0, sticky='w', pady=3)
        tk.Entry(ob, textvariable=self.prefix_var, font=(F, 9), width=20, relief=tk.FLAT,
                 bg=C['bg'], insertbackground=C['text']).grid(row=1, column=1, sticky='w', ipady=4)
        tk.Label(ob, text='키워드', font=(F, 9), bg=C['white'], fg=C['subtext']
                 ).grid(row=1, column=2, sticky='w', padx=(14, 6))
        tk.Entry(ob, textvariable=self.keyword_var, font=(F, 9), width=20, relief=tk.FLAT,
                 bg=C['bg'], insertbackground=C['text']).grid(row=1, column=3, sticky='w', ipady=4)
        tk.Label(ob, text='하단 문구', font=(F, 9), bg=C['white'], fg=C['subtext'], width=7,
                 anchor='nw').grid(row=2, column=0, sticky='nw', pady=(6, 0))
        pf = tk.Frame(ob, bg=C['white'])
        pf.grid(row=2, column=1, columnspan=4, sticky='w', pady=(4, 0))
        for i, ((name, _), var) in enumerate(zip(FOOTER_PRESETS, self.footer_preset_vars)):
            tk.Checkbutton(pf, text=name, variable=var, font=(F, 9), bg=C['white'],
                           fg=C['text'], activebackground=C['white'], selectcolor=C['white']
                           ).grid(row=i // 4, column=i % 4, sticky='w', padx=(0, 10))
        tk.Label(ob, text='이미지', font=(F, 9), bg=C['white'], fg=C['subtext'], width=7,
                 anchor='w').grid(row=3, column=0, sticky='w', pady=(6, 0))
        imf = tk.Frame(ob, bg=C['white'])
        imf.grid(row=3, column=1, columnspan=4, sticky='w', pady=(6, 0))
        tk.Entry(imf, textvariable=self.image_dir_var, font=(F, 9), width=40, relief=tk.FLAT,
                 bg=C['bg'], insertbackground=C['text']).pack(side=tk.LEFT, ipady=4)
        tk.Button(imf, text='폴더 선택', command=self._pick_img_dir, font=(F, 8), relief=tk.FLAT,
                  bg=C['light'], fg=C['text'], cursor='hand2').pack(side=tk.LEFT, padx=6)
        tk.Label(imf, text='넣을 때 글마다 세탁 · 비우면 사진 없음', font=(F, 8), bg=C['white'],
                 fg=C['subtext']).pack(side=tk.LEFT)

        # ── 실행 ──
        run = tk.Frame(win, bg=C['bg'])
        run.pack(fill=tk.X, padx=12, pady=10, side=tk.BOTTOM)
        tk.Button(run, text='결과 폴더', command=lambda: app_config.open_folder(app_config.OUTPUT_DIR),
                  font=(F, 9), bg=C['light'], fg=C['text'], relief=tk.FLAT, padx=12, pady=6,
                  cursor='hand2').pack(side=tk.LEFT)
        tk.Button(run, text='기록(로그)', command=lambda: app_config.open_folder(app_config.LOG_DIR),
                  font=(F, 9), bg=C['light'], fg=C['text'], relief=tk.FLAT, padx=12, pady=6,
                  cursor='hand2').pack(side=tk.LEFT, padx=(6, 0))
        def _save_auto():
            CONFIG['lawgood_auto'] = bool(self.lawgood_auto_var.get()); app_config.save_config()
        tk.Checkbutton(run, text='OneNote 복사 → 로앤굿 서식 자동', variable=self.lawgood_auto_var,
                       command=_save_auto, font=(F, 9), bg=C['bg'], fg=C['text'],
                       activebackground=C['bg'], selectcolor=C['white']).pack(side=tk.LEFT, padx=(6, 0))
        self.stop_btn = tk.Button(run, text='중지', command=self._stop_generate, font=(F, 10),
                                  bg=C['light'], fg=C['subtext'], relief=tk.FLAT, padx=16,
                                  pady=6, cursor='hand2', state=tk.DISABLED)
        self.stop_btn.pack(side=tk.RIGHT, padx=(6, 0))
        self.gen_btn = _btn(run, '원고 생성', self._start_generate, bg=C['accent'], fs=10,
                            px=28, py=7)
        self.gen_btn.pack(side=tk.RIGHT)
        tk.Button(run, text='⏰ 예약', command=self._open_schedule, font=(F, 9), bg=C['light'],
                  fg=C['text'], relief=tk.FLAT, padx=12, pady=6, cursor='hand2'
                  ).pack(side=tk.RIGHT, padx=(0, 6))
        self.retry_btn = tk.Button(run, text='실패한 것 다시 시도', command=self._retry_failed, font=(F, 9),
                                   bg=C['light'], fg=C['text'], relief=tk.FLAT, padx=12, pady=6,
                                   cursor='hand2', state=tk.DISABLED)
        self.retry_btn.pack(side=tk.RIGHT, padx=(0, 6))
        self.sched_lbl = tk.Label(run, text='', font=(F, 9), bg=C['bg'], fg=C['accent'])
        self.sched_lbl.pack(side=tk.LEFT, padx=10)

        # ── 진행 상황 ──
        lc = self._card(win, '진행 상황', side=tk.BOTTOM)
        self.last_run_lbl = tk.Label(lc._top, text='', font=(F, 8), bg=C['bg'], fg=C['subtext'])
        self.last_run_lbl.pack(side=tk.LEFT, padx=(0, 8))
        self.wait_limit_var = tk.BooleanVar(value=True)
        self.autofix_var = tk.BooleanVar(value=True)
        self.realtable_var = tk.BooleanVar(value=False)
        for text, var in [('한도에 걸리면 기다렸다 이어 쓰기', self.wait_limit_var),
                          ('검사에 걸린 원고는 그 편만 자동으로 다시 쓰기', self.autofix_var),
                          ("표를 칸 있는 표로 넣기 (로톡은 끔)", self.realtable_var)]:
            tk.Checkbutton(lc._top, text=text, variable=var, font=(F, 8), bg=C['bg'],
                           fg=C['subtext'], activebackground=C['bg'], selectcolor=C['white']
                           ).pack(side=tk.RIGHT, padx=(0, 8))
        self.prog_area = tk.Frame(lc, bg=C['white'])
        self.prog_area.pack(fill=tk.X, padx=12)
        self.prog_rows = {}
        self.prog_beat = {}   # 줄마다 마지막으로 갱신된 시각 (멈춤 감지용)
        self.ai_log = tk.Text(lc, font=(F, 9), bg=C['white'], fg=C['subtext'], relief=tk.FLAT,
                              padx=12, pady=6, height=3, state=tk.DISABLED, wrap=tk.WORD,
                              highlightthickness=0)
        self.ai_log.pack(fill=tk.X, padx=1, pady=(0, 1))
        for tag, col in [('ok', C['green']), ('err', C['red']), ('inf', C['subtext']),
                         ('warn', C['orange'])]:
            self.ai_log.tag_configure(tag, foreground=col)

        # ── 엑셀 사례 ──
        self.src_area = tk.Frame(win, bg=C['bg'])
        self.src_area.pack(fill=tk.BOTH, expand=True)

        ef = tk.Frame(self.src_area, bg=C['white'], highlightbackground=C['light'],
                      highlightthickness=1)
        self.excel_frame = ef
        top = tk.Frame(ef, bg=C['bg'])
        top.pack(fill=tk.X, padx=1, pady=1)
        tk.Label(top, text='사례 선택', font=(F, 9, 'bold'), bg=C['bg'],
                 fg=C['subtext']).pack(side=tk.LEFT, padx=12, pady=6)
        self.excel_lbl = tk.Label(top, text='', font=(F, 8), bg=C['bg'], fg='#94a3b8')
        self.excel_lbl.pack(side=tk.LEFT, padx=4)
        tk.Button(top, text='엑셀 파일 선택', command=self._pick_excel, font=(F, 8),
                  bg=C['bg'], fg=C['subtext'], activebackground=C['light'], relief=tk.FLAT,
                  bd=0, padx=8, cursor='hand2').pack(side=tk.RIGHT, padx=6)

        flt = tk.Frame(ef, bg=C['white'])
        flt.pack(fill=tk.X, padx=12, pady=(8, 6))
        tk.Label(flt, text='시트', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        self.sheet_dd = self._dropdown(flt, width=12, command=self._on_sheet)
        self.sheet_var = self.sheet_dd.var
        self.sheet_dd.pack(side=tk.LEFT, padx=(6, 14))
        tk.Label(flt, text='분류', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        self.cat_dd = self._dropdown(flt, width=14, command=self._fill_cases)
        self.cat_var = self.cat_dd.var
        self.cat_var.set('(전체)')
        self.cat_dd.pack(side=tk.LEFT, padx=(6, 14))
        self.unused_var = tk.BooleanVar(value=True)
        tk.Checkbutton(flt, text='안 쓴 사례만', variable=self.unused_var,
                       command=self._fill_cases, font=(F, 9), bg=C['white'],
                       fg=C['subtext'], activebackground=C['white'], selectcolor=C['white']
                       ).pack(side=tk.LEFT)
        self.case_count = tk.Label(flt, text='', font=(F, 8), bg=C['white'], fg='#94a3b8')
        self.case_count.pack(side=tk.RIGHT)

        tk.Frame(ef, bg=C['light'], height=1).pack(fill=tk.X)
        lw = tk.Frame(ef, bg=C['white'])
        lw.pack(fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(lw)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.case_canvas = tk.Canvas(lw, bg=C['white'], yscrollcommand=sb.set,
                                     highlightthickness=0)
        self.case_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.case_canvas.yview)
        self.case_frame = tk.Frame(self.case_canvas, bg=C['white'])
        cw = self.case_canvas.create_window((0, 0), window=self.case_frame, anchor='nw')
        self.case_frame.bind('<Configure>', lambda e: self.case_canvas.config(
            scrollregion=self.case_canvas.bbox('all')))
        self.case_canvas.bind('<Configure>', lambda e: self.case_canvas.itemconfig(cw, width=e.width))
        wheel = lambda e: self.case_canvas.yview_scroll(-1 * (e.delta // 120), 'units')
        self.case_canvas.bind('<Enter>', lambda e: self.case_canvas.bind_all('<MouseWheel>', wheel))
        self.case_canvas.bind('<Leave>', lambda e: self.case_canvas.unbind_all('<MouseWheel>'))
        self.case_checks = []

        bot = tk.Frame(ef, bg=C['bg'])
        bot.pack(fill=tk.X, padx=1, pady=1)
        tk.Label(bot, text='위에서', font=(F, 9), bg=C['bg'], fg=C['subtext']
                 ).pack(side=tk.LEFT, padx=(12, 4), pady=6)
        self.pick_n = tk.Entry(bot, width=3, font=(F, 9), relief=tk.FLAT, bg=C['white'],
                               justify='center')
        self.pick_n.insert(0, '1')
        self.pick_n.pack(side=tk.LEFT, ipady=3)
        for t, cmd in [('개 선택', self._auto_pick), ('✗ 해제', self._clear_pick)]:
            tk.Button(bot, text=t, command=cmd, font=(F, 9), bg=C['light'], fg=C['text'],
                      relief=tk.FLAT, padx=12, pady=4, cursor='hand2'
                      ).pack(side=tk.LEFT, padx=(6, 0))
        self.pick_lbl = tk.Label(bot, text='', font=(F, 9), bg=C['bg'], fg=C['accent'])
        self.pick_lbl.pack(side=tk.RIGHT, padx=12)

        # ── 직접 입력 ──
        df = tk.Frame(self.src_area, bg=C['white'], highlightbackground=C['light'],
                      highlightthickness=1)
        self.direct_frame = df
        dtop = tk.Frame(df, bg=C['bg'])
        dtop.pack(fill=tk.X, padx=1, pady=1)
        tk.Label(dtop, text='사건자료 · 주제', font=(F, 9, 'bold'), bg=C['bg'],
                 fg=C['subtext']).pack(side=tk.LEFT, padx=12, pady=6)
        self.batch_var = tk.StringVar(value='5')
        tk.Label(dtop, text='묶음', font=(F, 8), bg=C['bg'], fg=C['subtext']).pack(side=tk.RIGHT, padx=(2, 12))
        tk.Spinbox(dtop, from_=1, to=50, textvariable=self.batch_var, width=3, font=(F, 9),
                   relief=tk.FLAT, justify='center').pack(side=tk.RIGHT)
        tk.Label(dtop, text='비워 두면', font=(F, 8), bg=C['bg'], fg=C['subtext']).pack(side=tk.RIGHT, padx=(12, 4))
        self.direct_hint = tk.Label(dtop, text='', font=(F, 8), bg=C['bg'], fg='#94a3b8')
        self.direct_hint.pack(side=tk.RIGHT, padx=12)
        self.direct_txt = scrolledtext.ScrolledText(df, font=(F, 9), wrap=tk.WORD, height=8,
                                                    relief=tk.FLAT, bg=C['white'], padx=12, pady=8,
                                                    highlightthickness=0)
        self.direct_txt.pack(fill=tk.BOTH, expand=True, padx=1, pady=(0, 1))

        self._refresh_projects()
        self._check_accounts()
        if CONFIG.get('excel_path') and os.path.exists(CONFIG['excel_path']):
            win.after(200, lambda: self._load_excel(CONFIG['excel_path']))
        else:
            self.excel_lbl.config(text='엑셀 파일을 선택하세요')
        self._on_source()

    def _sync_ai_sections(self):
        self._refresh_section_pickers()
        if getattr(self, '_pending_section', None):
            self._apply_section(self._pending_section)

    def _lawgood_watch(self):
        """OneNote에서 복사하면 클립보드를 로앤굿용으로 바로 바꿔 둔다 (0.7초마다 확인)"""
        import ctypes
        import lawgood_html
        seq = self._clip_seq
        try:
            seq = ctypes.windll.user32.GetClipboardSequenceNumber()
            if self.lawgood_auto_var.get() and seq != self._clip_seq:
                hwnd = self.root.winfo_id()
                try:
                    src = lawgood_html.clipboard_html(only_onenote=True, hwnd=hwnd)
                except OSError:
                    src = None; seq = self._clip_seq   # 클립보드 사용 중 → 다음에 다시
                if seq != self._clip_seq:
                    self._clip_seq = seq
                    out = lawgood_html.convert(src) if src else ''
                    if out:
                        # 일반 글자는 태그 없이 → 아이디 칸·엑셀·메모장에 붙여도 <p>가 안 붙음
                        lawgood_html.set_clipboard(out, hwnd=hwnd, text=lawgood_html.plain(out))
                        self._clip_seq = ctypes.windll.user32.GetClipboardSequenceNumber()
                        self._log('OneNote 복사 → 로앤굿 서식으로 바꿈 (이제 붙여넣기)', 'ok')
            elif not self.lawgood_auto_var.get():
                self._clip_seq = seq
        except Exception as e:
            self._clip_seq = seq   # 같은 내용으로 계속 실패 로그가 쌓이지 않게
            self._log(f'로앤굿 서식 변환 실패: {e}', 'err')
        self.root.after(700, self._lawgood_watch)

    def _codex_login(self):
        try:
            generator.open_codex_login()
        except Exception as e:
            messagebox.showerror('ChatGPT 연결', str(e), parent=self.ai_win); return
        self.acc_status[3].config(text='● 로그인 창에서 진행 후 [다시 확인]', fg=C['orange'])

    def _check_accounts(self):
        for n, lb in self.acc_status.items():
            lb.config(text='● 확인 중', fg='#94a3b8')

        def work():
            for n in (1, 2, 3):
                ok, msg = generator.check_login(n)
                self._acc_login[n] = (ok, msg)
                self._ui(lambda n=n: self._show_acc(n))
        threading.Thread(target=work, daemon=True).start()

    def _show_acc(self, n):
        if not (self.ai_win and self.ai_win.winfo_exists()):
            return
        ok, msg = self._acc_login.get(n, (False, '확인 중'))
        u = generator.USAGE.get(str(n)) or {}
        parts = [msg]
        for k, lab in (('five_hour', '5시간'), ('seven_day', '7일')):
            if u.get(k) and u[k][0] is not None:
                parts.append(f'{lab} {int(u[k][0] * 100)}%')
        if u.get('status') == 'rejected':
            parts.append('한도 도달')
        same = self._same_account()
        if same and n == 2:
            parts = ['⚠ 계정 1과 같은 계정으로 보임 → [연결]에서 계정 2로 다시 연결']
        self.acc_status[n].config(text='● ' + ' · '.join(parts),
                                  fg=(C['red'] if (same and n == 2) else
                                      C['green'] if ok and u.get('status') != 'rejected' else
                                      C['orange'] if ok else C['red']))

    def _same_account(self):
        """두 계정의 토큰이 같거나, 사용량(5시간·7일 %와 초기화 시각)이 완전히 같으면 같은 계정으로 봄"""
        t1, t2 = generator.get_token('1'), generator.get_token('2')
        if t1 and t1 == t2:
            return True
        u1, u2 = generator.USAGE.get('1') or {}, generator.USAGE.get('2') or {}
        keys = ('five_hour', 'seven_day')
        if all(u1.get(k) and u2.get(k) for k in keys):
            return all(u1[k] == u2[k] for k in keys)
        return False

    def _token_dialog(self, n):
        """계정 연결: 장기 토큰(1년)을 발급받아 붙여넣기. 계정끼리 서로 로그아웃시키지 않음."""
        if not generator.find_claude_cli():
            self._offer_install(); return
        w = tk.Toplevel(self.ai_win)
        w.title(f'계정 {n} 연결')
        w.configure(bg=C['bg'])
        w.transient(self.ai_win)
        w.resizable(False, False)
        card = self._card(w, f'계정 {n} 연결 (한 번만 하면 약 1년 유지)')
        b = tk.Frame(card, bg=C['white'])
        b.pack(fill=tk.X, padx=12, pady=(8, 12))
        step = lambda r, t: tk.Label(b, text=t, font=(F, 9), bg=C['white'], fg=C['text'],
                                     justify='left', anchor='w').grid(row=r, column=0, columnspan=3,
                                                                      sticky='w', pady=(6, 2))
        step(0, '① 아래 버튼 → 검은 창이 뜨고 브라우저가 열립니다')
        def open_setup():
            try:
                generator.open_token_setup(n)
            except Exception as e:
                messagebox.showerror('연결', str(e), parent=w)
        self._small_btn(b, '토큰 발급 창 열기', open_setup).grid(row=1, column=0, sticky='w')
        tk.Label(b, text=f'브라우저에서 계정 {n}로 로그인 → 승인\n'
                         '(다른 계정으로 로그인돼 있으면 검은 창의 주소를 시크릿 창에 붙여넣기)',
                 font=(F, 9), bg=C['white'], fg=C['subtext'], justify='left'
                 ).grid(row=2, column=0, columnspan=3, sticky='w', pady=(4, 0))
        step(3, '② 검은 창에 나온 sk-ant-oat… 토큰을 복사해서 붙여넣기')
        ent = tk.Entry(b, font=(F, 9), width=40, relief=tk.FLAT, bg=C['bg'], show='•')
        ent.grid(row=4, column=0, sticky='w', ipady=4)
        if generator.get_token(n):
            ent.insert(0, generator.get_token(n))
        def paste():
            try:
                ent.delete(0, tk.END); ent.insert(0, w.clipboard_get())
            except Exception:
                pass
        self._small_btn(b, '붙여넣기', paste).grid(row=4, column=1, padx=(6, 0))
        status = tk.Label(b, text='', font=(F, 9), bg=C['white'], fg=C['subtext'],
                          wraplength=380, justify='left')
        status.grid(row=6, column=0, columnspan=3, sticky='w', pady=(8, 0))

        def save():
            tok = generator.clean_token(ent.get())
            if not tok:
                status.config(text='❌ sk-ant-oat 로 시작하는 토큰이 아닙니다. 검은 창의 토큰 전체를 복사하세요.',
                              fg=C['red']); return
            other = generator.get_token('2' if str(n) == '1' else '1')
            if other and other == tok:
                status.config(text=f'❌ 다른 계정에 이미 넣은 토큰과 같습니다. 브라우저를 시크릿 창으로 열어 '
                                   f'계정 {n}로 로그인한 뒤 토큰을 다시 받으세요.', fg=C['red']); return
            CONFIG[f'token_{n}'] = tok
            app_config.save_config()
            status.config(text='확인 중… (10초 정도)', fg=C['subtext'])
            def work():
                ok, msg = generator.verify_account(n)
                self._acc_login[n] = (ok, '토큰 연결됨' if ok else '토큰 오류')
                self._ui(lambda: (status.winfo_exists() and status.config(
                    text=('✅ ' if ok else '❌ ') + msg, fg=C['green'] if ok else C['red']),
                    self._show_acc(n)))
            threading.Thread(target=work, daemon=True).start()

        def remove():
            CONFIG[f'token_{n}'] = ''
            app_config.save_config()
            ent.delete(0, tk.END)
            status.config(text='연결을 해제했습니다.', fg=C['subtext'])
            self._check_accounts()

        bf = tk.Frame(w, bg=C['bg'])
        bf.pack(fill=tk.X, padx=12, pady=10)
        _btn(bf, '저장하고 확인', save, bg=C['accent'], fs=10, px=20, py=6).pack(side=tk.RIGHT)
        tk.Button(bf, text='연결 해제', command=remove, font=(F, 9), bg=C['light'],
                  relief=tk.FLAT, padx=12, pady=5, cursor='hand2').pack(side=tk.RIGHT, padx=6)

    def _login_account(self, n):
        if not generator.find_claude_cli():
            self._offer_install(); return
        try:
            generator.open_login(n)
        except Exception as e:
            messagebox.showerror('로그인', str(e), parent=self.ai_win); return
        self.acc_status[n].config(text='● 로그인 창에서 진행 후 [다시 확인]', fg=C['orange'])

    # ── 진행 표시 ──

    def _prog_set(self, key, text, frac=None):
        if not (self.ai_win and self.ai_win.winfo_exists()):
            return
        row = self.prog_rows.get(key)
        if row is None:
            f = tk.Frame(self.prog_area, bg=C['white'])
            f.pack(fill=tk.X, pady=(6, 0))
            lb = tk.Label(f, text='', font=(F, 9), bg=C['white'], fg=C['text'], anchor='w')
            lb.pack(fill=tk.X)
            track = tk.Frame(f, bg=C['light'], height=4)
            track.pack(fill=tk.X, pady=(3, 0))
            track.pack_propagate(False)
            bar = tk.Frame(track, bg=C['accent'], height=4)
            bar.place(x=0, y=0, relwidth=0.0, height=4)
            row = self.prog_rows[key] = (f, lb, bar)
        _, lb, bar = row
        self.prog_beat[key] = time.time()
        lb.config(text=text)
        if frac is not None:
            bar.place(x=0, y=0, relwidth=max(0.0, min(1.0, frac)), height=4)

    def _prog_clear(self, key=None):
        for k in ([key] if key is not None else list(self.prog_rows)):
            row = self.prog_rows.pop(k, None)
            if row and row[0].winfo_exists():
                row[0].destroy()

    def _ai_log_msg(self, msg, level='inf'):
        self._log(msg, level)
        if not (self.ai_win and self.ai_win.winfo_exists()):
            return
        ts = datetime.now().strftime('%H:%M')
        self.ai_log.config(state=tk.NORMAL)
        self.ai_log.insert(tk.END, f'{ts}  {msg}\n', level)
        self.ai_log.see(tk.END)
        self.ai_log.config(state=tk.DISABLED)

    # ── 프로젝트 ──

    def _current_project(self):
        name = self.project_var.get()
        return next((p for p in self.projects if p.name == name), None)

    def _refresh_projects(self):
        self.projects = proj.list_projects()
        names = [p.name for p in self.projects]
        self.project_dd.set_values(names)
        last = CONFIG.get('last_project')
        if self.project_var.get() in names:
            pass
        elif last in names:
            self.project_var.set(last)
        elif names:
            self.project_var.set(names[0])
        else:
            self.project_var.set('')
        self._on_project()

    def _ui_settings(self):
        """화면 값 → 프로젝트 설정.json에 저장할 값"""
        try:
            n = max(1, min(30, int(self.count_var.get())))
        except ValueError:
            n = 10
        return {
            '편수': n,
            '접두어': clean_field(self.prefix_var.get(), PREFIX_MAX),
            '상단키워드': clean_keyword(self.keyword_var.get()),
            '하단프리셋': [name for var, (name, _) in zip(self.footer_preset_vars, FOOTER_PRESETS)
                       if var.get()],
            '하단구분선': bool(self.footer_var.get()),
            '원노트섹션': self.section_var.get() if self.section_var.get() != '(자동)' else '',
            '계정': self.account_var.get(),
            '자동내보내기': bool(self.auto_export_var.get()),
            '자동다시쓰기': bool(self.autofix_var.get()),
            '진짜표': bool(self.realtable_var.get()),
            '한도대기': bool(self.wait_limit_var.get()),
            '사례방식': self.source_var.get(),   # 엑셀 사례 / 직접 입력 — 프로젝트마다 기억
            '묶음수': self._batch_n(),
            '이미지폴더': self.image_dir_var.get().strip(),
        }

    def _save_project_ui(self):
        """지금 화면 설정을 현재 프로젝트 기본값으로 자동 저장 (따로 저장 버튼 없음)"""
        name = getattr(self, '_loaded_project', None)
        p = next((x for x in self.projects if x.name == name), None)
        if not p or not (self.ai_win and self.ai_win.winfo_exists()):
            return
        try:
            proj.save_settings(p, self._ui_settings())
        except Exception as e:
            self._log(f'설정 저장 실패: {e}', 'err')

    def _apply_section(self, name):
        if name and name in self._section_map:
            self.section_var.set(name)
            self._on_section(None)
            self._pending_section = None
        else:
            self._pending_section = name   # 섹션 목록이 아직 안 왔으면 받은 뒤 적용

    def _on_project(self):
        if getattr(self, '_loaded_project', None) and self._loaded_project != self.project_var.get():
            self._save_project_ui()
        p = self._current_project()
        if not p:
            self.project_info.config(text='새 프로젝트를 만드세요')
            return
        try:
            s = p.settings
        except Exception as e:
            self.project_info.config(text=f'설정.json 오류: {e}')
            return
        self.project_info.config(text=f"{s.get('편수')}편 · 지침 파일 {len(p.guide_files())}개")
        # 프로젝트 기본값을 메인 화면 접두어/키워드/하단 프리셋에 반영
        self.prefix_var.set(clean_field(s.get('접두어', '') or '', PREFIX_MAX))
        self.keyword_var.set(clean_keyword(s.get('상단키워드', '')))
        wanted = {('진잠골프' if n == '진잠' else n) for n in (s.get('하단프리셋') or [])}   # 예전 이름 호환
        for var, (name, _) in zip(self.footer_preset_vars, FOOTER_PRESETS):
            var.set(name in wanted)
        self.batch_var.set(str(s.get('묶음수', 5)))
        if '이미지폴더' in s:
            self.image_dir_var.set(s.get('이미지폴더') or '')
        hint = s.get('입력안내', '')
        self.direct_hint.config(text=hint if '비워' in hint else (hint + '  (비워 두고 [생성]을 누르면 지침대로 알아서 씁니다)').strip())
        self.count_var.set(str(s.get('편수', 10)))
        self.footer_var.set(bool(s.get('하단구분선', False)))
        if s.get('계정'):
            self.account_var.set(str(s.get('계정')))
        self.auto_export_var.set(bool(s.get('자동내보내기', True)))
        self.autofix_var.set(bool(s.get('자동다시쓰기', True)))
        self.realtable_var.set(proj.real_table(p))
        self.wait_limit_var.set(bool(s.get('한도대기', True)))
        self._apply_section(s.get('원노트섹션', ''))
        self._loaded_project = p.name
        # 마지막으로 고른 방식 → 없으면 엑셀 안 쓰는 설정이거나 지침 자체 형식(사례 없이 뽑는 지침)이면 직접 입력
        src = s.get('사례방식') or ('direct' if (not s.get('엑셀사용', True) or p.own_format) else 'excel')
        self.source_var.set(src if src in ('excel', 'direct') else 'excel')
        self._on_source()
        if CONFIG.get('last_project') != p.name:
            CONFIG['last_project'] = p.name
            app_config.save_config()
        if self.cases:
            self._fill_cases()

    def _open_project_folder(self):
        p = self._current_project()
        app_config.open_folder(p.folder if p else app_config.PROJECTS_DIR)

    def _new_project(self):
        from tkinter import simpledialog
        name = simpledialog.askstring('새 프로젝트', '프로젝트 이름 (폴더 이름이 됩니다)\n예) 오엔_블로그칼럼',
                                      parent=self.ai_win)
        if not name:
            return
        try:
            p = proj.create_project(name)
        except Exception as e:
            messagebox.showerror('오류', str(e), parent=self.ai_win); return
        self._refresh_projects()
        self.project_var.set(p.name)
        self._on_project()
        self._guide_manager()
        messagebox.showinfo('새 프로젝트',
                            "지침 관리 창이 열렸습니다.\n\n"
                            "1) claude.ai 프로젝트 지침을 복사(Ctrl+C) → [복사해 둔 내용으로 전체 바꾸기]\n"
                            "2) 프로젝트 소스 파일은 [가져오기] 또는 [+ 새 파일]\n"
                            "3) 필요하면 [⚙ 자동 검사 규칙]\n\n"
                            "편수·하단 문구·섹션 등은 AI 원고 생성 창에서 고르면 자동 저장됩니다.", parent=self.ai_win)

    # ── 엑셀 ──

    def _on_source(self):
        self.excel_frame.pack_forget(); self.direct_frame.pack_forget()
        f = self.excel_frame if self.source_var.get() == 'excel' else self.direct_frame
        f.pack(fill=tk.BOTH, expand=True, padx=12, pady=(8, 0))

    def _pick_excel(self):
        path = filedialog.askopenfilename(title='사례 엑셀 선택', parent=self.ai_win,
                                          filetypes=[('엑셀', '*.xlsx *.xlsm'), ('전체', '*.*')])
        if path:
            self._load_excel(path)

    def _load_excel(self, path):
        try:
            self.cases = excel_source.load_cases(path)
        except Exception as e:
            messagebox.showerror('엑셀 오류', f'엑셀을 읽지 못했습니다.\n(엑셀에서 열려 있으면 닫고 다시 시도)\n\n{e}',
                                 parent=self.ai_win)
            return
        if not self.cases:
            messagebox.showwarning('엑셀', "'사건번호'와 '요약' 머리글이 있는 시트를 찾지 못했습니다.",
                                   parent=self.ai_win)
            return
        CONFIG['excel_path'] = path
        app_config.save_config()
        total = sum(len(v) for v in self.cases.values())
        self.excel_lbl.config(text=f'{os.path.basename(path)} · 사례 {total}건')
        self.sheet_dd.set_values(list(self.cases.keys()))
        if self.sheet_var.get() not in self.cases:
            self.sheet_var.set(next(iter(self.cases)))
        self._on_sheet()

    def _on_sheet(self):
        cases = self.cases.get(self.sheet_var.get(), [])
        cats = sorted({c.category for c in cases if c.category})
        self.cat_dd.set_values(['(전체)'] + cats)
        if self.cat_var.get() not in cats:
            self.cat_var.set('(전체)')
        self._fill_cases()

    def _is_used(self, case, used):
        if case.key in used:
            return True
        return bool(CONFIG.get('excel_used_check', True) and case.used_mark)

    def _fill_cases(self):
        if not (self.ai_win and self.ai_win.winfo_exists()):
            return
        for w in self.case_frame.winfo_children():
            w.destroy()
        self.case_checks = []
        p = self._current_project()
        used = excel_source.load_usage(p.name) if p else set()
        cat = self.cat_var.get()
        n_used = 0
        for c in self.cases.get(self.sheet_var.get(), []):
            if cat != '(전체)' and c.category != cat:
                continue
            is_used = self._is_used(c, used)
            n_used += is_used
            if is_used and self.unused_var.get():
                continue
            var = tk.BooleanVar(value=False)
            head = ' · '.join(x.replace('\n', ', ') for x in (c.crime, c.result1, c.result2) if x)
            text = f'{head}    {c.short()[:48]}'
            tk.Checkbutton(self.case_frame, text=text, variable=var, command=self._update_pick,
                           font=(F, 9), bg=C['white'], fg='#94a3b8' if is_used else C['text'],
                           activebackground=C['bg'], selectcolor=C['white'], anchor='w',
                           padx=8, pady=1).pack(fill=tk.X, padx=4)
            self.case_checks.append((var, c))
        self.case_canvas.yview_moveto(0)
        self.case_count.config(text=f'{len(self.case_checks)}건 · 사용함 {n_used}건')
        self._update_pick()

    def _update_pick(self):
        n = sum(1 for v, _ in self.case_checks if v.get())
        self.pick_lbl.config(text=f'{n}건 선택' if n else '')

    def _auto_pick(self):
        try:
            n = int(self.pick_n.get())
        except ValueError:
            n = 1
        for i, (v, _) in enumerate(self.case_checks):
            v.set(i < n)
        self._update_pick()

    def _clear_pick(self):
        for v, _ in self.case_checks:
            v.set(False)
        self._update_pick()

    # ── 생성 ──

    def _batch_n(self):
        try:
            return max(1, min(50, int(self.batch_var.get())))
        except (ValueError, AttributeError):
            return 5

    def _collect_jobs(self, auto_n=None):
        """선택한 사례(또는 직접 입력) → [(제목, 사건자료, Case 또는 None)]"""
        if self.source_var.get() == 'excel':
            if auto_n:
                self._fill_cases()
                for i, (v, _) in enumerate(self.case_checks):
                    v.set(i < auto_n)
                self._update_pick()
            sel = [c for v, c in self.case_checks if v.get()]
            return [(c.crime.split('\n')[0], c.to_prompt(), c) for c in sel]
        text = self.direct_txt.get('1.0', tk.END).strip()
        if len(text) >= 15:
            return [('직접입력', text, None)]
        self._auto_trigger = text or '글 줘'   # 비었거나 '글 줘'·'ㄱㄱ' 같은 짧은 말 → 묶음 수만큼 자동
        return [('자동', '', None)]   # 비워 두면 지침대로 알아서 (계정 수만큼 묶음으로 나눔 → _start_generate)

    def _retry_failed(self, auto=False):
        if not self.failed_jobs or self.generating:
            return
        if not auto:
            self._auto_round = 0          # 사람이 누르면 자동 재시도 횟수 초기화
            if getattr(self, '_auto_retry_job', None):
                self.root.after_cancel(self._auto_retry_job); self._auto_retry_job = None
        self._start_generate(unattended=auto, jobs_override=[j[:3] for j in self.failed_jobs])

    def _auto_retry(self):
        self._auto_retry_job = None
        self._ai_log_msg(f'실패한 {len(self.failed_jobs)}건 자동 다시 시도 시작', 'inf')
        self._retry_failed(auto=True)

    def _start_generate(self, unattended=False, auto_n=None, jobs_override=None):
        """unattended=True: 예약 실행 (확인 창 없이 바로 시작)"""
        if self.generating:
            return False
        w = self.ai_win
        warn = (lambda t, m: self._ai_log_msg(f'{t}: {m}', 'err')) if unattended else \
            (lambda t, m: messagebox.showwarning(t, m, parent=w))
        p = self._current_project()
        if not p:
            warn('경고', '프로젝트를 먼저 고르세요.'); return False
        self._save_project_ui()
        try:
            p.build_system_prompt()
        except Exception as e:
            warn('지침 오류', str(e)); return False
        if not generator.find_claude_cli():
            if unattended:
                warn('오류', 'Claude Code가 없습니다')
            else:
                self._offer_install()
            return False

        if not jobs_override:
            self._auto_round = 0
        jobs = list(jobs_override) if jobs_override else self._collect_jobs(auto_n)
        if not jobs:
            warn('경고', '사례를 체크하세요. (또는 [위에서 N개 선택])' if self.source_var.get() == 'excel'
                 else '사건자료(또는 주제)를 입력하세요.')
            return False

        accounts = self._accounts() or [1]
        multi = len(accounts) > 1
        if multi and 3 in accounts and not generator.find_codex_cli():
            accounts.remove(3)   # 여러 계정일 때 ChatGPT가 설치 안 돼 있으면 Claude만
        # 여러 계정 동시에서 ChatGPT 로그인이 안 돼 있어도 Claude는 시작 (ChatGPT는 작업 중에 계속 다시 시도)
        if jobs == [('자동', '', None)]:   # 사례 없이: 정한 묶음 수만큼 (요청문은 시작할 때 만듦 → 앞 묶음 제목도 피함)
            jobs = [(f'자동 묶음 {k}', '', None) for k in range(1, self._batch_n() + 1)]
        bad = [n for n in accounts if not (multi and n == 3) and not generator.check_login(n)[0]]
        if bad:
            warn('로그인 필요', ', '.join('ChatGPT' if n == 3 else f'계정 {n}' for n in bad) +
                 ' 로그인이 필요합니다. [로그인] 버튼으로 로그인한 뒤 다시 시도하세요.')
            self._check_accounts()
            return False

        auto_export = self.auto_export_var.get()
        if auto_export and not self.is_connected:
            if unattended:
                self.is_connected = self.onenote.connect()   # 밤새 꺼져 있었을 수 있어 다시 연결
                auto_export = self.is_connected
                if not auto_export:
                    self._ai_log_msg('OneNote 연결 실패 → 원고만 파일로 저장합니다', 'warn')
            elif not messagebox.askyesno('확인', 'OneNote가 연결되지 않았습니다.\n원고만 만들고 파일로 저장할까요?',
                                         parent=w):
                return False
            else:
                auto_export = False

        n = int(p.settings.get('편수', 10) or 10)
        if not unattended:
            acc_txt = (' + '.join('ChatGPT' if n == 3 else f'계정 {n}' for n in accounts) +
                       (' 동시' if len(accounts) > 1 else ''))
            msg = (f'{len(jobs)}건 × {n}편 = 원고 {len(jobs) * n}편을 생성합니다.\n'
                   f'{acc_txt} · 건당 수 분 걸립니다.')
            if auto_export:
                msg += f'\n\n완료되는 대로 OneNote "{self.section_var.get()}"에 내보냅니다.'
            if not messagebox.askyesno('원고 생성', msg, parent=w):
                return False

        opts = {
            'prefix': self.prefix_var.get().strip(),
            'keyword': self.keyword_var.get().strip(),
            'add_footer': self.footer_var.get(),
            'footers': [lines for var, (_, lines) in zip(self.footer_preset_vars, FOOTER_PRESETS)
                        if var.get()],
            'autofix': self.autofix_var.get(),
            'wait_limit': self.wait_limit_var.get(),
            'trigger': getattr(self, '_auto_trigger', '글 줘'),
        }
        self.generating = True
        self.gen_stop.clear()
        self.gen_soft.clear()
        _keep_awake(True)
        self.gen_btn.config(state=tk.DISABLED, text='생성 중…')
        self.stop_btn.config(state=tk.NORMAL)
        self.export_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._generate_run,
                         args=(p, jobs, accounts, auto_export, opts), daemon=True).start()
        return True

    def _stop_generate(self):
        par = self.ai_win if self.ai_win and self.ai_win.winfo_exists() else self.root
        if not self.gen_soft.is_set():
            ans = messagebox.askyesnocancel(
                '중지', '지금 쓰고 있는 글까지 마치고 멈출까요?\n\n'
                '예: 쓰는 중인 글은 끝까지 써서 OneNote에 넣고, 새 사례는 시작하지 않음\n'
                '아니요: 바로 멈춤 (쓰던 글은 버려짐, 쓴 사용량도 날아감)', parent=par)
            if ans is None:
                return
            self.continuous = None   # 중지 = 계속 돌리기도 끝
            self.sched_lbl.config(text='')
            if ans:
                self.gen_soft.set()
                self._ai_log_msg('중지 예약 — 지금 쓰는 글까지 마치고 멈춥니다 (바로 멈추려면 [중지]를 한 번 더)', 'warn')
                return
        elif not messagebox.askyesno('중지', '지금 쓰는 글도 버리고 바로 멈출까요?', parent=par):
            return
        self.continuous = None
        self.sched_lbl.config(text='')
        self.gen_stop.set()
        self._ai_log_msg('바로 중지 — 쓰던 글은 버리고 멈춥니다', 'warn')

    def _ui(self, fn):
        # 작업 스레드에서 tkinter를 직접 부르면 화면이 멈출 수 있어 → 큐에 넣고 화면 스레드가 꺼내 실행
        self._uiq.put(fn)

    def _on_close(self):
        """원고 생성 중에 실수로 닫으면 쓰던 원고·OneNote 넣기 대기 원고가 날아가므로 한 번 묻기"""
        if self.generating and not messagebox.askyesno(
                '종료', '원고를 만드는 중입니다.\n지금 닫으면 쓰던 원고와 OneNote에 넣을 차례를 기다리는 원고는 '
                'OneNote에 들어가지 않습니다 (받은 원고는 결과 폴더에 남음).\n\n그래도 닫을까요?'):
            return
        self.root.destroy()

    def _pump_ui(self):
        try:
            while True:
                fn = self._uiq.get_nowait()
                try:
                    fn()
                except Exception as e:
                    print(f'[화면] {e}')
        except queue.Empty:
            pass
        self.root.after(100, self._pump_ui)

    def _wait_limit(self, key, tag, resets_at, log, give_up=None, why='사용량 한도 도달'):
        """한도가 풀릴 때까지 기다림. 풀리면 True, 중지/너무 길면 False"""
        now = time.time()
        target = (resets_at + LIMIT_GRACE) if resets_at else now + 30 * 60   # 시각을 모르면 30분 뒤 다시 시도
        if target - now > LIMIT_MAX_WAIT_H * 3600:
            log(f'{tag} — 한도가 {datetime.fromtimestamp(target):%m/%d %H:%M}에 풀려서 이 계정은 멈춥니다', 'err')
            return False
        at = datetime.fromtimestamp(target).strftime('%H:%M')
        log(f'{tag} — {why} · {at}에 이어서 씁니다', 'warn')
        while time.time() < target:
            if self.gen_stop.is_set():
                return False
            if give_up and give_up():   # 남은 사례를 다른 계정이 다 가져갔으면 더 기다릴 이유 없음
                log(f'{tag} — 남은 사례가 없어서 대기 끝', 'inf')
                return False
            left = int(target - time.time())
            self._ui(lambda left=left: self._prog_set(
                key, f'{tag}  ·  한도 대기 중 · {at}에 다시 시작 (남은 {left // 3600}시간 {left % 3600 // 60}분)', 0.0))
            time.sleep(5)
        return True

    def _generate_run(self, p, jobs, accounts, auto_export, opts):
        """계정 수만큼 작업자를 띄워 사례를 나눠 처리.
        한 계정이 한도에 걸리면 그 사례는 대기열로 돌려서 다른 계정이 이어 받고,
        걸린 계정은 한도가 풀리면 다시 합류. OneNote 내보내기는 별도 스레드가 한 번에 하나씩."""
        import queue
        out_dir = os.path.join(app_config.OUTPUT_DIR,
                               datetime.now().strftime('%Y%m%d') + '_' + p.name)
        os.makedirs(out_dir, exist_ok=True)
        q = queue.Queue()
        for i, job in enumerate(jobs, 1):
            q.put((i, job))
        total = len(jobs)
        stats = {'ok': 0, 'fail': 0, 'done': 0, 'retry': 0, 'wait': 0,
                 'start': datetime.now(), 'failed': []}
        tries = {}                        # 사례 번호 → 재시도 횟수
        lock = threading.Lock()          # 통계·사용기록
        export_q = queue.Queue()         # OneNote는 이 스레드 하나가 순서대로 넣음 (작업자는 기다리지 않고 다음 사례로)
        busy = {a: False for a in accounts}   # 사례를 손에 쥐고 있는 계정
        cur = {}                               # 계정별 지금 쓰는 사례 (예상 못 한 오류 때 되돌리려고)
        crashes = {}
        multi = len(accounts) > 1
        per = int(p.settings.get('편수', 10) or 10)
        own = p.own_format   # 지침 자체 형식(글1 / 제목: …) → '# N' 번호 기준 이어 쓰기·검사는 건너뜀
        log = lambda m, l='inf': self._ui(lambda: self._ai_log_msg(m, l))

        def finish(ok):
            with lock:
                stats['ok' if ok else 'fail'] += 1
                stats['done'] += 1
                d = stats['done']
            self._ui(lambda: self.prog_status.config(text=f'생성 {d}/{total}'))

        def progress_fn(key, tag, t0, total_n):
            def on_progress(stage, txt, info=None):
                sec = int(time.time() - t0)
                el = f'{sec // 60}분 {sec % 60:02d}초'
                info = info or {}
                idle, stall = info.get('idle', 0), info.get('stall', 0)
                # 응답이 끊긴 상태면 언제 끊고 다시 시도하는지 보여줌 (무작정 기다리지 않게)
                if stall and idle >= 60:
                    tail = f'⚠ {idle // 60}분 {idle % 60:02d}초째 응답 없음 → {stall // 60}분 되면 끊고 다시 시도'
                elif idle >= 15:
                    tail = f'마지막 응답 {idle}초 전'
                else:
                    tail = '응답 받는 중'
                lim = info.get('timeout')
                cap = f' / 최대 {lim // 60}분' if lim else ''
                if stage == 'think' or not txt:
                    th = f' (생각 {info["think"]:,}자)' if info.get('think') else ''
                    msg = f'{tag}  ·  구상 중{th}  ·  {el}{cap}  ·  {tail}'
                    self._ui(lambda: self._prog_set(key, msg, 0.02))
                    return
                k = len(re.findall(r'(?m)^(?:#[ \t]+\d+|글[ \t]*\d+)[ \t]*$', txt))
                k = max(1, min(k, total_n))
                head = f'원고 {k}/{total_n}편 작성 중' if total_n > 1 else '작성 중'
                msg = f'{tag}  ·  {head}  ·  {len(txt):,}자  ·  {el}{cap}  ·  {tail}'
                self._ui(lambda: self._prog_set(key, msg, (k - 0.5) / total_n))
            return on_progress

        def worker(account):
            who = f'{_acc_name(account)} ' if multi else ''
            key = account

            def retry_or_fail(idx, job, tag, keep, reason):
                """한도가 아닌 실패: 1·5·15분 뒤 다시. 다 쓰면 실패 목록에 (이유와 함께).
                반환 True = 계속, False = 이 작업자 종료(중지됨)"""
                n_try = tries.get(idx, 0)
                if n_try < len(RETRY_DELAYS):
                    tries[idx] = n_try + 1
                    stats['retry'] += 1
                    delay = RETRY_DELAYS[n_try]
                    log(f'{tag} — {max(1, delay // 60)}분 뒤 다시 시도 ({n_try + 1}/{len(RETRY_DELAYS)}) · 이유: {reason[:80]}', 'warn')
                    if not self._sleep_with_progress(key, f'{tag}  ·  다시 시도 대기', delay):
                        q.put((idx, job)); return False
                    q.put((idx, tuple(job[:3]) + (keep,)))
                    return True
                stats['failed'].append(tuple(job[:3]) + ('', reason))
                finish(False)
                return True
            def on_limit(idx, job, resets_at):
                """한도: 사례를 대기열로 돌려놓고(다른 계정이 이어 받음) 이 계정은 풀릴 때까지 대기.
                반환 True = 풀려서 다시 합류, False = 이 작업자 종료"""
                self._ui(lambda: self._show_acc(account))
                q.put((idx, job))
                busy[account] = False
                if opts['wait_limit'] and self._wait_limit(
                        key, _acc_name(account), resets_at, log,
                        give_up=lambda: self.gen_soft.is_set() or (q.empty() and not any(busy.values()))):
                    stats['wait'] += 1
                    log(f'{_acc_name(account)} — 한도 풀림, 다시 합류', 'ok')
                    return True
                if not q.empty():
                    log(f'{_acc_name(account)} — 사용량 한도로 멈춤' + (' (다른 계정은 계속)' if multi else ''), 'err')
                self._ui(lambda: self._prog_clear(key))
                return False

            while not self.gen_stop.is_set():
                cur.pop(account, None)
                if self.gen_soft.is_set():   # 지금 것까지만: 새 사례는 안 잡음
                    busy[account] = False
                    self._ui(lambda: self._prog_clear(key))
                    return
                busy[account] = True
                try:
                    idx, job = q.get_nowait()
                    cur[account] = (idx, job)
                except queue.Empty:
                    busy[account] = False
                    if any(busy.values()):   # 다른 계정이 작업 중이면 그 계정이 한도로 돌려놓는 사례를 받으려고 대기
                        self._ui(lambda: self._prog_set(key, f'{_acc_name(account)}  ·  남은 사례 없음 · 다른 계정 끝날 때까지 대기', 0.0))
                        time.sleep(3)
                        continue
                    self._ui(lambda: self._prog_clear(key))
                    return
                title, case_text, case = job[:3]
                if not case_text and case is None:   # 사례 없이 뽑는 묶음: 지금까지 쓴 제목을 넣어 이 시점에 요청문 생성
                    case_text = proj.auto_prompt(p, idx, len(accounts), opts.get('trigger') or '글 줘')
                saved = job[3] if len(job) > 3 else ''   # 한도로 끊겼을 때 이미 받은 원고
                tag = f'{who}[{idx}/{total}] {title}'
                log(f'{tag} — ' + ('이어서 시작 (받아 둔 원고 있음)' if saved else '시작'))
                t0 = time.time()
                self._ui(lambda tag=tag: self._prog_set(key, f'{tag}  ·  시작 중…', 0.0))
                try:
                    if saved:
                        text = saved
                    else:
                        text = generator.generate(p, case_text, stop_flag=self.gen_stop, account=account,
                                                  progress=progress_fn(key, tag, t0, per))
                except generator.LimitError as e:
                    # 끊기기 전까지 다 쓴 원고는 버리지 않음 (마지막 1편은 쓰다 만 것이라 제외)
                    done_arts = proj.split_articles(e.partial or '')[:-1]
                    keep = proj.join_articles(done_arts) if done_arts else ''
                    if keep:
                        log(f'{tag} — 한도로 끊김 · 다 쓴 {len(done_arts)}편은 보관, 나머지만 이어서 씁니다', 'warn')
                    if on_limit(idx, (title, case_text, case, keep), e.resets_at):
                        continue
                    return
                except Exception as e:
                    log(f'{tag} 실패: {e}', 'err')
                    partial = getattr(e, 'partial', '')
                    if partial and len(partial) > 200:
                        safe = re.sub(r'[\\/:*?"<>|\s]+', '_', case.key if case else '직접입력')[:60]   # 윈도 파일 이름에 못 쓰는 글자
                        pp = os.path.join(out_dir, datetime.now().strftime('%H%M%S') + f'_{safe}_미완성.md')
                        with open(pp, 'w', encoding='utf-8') as f:
                            f.write(partial)
                        log(f'  써진 부분까지 저장: {os.path.basename(pp)}', 'warn')
                    self._ui(lambda: self._prog_clear(key))
                    if '중지' in str(e):
                        q.put((idx, job)); return
                    if '로그인' in str(e):
                        q.put((idx, job))
                        busy[account] = False
                        if account == 3 and multi:   # ChatGPT는 그만두지 않고 30분마다 다시 시도
                            if self._wait_limit(key, 'ChatGPT', None, log,
                                                give_up=lambda: q.empty() and not any(busy.values()),
                                                why='로그인 필요 (Claude 계정은 계속)'):
                                continue
                            self._ui(lambda: self._prog_clear(key)); return
                        log(f'{_acc_name(account)} — 로그인이 풀려서 이 계정은 멈춥니다 (다른 계정은 계속)', 'err')
                        return
                    done_arts = proj.split_articles(partial or '')[:-1]
                    keep = proj.join_articles(done_arts) if done_arts else (saved or '')
                    if retry_or_fail(idx, job, tag, keep, str(e)):
                        continue
                    return

                # 원고가 덜 왔으면(예: 7편) 빠진 번호만 이어서 쓰기
                for attempt in range(0 if own else 2):
                    arts_raw = proj.split_articles(text)
                    have = {n for n, _ in arts_raw}
                    missing = [str(i) for i in range(1, per + 1) if str(i) not in have]
                    if not missing or self.gen_stop.is_set():
                        break
                    info = generator.last_info()
                    why = ('사용량 한도로 끊겼던 사례' if (saved and attempt == 0) else
                           f'종료: {info.get("stop", "?")}, 출력 {info.get("out_tokens") or "?"}토큰')
                    log(f'{tag} — {len(arts_raw)}편만 받음 ({why}) → {", ".join(missing)}번만 이어서 씁니다', 'warn')
                    try:
                        more = generator.write_missing(
                            p, case_text, missing, [b.strip().split('\n')[0] for _, b in arts_raw],
                            stop_flag=self.gen_stop, account=account,
                            progress=progress_fn(key, f'{tag} 이어 쓰기', time.time(), len(missing)))
                    except generator.LimitError as e:
                        text = None   # 받아 둔 원고째로 다른 계정에 넘김
                        handed = on_limit(idx, (title, case_text, case, proj.join_articles(arts_raw)), e.resets_at)
                        break
                    except Exception as e:
                        log(f'{tag} — 이어 쓰기 실패: {e}', 'err')
                        break
                    add = [(n, b) for n, b in proj.split_articles(more) if n in missing]
                    merged = dict(arts_raw); merged.update(add)
                    text = proj.join_articles(sorted(merged.items(), key=lambda x: int(x[0])))
                if text is None:
                    if handed:
                        continue
                    return

                case_id = case.case_id if case else ''
                issues = [] if own else proj.check_output(text, p, case_id)
                # 검사에 걸린 원고는 그 편만 다시 쓰기 (1회)
                if opts['autofix'] and not own:
                    bad = {}
                    for num, msg in issues:
                        if num and not msg.startswith('[경고]'):
                            bad.setdefault(num, []).append(msg)
                    if bad:
                        arts_raw = proj.split_articles(text)
                        titles = {n: b.strip().split('\n')[0] for n, b in arts_raw}
                        for num, probs in bad.items():
                            if self.gen_stop.is_set():
                                break
                            log(f'{tag} — # {num} 다시 쓰기 ({probs[0]})', 'warn')
                            try:
                                new = generator.rewrite_one(
                                    p, case_text, num, dict(arts_raw).get(num, ''),
                                    [t for n, t in titles.items() if n != num], probs,
                                    stop_flag=self.gen_stop, account=account,
                                    progress=progress_fn(key, f'{tag} # {num} 다시 쓰기', time.time(), 1))
                                nb = proj.split_articles(new)
                                if nb:
                                    arts_raw = [(n, nb[0][1] if n == num else b) for n, b in arts_raw]
                            except Exception as e:
                                log(f'{tag} — # {num} 다시 쓰기 실패: {e}', 'err')
                        text = proj.join_articles(arts_raw)
                        issues = proj.check_output(text, p, case_id)
                # 지침 자체 형식: 금지문구 걸린 글만 다시 쓰기 (1회)
                if opts['autofix'] and own:
                    arts_raw = proj.split_own(text)
                    bad = {n: proj.banned_hits(b, p) for n, b in arts_raw}
                    bad = {n: w for n, w in bad.items() if w}
                    for num, words in bad.items():
                        if self.gen_stop.is_set():
                            break
                        log(f'{tag} — 글{num} 다시 쓰기 (금지문구 "{words[0]}")', 'warn')
                        try:
                            new = generator.rewrite_one(
                                p, case_text, num, dict(arts_raw).get(num, ''),
                                [proj.own_title(b) for n, b in arts_raw if n != num],
                                [f'금지 문구 "{w}" 포함 — 절대 쓰지 말 것' for w in words],
                                stop_flag=self.gen_stop, account=account,
                                progress=progress_fn(key, f'{tag} 글{num} 다시 쓰기', time.time(), 1))
                            nb = proj.split_own(new)
                            if nb:
                                arts_raw = [(n, nb[0][1] if n == num else b) for n, b in arts_raw]
                        except Exception as e:
                            log(f'{tag} — 글{num} 다시 쓰기 실패: {e}', 'err')
                    if bad:
                        text = proj.join_own(arts_raw)
                for num, msg in issues:
                    log(f'  ⚠ {"# " + num + " " if num else ""}{msg}', 'warn')

                stamp = datetime.now().strftime('%H%M%S')
                safe = re.sub(r'[\\/:*?"<>|\s]+', '_', case.key if case else '직접입력')[:60]   # 윈도 파일 이름에 못 쓰는 글자
                fpath = os.path.join(out_dir, f'{stamp}_{safe}.md')
                with open(fpath, 'w', encoding='utf-8') as f:
                    f.write(text)

                arts = ArticleParser.parse(text)
                if not arts:
                    log(f'{tag}: 원고 형식을 읽지 못했습니다 (받은 글 앞부분: {text.strip()[:80]!r}) → '
                        f'{os.path.basename(fpath)}', 'err')
                    self._ui(lambda: self._prog_clear(key))
                    if retry_or_fail(idx, job, tag, '', '원고 형식을 읽지 못함'):
                        continue
                    return
                if own and len(arts) != per:
                    log(f'  ⚠ 원고 {len(arts)}편 (목표 {per}편)', 'warn')
                if own:   # 지침 자체 형식: 번호별 검사는 못 하지만 금지문구는 알려 줌
                    for wd in (p.settings.get('검사') or {}).get('금지문구', []):
                        hit = [a['title'][:20] for a in arts if wd and wd in a.get('title', '') + a.get('raw_content', '')]
                        if hit:
                            log(f'  ⚠ 금지문구 "{wd}" {len(hit)}편: {", ".join(hit[:3])}{" …" if len(hit) > 3 else ""}', 'warn')
                meta = case_meta(case, case_text)
                group = f'{stamp}_{safe}'
                for a in arts:
                    a['meta'] = meta
                    kw = re.search(rf"(?m)^# {a.get('number')}: (\S+)$", case_text or '')   # 원고별 배정 키워드
                    if kw:
                        a['meta'] = dict(meta, 키워드=proj.keyword_tag(kw.group(1)))
                    a['real_table'] = proj.real_table(p)
                    a['gen'] = {'project': p.name, 'case_text': case_text, 'account': account,
                                'group': group, 'file': fpath}
                self._ui(lambda a=arts: self._add_articles(a))

                self._ui(lambda: (self._prog_clear(key), self._show_acc(account)))
                if auto_export:
                    log(f'{tag} — 원고 완료 ({len(arts)}편) · OneNote 넣기 대기열로', 'ok')
                    export_q.put((arts, case, tag, t0))
                else:
                    done_case(arts, case, tag, t0, True)

        def done_case(arts, case, tag, t0, exported):
            if case and exported:
                with lock:
                    excel_source.record_usage(p.name, case)
            sec = int(time.time() - t0)
            log(f'{tag} 완료 ({len(arts)}편 · {sec // 60}분 {sec % 60:02d}초)', 'ok')
            finish(True)

        def exporter():
            """OneNote 넣기 전담. 작업자는 여기서 기다리지 않음"""
            while True:
                item = export_q.get()
                if item is None:
                    return
                arts, case, tag, t0 = item
                te = time.time()
                def ex_cb(i, n, art, tag=tag, te=te):
                    s = int(time.time() - te)
                    left = export_q.qsize()
                    more = f'  ·  뒤에 {left}건 대기' if left else ''
                    self._ui(lambda: self._prog_set(
                        'export', f'OneNote  ·  {tag} 넣는 중 {i}/{n}편  ·  {s // 60}분 {s % 60:02d}초{more}', i / n))
                try:
                    res = self._export_articles(arts, opts['prefix'], opts['keyword'],
                                                opts['footers'], opts['add_footer'], progress_cb=ex_cb)
                    exported = res['fail'] == 0
                    if not exported:
                        log(f"{tag} — OneNote {res['fail']}편 실패 (글 목록에서 다시 내보내기)", 'err')
                except Exception as e:
                    exported = False
                    log(f'{tag} — OneNote 넣기 실패: {e} (글 목록에서 다시 내보내기)', 'err')
                self._ui(lambda: self._prog_clear('export'))
                done_case(arts, case, tag, t0, exported)

        def run_worker(a):
            # 예상 못 한 오류로 작업자가 조용히 죽으면 진행 줄이 멈춘 채 남고 사례도 사라짐 → 기록하고 계속
            import traceback
            while True:
                try:
                    worker(a)
                    return
                except Exception as e:
                    fn = '(저장 실패)'
                    try:
                        os.makedirs(app_config.LOG_DIR, exist_ok=True)
                        fn = os.path.join(app_config.LOG_DIR, datetime.now().strftime('오류_%Y%m%d_%H%M%S.txt'))
                        with open(fn, 'w', encoding='utf-8') as f:
                            f.write(f'{_acc_name(a)} · 사례 {cur.get(a, ("?", ("?",)))[1][0]}\n\n{traceback.format_exc()}')
                    except Exception:
                        pass
                    self._ui(lambda: self._prog_clear(a))
                    got = cur.pop(a, None)
                    why = f'{type(e).__name__}: {e}'[:120]
                    if got:
                        idx, job = got
                        crashes[idx] = crashes.get(idx, 0) + 1
                        if crashes[idx] < 2:
                            q.put((idx, tuple(job[:3])))
                            log(f'{_acc_name(a)} [{idx}/{total}] {job[0]} — 오류로 끊겨서 다시 씁니다 ({why}) · '
                                f'원인 기록: logs\\{os.path.basename(fn)}', 'err')
                        else:
                            stats['failed'].append(tuple(job[:3]) + ('', '오류: ' + why))
                            finish(False)
                            log(f'{_acc_name(a)} [{idx}/{total}] {job[0]} — 같은 오류가 또 나서 건너뜀 ({why}) · '
                                f'원인 기록: logs\\{os.path.basename(fn)}', 'err')
                    else:
                        log(f'{_acc_name(a)} — 오류 ({why}) · 원인 기록: logs\\{os.path.basename(fn)}', 'err')
                    if self.gen_stop.is_set():
                        return
                finally:
                    busy[a] = False   # 예외로 죽어도 다른 계정이 기다리지 않게
        running = [True]

        def watchdog():
            """진행 줄이 한동안 안 바뀌면(작업 스레드가 어딘가에 걸림) 모든 스레드의 위치를 logs에 남김"""
            import sys, traceback
            dumped = set()
            while running[0]:
                time.sleep(min(30, STUCK_SEC / 3))
                now = time.time()
                for k in list(self.prog_rows):
                    age = now - self.prog_beat.get(k, now)
                    if age < (STUCK_SEC + 240 if k == 'export' else STUCK_SEC) or (k, int(self.prog_beat.get(k, 0))) in dumped:
                        continue
                    dumped.add((k, int(self.prog_beat.get(k, 0))))
                    names = {t.ident: t.name for t in threading.enumerate()}
                    dump = '\n\n'.join(f'--- {names.get(tid, tid)}\n' + ''.join(traceback.format_stack(fr))
                                        for tid, fr in sys._current_frames().items())
                    try:
                        os.makedirs(app_config.LOG_DIR, exist_ok=True)
                        fn = os.path.join(app_config.LOG_DIR, datetime.now().strftime('멈춤_%Y%m%d_%H%M%S.txt'))
                        with open(fn, 'w', encoding='utf-8') as f:
                            f.write(f'멈춘 줄: {k} · {int(age)}초째 그대로\n\n{dump}')
                    except Exception:
                        fn = '(저장 실패)'
                    who = 'OneNote 넣기' if k == 'export' else _acc_name(k) if k in accounts else str(k)
                    log(f'⚠ {who} 진행 표시가 {int(age) // 60}분째 그대로 — 원인 기록: logs\\{os.path.basename(fn)}', 'err')
        threading.Thread(target=watchdog, daemon=True, name='감시').start()
        ex_t = threading.Thread(target=exporter, daemon=True, name='OneNote 넣기')
        ex_t.start()
        threads = [threading.Thread(target=run_worker, args=(a,), daemon=True, name=_acc_name(a)) for a in accounts]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        export_q.put(None)                # 남은 OneNote 넣기를 다 끝낸 뒤에 마무리 (계속 돌리기가 같은 사례를 또 집지 않게)
        ex_t.join()
        running[0] = False
        while not q.empty():              # 계정이 멈춰서 못 쓴 사례
            try:
                j = q.get_nowait()[1]
                if (self.gen_stop.is_set() or self.gen_soft.is_set()) and len(j) < 5:
                    j = tuple(j[:3]) + ((j[3] if len(j) > 3 else ''), '[중지]로 안 씀')
                stats['failed'].append(j)
            except Exception:
                break
        stats['end'] = datetime.now()
        self._ui(lambda: self._generate_done(stats['ok'], len(stats['failed']), stats))

    def _add_articles(self, arts):
        self.articles.extend(arts)
        self._rebuild_checks()
        self.count_lbl.config(text=f'{len(self.articles)}개')

    def _sleep_with_progress(self, key, label, seconds):
        """재시도 대기 (중지 누르면 False)"""
        end = time.time() + seconds
        at = datetime.fromtimestamp(end).strftime('%H:%M')
        while time.time() < end:
            if self.gen_stop.is_set() or self.gen_soft.is_set():
                return False
            left = int(end - time.time())
            self._ui(lambda left=left: self._prog_set(key, f'{label} · {at}에 다시 시작 (남은 {left // 60}분 {left % 60:02d}초)', 0.0))
            time.sleep(2)
        return True

    def _generate_done(self, ok, fail, stats=None):
        self.generating = False
        st = stats or {}
        self.failed_jobs = list(st.get('failed', []))
        if self.ai_win and self.ai_win.winfo_exists():
            self.retry_btn.config(state=tk.NORMAL if self.failed_jobs else tk.DISABLED,
                                  text=f'실패한 것 다시 시도 ({len(self.failed_jobs)})' if self.failed_jobs
                                  else '실패한 것 다시 시도')
        if st.get('start'):
            summary = (f"작업 요약 · {st['start']:%m/%d %H:%M} 시작 → {st.get('end', datetime.now()):%H:%M} 끝 · "
                       f"성공 {ok}건 · 실패 {fail}건 · 자동 재시도 {st.get('retry', 0)}번 · 한도 대기 {st.get('wait', 0)}번")
            self._ai_log_msg(summary, 'ok' if not fail else 'warn')
            for job in self.failed_jobs:
                why = job[4] if len(job) > 4 else '계정이 멈춰서(한도·로그인) 못 씀'
                self._ai_log_msg(f'  실패/남음: {job[0]}' + (f" ({job[2].key})" if job[2] else '') + f' — {why[:100]}', 'warn')
            if self.continuous and not self.gen_stop.is_set():
                # 계속 돌리기: 실패한 사례도 '안 쓴 사례'로 남아 있어 다음 묶음에서 다시 잡힘
                n = self.continuous
                self._ai_log_msg(f'🔁 계속 돌리기 — 1분 뒤 안 쓴 사례 {n}건 이어서 시작 (멈추려면 [중지] 또는 예약 취소)', 'inf')
                _keep_awake(True)
                self.root.after(CONTINUE_SEC * 1000, self._continue_next)
            # 실패가 있으면 20분 뒤 실패한 것만 자동으로 다시 (최대 2번) — 밤새 돌릴 때 멈추지 않게
            elif self.failed_jobs and not self.gen_stop.is_set() and not self.gen_soft.is_set() and self._auto_round < AUTO_RETRY_ROUNDS:
                self._auto_round += 1
                at = datetime.fromtimestamp(time.time() + AUTO_RETRY_SEC).strftime('%H:%M')
                self._ai_log_msg(f'{at}에 실패한 {len(self.failed_jobs)}건을 자동으로 다시 시도합니다 '
                                 f'({self._auto_round}/{AUTO_RETRY_ROUNDS}) — 지금 하려면 [실패한 것 다시 시도]', 'warn')
                _keep_awake(True)
                rid = self.root.after(AUTO_RETRY_SEC * 1000, lambda: self._auto_retry())
                self._auto_retry_job = rid
            if hasattr(self, 'last_run_lbl') and self.last_run_lbl.winfo_exists():
                self.last_run_lbl.config(text=f"마지막 작업: {st['start']:%m/%d %H:%M} · 성공 {ok} · 실패 {fail}",
                                         fg=C['green'] if not fail else C['orange'])
        if not self.schedule and not self.continuous:
            _keep_awake(False)
        self._prog_clear()
        if self.ai_win and self.ai_win.winfo_exists():
            self.gen_btn.config(state=tk.NORMAL, text='원고 생성')
            self.stop_btn.config(state=tk.DISABLED)
        if self.is_connected:
            self.export_btn.config(state=tk.NORMAL)
        self.prog_status.config(text='')
        self._set_status(f'AI 생성 완료: {ok}건', C['green'] if not fail else C['orange'])
        self._fill_cases()
        try:
            self.root.bell()
        except Exception:
            pass

    # ── 링크 기록 (엑셀 + OneNote 페이지) ──

    def _full_title(self, art):
        pre = fill_template(self.prefix_var.get().strip(), art.get('meta'))
        return (pre + ' ' if pre else '') + art.get('title', '')

    def _link_dialog(self):
        """OneNote 섹션의 페이지를 직접 읽어서 링크 기록 — 매크로를 껐다 켜도, 예전 페이지도 언제든 가능"""
        if not self.is_connected:
            messagebox.showwarning('링크 기록', 'OneNote가 연결되어 있어야 합니다.'); return
        w = tk.Toplevel(self.root)
        w.title('링크 기록')
        w.geometry('960x640')
        w.configure(bg=C['bg'])
        w.transient(self.root)
        top = self._card(w, '링크 기록')
        bar = tk.Frame(top, bg=C['white']); bar.pack(fill=tk.X, padx=12, pady=8)
        tk.Label(bar, text='섹션', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9, anchor='w').pack(side=tk.LEFT)
        sec_var = tk.StringVar(value=self.section_var.get() if self.section_var.get() in self._section_map
                               else (next(iter(self._section_map), '')))
        sec_dd = self._dropdown(bar, width=30, var=sec_var, command=lambda: load())
        sec_dd.set_values(list(self._section_map.keys()))
        sec_var.set(sec_var.get())
        sec_dd.pack(side=tk.LEFT, padx=(6, 12))
        tk.Label(bar, text='찾기', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        q_var = tk.StringVar()
        qe = tk.Entry(bar, textvariable=q_var, font=(F, 9), width=18, relief=tk.FLAT, bg=C['bg'])
        qe.pack(side=tk.LEFT, padx=6, ipady=3)
        self._small_btn(bar, '↻ 다시 불러오기', lambda: load()).pack(side=tk.RIGHT)

        # 기록 엑셀 형식 설정 (자동 저장)
        cfgr = tk.Frame(top, bg=C['white']); cfgr.pack(fill=tk.X, padx=12, pady=(0, 8))
        tk.Label(cfgr, text='아이디', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9, anchor='w').pack(side=tk.LEFT)
        id_var = tk.StringVar(value=CONFIG.get('lawtalk_id', ''))
        tk.Entry(cfgr, textvariable=id_var, font=(F, 9), width=12, relief=tk.FLAT, bg=C['bg']
                 ).pack(side=tk.LEFT, padx=(6, 12), ipady=3)
        tk.Label(cfgr, text='숨길 제목', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        hide_var = tk.StringVar(value=CONFIG.get('link_hide_prefix', '사용'))
        tk.Entry(cfgr, textvariable=hide_var, font=(F, 9), width=14, relief=tk.FLAT, bg=C['bg']
                 ).pack(side=tk.LEFT, padx=(6, 4), ipady=3)
        hide_var.trace_add('write', lambda *a: show_later())
        strip_var = tk.BooleanVar(value=bool(CONFIG.get('title_strip_result', False)))
        tk.Checkbutton(cfgr, text='끝의 결과 괄호 빼기', variable=strip_var, font=(F, 9), bg=C['white'],
                       activebackground=C['white'], selectcolor=C['white']).pack(side=tk.LEFT, padx=10)
        dash_var = tk.BooleanVar(value=bool(CONFIG.get('link_strip_dash', True)))
        tk.Checkbutton(cfgr, text='OneNote 제목 정리', variable=dash_var, font=(F, 9), bg=C['white'],
                       activebackground=C['white'], selectcolor=C['white']).pack(side=tk.LEFT)
        dr = tk.Frame(top, bg=C['white']); dr.pack(fill=tk.X, padx=12, pady=(0, 8))
        tk.Label(dr, text='날짜 없는 글', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9, anchor='w').pack(side=tk.LEFT)
        _now = datetime.now()
        date_var = tk.StringVar(value=f'{_now.month}/{_now.day}')
        tk.Entry(dr, textvariable=date_var, font=(F, 9), width=8, relief=tk.FLAT, bg=C['bg'], justify='center'
                 ).pack(side=tk.LEFT, padx=6, ipady=3)
        date_lbl = tk.Label(dr, text='', font=(F, 9), bg=C['white'], fg=C['accent'])
        date_lbl.pack(side=tk.LEFT)
        def _date_show(*_):
            d = excel_source.parse_date_label(date_var.get())
            date_lbl.config(text=f'→ {d}' if d else '→ 날짜 형식 확인 (예: 11/25)',
                            fg=C['accent'] if d else C['red'])
        date_var.trace_add('write', _date_show); _date_show()
        cfgr = tk.Frame(top, bg=C['white']); cfgr.pack(fill=tk.X, padx=12, pady=(0, 8))
        xl_var = tk.StringVar(value=CONFIG.get('upload_xlsx') or app_config.UPLOAD_XLSX)
        def pick_xl():
            pth = filedialog.asksaveasfilename(parent=w, title='링크를 이어서 기록할 엑셀 (기존 파일 선택 또는 새 이름)',
                                               defaultextension='.xlsx',
                                               initialfile=os.path.basename(xl_var.get()),
                                               filetypes=[('엑셀', '*.xlsx')], confirmoverwrite=False)
            if pth:
                xl_var.set(pth); xl_lbl.config(text=os.path.basename(pth))
        tk.Label(cfgr, text='기록 엑셀', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9, anchor='w').pack(side=tk.LEFT)
        xl_lbl = tk.Label(cfgr, text=os.path.basename(xl_var.get()), font=(F, 9), bg=C['white'], fg=C['text'])
        xl_lbl.pack(side=tk.LEFT, padx=6)
        self._small_btn(cfgr, '바꾸기', pick_xl).pack(side=tk.LEFT)

        lc = tk.Frame(w, bg=C['white'], highlightbackground=C['light'], highlightthickness=1)
        lc.pack(fill=tk.BOTH, expand=True, padx=12, pady=(8, 0))
        hdr = tk.Frame(lc, bg=C['bg']); hdr.pack(fill=tk.X, padx=1, pady=1)
        for t, wd in (('날짜', 8), ('사건번호', 12), ('OneNote 페이지 제목', 46), ('링크', 30)):
            tk.Label(hdr, text=t, font=(F, 9, 'bold'), bg=C['bg'], fg=C['subtext'], width=wd,
                     anchor='w').pack(side=tk.LEFT, padx=(8, 0), pady=5)
        wrap = tk.Frame(lc, bg=C['white']); wrap.pack(fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(wrap); sb.pack(side=tk.RIGHT, fill=tk.Y)
        cv = tk.Canvas(wrap, bg=C['white'], highlightthickness=0, yscrollcommand=sb.set)
        cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True); sb.config(command=cv.yview)
        inner = tk.Frame(cv, bg=C['white'])
        cv.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>', lambda e: cv.config(scrollregion=cv.bbox('all')))
        wheel = lambda e: cv.yview_scroll(-1 * (e.delta // 120), 'units')
        cv.bind('<Enter>', lambda e: cv.bind_all('<MouseWheel>', wheel))
        cv.bind('<Leave>', lambda e: cv.unbind_all('<MouseWheel>'))
        status = tk.Label(w, text='', font=(F, 9), bg=C['bg'], fg=C['subtext'])
        st = {'pages': [], 'typed': {}}   # typed: 페이지ID → 입력한 링크 (필터 바뀌어도 유지, link_draft.json에 임시 저장)
        rows = []

        draft_path = os.path.join(app_config.APP_DIR, 'link_draft.json')

        def load_draft():
            try:
                import json
                with open(draft_path, encoding='utf-8') as f:
                    return {k: v for k, v in json.load(f).items() if v}
            except Exception:
                return {}

        def write_draft():
            import json
            try:
                with open(draft_path, 'w', encoding='utf-8') as f:
                    json.dump({k: v for k, v in st['typed'].items() if v}, f, ensure_ascii=False)
            except Exception:
                pass

        def keep_draft():
            remember(); write_draft()
            n = sum(1 for v in st['typed'].values() if v)
            if n and status.winfo_exists():
                status.config(text=f'임시 저장됨 · 아직 안 넣은 링크 {n}개 (창을 닫아도 남음, [저장]해야 OneNote·엑셀에 들어감)',
                              fg=C['subtext'])

        pending = {'job': None}

        def show_later():
            """찾기·숨길 제목은 글자 칠 때마다 다시 그리면 느림 → 입력이 0.4초 멈추면 한 번만 다시 그림"""
            if pending['job']:
                w.after_cancel(pending['job'])
            pending['job'] = w.after(400, lambda: (pending.update(job=None), show()))

        def hides():
            return [x.strip() for x in hide_var.get().split(',') if x.strip()]

        def remember():
            for pg, e in rows:
                if e.winfo_exists() and e.cget('state') != 'disabled':
                    st['typed'][pg['id']] = e.get().strip()

        def show():
            remember()
            for c in inner.winfo_children():
                c.destroy()
            rows.clear()
            q = q_var.get().strip()
            n = 0
            for pg in st['pages']:
                if not pg['title'] or set(pg['title']) <= set('ㅡ-─ '):
                    continue   # 구분선 페이지
                if pg.get('skipped') or any(pg['title'].lstrip().startswith(h) for h in hides()):
                    continue   # 예) '사용'으로 시작 = 이미 올린 글 (ㅡ 지워진 것)
                if q and q not in pg['title'] and q not in pg['case_no']:
                    continue
                if n:
                    tk.Frame(inner, bg=C['bg'], height=1).pack(fill=tk.X)   # 줄 사이 얇은 구분선
                r = tk.Frame(inner, bg=C['white']); r.pack(fill=tk.X, pady=3)
                td = excel_source.title_date(pg['title'])
                tk.Label(r, text=td or '—', font=(F, 9), bg=C['white'], width=8, anchor='w',
                         fg=C['text'] if td else '#94a3b8').pack(side=tk.LEFT, padx=(8, 0))
                tk.Label(r, text=pg['case_no'] or '-', font=(F, 9), bg=C['white'], width=12,
                         anchor='w').pack(side=tk.LEFT, padx=(8, 0))
                t = pg['title']
                tk.Label(r, text=t[:44] + ('…' if len(t) > 44 else ''), font=(F, 9), bg=C['white'],
                         fg=C['subtext'] if pg['link'] else C['text'],
                         width=46, anchor='w').pack(side=tk.LEFT, padx=(8, 0))
                e = tk.Entry(r, font=(F, 9), width=30, relief=tk.FLAT, bg=C['bg'])
                e.pack(side=tk.LEFT, ipady=3, padx=(8, 0))
                if pg['link']:
                    e.insert(0, pg['link'])
                    e.config(state='disabled', disabledbackground=C['white'], disabledforeground=C['subtext'])
                else:
                    e.insert(0, st['typed'].get(pg['id'], ''))
                    # 넣는 즉시 임시 저장 → 실수로 창을 닫거나 프로그램이 꺼져도 다시 열면 그대로
                    e.bind('<KeyRelease>', lambda ev: w.after(50, keep_draft))
                    e.bind('<<Paste>>', lambda ev: w.after(50, keep_draft))
                    e.bind('<FocusOut>', lambda ev: keep_draft())
                rows.append((pg, e))
                n += 1
            cv.yview_moveto(0)
            linked = sum(1 for p in st['pages'] if p['link'])
            status.config(text=f'보이는 글 {n}개 / 전체 {len(st["pages"])}개 (링크 들어간 글 {linked}개)',
                          fg=C['subtext'])

        q_var.trace_add('write', lambda *a: show_later())

        def load():
            name = sec_var.get()
            sec = self._section_map.get(name)
            if not sec:
                status.config(text='섹션을 고르세요.'); return
            remember()
            status.config(text='OneNote에서 페이지 목록 받는 중…', fg=C['orange'])
            skip = hides()   # 숨길 제목('사용…')은 목록에서만 숨김 (화면 변수는 스레드 밖에서 읽기)
            t0 = time.time()
            def prog(i, n):
                el = time.time() - t0
                left = int(el / i * (n - i)) if i else 0
                tail = f' · 남은 약 {left // 60}분 {left % 60:02d}초' if left >= 60 else (f' · 남은 약 {left}초' if left else '')
                self._ui(lambda: status.winfo_exists() and status.config(
                    text=f'OneNote에서 페이지 읽는 중 {i}/{n}{tail}',
                    fg=C['orange']))
            def work():
                try:
                    pages = self.onenote.list_pages(sec.id, progress=prog, skip_prefixes=skip)
                except Exception as ex:
                    msg = str(ex)
                    self._ui(lambda: status.winfo_exists() and status.config(text=f'불러오기 실패: {msg[:80]}', fg=C['red']))
                    return
                def done():
                    if w.winfo_exists():
                        remember()
                        for k, v in load_draft().items():
                            st['typed'].setdefault(k, v)   # 지난번에 넣다 만 링크 되살리기
                        st['pages'] = pages; show()
                        ids = {p['id'] for p in pages if not p['link']}
                        back = sum(1 for k, v in st['typed'].items() if v and k in ids)
                        if back:
                            status.config(text=status.cget('text') + f' · 지난번에 넣다 만 링크 {back}개 되살림', fg=C['accent'])
                self._ui(done)
            threading.Thread(target=work, daemon=True).start()

        def save():
            remember()
            items = []
            for pg in st['pages']:
                url = st['typed'].get(pg['id'], '')
                if url and not pg['link']:
                    if not re.match(r'^https?://', url):
                        messagebox.showwarning('링크 기록', f'주소 형식이 아닙니다:\n{url}', parent=w); return
                    items.append((pg, url))
            if not items:
                status.config(text='새로 넣은 링크가 없습니다.', fg=C['subtext']); return
            words = []
            set_date = excel_source.parse_date_label(date_var.get())
            if not set_date and any(not excel_source.title_date(pg['title']) for pg, _ in items):
                messagebox.showwarning('링크 기록', "날짜가 없는 글이 있습니다. '날짜 없는 글에 넣을 날짜'를 11/25 처럼 넣어 주세요.",
                                       parent=w); return
            plan = []
            for pg, u in items:
                new_t, added = excel_source.upload_title(pg['title'], set_date)
                d = excel_source.title_date(pg['title']) or set_date
                plan.append((pg, u, new_t if dash_var.get() else pg['title'], added and dash_var.get(), d))
            CONFIG.update({'lawtalk_id': id_var.get().strip(), 'link_hide_prefix': hide_var.get().strip(),
                           'title_strip_result': bool(strip_var.get()), 'link_strip_dash': bool(dash_var.get()),
                           'upload_xlsx': '' if xl_var.get() == app_config.UPLOAD_XLSX else xl_var.get()})
            app_config.save_config()
            try:
                n = excel_source.record_upload(xl_var.get(), [
                    {'날짜': d,   # 제목에 적힌 날짜, 없으면 설정한 날짜
                     '아이디': id_var.get().strip(), '사건번호': pg['case_no'], 'url': u,
                     '제목': excel_source.clean_title(new_t, words, strip_var.get())}
                    for pg, u, new_t, added, d in plan])
            except PermissionError:
                messagebox.showerror('링크 기록', f'{os.path.basename(xl_var.get())} 가 엑셀에서 열려 있어 저장하지 못했습니다.\n닫고 다시 저장하세요.', parent=w)
                return
            except ValueError as ex:
                messagebox.showerror('링크 기록', str(ex), parent=w); return
            except Exception as ex:
                messagebox.showerror('링크 기록', f'엑셀 저장 실패: {ex}', parent=w); return
            status.config(text=f'엑셀에 {n}건 기록. OneNote 페이지에 넣는 중…', fg=C['orange'])
            def work():
                ok = 0
                for pg, u, new_t, added, d in plan:
                    if self.onenote.add_link(pg['id'], u, strip_dash=dash_var.get(),
                                             new_title=new_t if added else None):
                        pg['link'] = u; ok += 1
                        if dash_var.get():
                            pg['title'] = new_t
                        st['typed'].pop(pg['id'], None)
                write_draft()   # 넣은 것은 임시 저장에서 지움
                msg = f'엑셀 {n}건 · OneNote {ok}건 기록 완료'
                if ok < len(items):
                    msg += f' ({len(items) - ok}건은 OneNote에 못 넣음 — 페이지가 지워졌는지 확인)'
                self._ui(lambda: (w.winfo_exists() and (show(), status.config(text=msg, fg=C['green'])),
                                  self._log(msg, 'ok')))
            threading.Thread(target=work, daemon=True).start()

        def export():
            self._link_export(w, st, id_var.get().strip(), strip_var.get(), xl_var.get())

        bf = tk.Frame(w, bg=C['bg']); bf.pack(fill=tk.X, padx=12, pady=10, side=tk.BOTTOM, before=lc)
        _btn(bf, '저장', save, bg=C['accent'], fs=10, px=24, py=6).pack(side=tk.RIGHT)
        tk.Button(bf, text='⬇ 링크 내려받기', command=export, font=(F, 9), bg=C['light'], relief=tk.FLAT,
                  padx=12, pady=5, cursor='hand2').pack(side=tk.LEFT)

        tk.Button(bf, text='기록 엑셀 열기',
                  command=lambda: app_config.open_file(xl_var.get()) or
                  status.config(text='아직 기록이 없습니다.', fg=C['subtext']),
                  font=(F, 9), bg=C['light'], relief=tk.FLAT, padx=12, pady=5, cursor='hand2').pack(side=tk.RIGHT, padx=6)
        status.pack(side=tk.BOTTOM, anchor='w', padx=14, before=lc)
        load()

    def _link_export(self, parent, st, user_id, strip_result, xl_path):
        """이미 링크가 들어간 글 중 원하는 것만(체크·기간·찾기) 골라 엑셀로 내려받기"""
        linked = []
        for pg in st['pages']:
            if pg['link']:
                d, lab = excel_source.page_date(pg['title'], pg['time'])
                linked.append((pg, d, lab))
        if not linked:
            messagebox.showinfo('링크 내려받기', '이 섹션에는 링크가 들어간 글이 없습니다.', parent=parent); return
        w = tk.Toplevel(parent)
        w.title('링크 내려받기'); w.geometry('900x600'); w.configure(bg=C['bg']); w.transient(parent)
        top = self._card(w, '링크 내려받기')
        r1 = tk.Frame(top, bg=C['white']); r1.pack(fill=tk.X, padx=12, pady=(8, 4))
        tk.Label(r1, text='기간', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        a_var, b_var = tk.StringVar(), tk.StringVar()
        tk.Entry(r1, textvariable=a_var, font=(F, 9), width=8, relief=tk.FLAT, bg=C['bg'], justify='center'
                 ).pack(side=tk.LEFT, padx=(6, 4), ipady=3)
        tk.Label(r1, text='~', font=(F, 9), bg=C['white']).pack(side=tk.LEFT)
        tk.Entry(r1, textvariable=b_var, font=(F, 9), width=8, relief=tk.FLAT, bg=C['bg'], justify='center'
                 ).pack(side=tk.LEFT, padx=4, ipady=3)
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        def md(d): return f'{d.month}/{d.day}'
        def quick(a, b):
            a_var.set(md(a) if a else ''); b_var.set(md(b) if b else '')
        mon = today - timedelta(days=today.weekday())
        first = today.replace(day=1)
        prev_last = first - timedelta(days=1)
        for t, rng in (('오늘', (today, today)), ('이번 주', (mon, today)), ('지난주', (mon - timedelta(7), mon - timedelta(1))),
                       ('이번 달', (first, today)), ('지난달', (prev_last.replace(day=1), prev_last)), ('전체', (None, None))):
            self._small_btn(r1, t, lambda rng=rng: quick(*rng)).pack(side=tk.LEFT, padx=(6 if t == '오늘' else 2, 0))
        r2 = tk.Frame(top, bg=C['white']); r2.pack(fill=tk.X, padx=12, pady=(0, 8))
        tk.Label(r2, text='찾기', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT)
        f_var = tk.StringVar()
        tk.Entry(r2, textvariable=f_var, font=(F, 9), width=24, relief=tk.FLAT, bg=C['bg']
                 ).pack(side=tk.LEFT, padx=6, ipady=3)
        self._small_btn(r2, '전체 해제', lambda: set_all(False)).pack(side=tk.RIGHT)
        self._small_btn(r2, '보이는 것 전체 선택', lambda: set_all(True)).pack(side=tk.RIGHT, padx=4)

        lf = tk.Frame(w, bg=C['white'], highlightbackground=C['light'], highlightthickness=1)
        lf.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
        hdr = tk.Frame(lf, bg=C['bg']); hdr.pack(fill=tk.X, padx=1, pady=1)
        for t, wd in (('', 3), ('날짜', 8), ('사건번호', 12), ('제목', 50), ('링크', 22)):
            tk.Label(hdr, text=t, font=(F, 9, 'bold'), bg=C['bg'], fg=C['subtext'], width=wd, anchor='w'
                     ).pack(side=tk.LEFT, padx=(6, 0), pady=4)
        wrap = tk.Frame(lf, bg=C['white']); wrap.pack(fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(wrap); sb.pack(side=tk.RIGHT, fill=tk.Y)
        cv = tk.Canvas(wrap, bg=C['white'], highlightthickness=0, yscrollcommand=sb.set)
        cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True); sb.config(command=cv.yview)
        inner = tk.Frame(cv, bg=C['white'])
        cv.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>', lambda e: cv.config(scrollregion=cv.bbox('all')))
        wheel = lambda e: cv.yview_scroll(-1 * (e.delta // 120), 'units')
        cv.bind('<Enter>', lambda e: cv.bind_all('<MouseWheel>', wheel))
        cv.bind('<Leave>', lambda e: cv.unbind_all('<MouseWheel>'))
        status = tk.Label(w, text='', font=(F, 9), bg=C['bg'], fg=C['subtext'])
        shown = []                 # 지금 보이는 [(pg, 날짜글자, 체크 변수)]
        checked = set()            # 체크한 페이지 ID (기간·찾기를 바꿔도 유지)

        def count():
            status.config(text=f'보이는 글 {len(shown)}개 · 선택 {len(checked)}개 (전체 링크 {len(linked)}개) '
                               f'— 체크한 것만 저장합니다.', fg=C['text'])

        def set_all(on):
            for pg, _, v in shown:
                v.set(on); (checked.add if on else checked.discard)(pg['id'])
            count()

        row_of, drag = {}, {'on': True}
        def _row(wdg):
            while wdg is not None and str(wdg) not in row_of:
                wdg = wdg.master
            return row_of.get(str(wdg)) if wdg is not None else None
        def _set(hit):
            pg, v = hit
            if v.get() != drag['on']:
                v.set(drag['on']); (checked.add if drag['on'] else checked.discard)(pg['id']); count()
        def drag_start(e):
            hit = _row(e.widget)
            if hit:
                drag['on'] = not hit[1].get(); _set(hit)
            return 'break'
        def drag_move(e):
            y = e.y_root - cv.winfo_rooty()
            if y < 0: cv.yview_scroll(-1, 'units')            # 창 밖으로 끌면 그쪽으로 스크롤
            elif y > cv.winfo_height(): cv.yview_scroll(1, 'units')
            hit = _row(w.winfo_containing(e.x_root, min(max(e.y_root, cv.winfo_rooty() + 2),
                                                        cv.winfo_rooty() + cv.winfo_height() - 2)))
            if hit: _set(hit)
            return 'break'

        def show(*_):
            for c in inner.winfo_children():
                c.destroy()
            shown.clear(); row_of.clear()
            a_t, b_t = a_var.get().strip(), b_var.get().strip()
            da = excel_source.label_to_date(a_t) if a_t else None
            db = excel_source.label_to_date(b_t) if b_t else None
            if (a_t and not da) or (b_t and not db):
                status.config(text='기간 형식을 확인하세요 (예: 11/1 ~ 11/30).', fg=C['red']); return
            if da and db and da > db:
                da, db = db, da
            q = f_var.get().strip()
            for pg, d, lab in linked:
                if (da or db) and not d:
                    continue
                if da and d < da or db and d > db:
                    continue
                if q and q not in pg['title'] and q not in pg['case_no'] and q not in pg['link']:
                    continue
                v = tk.BooleanVar(value=pg['id'] in checked)
                def tog(v=v, pid=pg['id']):
                    (checked.add if v.get() else checked.discard)(pid); count()
                r = tk.Frame(inner, bg=C['white']); r.pack(fill=tk.X, pady=1)
                tk.Checkbutton(r, variable=v, command=tog, bg=C['white'], activebackground=C['white'],
                               selectcolor=C['white']).pack(side=tk.LEFT, padx=(4, 0))
                t = pg['title']
                for txt, wd in ((lab or '-', 8), (pg['case_no'] or '-', 12),
                                (t[:48] + ('…' if len(t) > 48 else ''), 50), (pg['link'][-26:], 22)):
                    tk.Label(r, text=txt, font=(F, 9), bg=C['white'], width=wd, anchor='w'
                             ).pack(side=tk.LEFT, padx=(6, 0))
                shown.append((pg, lab, v))
                row_of[str(r)] = (pg, v)
                for wdg in (r, *r.winfo_children()):   # 누른 채로 위아래로 끌면 지나간 줄을 모두 같은 상태로
                    wdg.bind('<ButtonPress-1>', drag_start)
                    wdg.bind('<B1-Motion>', drag_move)
                    wdg.bind('<ButtonRelease-1>', lambda e: 'break')
            cv.yview_moveto(0)
            count()

        for v in (a_var, b_var, f_var):
            v.trace_add('write', show)

        def save():
            sel = [(pg, lab) for pg, _, lab in linked if pg['id'] in checked]
            if not sel:
                status.config(text='내려받을 글을 체크하세요.', fg=C['red']); return
            pth = filedialog.asksaveasfilename(
                parent=w, title='저장할 엑셀 (새 이름 = 새 파일, 기존 파일 = 없는 것만 이어서 추가)',
                defaultextension='.xlsx', initialdir=os.path.dirname(os.path.abspath(xl_path)),
                initialfile=f'링크목록_{datetime.now():%Y%m%d}.xlsx', filetypes=[('엑셀', '*.xlsx')],
                confirmoverwrite=False)
            if not pth:
                return
            data = [{'날짜': lab, '아이디': user_id, '사건번호': pg['case_no'], 'url': pg['link'],
                     '제목': excel_source.clean_title(pg['title'], (), strip_result)} for pg, lab in sel]
            try:
                n = excel_source.record_upload(pth, data)
            except PermissionError:
                messagebox.showerror('링크 내려받기', f'{os.path.basename(pth)} 가 열려 있습니다. 닫고 다시 하세요.', parent=w)
                return
            except Exception as ex:
                messagebox.showerror('링크 내려받기', f'저장 실패: {ex}', parent=w); return
            msg = f'선택한 {len(sel)}개 중 {n}개를 {os.path.basename(pth)}에 저장' + \
                  (f' ({len(sel) - n}개는 이미 있음)' if n < len(sel) else '')
            status.config(text=msg, fg=C['green']); self._log(msg, 'ok')
            if messagebox.askyesno('링크 내려받기', msg + '\n\n파일을 열까요?', parent=w):
                app_config.open_file(pth)

        bf = tk.Frame(w, bg=C['bg']); bf.pack(fill=tk.X, padx=12, pady=10, side=tk.BOTTOM, before=lf)
        _btn(bf, '엑셀로 저장', save, bg=C['accent'], fs=10, px=24, py=6).pack(side=tk.RIGHT)
        status.pack(side=tk.BOTTOM, anchor='w', padx=14, before=lf)
        show()

    def _title_bulk_main(self):
        """메인 화면에서 바로: 창을 먼저 열고, 지금 고른 섹션의 제목을 읽어 채운다"""
        if not self.is_connected:
            messagebox.showwarning('제목 일괄 변경', 'OneNote가 연결되어 있지 않습니다.\nOneNote를 켠 뒤 매크로를 다시 시작하세요.')
            return
        sec = self._section_map.get(self.section_var.get())
        if not sec:
            messagebox.showwarning('제목 일괄 변경', '위의 [섹션]에서 OneNote 섹션을 먼저 고르세요.'); return
        st = {'pages': []}
        ui = {}
        def load_pages():
            if ui.get('loading'):
                ui['loading']()
            def work():
                try:
                    pages = self.onenote.list_titles(sec.id)
                except Exception as ex:
                    msg = str(ex)[:80]
                    self._ui(lambda: ui.get('failed') and ui['failed'](f'페이지 읽기 실패: {msg}')); return
                def done():
                    st['pages'][:] = pages
                    if ui.get('loaded'):
                        ui['loaded']()
                self._ui(done)
            threading.Thread(target=work, daemon=True).start()
        def scan(progress, done, failed):
            """본문 정리용: 모든 페이지 본문을 읽어 링크 목록 받기 (한 번 읽은 페이지는 캐시)"""
            def work():
                try:
                    pages = self.onenote.list_pages(sec.id, progress=progress)
                except Exception as ex:
                    msg = str(ex)[:120]
                    self._ui(lambda: failed(msg)); return
                self._ui(lambda: done(pages))
            threading.Thread(target=work, daemon=True).start()
        ui['scan'] = scan
        self._title_bulk(self.root, st, load_pages, hooks=ui, section=self.section_var.get())
        load_pages()

    def _title_bulk(self, parent, st, reload, hooks=None, section=''):
        """섹션 페이지 제목 일괄 변경: 날짜 바꾸기(11/25 → 11/26 목) 또는 글자 바꾸기"""
        if not st['pages'] and hooks is None:
            messagebox.showwarning('제목 일괄 변경', '페이지를 먼저 불러오세요.', parent=parent); return
        w = tk.Toplevel(parent)
        w.title('제목 일괄 변경  ·  v3.3'); w.geometry('820x560'); w.configure(bg=C['bg']); w.transient(parent)
        top = self._card(w, '제목 일괄 변경' + (f'  ·  {section}' if section else ''))
        w.lift(); w.focus_force()
        mode = tk.StringVar(value='date')
        def lab(parent, text):
            tk.Label(parent, text=text, font=(F, 9), bg=C['white'], fg=C['subtext'], width=6,
                     anchor='w').pack(side=tk.LEFT)
        def ent(parent, var, width):
            tk.Entry(parent, textvariable=var, font=(F, 9), width=width, relief=tk.FLAT, bg=C['bg'],
                     justify='center').pack(side=tk.LEFT, padx=(0, 4), ipady=3)
        r0 = tk.Frame(top, bg=C['white']); r0.pack(fill=tk.X, padx=12, pady=(10, 6))
        lab(r0, '방식')
        def switch():
            r1.pack_forget(); r2.pack_forget()
            if mode.get() != 'fix':
                (r1 if mode.get() == 'date' else r2).pack(fill=tk.X, padx=12, pady=(0, 6), after=r0)
            go_btn.config(text='정리하기' if mode.get() == 'fix' else '바꾸기')
            preview()
        self._segment(r0, mode, [('date', '날짜 바꾸기'), ('text', '글자 바꾸기'), ('fix', '본문 정리')],
                      command=switch).pack(side=tk.LEFT)
        a_var, b_var = tk.StringVar(), tk.StringVar()
        r1 = tk.Frame(top, bg=C['white']); r1.pack(fill=tk.X, padx=12, pady=(0, 6))
        lab(r1, '날짜'); ent(r1, a_var, 10)
        tk.Label(r1, text='→', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT, padx=(0, 4))
        ent(r1, b_var, 10)
        c_var, d_var = tk.StringVar(), tk.StringVar()
        r2 = tk.Frame(top, bg=C['white'])
        lab(r2, '글자'); ent(r2, c_var, 20)
        tk.Label(r2, text='→', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT, padx=(0, 4))
        ent(r2, d_var, 20)
        pa_var, pb_var = tk.StringVar(), tk.StringVar()
        rp = tk.Frame(top, bg=C['white']); rp.pack(fill=tk.X, padx=12, pady=(0, 6))
        lab(rp, '기간'); ent(rp, pa_var, 10)
        tk.Label(rp, text='~', font=(F, 9), bg=C['white'], fg=C['subtext']).pack(side=tk.LEFT, padx=(0, 4))
        ent(rp, pb_var, 10)
        f_var = tk.StringVar()
        r3 = tk.Frame(top, bg=C['white']); r3.pack(fill=tk.X, padx=12, pady=(0, 10))
        lab(r3, '찾기')
        tk.Entry(r3, textvariable=f_var, font=(F, 9), width=24, relief=tk.FLAT, bg=C['bg']
                 ).pack(side=tk.LEFT, ipady=3)
        self._small_btn(r3, '전체 해제', lambda: set_all(False)).pack(side=tk.RIGHT)
        def rescan():
            st['extra'] = None; st['scan_msg'] = ''
            mode.set('fix'); switch()
        self._small_btn(r3, '링크 다시 검사', rescan).pack(side=tk.RIGHT, padx=(0, 12))
        self._small_btn(r3, '전체 선택', lambda: set_all(True)).pack(side=tk.RIGHT, padx=4)
        # 체크 목록 (바꿀 것만 골라서)
        lf = tk.Frame(w, bg=C['white'], highlightbackground=C['light'], highlightthickness=1)
        lf.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
        sb = tk.Scrollbar(lf); sb.pack(side=tk.RIGHT, fill=tk.Y)
        cv = tk.Canvas(lf, bg=C['white'], highlightthickness=0, yscrollcommand=sb.set)
        cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True); sb.config(command=cv.yview)
        inner = tk.Frame(cv, bg=C['white'])
        cv.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>', lambda e: cv.config(scrollregion=cv.bbox('all')))
        wheel = lambda e: cv.yview_scroll(-1 * (e.delta // 120), 'units')
        cv.bind('<Enter>', lambda e: cv.bind_all('<MouseWheel>', wheel))
        cv.bind('<Leave>', lambda e: cv.unbind_all('<MouseWheel>'))
        box = lf
        status = tk.Label(w, text='', font=(F, 9), bg=C['bg'], fg=C['subtext'])
        plan = []          # [(페이지, 새 제목, 체크 변수)]
        checked = set()    # 체크한 페이지 ID (목록이 바뀌어도 유지)

        def count():
            n = sum(1 for _, _, v in plan if v.get())
            status.config(text=f'후보 {len(plan)}개 중 {n}개 선택 — 체크한 것만 바뀝니다.', fg=C['text'])

        def set_all(on):
            for pg, _, v in plan:
                v.set(on); (checked.add if on else checked.discard)(pg['id'])
            count()

        def preview(*_):
            plan.clear()
            if mode.get() == 'date':
                old = a_var.get().strip()
                new = excel_source.parse_date_label(b_var.get())
                old_ok = not old or excel_source.parse_date_label(old)
                cands = []
                for pg in st['pages']:
                    if new and old_ok:
                        nt = excel_source.replace_title_date(pg['title'], old, new)
                        if nt and nt != pg['title']:
                            cands.append((pg, nt))
                hint = (f'페이지 {len(st["pages"])}개 · 바꿀 날짜를 넣으세요 (예: 11/30 → 12/01).'
                        if not b_var.get().strip() else
                        '날짜 형식을 확인하세요 (예: 11/25).' if not (new and old_ok) else '')
            elif mode.get() == 'fix':   # 로톡 링크·하단 문구 말고 다른 링크가 남은 페이지만
                extra = st.get('extra')
                if extra is None:
                    cands = []
                    hint = st.get('scan_msg') or '본문의 링크를 검사합니다…'
                    if not st.get('scanning'):
                        start_scan()
                else:
                    cands = [(pg, ' · '.join(extra[pg['id']][:2]) + (f'  외 {len(extra[pg["id"]]) - 2}개' if len(extra[pg['id']]) > 2 else ''))
                             for pg in st['pages'] if extra.get(pg['id'])]
                    hint = '' if cands else '로톡 링크·하단 문구 말고 다른 링크가 있는 페이지가 없습니다.'
            else:
                a, b = c_var.get(), d_var.get()
                cands = []
                for pg in st['pages']:
                    if a and a in pg['title']:
                        nt = pg['title'].replace(a, b).strip()
                        if nt and nt != pg['title']:
                            cands.append((pg, nt))
                hint = '' if a else '찾을 글자를 넣으세요.'
            fq = f_var.get().strip()
            if fq:
                cands = [(pg, nt) for pg, nt in cands if fq in pg['title'] or fq in pg.get('case_no', '')]
            pa, pb = pa_var.get().strip(), pb_var.get().strip()
            da = excel_source.label_to_date(pa) if pa else None
            db = excel_source.label_to_date(pb) if pb else None
            if (pa and not da) or (pb and not db):
                hint = hint or '기간 형식을 확인하세요 (예: 11/30 ~ 11/30).'
            elif da or db:
                if da and db and da > db:
                    da, db = db, da
                def in_range(pg):
                    d = excel_source.page_date(pg['title'], pg.get('time', ''))[0]
                    return d and not (da and d < da) and not (db and d > db)
                cands = [(pg, nt) for pg, nt in cands if in_range(pg)]
            for c in inner.winfo_children():
                c.destroy()
            for pg, nt in cands:
                v = tk.BooleanVar(value=pg['id'] in checked)
                def tog(v=v, pid=pg['id']):
                    (checked.add if v.get() else checked.discard)(pid); count()
                row = tk.Frame(inner, bg=C['white']); row.pack(fill=tk.X, anchor='w', pady=2)
                tk.Checkbutton(row, variable=v, command=tog, bg=C['white'], activebackground=C['white'],
                               selectcolor=C['white']).pack(side=tk.LEFT, anchor='n')
                txt = tk.Frame(row, bg=C['white']); txt.pack(side=tk.LEFT, fill=tk.X)
                tk.Label(txt, text=pg['title'], font=(F, 9), bg=C['white'], fg=C['subtext'], anchor='w'
                         ).pack(anchor='w')
                tk.Label(txt, text=('→ 다른 링크: ' + nt if mode.get() == 'fix' else '→ ' + nt),
                         font=(F, 9), bg=C['white'], fg=C['accent'], anchor='w').pack(anchor='w')
                plan.append((pg, nt, v))
            cv.yview_moveto(0)
            if hint:
                status.config(text=hint, fg=C['red'] if '확인' in hint else C['subtext'])
            elif not plan:
                status.config(text='바꿀 수 있는 제목이 없습니다.', fg=C['subtext'])
            else:
                count()

        for v in (a_var, b_var, c_var, d_var, f_var, pa_var, pb_var):
            v.trace_add('write', preview)

        def apply():
            todo = [(pg, nt) for pg, nt, v in plan if v.get()]
            if not todo:
                status.config(text='바꿀 페이지를 체크하세요.', fg=C['red']); return
            if mode.get() == 'fix':
                return fix(todo)
            if not messagebox.askyesno('제목 일괄 변경', f'체크한 {len(todo)}개 페이지 제목을 바꿀까요?', parent=w):
                return
            status.config(text='OneNote 제목 바꾸는 중…', fg=C['orange'])
            def work():
                ok = 0
                for pg, nt in todo:
                    if self.onenote.set_title(pg['id'], nt):
                        pg['title'] = nt; ok += 1; checked.discard(pg['id'])
                msg = f'제목 {ok}개 변경' + (f' ({len(todo) - ok}개 실패)' if ok < len(todo) else '')
                def done():
                    self._log(msg, 'ok' if ok == len(todo) else 'warn')
                    if w.winfo_exists():
                        preview()   # 목록 새로 그린 뒤에 결과 표시 (preview가 상태 글을 덮어써서)
                        status.config(text=msg + ' · 엑셀에 이미 적힌 날짜는 따로 고쳐야 합니다.', fg=C['green'])
                    reload()
                self._ui(done)
            threading.Thread(target=work, daemon=True).start()

        footer_urls = {u for _, lines in FOOTER_PRESETS for ln, _ in lines for u in re.findall(r'https?://\S+', ln)}

        def start_scan():
            if not (hooks and hooks.get('scan')):
                st['extra'] = {}; return
            st['scanning'] = True
            def prog(i, n):
                st['scan_msg'] = f'본문의 링크 검사 중 {i}/{n} (처음 한 번만 오래 걸림)'
                if w.winfo_exists() and mode.get() == 'fix':
                    status.config(text=st['scan_msg'], fg=C['orange'])
            def done(pages):
                st['scanning'] = False
                st['extra'] = {p['id']: [u for u in p.get('urls', []) if u not in footer_urls] for p in pages}
                if w.winfo_exists():
                    preview()
            def failed(msg):
                st['scanning'] = False; st['scan_msg'] = f'링크 검사 실패: {msg}'
                if w.winfo_exists():
                    status.config(text=st['scan_msg'], fg=C['red'])
            self._ui(lambda: status.config(text='본문의 링크 검사 중…', fg=C['orange']))
            hooks['scan'](lambda i, n: self._ui(lambda: prog(i, n)), done, failed)

        def fix(todo):
            if not messagebox.askyesno('본문 정리', f'체크한 {len(todo)}개 페이지에서\n'
                                       '· [국가법령정보센터 …](https://…) 출처 링크를 지우고\n'
                                       '· 긴 제목 아래 큰 공백을 줄입니다.\n\n진행할까요?', parent=w):
                return
            def work():
                links = fail = 0
                for i, (pg, _) in enumerate(todo, 1):
                    self._ui(lambda i=i: w.winfo_exists() and status.config(
                        text=f'정리하는 중 {i}/{len(todo)}…', fg=C['orange']))
                    n = self.onenote.fix_page(pg['id'], pg['title'])
                    if n is None:
                        fail += 1
                    else:
                        links += n; checked.discard(pg['id'])
                msg = f'본문 정리 {len(todo) - fail}개 (출처 링크 {links}개 지움)' + (f' · {fail}개 실패' if fail else '')
                def done():
                    self._log(msg, 'warn' if fail else 'ok')
                    if w.winfo_exists():
                        for pg, _ in todo:   # 지운 [글자](주소) 링크는 목록에서 빼고, 남은 건 그대로 보여줌
                            st.get('extra', {}).pop(pg['id'], None)
                        preview()
                        status.config(text=msg + ' · [링크 다시 검사]로 남은 링크 확인', fg=C['orange'] if fail else C['green'])
                self._ui(done)
            threading.Thread(target=work, daemon=True).start()

        bf = tk.Frame(w, bg=C['bg']); bf.pack(fill=tk.X, padx=12, pady=10, side=tk.BOTTOM, before=box)
        go_btn = _btn(bf, '바꾸기', apply, bg=C['accent'], fs=10, px=24, py=6)
        go_btn.pack(side=tk.RIGHT)
        status.pack(side=tk.BOTTOM, anchor='w', padx=14, before=box)
        if hooks is not None:
            hooks['loading'] = lambda: w.winfo_exists() and status.config(
                text='OneNote에서 페이지 제목 읽는 중…', fg=C['orange'])
            hooks['loaded'] = lambda: w.winfo_exists() and (preview(), status.cget('text') or
                                                            status.config(text=f'페이지 {len(st["pages"])}개'))
            hooks['failed'] = lambda m: w.winfo_exists() and status.config(text=m, fg=C['red'])
        preview()

    # ── 1편 다시 쓰기 (메인 화면 글 목록) ──

    def _rewrite_selected(self):
        if self.generating:
            messagebox.showwarning('경고', '원고 생성이 끝난 뒤에 다시 쓰기를 하세요.'); return
        sel = [i for i, v in enumerate(self.check_vars) if v.get()]
        targets = [i for i in sel if self.articles[i].get('gen')]
        if not sel:
            messagebox.showwarning('경고', '다시 쓸 글을 체크하세요.'); return
        if not targets:
            messagebox.showwarning('경고', 'AI로 생성한 글만 다시 쓸 수 있습니다.\n(붙여넣기로 가져온 글은 사건자료 정보가 없음)')
            return
        replace = any(self.articles[i].get('page_id') for i in targets) and self.is_connected
        msg = f'{len(targets)}편을 한 편씩 다시 씁니다. (편당 1~2분)'
        if replace:
            msg += '\n\nOneNote에 이미 넣은 글은 새 글로 바꿉니다.\n(옛 페이지는 OneNote 휴지통으로 이동)'
        if not messagebox.askyesno('다시 쓰기', msg):
            return
        opts = (self.prefix_var.get().strip(), self.keyword_var.get().strip(),
                [lines for var, (_, lines) in zip(self.footer_preset_vars, FOOTER_PRESETS) if var.get()])
        self.generating = True
        self.export_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._rewrite_thread, args=(targets, opts), daemon=True).start()

    def _rewrite_thread(self, targets, opts):
        prefix, keyword, footers = opts
        done = 0
        for k, i in enumerate(targets, 1):
            art = self.articles[i]
            g = art['gen']
            p = next((x for x in proj.list_projects() if x.name == g['project']), None)
            if not p:
                self._ui(lambda: self._log('프로젝트를 찾을 수 없습니다', 'err')); continue
            num = str(art.get('number', '1'))
            siblings = [a['title'] for a in self.articles
                        if a.get('gen', {}).get('group') == g['group'] and a is not art]
            self._ui(lambda k=k: self._set_status(f'다시 쓰는 중 {k}/{len(targets)}…', C['orange']))
            try:
                old = art.get('title', '') + '\n' + art.get('raw_content', '')
                new_text = generator.rewrite_one(p, g['case_text'], num, old,
                                                 siblings, account=g['account'])
            except Exception as e:
                self._ui(lambda e=e: self._log(f'다시 쓰기 실패: {e}', 'err')); continue
            new = ArticleParser.parse(new_text)
            if not new:
                self._ui(lambda: self._log('다시 쓴 원고 형식 오류', 'err')); continue
            na = new[0]
            na['number'] = num
            na['meta'], na['gen'] = art.get('meta'), g
            if 'real_table' in art:
                na['real_table'] = art['real_table']
            if art.get('page_id') and self.is_connected:
                res = self._export_articles([na], prefix, keyword, footers, False)
                if res['success']:
                    self.onenote.delete_page(art['page_id'])
            self.articles[i] = na
            done += 1
            # 원고 파일에도 반영
            try:
                with open(g['file'], encoding='utf-8') as f:
                    raw = proj.split_articles(f.read())
                if not raw:
                    raise ValueError('번호 형식 아님')   # 지침 자체 형식 원고 파일은 건드리지 않음
                raw = [(n, new_text.split('\n', 1)[1] if n == num else b) for n, b in raw]
                with open(g['file'], 'w', encoding='utf-8') as f:
                    f.write(proj.join_articles(raw))
            except Exception:
                pass
        self._ui(lambda: self._rewrite_done(done, len(targets)))

    def _rewrite_done(self, done, total):
        self.generating = False
        if self.is_connected:
            self.export_btn.config(state=tk.NORMAL)
        self._rebuild_checks()
        self._set_status(f'다시 쓰기 완료: {done}/{total}편', C['green'] if done == total else C['orange'])
        self._log(f'다시 쓰기 완료: {done}/{total}편', 'ok')

    # ── 예약 실행 ──

    def _open_schedule(self):
        w = tk.Toplevel(self.ai_win)
        w.title('예약 실행')
        w.configure(bg=C['bg'])
        w.transient(self.ai_win)
        w.resizable(False, False)
        card = self._card(w, '정해진 시간에 자동으로 원고 생성')
        b = tk.Frame(card, bg=C['white'])
        b.pack(fill=tk.X, padx=12, pady=(8, 12))
        tk.Label(b, text='시작 시간', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9,
                 anchor='w').grid(row=0, column=0, sticky='w', pady=4)
        tf = tk.Frame(b, bg=C['white'])
        tf.grid(row=0, column=1, sticky='w')
        hh = tk.Entry(tf, width=3, font=(F, 10), relief=tk.FLAT, bg=C['bg'], justify='center')
        mm = tk.Entry(tf, width=3, font=(F, 10), relief=tk.FLAT, bg=C['bg'], justify='center')
        hh.insert(0, '02'); mm.insert(0, '00')
        hh.pack(side=tk.LEFT, ipady=3)
        tk.Label(tf, text=':', bg=C['white']).pack(side=tk.LEFT, padx=2)
        mm.pack(side=tk.LEFT, ipady=3)

        tk.Label(b, text='무엇을', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9,
                 anchor='w').grid(row=1, column=0, sticky='nw', pady=4)
        mode = tk.StringVar(value='auto' if self.source_var.get() == 'excel' else 'now')
        mf = tk.Frame(b, bg=C['white'])
        mf.grid(row=1, column=1, sticky='w')
        af = tk.Frame(mf, bg=C['white'])
        af.pack(anchor='w')
        tk.Radiobutton(af, text='그 시간에 안 쓴 사례 위에서', variable=mode, value='auto',
                       font=(F, 9), bg=C['white'], activebackground=C['white']).pack(side=tk.LEFT)
        cnt = tk.Entry(af, width=4, font=(F, 9), relief=tk.FLAT, bg=C['bg'], justify='center')
        cnt.insert(0, '10')
        cnt.pack(side=tk.LEFT, ipady=2)
        tk.Label(af, text='건', font=(F, 9), bg=C['white']).pack(side=tk.LEFT, padx=(2, 0))
        tk.Radiobutton(mf, text='지금 체크해 둔 사례 / 입력한 내용', variable=mode, value='now',
                       font=(F, 9), bg=C['white'], activebackground=C['white']).pack(anchor='w')
        rep_var = tk.BooleanVar(value=True)
        tk.Label(b, text='반복', font=(F, 9), bg=C['white'], fg=C['subtext'], width=9,
                 anchor='w').grid(row=2, column=0, sticky='nw', pady=4)
        tk.Checkbutton(b, text='끝나면 안 쓴 사례로 계속 (한도면 기다렸다가, 사례가 다 떨어질 때까지)',
                       variable=rep_var, font=(F, 9), bg=C['white'], activebackground=C['white'],
                       selectcolor=C['white']).grid(row=2, column=1, sticky='w', pady=4)

        def ok(now_start=False):
            try:
                h, m = int(hh.get()), int(mm.get())
                assert 0 <= h < 24 and 0 <= m < 60
                n = int(cnt.get()) if mode.get() == 'auto' else None
            except Exception:
                messagebox.showwarning('예약', '시간(0~23 : 0~59)과 건수를 숫자로 넣으세요.', parent=w); return
            if mode.get() == 'now' and not self._collect_jobs():
                messagebox.showwarning('예약', '체크한 사례(또는 입력 내용)가 없습니다.', parent=w); return
            now = datetime.now()
            at = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if at <= now:
                at += timedelta(days=1)
            if now_start:
                at = now
            # 계속 돌리기: 안 쓴 사례만 · 한도 대기 켜기 (꺼져 있으면 같은 사례 반복·한도에서 멈춤)
            self.continuous = n if (rep_var.get() and n) else None
            if self.continuous:
                self.unused_var.set(True); self.wait_limit_var.set(True)
            self._save_project_ui()
            self.schedule = {'at': at, 'auto_n': n}
            _keep_awake(True)
            self._tick_schedule()
            self._ai_log_msg(f'예약: {at:%m/%d %H:%M} · ' + (f'안 쓴 사례 {n}건' if n else '체크한 사례'), 'inf')
            w.destroy()

        def cancel():
            self._cancel_schedule(); w.destroy()

        bf = tk.Frame(w, bg=C['bg'])
        bf.pack(fill=tk.X, padx=12, pady=10)
        _btn(bf, '예약하기', ok, bg=C['accent'], fs=10, px=22, py=6).pack(side=tk.RIGHT)
        tk.Button(bf, text='지금 바로 시작', command=lambda: ok(now_start=True), font=(F, 9), bg=C['light'],
                  relief=tk.FLAT, padx=12, pady=5, cursor='hand2').pack(side=tk.RIGHT, padx=6)
        if self.schedule:
            tk.Button(bf, text='예약 취소', command=cancel, font=(F, 9), bg=C['light'],
                      relief=tk.FLAT, padx=12, pady=5).pack(side=tk.RIGHT, padx=6)

    def _continue_next(self):
        if not self.continuous or self.generating:
            return
        self._fill_cases()
        if self.source_var.get() == 'excel' and not self.case_checks:
            self._ai_log_msg('🔁 안 쓴 사례를 모두 썼습니다 — 계속 돌리기를 끝냅니다', 'ok')
            self.continuous = None
            self.sched_lbl.config(text='')
            _keep_awake(False)
            return
        self._scheduled_start(self.continuous, 0)

    def _cancel_schedule(self):
        self.schedule = None
        self.continuous = None
        if hasattr(self, 'sched_lbl') and self.sched_lbl.winfo_exists():
            self.sched_lbl.config(text='')
        if not self.generating:
            _keep_awake(False)
        self._ai_log_msg('예약 취소', 'warn')

    def _tick_schedule(self):
        sc = self.schedule
        if not sc:
            return
        left = (sc['at'] - datetime.now()).total_seconds()
        if left > 0:
            h, m = int(left // 3600), int(left % 3600 // 60)
            if self.sched_lbl.winfo_exists():
                self.sched_lbl.config(text=f'⏰ {sc["at"]:%H:%M} 예약 (남은 {h}시간 {m}분)  ')
            self.root.after(20000 if left > 60 else 1000, self._tick_schedule)
            return
        self.schedule = None
        self.sched_lbl.config(text='🔁 계속 돌리기 켜짐  ' if self.continuous else '')
        if self.ai_win:
            self.ai_win.deiconify()
        self._ai_log_msg('예약 시간 — 원고 생성 시작', 'ok')
        self._scheduled_start(sc['auto_n'], 0)

    def _scheduled_start(self, auto_n, attempt):
        """예약 시작이 실패하면(인터넷·로그인 확인 실패 등) 5분마다 다시 (최대 30분)"""
        if self._start_generate(unattended=True, auto_n=auto_n):
            if attempt:
                self._ai_log_msg(f'예약 실행 시작됨 ({attempt}번째 재시도에서)', 'ok')
            return
        if attempt < 6:
            at = datetime.fromtimestamp(time.time() + SCHEDULE_RETRY_SEC).strftime('%H:%M')
            self._ai_log_msg(f'예약 실행을 시작하지 못함 → {at}에 다시 시도 ({attempt + 1}/6)', 'warn')
            self.root.after(SCHEDULE_RETRY_SEC * 1000, lambda: self._scheduled_start(auto_n, attempt + 1))
        else:
            self._ai_log_msg('예약 실행을 30분 동안 시작하지 못해 포기했습니다 (위 메시지 참고)', 'err')
            _keep_awake(False)

    # ── 지침 관리 (파일 추가·삭제·수정, 검사 규칙) ──

    def _guide_manager(self):
        """지침 관리: 모든 지침을 이름으로 보여주고 추가·이름 변경·삭제·편집, 지침별 검사 규칙"""
        w = tk.Toplevel(self.ai_win)
        w.title('지침 관리')
        w.geometry('1000x700')
        w.minsize(800, 540)
        w.configure(bg=C['bg'])
        w.transient(self.ai_win)
        st = {'rows': [], 'cur': None, 'dirty': False}   # cur = (kind, project, filename)

        # ── 왼쪽: 지침 목록 ──
        left = tk.Frame(w, bg=C['white'], highlightbackground=C['light'], highlightthickness=1, width=300)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(12, 0), pady=12)
        left.pack_propagate(False)
        lt = tk.Frame(left, bg=C['bg']); lt.pack(fill=tk.X, padx=1, pady=1)
        tk.Label(lt, text='지침 목록', font=(F, 9, 'bold'), bg=C['bg'],
                 fg=C['subtext']).pack(side=tk.LEFT, padx=12, pady=6)
        lb = tk.Listbox(left, font=(F, 9), relief=tk.FLAT, bd=0, highlightthickness=0,
                        selectbackground='#dbeafe', selectforeground=C['text'], fg=C['text'],
                        activestyle='none', exportselection=False)
        lb.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        lbtn = tk.Frame(left, bg=C['white']); lbtn.pack(fill=tk.X, padx=6, pady=(0, 4))
        lbtn2 = tk.Frame(left, bg=C['white']); lbtn2.pack(fill=tk.X, padx=6, pady=(0, 8))

        # ── 오른쪽 ──
        right = tk.Frame(w, bg=C['white'], highlightbackground=C['light'], highlightthickness=1)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=12, pady=12)
        rt = tk.Frame(right, bg=C['bg']); rt.pack(fill=tk.X, padx=1, pady=1)
        title = tk.Label(rt, text='', font=(F, 9, 'bold'), bg=C['bg'], fg=C['subtext'])
        title.pack(side=tk.LEFT, padx=12, pady=6)
        info = tk.Label(rt, text='', font=(F, 8), bg=C['bg'], fg='#94a3b8')
        info.pack(side=tk.RIGHT, padx=12)
        rbtn = tk.Frame(right, bg=C['bg']); rbtn.pack(fill=tk.X, padx=1, pady=1, side=tk.BOTTOM)
        body = tk.Frame(right, bg=C['white']); body.pack(fill=tk.BOTH, expand=True)
        editor = scrolledtext.ScrolledText(body, font=(F, 10), wrap=tk.WORD, relief=tk.FLAT,
                                           padx=14, pady=10, undo=True, highlightthickness=0)
        panel = tk.Frame(body, bg=C['white'])
        rv = {}

        def projects_now():
            return proj.list_projects()

        def refresh(select=None):
            """select = (kind, project_name, filename)"""
            lb.delete(0, tk.END)
            st['rows'] = []
            for p in projects_now():
                st['rows'].append(('project', p.name, None))
                lb.insert(tk.END, f'■  {p.name}')
                lb.itemconfig(tk.END, fg=C['text'])
                for f in p.guide_files():
                    fn = os.path.basename(f)
                    kind = '메인 지침' if fn == proj.MAIN_GUIDE else '참고'
                    st['rows'].append(('file', p.name, fn))
                    lb.insert(tk.END, f'      {kind} · {proj.file_title(f, 22)}')
                    lb.itemconfig(tk.END, fg=C['subtext'])
                r = p.settings.get('검사', {})
                n = (len(r.get('원고당_정확히1회', [])) + len(r.get('금지문구', [])) +
                     bool(r.get('제목_최대글자')) + bool(r.get('본문_최소글자')))
                st['rows'].append(('rules', p.name, None))
                lb.insert(tk.END, f'      ⚙ 자동 검사 규칙 ({n}개)' if n else '      ⚙ 자동 검사 규칙 (없음)')
                lb.itemconfig(tk.END, fg='#94a3b8')
            if not st['rows']:
                open_item(None); return
            idx = 0
            if select:
                for i, row in enumerate(st['rows']):
                    if row[:2] == select[:2] and (row[2] == select[2] or select[0] != 'file'):
                        idx = i; break
            lb.selection_clear(0, tk.END); lb.selection_set(idx); lb.see(idx)
            open_item(st['rows'][idx])

        def get_p(name):
            return next((x for x in projects_now() if x.name == name), None)

        def count():
            info.config(text=f"{len(editor.get('1.0', 'end-1c')):,}자" + ('  · 수정됨' if st['dirty'] else ''))

        def save_cur():
            cur = st['cur']
            if not cur:
                return
            kind, pname, fn = cur
            p = get_p(pname)
            if kind == 'file' and st['dirty'] and p:
                with open(os.path.join(p.folder, fn), 'w', encoding='utf-8') as f:
                    f.write(editor.get('1.0', 'end-1c'))
                st['dirty'] = False
                count()
            elif kind == 'rules' and p:
                save_rules(p)

        def clear_right():
            editor.pack_forget(); panel.pack_forget()
            for c in panel.winfo_children():
                c.destroy()
            for c in rbtn.winfo_children():
                c.destroy()

        def open_item(row):
            if st['cur'] and st['cur'] != row:
                save_cur()
            st['cur'] = row
            clear_right()
            if not row:
                title.config(text='지침이 없습니다'); info.config(text='')
                return
            kind, pname, fn = row
            p = get_p(pname)
            if kind == 'project':
                show_project(p)
            elif kind == 'rules':
                show_rules(p)
            else:
                show_file(p, fn)

        # 지침(프로젝트) 개요
        def show_project(p):
            title.config(text=p.name); info.config(text='')
            panel.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
            tk.Label(panel, text='지침 이름', font=(F, 9, 'bold'), bg=C['white']).pack(anchor='w')
            row = tk.Frame(panel, bg=C['white']); row.pack(fill=tk.X, pady=(4, 12))
            ent = tk.Entry(row, font=(F, 10), width=30, relief=tk.FLAT, bg=C['bg'])
            ent.insert(0, p.name); ent.pack(side=tk.LEFT, ipady=4)
            def rename():
                if self.generating:
                    messagebox.showwarning('지침', '원고 생성 중에는 바꿀 수 없습니다.', parent=w); return
                if ent.get().strip() == p.name:
                    return
                try:
                    np_ = proj.rename_project(p, ent.get())
                except Exception as e:
                    messagebox.showerror('지침', str(e), parent=w); return
                if CONFIG.get('last_project') == p.name:
                    CONFIG['last_project'] = np_.name; app_config.save_config()
                if self.project_var.get() == p.name:
                    self._loaded_project = None
                    self.project_var.set(np_.name)
                self._refresh_projects()
                st['cur'] = None
                refresh(('project', np_.name, None))
            self._small_btn(row, '이름 바꾸기', rename).pack(side=tk.LEFT, padx=6)
            files = [os.path.basename(f) for f in p.guide_files()]
            tk.Label(panel, text=f'파일 {len(files)}개 — 모두 함께 Claude에게 전달됩니다', font=(F, 9),
                     bg=C['white'], fg=C['subtext']).pack(anchor='w')
            for f in p.guide_files():
                fn = os.path.basename(f)
                tk.Label(panel, text=f"  · {'메인 지침' if fn == proj.MAIN_GUIDE else '참고'}  "
                                     f"{proj.file_title(f, 50)}", font=(F, 9), bg=C['white'],
                         fg=C['text']).pack(anchor='w', pady=1)

        # 파일 편집
        def show_file(p, fn):
            kind = '메인 지침' if fn == proj.MAIN_GUIDE else '참고 파일'
            title.config(text=f'{p.name}  ›  {kind}  ·  {proj.file_title(os.path.join(p.folder, fn), 40)}')
            editor.delete('1.0', tk.END)
            editor.insert('1.0', proj._read_text(os.path.join(p.folder, fn)))
            editor.edit_reset(); editor.edit_modified(False)
            st['dirty'] = False
            editor.pack(fill=tk.BOTH, expand=True)
            count()
            _btn(rbtn, '저장', lambda: (save_cur(), refresh(st['cur'])), bg=C['accent'], fs=10,
                 px=22, py=6).pack(side=tk.RIGHT, padx=8, pady=6)
            self._small_btn(rbtn, '복사해 둔 내용으로 전체 바꾸기', replace_clip).pack(side=tk.RIGHT, pady=6)
            tk.Label(rbtn, text='다른 항목으로 넘어가거나 창을 닫으면 자동 저장', font=(F, 8),
                     bg=C['bg'], fg='#94a3b8').pack(side=tk.LEFT, padx=12)

        def on_mod(_=None):
            if editor.edit_modified():
                st['dirty'] = True
                editor.edit_modified(False)
                count()
        editor.bind('<<Modified>>', on_mod)
        editor.bind('<Control-s>', lambda e: (save_cur(), 'break')[1])

        def replace_clip():
            try:
                txt = w.clipboard_get()
            except Exception:
                txt = ''
            if not txt.strip():
                messagebox.showwarning('지침', '먼저 새 지침 내용을 복사(Ctrl+C)하세요.', parent=w); return
            if not messagebox.askyesno('지침', f'복사해 둔 내용({len(txt):,}자)으로 전체를 바꿀까요?', parent=w):
                return
            editor.delete('1.0', tk.END); editor.insert('1.0', txt)
            st['dirty'] = True
            cur = st['cur']
            save_cur()
            refresh(cur)
            offer_rules(get_p(cur[1]))

        # 검사 규칙
        def show_rules(p):
            title.config(text=f'{p.name}  ›  자동 검사 규칙'); info.config(text='')
            panel.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
            tk.Label(panel, text='원고를 다 쓴 뒤 매크로가 이 지침의 규칙을 기계적으로 점검합니다. '
                                 '걸린 원고는 그 편만 자동으로 다시 씁니다.\n'
                                 '지침마다 따로 저장되고, 비워 두면 검사하지 않습니다.',
                     font=(F, 8), bg=C['white'], fg=C['subtext'], justify='left').pack(anchor='w')
            ar = tk.Frame(panel, bg=C['white']); ar.pack(fill=tk.X, pady=(6, 4))
            self._small_btn(ar, '✨ 지침에서 자동으로 만들기', lambda: auto_rules(p)).pack(side=tk.LEFT)
            rv['status'] = tk.Label(ar, text='', font=(F, 8), bg=C['white'], fg=C['subtext'])
            rv['status'].pack(side=tk.LEFT, padx=8)
            build_rule_form(p.settings.get('검사', {}))
            _btn(rbtn, '저장', lambda: (save_rules(p), refresh(('rules', p.name, None))),
                 bg=C['accent'], fs=10, px=22, py=6).pack(side=tk.RIGHT, padx=8, pady=6)

        def build_rule_form(r):
            if rv.get('form') and rv['form'].winfo_exists():
                rv['form'].destroy()
            f = tk.Frame(panel, bg=C['white']); f.pack(fill=tk.BOTH, expand=True)
            rv['form'] = f
            def lab(t):
                tk.Label(f, text=t, font=(F, 9, 'bold'), bg=C['white'], fg=C['text']).pack(anchor='w', pady=(8, 0))
            lab('원고마다 정확히 1번 나와야 하는 문구 (한 줄에 하나)')
            rv['once'] = tk.Text(f, font=(F, 9), height=3, relief=tk.FLAT, bg=C['bg'], padx=8, pady=4)
            rv['once'].insert('1.0', '\n'.join(r.get('원고당_정확히1회', [])))
            rv['once'].pack(fill=tk.X, pady=(4, 0))
            lab('원고에 나오면 안 되는 문구 (한 줄에 하나)')
            rv['ban'] = tk.Text(f, font=(F, 9), height=6, relief=tk.FLAT, bg=C['bg'], padx=8, pady=4)
            rv['ban'].insert('1.0', '\n'.join(r.get('금지문구', [])))
            rv['ban'].pack(fill=tk.X, pady=(4, 0))
            row = tk.Frame(f, bg=C['white']); row.pack(fill=tk.X, pady=(12, 0))
            for key, text, unit, k2 in [('title', '제목 최대', '자 (끝 결과 괄호 제외)', '제목_최대글자'),
                                        ('body', '    본문 최소', '자 (0 = 검사 안 함)', '본문_최소글자')]:
                tk.Label(row, text=text, font=(F, 9, 'bold'), bg=C['white']).pack(side=tk.LEFT)
                e = tk.Entry(row, width=6, font=(F, 9), relief=tk.FLAT, bg=C['bg'], justify='center')
                e.insert(0, str(r.get(k2, 0) or 0)); e.pack(side=tk.LEFT, padx=6, ipady=3)
                tk.Label(row, text=unit, font=(F, 8), bg=C['white'], fg='#94a3b8').pack(side=tk.LEFT)
                rv[key] = e
            rv['case'] = tk.BooleanVar(value=bool(r.get('사건번호_노출금지', True)))
            tk.Checkbutton(f, text='엑셀 사건번호가 원고에 나오면 걸리게', variable=rv['case'], font=(F, 9),
                           bg=C['white'], activebackground=C['white'], selectcolor=C['white']
                           ).pack(anchor='w', pady=(10, 0))

        def save_rules(p):
            if not (rv.get('once') and rv['once'].winfo_exists()):
                return
            lines = lambda t: [x.strip() for x in t.get('1.0', tk.END).split('\n') if x.strip()]
            num = lambda e: max(0, int(e.get())) if e.get().strip().isdigit() else 0
            rules = dict(p.settings.get('검사', {}))
            rules.update({'원고당_정확히1회': lines(rv['once']), '금지문구': lines(rv['ban']),
                          '제목_최대글자': num(rv['title']), '본문_최소글자': num(rv['body']),
                          '사건번호_노출금지': bool(rv['case'].get())})
            proj.save_settings(p, {'검사': rules})

        def auto_rules(p, then_open=False):
            acc = next((n for n in self._accounts() if n != 3), (self._accounts() or [1])[0])
            if rv.get('status') and rv['status'].winfo_exists():
                rv['status'].config(text='지침 읽는 중… (1분 정도)', fg=C['subtext'])
            self._ai_log_msg(f'{p.name}: 지침에서 검사 규칙 만드는 중…', 'inf')
            def work():
                try:
                    r = generator.extract_rules(p, account=acc)
                except Exception as e:
                    msg = str(e)
                    self._ui(lambda: (rv.get('status') and rv['status'].winfo_exists() and
                                      rv['status'].config(text=f'❌ {msg[:60]}', fg=C['red']),
                                      self._ai_log_msg(f'검사 규칙 만들기 실패: {msg}', 'err')))
                    return
                def done():
                    rules = dict(p.settings.get('검사', {})); rules.update(r)
                    proj.save_settings(p, {'검사': rules})
                    self._ai_log_msg(f'{p.name}: 검사 규칙을 지침에 맞게 새로 만들었습니다', 'ok')
                    if w.winfo_exists():
                        st['cur'] = None
                        refresh(('rules', p.name, None))
                        if rv.get('status') and rv['status'].winfo_exists():
                            rv['status'].config(text='✅ 지침에 맞게 채웠습니다. 확인 후 필요하면 고치세요', fg=C['green'])
                self._ui(done)
            threading.Thread(target=work, daemon=True).start()

        def offer_rules(p):
            if p and messagebox.askyesno('검사 규칙', '지침이 바뀌었습니다.\n자동 검사 규칙도 새 지침에 맞게 자동으로 만들까요?\n(1분 정도, 사용량 조금)',
                                         parent=w):
                auto_rules(p)

        def on_select(_=None):
            sel = lb.curselection()
            if sel and st['rows'][sel[0]] != st['cur']:
                open_item(st['rows'][sel[0]])
        lb.bind('<<ListboxSelect>>', on_select)

        # 버튼
        def cur_project():
            return get_p(st['cur'][1]) if st['cur'] else None

        def new_guide():
            from tkinter import simpledialog
            name = simpledialog.askstring('새 지침', '지침 이름\n예) 오엔_블로그칼럼', parent=w)
            if not name:
                return
            try:
                p = proj.create_project(name)
            except Exception as e:
                messagebox.showerror('새 지침', str(e), parent=w); return
            self._refresh_projects()
            st['cur'] = None
            refresh(('file', p.name, proj.MAIN_GUIDE))
            messagebox.showinfo('새 지침', '새 지침을 만들었습니다.\n지침 내용을 복사(Ctrl+C)한 뒤 [복사해 둔 내용으로 전체 바꾸기]를 누르세요.',
                                parent=w)

        def new_file():
            p = cur_project()
            if not p:
                return
            from tkinter import simpledialog
            name = simpledialog.askstring('새 파일', '파일 이름 (예: 세부지침)', parent=w)
            if not name:
                return
            name = re.sub(r'[\\/:*?"<>|]', '_', name.strip())
            if not name.lower().endswith(('.md', '.txt')):
                name += '.md'
            path = os.path.join(p.folder, name)
            if os.path.exists(path):
                messagebox.showwarning('새 파일', '같은 이름의 파일이 있습니다.', parent=w); return
            save_cur()
            with open(path, 'w', encoding='utf-8') as f:
                f.write(os.path.splitext(name)[0] + '\n')
            st['cur'] = None
            refresh(('file', p.name, name))

        def import_files():
            p = cur_project()
            if not p:
                return
            paths = filedialog.askopenfilenames(parent=w, title='지침·참고 파일 가져오기',
                                                filetypes=[('텍스트·PDF', '*.md *.txt *.pdf'), ('전체', '*.*')])
            pdfs = [x for x in paths if x.lower().endswith('.pdf')]
            paths = [x for x in paths if x not in pdfs]
            if pdfs:
                import_pdfs(p, pdfs)
            last = None
            for src in paths:
                name = os.path.basename(src)
                if not name.lower().endswith(('.md', '.txt')):
                    name = os.path.splitext(name)[0] + '.md'
                dst = os.path.join(p.folder, name)
                if os.path.exists(dst) and not messagebox.askyesno('가져오기', f'{name} 이(가) 이미 있습니다. 덮어쓸까요?',
                                                                    parent=w):
                    continue
                with open(dst, 'w', encoding='utf-8') as f:
                    f.write(proj._read_text(src))
                last = name
            if last:
                save_cur(); st['cur'] = None
                refresh(('file', p.name, last))
                offer_rules(p)

        def import_pdfs(p, pdfs):
            """PDF는 통째로 못 보내므로 글자만 뽑아 '자료' 폴더에 둠 → 원고 쓸 때 관련 쪽만 발췌해 보냄"""
            def run():
                for src in pdfs:
                    nm = os.path.basename(src)
                    say = lambda t: self._ui(lambda t=t: info.winfo_exists() and info.config(text=t, fg=C['orange']))
                    say(f'{nm} 글자 뽑는 중… (큰 책은 몇 분 걸림)')
                    try:
                        n, empty, chars = proj.import_pdf(p, src, progress=lambda i, t: say(f'{nm} 글자 뽑는 중 {i}/{t}쪽'))
                    except Exception as e:
                        self._ui(lambda e=e, nm=nm: messagebox.showerror('PDF 가져오기', f'{nm}\n{e}', parent=w)); continue
                    if empty > n * 0.8:
                        msg = (f'{nm}: {n}쪽 중 {empty}쪽에서 글자를 못 찾았습니다.\n스캔 이미지뿐인 PDF라 글자 인식(OCR)을 '
                               '먼저 해야 합니다. 이대로는 원고에 쓸 수 없습니다.')
                    else:
                        msg = (f'{nm}: {n}쪽 · {chars:,}자를 \'{proj.REF_DIR}\' 폴더에 넣었습니다.\n\n'
                               f'원고를 쓸 때 입력칸 낱말(예: 카메라등이용촬영, 친권)이 많이 나오는 쪽을 골라 '
                               f'최대 {proj.REF_LIMIT:,}자까지 AI에게 같이 보냅니다.')
                    self._ui(lambda m=msg: (info.winfo_exists() and info.config(text=''),
                                            messagebox.showinfo('PDF 가져오기', m, parent=w)))
            threading.Thread(target=run, daemon=True).start()

        def delete_item():
            cur = st['cur']
            if not cur:
                return
            kind, pname, fn = cur
            p = get_p(pname)
            if kind == 'project':
                if self.generating:
                    messagebox.showwarning('삭제', '원고 생성 중에는 지울 수 없습니다.', parent=w); return
                if not messagebox.askyesno('지침 삭제', f'지침 "{pname}" 전체(파일·설정)를 삭제할까요?\n되돌릴 수 없습니다.',
                                           parent=w):
                    return
                proj.delete_project(p)
                st['cur'] = None
                self._refresh_projects()
                refresh()
            elif kind == 'file':
                if fn == proj.MAIN_GUIDE:
                    messagebox.showinfo('삭제', '메인 지침은 지울 수 없습니다.\n지침 전체를 지우려면 지침 이름(■)을 고르고 삭제하세요.',
                                        parent=w); return
                if not messagebox.askyesno('삭제', f'참고 파일 "{proj.file_title(os.path.join(p.folder, fn), 40)}"을(를) 삭제할까요?',
                                           parent=w):
                    return
                os.remove(os.path.join(p.folder, fn))
                st['cur'] = None; st['dirty'] = False
                refresh(('project', pname, None))

        for t, cmd in [('+ 새 지침', new_guide), ('+ 파일', new_file), ('가져오기', import_files)]:
            self._small_btn(lbtn, t, cmd).pack(side=tk.LEFT, padx=(0, 4))
        self._small_btn(lbtn2, '삭제', delete_item).pack(side=tk.LEFT)

        def close():
            save_cur(); w.destroy()
            self._refresh_projects()
        w.protocol('WM_DELETE_WINDOW', close)
        cp = self._current_project()
        refresh(('project', cp.name, None) if cp else None)

    # ── Claude Code 설치 / 로그인 ──

    def _install_claude(self):
        try:
            generator.open_installer()
        except Exception as e:
            messagebox.showerror('설치', f'설치 창을 열지 못했습니다: {e}\n\n'
                                 'PowerShell에서 직접 실행하세요:\nirm https://claude.ai/install.ps1 | iex')

    def _offer_install(self):
        if messagebox.askyesno('Claude Code 없음',
                               '이 PC에서 Claude Code를 찾지 못했습니다.\n\n'
                               '지금 설치할까요? (1~2분)\n'
                               '설치가 끝나면 브라우저에서 Claude 계정으로 로그인하면 됩니다.'):
            self._install_claude()

    # ── 설정 ──

    def _open_settings(self):
        win = tk.Toplevel(self.root)
        win.title('설정')
        win.configure(bg=C['bg'])
        win.transient(self.root)
        win.resizable(False, False)
        entries = {}

        card = self._card(win, 'Claude Code')
        body = tk.Frame(card, bg=C['white'])
        body.pack(fill=tk.X, padx=12, pady=(4, 10))

        def field(label, key, width=40):
            row = tk.Frame(body, bg=C['white'])
            row.pack(fill=tk.X, pady=3)
            tk.Label(row, text=label, font=(F, 9), bg=C['white'], fg=C['subtext'],
                     width=12, anchor='w').pack(side=tk.LEFT)
            e = tk.Entry(row, font=(F, 9), width=width, relief=tk.FLAT, bg=C['bg'],
                         insertbackground=C['text'])
            e.insert(0, str(CONFIG.get(key, '')))
            e.pack(side=tk.LEFT, ipady=4, fill=tk.X, expand=True)
            entries[key] = e

        field('모델', 'claude_model')
        field('실행 파일 경로', 'claude_cli_path')
        field('최대 대기(분)', 'claude_timeout_min', width=6)

        irow = tk.Frame(body, bg=C['white'])
        irow.pack(fill=tk.X, pady=(6, 0))
        tk.Label(irow, text='설치', font=(F, 9), bg=C['white'], fg=C['subtext'],
                 width=12, anchor='w').pack(side=tk.LEFT)
        self._small_btn(irow, 'Claude Code 설치하기', self._install_claude).pack(side=tk.LEFT)

        def apply_entries():
            CONFIG['claude_model'] = entries['claude_model'].get().strip()
            CONFIG['claude_cli_path'] = entries['claude_cli_path'].get().strip()

        ex = self._card(win, '엑셀')
        used_var = tk.BooleanVar(value=CONFIG.get('excel_used_check', True))
        tk.Checkbutton(ex, text="'사용체크' 열에 표시된 사례도 사용한 것으로 보기",
                       variable=used_var, font=(F, 9), bg=C['white'], fg=C['subtext'],
                       activebackground=C['white'], selectcolor=C['white']
                       ).pack(anchor='w', padx=12, pady=8)

        def save():
            apply_entries()
            try:
                CONFIG['claude_timeout_min'] = max(5, int(entries['claude_timeout_min'].get()))
            except ValueError:
                pass
            CONFIG['excel_used_check'] = used_var.get()
            app_config.save_config()
            self._fill_cases()
            win.destroy()

        bf = tk.Frame(win, bg=C['bg']); bf.pack(fill=tk.X, padx=12, pady=10)
        _btn(bf, '저장', save, bg=C['accent'], fs=10, px=24, py=6).pack(side=tk.RIGHT)


def run(root=None, input_file=''):
    if root is None:
        root = tk.Tk()
    app = OneNoteExporterGUI(root)
    if input_file:
        root.after(200, lambda: app._open_file_path(input_file))
    root.mainloop()


if __name__ == '__main__':
    run()
