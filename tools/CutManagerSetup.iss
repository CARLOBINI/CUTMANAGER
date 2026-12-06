
[Setup]
AppId={{4F18C21C-E986-4A51-A9C0-EFE7D98B2B33}
AppName=CutManager
AppVersion={#CmVersion}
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

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
#include CmFiles

[Icons]
Name: "{group}\CutManager"; Filename: "{app}\CutManager.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\CutManager"; Filename: "{app}\CutManager.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\CutManager.exe"; Description: "{cm:LaunchProgram,CutManager}"; Flags: nowait postinstall skipifsilent

[Code]
var
  DownloadPage: TDownloadWizardPage;
  PackageNames: TArrayOfString;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(SetupMessage(msgWizardPreparing),
    CustomMessage('GettingPackages'), nil);
end;

function UseLocalPackages: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), '/OFFLINE') = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;



procedure PreparePackage(const PackageUrl, Name, Hash: String);
var
  Target: String;
  Index: Integer;
begin
  Index := GetArrayLength(PackageNames);
  SetArrayLength(PackageNames, Index + 1);
  PackageNames[Index] := Name;
  if UseLocalPackages then
  begin
    Target := ExpandConstant('{tmp}\') + Name;
    if not CopyFile(ExpandConstant('{src}\packages\') + Name, Target, False) then
      RaiseException(FmtMessage(CustomMessage('PackageUnavailable'), [Name]));
    if CompareText(GetSHA256OfFile(Target), Hash) <> 0 then
      RaiseException(FmtMessage(CustomMessage('PackageDamaged'), [Name]));
  end
  else
    DownloadPage.Add(PackageUrl, Name, Hash);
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
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      '-NoProfile -NonInteractive -Command "' + Command + '"', '', SW_HIDE,
      ewWaitUntilTerminated, ExitCode) or (ExitCode <> 0) then
    RaiseException(CustomMessage('ExtractionFailed'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  DownloadPage.Clear;
  SetArrayLength(PackageNames, 0);
  try
    #include CmDownload
    if not UseLocalPackages then
    begin
      DownloadPage.Show;
      try
        DownloadPage.Download;
      finally
        DownloadPage.Hide;
      end;
    end;
    ExtractPackages;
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
