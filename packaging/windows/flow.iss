; The Windows installer of Flow. Build it with build.ps1 (it passes AppVersion and Repo).
; It installs for the current user only (no administrator rights), in
; %LOCALAPPDATA%\Programs\Flow. Your tickets and flows are in %LOCALAPPDATA%\ticket-progress and
; %APPDATA%\ticket-progress: the uninstaller does not delete them.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Repo
  #define Repo "..\.."
#endif

[Setup]
AppId={{6F1C9A52-3B7E-4D8A-9C21-7E5B0D4A8F13}
AppName=Flow
AppVersion={#AppVersion}
AppVerName=Flow {#AppVersion}
AppPublisher=Flow
AppPublisherURL=https://github.com/alonlot/elen2.0
DefaultDirName={localappdata}\Programs\Flow
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir={#Repo}\dist
OutputBaseFilename=Flow-Setup-{#AppVersion}
SetupIconFile={#Repo}\packaging\windows\flow.ico
UninstallDisplayIcon={app}\Flow.exe
UninstallDisplayName=Flow
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "claude"; Description: "Register the MCP server ""flow"" with Claude Code (needs ""claude"" on the PATH)"
Name: "hook"; Description: "Add the gate hook to %USERPROFILE%\.claude\settings.json"
Name: "startup"; Description: "Start Flow when I log in"
Name: "desktopicon"; Description: "A desktop icon"; Flags: unchecked

[Files]
Source: "{#Repo}\dist\Flow\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "{#Repo}\dist\flow-server\*"; DestDir: "{app}\server"; Flags: recursesubdirs ignoreversion
Source: "{#Repo}\skills\*"; DestDir: "{app}\skills"; Excludes: "__pycache__"; Flags: recursesubdirs ignoreversion
Source: "{#Repo}\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Flow"; Filename: "{app}\Flow.exe"; Parameters: "--show"
Name: "{userdesktop}\Flow"; Filename: "{app}\Flow.exe"; Parameters: "--show"; Tasks: desktopicon
Name: "{userstartup}\Flow"; Filename: "{app}\Flow.exe"; Tasks: startup

[Run]
; The default flows, "claude mcp add flow" and the gate hook (see "flow-server.exe setup").
Filename: "{app}\server\flow-server.exe"; Parameters: "setup{code:SetupArgs}"; \
    StatusMsg: "Setting up Flow for Claude Code..."; Flags: runhidden waituntilterminated
Filename: "{app}\Flow.exe"; Parameters: "--show"; Description: "Start Flow"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM Flow.exe"; Flags: runhidden; RunOnceId: "StopFlow"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM flow-server.exe"; Flags: runhidden; RunOnceId: "StopServer"
Filename: "{app}\server\flow-server.exe"; Parameters: "unsetup"; Flags: runhidden waituntilterminated; RunOnceId: "Unsetup"

[Code]
function SetupArgs(Param: String): String;
begin
  Result := '';
  if not WizardIsTaskSelected('claude') then Result := Result + ' --no-claude';
  if not WizardIsTaskSelected('hook') then Result := Result + ' --no-hook';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { An update: stop the running app and its API server, so their files can be replaced. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Flow.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM flow-server.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
