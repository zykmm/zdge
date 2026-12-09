#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceDir
  #error SourceDir must point to the staged application
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{4ACB2530-3C4A-44EA-B7E9-08037B9248D9}
AppName=ZDGE
AppVersion={#AppVersion}
AppPublisher=ZDGE contributors
AppPublisherURL=https://github.com/zykmm/zdge
AppSupportURL=https://github.com/zykmm/zdge/issues
DefaultDirName={localappdata}\Programs\ZDGE
DefaultGroupName=ZDGE
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
OutputDir={#OutputDir}
OutputBaseFilename=ZDGE-{#AppVersion}-setup
SetupIconFile=..\app\icons\icon.ico
UninstallDisplayIcon={app}\ZDGE.exe
LicenseFile=..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no
UninstallDisplayName=ZDGE

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[CustomMessages]
english.DesktopShortcut=Create a desktop shortcut
spanish.DesktopShortcut=Crear un acceso directo en el escritorio
english.OpenApp=Open ZDGE
spanish.OpenApp=Abrir ZDGE
english.CleanupFailed=ZDGE could not restore the active session. Accept the Windows permission prompt and try again. No application files have been removed.
spanish.CleanupFailed=ZDGE no pudo restaurar la sesión activa. Acepta el permiso de Windows y vuelve a intentarlo. No se han eliminado archivos de la aplicación.
english.CloseGame=Close your game and ZDGE before updating. This lets the current session restore its changes.
spanish.CloseGame=Cierra el juego y ZDGE antes de actualizar para que la sesión restaure sus cambios.

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopShortcut}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "config.json"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{group}\ZDGE"; Filename: "{app}\ZDGE.exe"
Name: "{autodesktop}\ZDGE"; Filename: "{app}\ZDGE.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ZDGE.exe"; Description: "{cm:OpenApp}"; Flags: nowait postinstall skipifsilent

[Code]
function OwnsRegistration(): Boolean;
var Command: String;
begin
  Result := RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ZDGE', Command) and
    (CompareText(Command, '"' + ExpandConstant('{app}\ZDGE.exe') + '" --start') = 0);
end;

function RunCleanup(Verb: String): Boolean;
var Code: Integer;
begin
  Result := True;
  if OwnsRegistration() then begin
    Result := ShellExec('runas', ExpandConstant('{app}\runtime\python.exe'),
      '"' + ExpandConstant('{app}\zdge.py') + '" ' + Verb,
      ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
    if Result then Result := Code = 0;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\data\status.json')) then
    Result := CustomMessage('CloseGame')
  else if not RunCleanup('stop') then
    Result := CustomMessage('CleanupFailed');
end;

function InitializeUninstall(): Boolean;
begin
  Result := RunCleanup('uninstall');
  if not Result then MsgBox(CustomMessage('CleanupFailed'), mbError, MB_OK);
end;
