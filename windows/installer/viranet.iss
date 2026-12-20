; ViraNet Windows installer (Inno Setup 6.5+). One setup file that carries the whole client:
; the self-contained .NET app, OpenVPN 2.6 + wintun, WinDivert, the Vazirmatn font (embedded in the app),
; config.json and the server packs. Built by .github/workflows/windows.yml.
;
;   iscc /DAppVersion=1.0.14 /DSourceDir=..\artifacts\publish /DOutputDir=..\artifacts [/DSign] viranet.iss
;
; With /DSign, ISCC must also get /Svnsign=... (the sign command); setup and uninstaller are then signed.

#ifndef AppVersion
  #define AppVersion "1.0.14"
#endif
#ifndef SourceDir
  #define SourceDir "..\artifacts\publish"
#endif
#ifndef OutputDir
  #define OutputDir "..\artifacts"
#endif

[Setup]
AppId={{6C1E3B52-7A0D-4E39-9B4F-2A9F0D6E7A11}
AppName=ViraNet
AppVersion={#AppVersion}
AppVerName=ViraNet {#AppVersion}
AppPublisher=ViraNet
AppCopyright=© 2026 ViraNet
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=ViraNet
VersionInfoDescription=ViraNet Setup
VersionInfoProductName=ViraNet
VersionInfoProductVersion={#AppVersion}
VersionInfoCopyright=© 2026 ViraNet
DefaultDirName={autopf}\ViraNet
DefaultGroupName=ViraNet
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=viranet-{#AppVersion}-windows
SetupIconFile=..\src\ViraNet.App\Assets\viranet.ico
UninstallDisplayIcon={app}\ViraNet.exe
UninstallDisplayName=ViraNet
WizardStyle=modern
WizardImageFile=assets\wizard.bmp,assets\wizard@2x.bmp
WizardSmallImageFile=assets\wizard-small.bmp,assets\wizard-small@2x.bmp
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
; The app holds this mutex while it runs; setup and uninstall ask the user to close it first.
AppMutex=Local\viranet-ui
CloseApplications=yes
RestartApplications=no
ShowLanguageDialog=no
LanguageDetectionMethod=none
#ifdef Sign
SignTool=vnsign
SignedUninstaller=yes
#endif

[Languages]
Name: "fa"; MessagesFile: "lang\Farsi.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
fa.DesktopIcon=ساخت میانبر روی دسکتاپ
fa.AutoStart=اجرای خودکار ویرانت هنگام ورود به ویندوز
fa.ExtraTasks=گزینه‌های بیشتر:
fa.RunNow=اجرای ویرانت
en.DesktopIcon=Create a desktop shortcut
en.AutoStart=Start ViraNet when I sign in to Windows
en.ExtraTasks=More options:
en.RunNow=Run ViraNet

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "{cm:ExtraTasks}"
Name: "autostart"; Description: "{cm:AutoStart}"; GroupDescription: "{cm:ExtraTasks}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ViraNet"; Filename: "{app}\ViraNet.exe"; Comment: "ViraNet"
Name: "{autodesktop}\ViraNet"; Filename: "{app}\ViraNet.exe"; Comment: "ViraNet"; Tasks: desktopicon

[Registry]
; Off by default. Starts minimized so sign-in is not interrupted.
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ViraNet"; ValueData: """{app}\ViraNet.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
; The client runs without admin rights. The ViraNetTunnel service (LocalSystem, created below) owns the tunnel,
; so connecting and switching servers never shows a UAC prompt.
Filename: "{app}\ViraNet.exe"; Description: "{cm:RunNow}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallDelete]
Type: filesandordirs; Name: "{app}\vpn"
Type: dirifempty; Name: "{app}"

[Code]
// Stop and remove the WinDivert driver service only when it was loaded from this install folder,
// so another program that uses WinDivert (for example GoodbyeDPI) is never touched.
procedure StopOwnWinDivert();
var
  ImagePath, AppDir: String;
  Code: Integer;
begin
  if not RegQueryStringValue(HKLM, 'SYSTEM\CurrentControlSet\Services\WinDivert', 'ImagePath', ImagePath) then
    exit;
  AppDir := Lowercase(ExpandConstant('{app}'));
  if Pos(AppDir, Lowercase(ImagePath)) = 0 then
    exit;
  Exec(ExpandConstant('{sys}\sc.exe'), 'stop WinDivert', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\sc.exe'), 'delete WinDivert', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

const
  TunnelService = 'ViraNetTunnel';

procedure Sc(Params: String);
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\sc.exe'), Params, '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// net stop waits until the service has stopped, so its files are no longer in use.
procedure StopTunnelService();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\net.exe'), 'stop ' + TunnelService, '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// The tunnel service: LocalSystem, automatic start, restarts after a crash. The signed-in user may start it
// and query it (IU: RP), but not stop, reconfigure or delete it.
procedure InstallTunnelService();
var
  Bin: String;
begin
  Bin := '"\"' + ExpandConstant('{app}\ViraNet.exe') + '\" --service"';
  Sc('create ' + TunnelService + ' binPath= ' + Bin + ' start= auto obj= LocalSystem DisplayName= "ViraNet Tunnel"');
  Sc('config ' + TunnelService + ' binPath= ' + Bin + ' start= auto obj= LocalSystem DisplayName= "ViraNet Tunnel"');
  Sc('description ' + TunnelService + ' "ViraNet VPN tunnel: runs OpenVPN, the Wintun adapter and per-app split for the ViraNet app."');
  Sc('failure ' + TunnelService + ' reset= 86400 actions= restart/5000/restart/5000/restart/30000');
  Sc('sdset ' + TunnelService + ' D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;CCLCSWRPLOCRRC;;;IU)(A;;CCLCSWLOCRRC;;;SU)');
  Sc('start ' + TunnelService);
end;

// Before Restart Manager looks for files in use: the running service would otherwise hold ViraNet.exe.
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopTunnelService();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    StopTunnelService();
    StopOwnWinDivert();
  end;
  if CurStep = ssPostInstall then
    InstallTunnelService();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    StopTunnelService();
    Sc('delete ' + TunnelService);
    StopOwnWinDivert();
  end;
end;
