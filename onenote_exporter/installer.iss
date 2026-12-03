; OneNote 글 내보내기 설치 파일 (Inno Setup 6)
; build.bat 이 exe를 만든 뒤 자동으로 이 스크립트를 컴파일 → installer\OneNoteExporter_Setup_버전.exe
; 사용자 폴더(%LOCALAPPDATA%\Programs)에 설치 → 관리자 권한 없이 설치되고, 설정·기록 파일을 exe 옆에 저장 가능

#define AppName "OneNote 글 내보내기"
#define AppExe "OneNoteExporter.exe"
#ifndef AppVersion
  #define AppVersion "3.1"
#endif

[Setup]
AppId={{6B1E2F0A-4C55-4E0B-9D7E-1A3C5B7D9E21}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=JNC
DefaultDirName={localappdata}\Programs\OneNoteExporter
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename=OneNoteExporter_Setup_{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
#if FileExists(AddBackslash(CompilerPath) + "Languages\Korean.isl")
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
#else
Name: "en"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; GroupDescription: "바로가기:"
Name: "installclaude"; Description: "Claude Code 설치 (AI 원고 생성에 필요 · 이 PC에 없을 때만 표시)"; GroupDescription: "추가 설치:"; Check: not ClaudeInstalled

[Files]
; exe 하나만 설치 (기본 지침 projects 는 exe 안에 들어 있고 처음 실행할 때 옆에 풀림)
; 개인 config.json · 사용기록 · 업로드기록 · logs · output 은 넣지 않음 (계정 토큰만 shared_tokens.json 으로)
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; DestName: "사용설명서.md"; Flags: ignoreversion
#if FileExists(AddBackslash(SourcePath) + "installer\shared_tokens.json")
Source: "installer\shared_tokens.json"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\사용설명서"; Filename: "{app}\사용설명서.md"
Name: "{group}\{#AppName} 제거"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""irm https://claude.ai/install.ps1 | iex"""; StatusMsg: "Claude Code 설치 중… (1~2분)"; Tasks: installclaude; Flags: waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "지금 실행"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 제거해도 설정·토큰·기록·원고(config.json, logs, output, projects, 엑셀)는 남겨 둠 (다시 설치하면 그대로 이어서)
Type: filesandordirs; Name: "{app}\__pycache__"

[Code]
function ClaudeInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{%USERPROFILE}\.local\bin\claude.exe')) or
            FileExists(ExpandConstant('{userappdata}\npm\claude.cmd'));
end;
