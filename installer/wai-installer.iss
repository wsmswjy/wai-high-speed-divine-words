; Optional Inno Setup 6 script for 「歪的高速神言」 (per-user, no admin required)
; Can be compiled on a standard Windows desktop or GitHub Actions `windows-latest`
; where Inno Setup 6 (`iscc`) is pre-installed:
;   iscc /DSourceDir="path\to\unpacked\wai-high-speed-divine-words" wai-installer.iss

#ifndef SourceDir
  #define SourceDir "wai-high-speed-divine-words"
#endif

#define AppName "歪的高速神言"
#define AppFullName "歪的高速神言 · CSP 流畅预览器"
#define AppVersion "1.1.9"
#define AppPublisher "为什么是歪酱"
#define AppURL "https://github.com/wsmswjy/wai-high-speed-divine-words"

[Setup]
AppId={{8F6D31C9-7A1E-4E9B-9E3A-5A8D1C2B4E11}
AppName={#AppFullName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\Programs\WaiHighSpeedDivineWords
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=wai-high-speed-divine-words-v{#AppVersion}-windows-x64-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\python\pythonw.exe
UninstallDisplayName={#AppFullName}

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\csp_preview.py"" --desktop"; WorkingDir: "{app}"; Comment: "{#AppFullName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\csp_preview.py"" --desktop"; WorkingDir: "{app}"; Comment: "{#AppFullName}"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\csp_preview.py"" --desktop"; WorkingDir: "{app}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent
