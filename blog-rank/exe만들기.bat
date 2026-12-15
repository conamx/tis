@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=python
where python >nul 2>nul || set PY=py
echo exe 파일을 만들고 있어요. 1~2분 걸려요...
%PY% -m pip install --quiet pillow pyinstaller
%PY% -m PyInstaller --noconfirm --onefile --noconsole --name "블로그순위체크" app.py
echo.
echo 다 됐어요. dist 폴더 안의 블로그순위체크.exe 를 실행하면 돼요.
pause
