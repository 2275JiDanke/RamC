; RamC 的 Inno Setup 脚本（等 ISCC 可用时用；没装 Inno Setup 时用 install.ps1）
;
; 为什么同时留两套：
;   - install.ps1 不依赖任何外部工具，装到 %LOCALAPPDATA% 免管理员，今天就能用；
;   - Inno 版本能生成带签名的 setup.exe，适合发给别人。两者装出来的目录结构一致，
;     都是把 PyInstaller 的目录版（RAMC_ONEDIR=1）原样铺进去。
;
; 构建：
;   python tools\build_installer.py --build            # 产出 dist\RamC（目录版）
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\RamC.iss
; 输出：dist\installer\RamC-<version>-setup.exe

#define AppName "RamC"
#define AppExe "RamC.exe"
#define AppPublisher "RamC"
; 版本号在构建脚本里用 /DAppVersion=x.y.z 覆盖；这里给个兜底值
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{9E2C3A64-5F1B-4C77-9E2A-1F6B7C8D9E01}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
; 默认不需要管理员：装到用户目录，避免每次启动都弹 UAC
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename=RamC-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
; 目录版约 93 MB，压缩后 30-40 MB
SetupIconFile=..\ramc.ico

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
; 目录版载荷：RamC.exe + _internal\（Qt 与 Python 运行时）
Source: "..\dist\RamC\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; 默认勾选但不强制：装完直接起一次，用户能马上确认能跑
Filename: "{app}\{#AppExe}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent
