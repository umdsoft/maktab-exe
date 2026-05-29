; ============================================================
; Inno Setup Script - Maktab Monitoring Agent
; ============================================================
; Bu skript Windows o'rnatuvchi (installer) yaratish uchun.
;
; Talablar:
; - Inno Setup 6.x
; - dist/school_agent papkasi (PyInstaller natijasi)
;
; Qurish:
; 1. PyInstaller: pyinstaller agent.spec
; 2. Inno Setup: iscc installer.iss
;
; Natija: Output/SchoolAgentSetup.exe
; ============================================================

#define MyAppName "Maktab Monitoring Agent"
#define MyAppVersion "2.2.0"
#define MyAppPublisher "Xorazm viloyati Hokimligi"
#define MyAppURL "https://monitoring.xorazm.uz"
#define MyAppExeName "SchoolAgent.exe"
#define MyAppServiceName "SchoolMonitoringAgent"
#define MyAppChannel "stable"

[Setup]
; Unikal identifikator (GUID)
AppId={{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}

; O'rnatish papkasi
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}

; Imkonlar
AllowNoIcons=yes
DisableProgramGroupPage=yes

; Chiqish
OutputDir=Output
OutputBaseFilename=SchoolAgentSetup
SetupIconFile=dist\school_agent\assets\icons\app_icon.ico

; Siqish
Compression=lzma2
SolidCompression=yes

; Windows versiyasi
MinVersion=10.0

; Admin huquq (UAC)
PrivilegesRequired=admin

; 64-bit
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

; Til
; TODO: O'zbek tilini qo'shish

; Wizard
WizardStyle=modern
WizardSizePercent=120

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
; Name: "uzbek"; MessagesFile: "compiler:Languages\Uzbek.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Asosiy dastur fayllari
Source: "dist\school_agent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; Config papkasi (bo'sh, o'rnatuvchi to'ldiradi)
Source: "dist\school_agent\config\config.schema.json"; DestDir: "{app}\config"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; Xizmatni o'rnatish
Filename: "{app}\{#MyAppExeName}"; Parameters: "install"; StatusMsg: "Xizmatni o'rnatish..."; Flags: runhidden waituntilterminated
; Xizmatni ishga tushirish
Filename: "net"; Parameters: "start {#MyAppServiceName}"; StatusMsg: "Xizmatni ishga tushirish..."; Flags: runhidden waituntilterminated
; Tray ilovasini Startup ga qo'shish
Filename: "{app}\{#MyAppExeName}"; Parameters: "--tray"; Description: "Tray ilovasini ishga tushirish"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Xizmatni to'xtatish
Filename: "net"; Parameters: "stop {#MyAppServiceName}"; Flags: runhidden waituntilterminated
; Xizmatni o'chirish
Filename: "{app}\{#MyAppExeName}"; Parameters: "remove"; Flags: runhidden waituntilterminated

[Registry]
; Startup ga tray qo'shish
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#MyAppName} Tray"; ValueData: """{app}\{#MyAppExeName}"" --tray"; Flags: uninsdeletevalue

[UninstallDelete]
; Log fayllarni o'chirish
Type: filesandordirs; Name: "{app}\logs"
; Vaqtinchalik fayllarni o'chirish
Type: filesandordirs; Name: "{app}\temp"

[Code]
// ============================================================
// Pascal Script - O'rnatuvchi logikasi
// ============================================================

var
  ConfigPage: TInputQueryWizardPage;
  CameraPage: TInputQueryWizardPage;
  SchoolCode, SchoolName, ServerURL, ClientID, ClientSecret: String;
  CameraCount: Integer;

// Maxsus sahifalar yaratish
procedure InitializeWizard;
begin
  // Maktab sozlamalari sahifasi
  ConfigPage := CreateInputQueryPage(wpSelectDir,
    'Maktab sozlamalari',
    'Maktab ma''lumotlarini kiriting',
    'Bu ma''lumotlar markaziy server bilan bog''lanish uchun kerak.');

  ConfigPage.Add('Maktab kodi (masalan: XOR-042):', False);
  ConfigPage.Add('Maktab nomi:', False);
  ConfigPage.Add('Server URL:', False);
  ConfigPage.Add('Client ID:', False);
  ConfigPage.Add('Client Secret:', True); // Parol maydoni

  // Default qiymatlar
  ConfigPage.Values[0] := 'XOR-';
  ConfigPage.Values[1] := '';
  ConfigPage.Values[2] := 'https://monitoring.xorazm.uz';
  ConfigPage.Values[3] := '';
  ConfigPage.Values[4] := '';

  // Kamera sahifasi
  CameraPage := CreateInputQueryPage(ConfigPage.ID,
    'Kamera sozlamalari',
    'Kamera ma''lumotlarini kiriting',
    'Kameralarning RTSP URL manzillarini kiriting.');

  CameraPage.Add('Kamera 1 nomi:', False);
  CameraPage.Add('Kamera 1 RTSP:', False);
  CameraPage.Add('Kamera 2 nomi (ixtiyoriy):', False);
  CameraPage.Add('Kamera 2 RTSP (ixtiyoriy):', False);
end;

// Ma'lumotlarni validatsiya qilish
function NextButtonClick(CurPageID: Integer): Boolean;
var
  Code: String;
begin
  Result := True;

  if CurPageID = ConfigPage.ID then
  begin
    Code := ConfigPage.Values[0];

    // Maktab kodi formati tekshiruvi
    if Length(Code) < 7 then
    begin
      MsgBox('Maktab kodi formati: XOR-XXX (masalan: XOR-042)', mbError, MB_OK);
      Result := False;
      Exit;
    end;

    // Majburiy maydonlar
    if ConfigPage.Values[1] = '' then
    begin
      MsgBox('Maktab nomini kiriting!', mbError, MB_OK);
      Result := False;
      Exit;
    end;

    if ConfigPage.Values[3] = '' then
    begin
      MsgBox('Client ID ni kiriting!', mbError, MB_OK);
      Result := False;
      Exit;
    end;

    if ConfigPage.Values[4] = '' then
    begin
      MsgBox('Client Secret ni kiriting!', mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;

  if CurPageID = CameraPage.ID then
  begin
    // Kamida bitta kamera bo'lishi kerak
    if (CameraPage.Values[0] = '') or (CameraPage.Values[1] = '') then
    begin
      MsgBox('Kamida bitta kamera sozlanishi kerak!', mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;
end;

// Config faylini yaratish
procedure CreateConfigFile;
var
  ConfigContent: String;
  ConfigFile: String;
begin
  ConfigFile := ExpandConstant('{app}\config\config.json');

  ConfigContent := '{' + #13#10;
  ConfigContent := ConfigContent + '  "school_code": "' + ConfigPage.Values[0] + '",' + #13#10;
  ConfigContent := ConfigContent + '  "school_name": "' + ConfigPage.Values[1] + '",' + #13#10;
  ConfigContent := ConfigContent + '  "server_url": "' + ConfigPage.Values[2] + '",' + #13#10;
  ConfigContent := ConfigContent + '  "auth": {' + #13#10;
  ConfigContent := ConfigContent + '    "client_id": "' + ConfigPage.Values[3] + '",' + #13#10;
  ConfigContent := ConfigContent + '    "client_secret": "' + ConfigPage.Values[4] + '"' + #13#10;
  ConfigContent := ConfigContent + '  },' + #13#10;
  ConfigContent := ConfigContent + '  "cameras": [' + #13#10;

  // Kamera 1 (majburiy)
  ConfigContent := ConfigContent + '    {' + #13#10;
  ConfigContent := ConfigContent + '      "id": "cam-1",' + #13#10;
  ConfigContent := ConfigContent + '      "name": "' + CameraPage.Values[0] + '",' + #13#10;
  ConfigContent := ConfigContent + '      "rtsp": "' + CameraPage.Values[1] + '"' + #13#10;
  ConfigContent := ConfigContent + '    }';

  // Kamera 2 (ixtiyoriy)
  if (CameraPage.Values[2] <> '') and (CameraPage.Values[3] <> '') then
  begin
    ConfigContent := ConfigContent + ',' + #13#10;
    ConfigContent := ConfigContent + '    {' + #13#10;
    ConfigContent := ConfigContent + '      "id": "cam-2",' + #13#10;
    ConfigContent := ConfigContent + '      "name": "' + CameraPage.Values[2] + '",' + #13#10;
    ConfigContent := ConfigContent + '      "rtsp": "' + CameraPage.Values[3] + '"' + #13#10;
    ConfigContent := ConfigContent + '    }';
  end;

  ConfigContent := ConfigContent + #13#10 + '  ],' + #13#10;
  ConfigContent := ConfigContent + '  "sampling": { "fps": 2, "motion_boost_fps": 5 },' + #13#10;
  ConfigContent := ConfigContent + '  "quality": { "min_face_px": 80, "max_blur": 100, "max_yaw_deg": 35 },' + #13#10;
  ConfigContent := ConfigContent + '  "upload": { "batch_size": 25, "max_retry": 5 },' + #13#10;
  ConfigContent := ConfigContent + '  "queue": { "retention_days": 7, "max_disk_gb": 20 },' + #13#10;
  ConfigContent := ConfigContent + '  "offline": { "enabled": true, "match_threshold": 0.55 }' + #13#10;
  ConfigContent := ConfigContent + '}';

  SaveStringToFile(ConfigFile, ConfigContent, False);
end;

// O'rnatish tugagandan keyin
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    CreateConfigFile;
  end;
end;

// Firewall qoidasi qo'shish
procedure AddFirewallRule;
var
  ResultCode: Integer;
begin
  Exec('netsh', 'advfirewall firewall add rule name="Maktab Monitoring Agent" dir=out action=allow program="' + ExpandConstant('{app}\{#MyAppExeName}') + '" enable=yes', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;
