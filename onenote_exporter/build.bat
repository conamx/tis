@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo [1/3] 필요한 패키지 설치 중...
python -m pip install -r requirements.txt pyinstaller || goto :error

echo [2/3] exe 만드는 중... (1~3분)
rem 예전 빌드 찌꺼기를 지우고 새로 만듦 (헷갈리지 않게)
if exist build rmdir /s /q build
if exist dist\OneNoteExporter.exe del /q dist\OneNoteExporter.exe
if exist OneNoteExporter.spec del /q OneNoteExporter.spec
python -m PyInstaller --noconfirm --onefile --noconsole --name OneNoteExporter --icon icon.ico ^
  --add-data "icon.png;." --add-data "icon.ico;." ^
  --add-data "projects;projects" ^
  main.py || goto :error

echo [3/3] 설치 파일 만드는 중...
set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC (
  echo   Inno Setup 이 없어 설치 파일은 건너뜁니다. ^(exe만 완성^)
  echo   설치 파일까지 만들려면: winget install JRSoftware.InnoSetup  후 build.bat 다시 실행
  goto :done
)
python share_tokens.py
"%ISCC%" /Q installer.iss || goto :error
echo   installer 폴더에 OneNoteExporter_Setup_*.exe 생성 — 이 파일 하나만 다른 사람에게 주면 됩니다.

:done
echo.
echo 완료! dist\OneNoteExporter.exe (직접 실행용)
pause
exit /b 0

:error
echo.
echo 빌드 실패. 위 오류 메시지를 확인하세요.
pause
exit /b 1
