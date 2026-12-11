; Artemis Windows kurucu betiği (Inno Setup 6).
; Derleme betiği /DMyAppVersion=... parametresiyle sürümü geçer (CI release-windows.yml bunu pyproject.toml'dan geçirir).
; Aşağıdaki varsayılan yalnız elle derleme içindir; tests/test_release_workflow.py pyproject sürümüyle hizalı tutar.
#ifndef MyAppVersion
  #define MyAppVersion "0.2.16"
#endif

[Setup]
AppId={{8D6D4A7E-4D1B-4C9A-9D5F-3B2E7A1C6F04}
AppName=Artemis
AppVersion={#MyAppVersion}
AppPublisher=Artemis
AppPublisherURL=https://github.com/UmutErayAltay/artemis
AppSupportURL=https://github.com/UmutErayAltay/artemis/issues
AppUpdatesURL=https://github.com/UmutErayAltay/artemis/releases
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName=Artemis
VersionInfoCompany=Artemis
VersionInfoDescription=Artemis Masaüstü Asistanı Kurulumu
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DefaultDirName={localappdata}\Programs\Artemis
DefaultGroupName=Artemis
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
; Kullanıcı başına kurulum {localappdata}\Programs\Artemis altına yapılır; klasör seçimine gerek yoktur.
; [UninstallDelete] {app} dizinini tamamen sildiği için Belgeler gibi seçilen bir klasör silinebilirdi.
DisableDirPage=yes
SetupIconFile=..\artemis\channels\desktop\artemis.ico
InfoBeforeFile=PRIVACY.txt
UninstallDisplayIcon={app}\Artemis.exe
OutputDir=..\dist\installer
OutputBaseFilename=Artemis-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Güncellemede eski sürümün _internal dosyaları kalırsa birden çok artemis_tr-*.dist-info birikir ve
; Hakkında eski sürümü (0.1.0) gösterir, eski modüller yeni kodun yanında durur (2026-11-26). Klasör
; yalnız uygulamanındır (DisableDirPage=yes, {app} sabit); kullanıcı verisi %APPDATA%\Artemis'tedir.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Artemis\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Artemis"; Filename: "{app}\Artemis.exe"
Name: "{autodesktop}\Artemis"; Filename: "{app}\Artemis.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Artemis.exe"; Description: "{cm:LaunchProgram,Artemis}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Kurulan dosyaları Inno kendisi kaldırır; burada yalnız boş kalan klasör silinir. filesandordirs
; /DIR= ile seçilmiş bir klasörü (ör. Belgeler) tümüyle silebilirdi. Kullanıcı verisi %APPDATA%\Artemis.
; Fark güncellemesi (ADR 0094) Inno kaydında olmayan dosyalar ekleyebilir; _internal yalnız uygulamanındır.
Type: filesandordirs; Name: "{app}\_internal"
Type: dirifempty; Name: "{app}"
