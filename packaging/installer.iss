; Inno Setup script for the PhoneBridge installer.
;   iscc /DAppVersion=0.1.0 packaging\installer.iss
; Installs for the current user (no admin rights needed) into
; %LOCALAPPDATA%\Programs\PhoneBridge. Uninstalling removes the program only: backups,
; reports and logs in %LOCALAPPDATA%\PhoneBridge stay until the user deletes them, because
; they can be the only copy of someone's data.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{7E0C3F4B-5B8E-4F7E-9C51-2E8C6D1B4A90}
AppName=PhoneBridge
AppVersion={#AppVersion}
AppVerName=PhoneBridge {#AppVersion}
AppPublisher=PhoneBridge
DefaultDirName={autopf}\PhoneBridge
DefaultGroupName=PhoneBridge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\LICENSE
SetupIconFile=phonebridge.ico
UninstallDisplayIcon={app}\PhoneBridge.exe
OutputDir=..\dist
OutputBaseFilename=PhoneBridge-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\PhoneBridge\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PhoneBridge"; Filename: "{app}\PhoneBridge.exe"
Name: "{group}\PhoneBridge demo (no phones needed)"; Filename: "{app}\PhoneBridge.exe"; Parameters: "--simulate"
Name: "{autodesktop}\PhoneBridge"; Filename: "{app}\PhoneBridge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PhoneBridge.exe"; Description: "{cm:LaunchProgram,PhoneBridge}"; Flags: nowait postinstall skipifsilent
