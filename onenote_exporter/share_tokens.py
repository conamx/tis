# share_tokens.py
"""build.bat 이 실행: 지금 쓰는 config.json 에서 계정 토큰만 꺼내 installer\\shared_tokens.json 으로 저장.
설치 파일에 같이 들어가서, 받은 사람 PC에서도 같은 계정으로 바로 원고 생성이 됨 (회사 내부 배포용).
토큰 말고 다른 설정(엑셀 위치 등)은 넣지 않는다."""
import json
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
cands = [os.path.join(here, 'config.json'),
         os.path.join(here, 'dist', 'config.json'),
         os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'OneNoteExporter', 'config.json')]
cands += [a for a in sys.argv[1:]]
out = os.path.join(here, 'installer', 'shared_tokens.json')
os.makedirs(os.path.dirname(out), exist_ok=True)
for c in cands:
    try:
        with open(c, encoding='utf-8') as f:
            cfg = json.load(f)
    except Exception:
        continue
    toks = {k: cfg.get(k, '') for k in ('token_1', 'token_2') if cfg.get(k)}
    if toks:
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(toks, f, ensure_ascii=False, indent=2)
        print(f'  계정 토큰 {len(toks)}개를 설치 파일에 넣습니다 ({c})')
        break
else:
    if os.path.exists(out):
        os.remove(out)
    print('  연결된 계정 토큰을 찾지 못해 토큰 없이 만듭니다 (받은 사람이 직접 [연결])')
