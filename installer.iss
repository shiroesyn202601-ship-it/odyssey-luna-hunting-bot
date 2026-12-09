; Installer Luna Hunting Bot (Inno Setup 6). Jangan compile langsung — jalankan build-installer.bat.
; Dipasang per-user ke %LOCALAPPDATA%\Programs karena aplikasi menyimpan config, log, akun dan
; browser-profile di sebelah .exe (Program Files tidak bisa ditulis tanpa admin).

#define AppName "Luna Hunting Bot"
#define AppExe "LunaHuntingBot.exe"
#ifndef AppVersion
  #define AppVersion "1.6.0"
#endif
#ifndef SourceDir
  #define SourceDir "build\installer-dist\LunaHuntingBot"
#endif

[Setup]
AppId={{8C8C341D-703B-4287-96F6-9FA8A23A4593}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename=LunaHuntingBot-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; hanya program; data pengguna (config.yaml, accounts.yaml, browser-profile, log) dibuat saat aplikasi jalan
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
// Bot membuka game lewat Google Chrome. Kalau belum ada, beri tahu sebelum memasang.
function ChromeInstalled(): Boolean;
begin
  Result :=
    RegKeyExists(HKLM, 'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe') or
    RegKeyExists(HKCU, 'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe') or
    FileExists(ExpandConstant('{commonpf}\Google\Chrome\Application\chrome.exe')) or
    FileExists(ExpandConstant('{commonpf32}\Google\Chrome\Application\chrome.exe')) or
    FileExists(ExpandConstant('{localappdata}\Google\Chrome\Application\chrome.exe'));
end;

function InitializeSetup(): Boolean;
var
  ErrCode: Integer;
begin
  Result := True;
  if not ChromeInstalled() then
  begin
    if MsgBox('Google Chrome belum terpasang di PC ini.' + #13#10 +
              'Luna Hunting Bot butuh Google Chrome untuk membuka game.' + #13#10#13#10 +
              'Buka halaman download Chrome sekarang?' + #13#10 +
              '(Instalasi bot tetap dilanjutkan. Pasang Chrome sebelum memakai bot.)',
              mbConfirmation, MB_YESNO) = IDYES then
      ShellExec('open', 'https://www.google.com/chrome/', '', '', SW_SHOWNORMAL, ewNoWait, ErrCode);
  end;
end;

[UninstallDelete]
; file sementara; config/akun/browser-profile sengaja dibiarkan supaya install ulang tidak kehilangan setting
Type: files; Name: "{app}\.instance-*.lock"
Type: files; Name: "{app}\.instance-*.json"
