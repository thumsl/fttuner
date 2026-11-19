; The Windows installer of fttuner (Inno Setup 6), made of what PyInstaller built in dist\fttuner:
;
;   iscc /DAppVersion=0.1.0 tuner\packaging\windows\fttuner.iss      -> dist\fttuner-windows-x64-setup.exe
;
; For this user alone, in %LOCALAPPDATA%\Programs\fttuner: no administrator needed, and the app can update itself.
; Run silently by an update (/VERYSILENT /after=<pid>), it starts the app again in the background once installed.

#ifndef AppVersion
  #error Give the version: iscc /DAppVersion=X.Y.Z
#endif

[Setup]
AppId={{6B1F3E0A-5C2D-4C8E-9F1A-7D2B3C4E5F60}
AppName=fttuner
AppVersion={#AppVersion}
AppVerName=fttuner {#AppVersion}
AppPublisherURL=https://tuner.thums.com.br
AppSupportURL=https://github.com/thumsl/fttuner
AppUpdatesURL=https://github.com/thumsl/fttuner/releases
DefaultDirName={localappdata}\Programs\fttuner
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\..\dist
OutputBaseFilename=fttuner-windows-x64-setup
SetupIconFile=..\fttuner.ico
UninstallDisplayIcon={app}\fttuner.exe
UninstallDisplayName=fttuner
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; an fttuner still running holds its files: it is closed (an update has it stop by itself first)
CloseApplications=force
RestartApplications=no

[InstallDelete]
; what an earlier version carried and this one may not
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\..\dist\fttuner\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Icons]
Name: "{userprograms}\fttuner"; Filename: "{app}\fttuner.exe"
Name: "{userdesktop}\fttuner"; Filename: "{app}\fttuner.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\fttuner.exe"; Description: "Start fttuner"; Flags: nowait postinstall skipifsilent
Filename: "{app}\fttuner.exe"; Parameters: "--background --after {param:after|0}"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM fttuner.exe /F"; Flags: runhidden; RunOnceId: "StopFttuner"

[Code]
var
  Installed: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    Installed := True;
end;

procedure DeinitializeSetup();
var
  AppExe: String;
  Code: Integer;
begin
  { an update the app ran silently, and stopped for, that did not get through: the app is started again as it is }
  if WizardSilent and not Installed then
  begin
    AppExe := ExpandConstant('{localappdata}\Programs\fttuner\fttuner.exe');
    if FileExists(AppExe) then
      Exec(AppExe, '--background', '', SW_HIDE, ewNoWait, Code);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { the app set itself to start at login (fttune/autostart.py): that goes with it }
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'fttuner');
end;
