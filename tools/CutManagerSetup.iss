
[Setup]
AppId={{4F18C21C-E986-4A51-A9C0-EFE7D98B2B33}
AppName=CutManager
AppVersion={code:ReleaseVersion}
AppPublisher=DevStudio
AppPublisherURL=https://www.devstudio.it/
DefaultDirName={localappdata}\Programs\DevStudio\CutManager
DefaultGroupName=CutManager
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile={#CmIcon}
UninstallDisplayIcon={app}\CutManager.exe
OutputBaseFilename=CutManagerSetup
CloseApplications=yes
RestartApplications=no
VersionInfoCompany=DevStudio
VersionInfoDescription=CutManager Setup
VersionInfoVersion={#CmVersion}
VersionInfoProductTextVersion={#CmVersion}

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"
#ifdef CmChineseMessages
Name: "zh_CN"; MessagesFile: "{#CmChineseMessages}"
#endif

#define CmWindow SourcePath + '\CutManagerSetupWindow.ps1'
[Files]
Source: "{#CmWindow}"; Flags: dontcopy
Source: "{#CmCatalog}"; Flags: dontcopy
#include CmFiles

[Icons]
Name: "{group}\CutManager"; Filename: "{app}\CutManager.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\CutManager"; Filename: "{app}\CutManager.exe"; WorkingDir: "{app}"; Check: CreateDesktopShortcut

[Run]
Filename: "{app}\CutManager.exe"; Description: "{cm:LaunchProgram,CutManager}"; Flags: nowait postinstall skipifsilent

[Code]
var
  DownloadPage: TDownloadWizardPage;
  PackageNames, MissingPackages: TArrayOfString;
  CacheDir, SelectedVersion: String;
  DownloadCount: Integer;

function CreateDesktopShortcut: Boolean;
begin
  Result := not FileExists(ExpandConstant('{autodesktop}\CutManager.lnk'));
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing),
    CustomMessage('GettingPackages'), nil);
end;

function Argument(const Prefix: String): String;
var
  I: Integer;
  Value: String;
begin
  Result := '';
  for I := 1 to ParamCount do
  begin
    Value := ParamStr(I);
    if CompareText(Copy(Value, 1, Length(Prefix)), Prefix) = 0 then
    begin
      Result := Copy(Value, Length(Prefix) + 1, MaxInt);
      Exit;
    end;
  end;
end;

function HasSwitch(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := True;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then Exit;
  Result := False;
end;

function UseLocalPackages: Boolean;
begin
  Result := HasSwitch('/OFFLINE');
end;

function PowerShellExe: String;
begin
  Result := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
end;

function ReleaseVersion(Param: String): String;
begin
  Result := SelectedVersion;
  if Result = '' then Result := '{#CmVersion}';
end;

function InitializeSetup: Boolean;
var
  Command, Language: String;
  ExitCode: Integer;
begin
  SelectedVersion := Argument('/VERSION=');
  if SelectedVersion = '' then SelectedVersion := '{#CmVersion}';
  Result := WizardSilent or HasSwitch('/WORKER');
  if Result then Exit;
  ExtractTemporaryFile('CutManagerSetupWindow.ps1');
  ExtractTemporaryFile('CutManagerCatalog.json');
  Language := ActiveLanguage;
  Command := '-NoProfile -NonInteractive -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{tmp}\CutManagerSetupWindow.ps1') + '" -Bootstrap "' +
    ExpandConstant('{srcexe}') + '" -Catalog "' +
    ExpandConstant('{tmp}\CutManagerCatalog.json') + '" -Language "' + Language + '"';
  if UseLocalPackages then Command := Command + ' -Offline';
  if not Exec(PowerShellExe, Command, '', SW_SHOWNORMAL, ewWaitUntilTerminated, ExitCode) or (ExitCode <> 0) then
    MsgBox(CustomMessage('WindowFailed'), mbError, MB_OK);
end;


procedure PreparePackage(const PackageUrl, Name, Hash: String);
var
  Target, CachedFile: String;
  Index: Integer;
begin
  Index := GetArrayLength(PackageNames);
  SetArrayLength(PackageNames, Index + 1);
  PackageNames[Index] := Name;
  Target := ExpandConstant('{tmp}\') + Name;
  if UseLocalPackages then
  begin
    if not CopyFile(ExpandConstant('{src}\packages\') + Name, Target, False) then
      RaiseException(FmtMessage(CustomMessage('PackageUnavailable'), [Name]));
    if CompareText(GetSHA256OfFile(Target), Hash) <> 0 then
      RaiseException(FmtMessage(CustomMessage('PackageDamaged'), [Name]));
  end
  else
  begin
    CachedFile := AddBackslash(CacheDir) + Name;
    if FileExists(CachedFile) and (CompareText(GetSHA256OfFile(CachedFile), Hash) = 0) and
       CopyFile(CachedFile, Target, False) then
      Log('Reused verified package: ' + Name)
    else
    begin
      DownloadPage.Add(PackageUrl, Name, Hash);
      SetArrayLength(MissingPackages, DownloadCount + 1);
      MissingPackages[DownloadCount] := Name;
      DownloadCount := DownloadCount + 1;
    end;
  end;
end;

function PowerShellLiteral(Value: String): String;
begin
  StringChangeEx(Value, #39, #39 + #39, True);
  Result := #39 + Value + #39;
end;

procedure ExtractPackages;
var
  I, ExitCode: Integer;
  Command, Stage: String;
begin
  Stage := ExpandConstant('{tmp}\stage');
  Command := '$ErrorActionPreference = ' + PowerShellLiteral('Stop') + '; ';
  for I := 0 to GetArrayLength(PackageNames) - 1 do
    Command := Command + 'Expand-Archive -LiteralPath ' +
      PowerShellLiteral(ExpandConstant('{tmp}\') + PackageNames[I]) +
      ' -DestinationPath ' + PowerShellLiteral(Stage) + ' -Force; ';
  if not Exec(PowerShellExe,
      '-NoProfile -NonInteractive -Command "' + Command + '"', '', SW_HIDE,
      ewWaitUntilTerminated, ExitCode) or (ExitCode <> 0) then
    RaiseException(CustomMessage('ExtractionFailed'));
  if not SaveStringToFile(AddBackslash(Stage) + 'cutmanager-version.txt', SelectedVersion, False) then
    RaiseException(CustomMessage('ExtractionFailed'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  I: Integer;
begin
  Result := '';
  DownloadPage.Clear;
  SetArrayLength(PackageNames, 0);
  DownloadCount := 0;
  SetArrayLength(MissingPackages, 0);
  CacheDir := ExpandConstant('{localappdata}\DevStudio\CutManager\updates');
  try
    #include CmDownload
    if GetArrayLength(PackageNames) = 0 then RaiseException(CustomMessage('VersionUnavailable'));
    if DownloadCount > 0 then
    begin
      DownloadPage.Show;
      try
        DownloadPage.Download;
      finally
        DownloadPage.Hide;
      end;
    end;
    ExtractPackages;
    if not UseLocalPackages and ForceDirectories(CacheDir) then
      for I := 0 to DownloadCount - 1 do
        CopyFile(ExpandConstant('{tmp}\') + MissingPackages[I], AddBackslash(CacheDir) + MissingPackages[I], False);
  except
    Result := GetExceptionMessage;
  end;
end;

[CustomMessages]
GettingPackages=Downloading and verifying the CutManager components…
PackageUnavailable=Package missing or unreadable: %1
PackageDamaged=Package failed SHA-256 verification: %1
it.GettingPackages=Scaricamento e verifica dei componenti di CutManager…
it.PackageUnavailable=Pacchetto mancante o illeggibile: %1
it.PackageDamaged=Verifica SHA-256 del pacchetto non riuscita: %1
ExtractionFailed=The CutManager packages could not be extracted.
it.ExtractionFailed=Estrazione dei pacchetti CutManager non riuscita.
WindowFailed=Unable to open the CutManager installer.
it.WindowFailed=Impossibile aprire il setup di CutManager.
VersionUnavailable=The selected version is unavailable.
it.VersionUnavailable=La versione selezionata non è disponibile.
