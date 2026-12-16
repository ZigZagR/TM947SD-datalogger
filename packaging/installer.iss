[Setup]
AppId=TM947SD.Datalogger
AppName=TM947SD Monitor
AppVersion=2.3.0
DefaultDirName={localappdata}\Programs\TM947SD
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
WizardStyle=modern
OutputDir=..\dist
OutputBaseFilename=TM947SD-Setup
SetupIconFile=..\build\TM947SD.ico
UninstallDisplayIcon={app}\TM947SD.exe
Compression=lzma2/fast
CloseApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na Área de Trabalho"
Name: "autostart"; Description: "Abrir o monitor ao entrar no Windows"; Flags: unchecked

[Files]
Source: "..\dist\TM947SD.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\exemplo.xlsx"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\TM947SD Monitor"; Filename: "{app}\TM947SD.exe"
Name: "{userdesktop}\TM947SD Monitor"; Filename: "{app}\TM947SD.exe"; Tasks: desktopicon
Name: "{userstartup}\TM947SD Monitor"; Filename: "{app}\TM947SD.exe"; Tasks: autostart

[Run]
Filename: "{app}\TM947SD.exe"; Description: "Abrir TM947SD Monitor"; Flags: nowait postinstall skipifsilent
