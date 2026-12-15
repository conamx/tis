@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=python
where python >nul 2>nul || set PY=py
%PY% -c "import PIL" 2>nul || (
  echo 처음 실행이라 사진 비교에 필요한 Pillow를 설치하고 있어요...
  %PY% -m pip install --quiet pillow
)
start "" %PY%w app.py
