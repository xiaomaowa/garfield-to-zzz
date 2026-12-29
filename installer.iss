; Inno Setup 安装包脚本（免费软件：https://jrsoftware.org/isinfo.php）
; 由 BUILD_WINDOWS.cmd 在 PyInstaller 打包后自动调用 ISCC 编译；
; 也可手动打开本文件点 Compile。产物：dist\GarfieldToZZZ-Setup-1.4.7.exe
; 注意：用户数据在 %APPDATA%\ResumeMailAssistant，卸载时不删除。

#define MyAppName "Garfield to ZZZ"
#define MyAppVersion "1.4.7"
#define MyAppExeName "GarfieldToZZZ.exe"

[Setup]
AppId={{48587D16-9F8C-4562-89C8-AB06EAE3B0E2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Garfield to ZZZ
DefaultDirName={autopf}\GarfieldToZZZ
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=GarfieldToZZZ-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："

[Files]
Source: "dist\GarfieldToZZZ\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent
