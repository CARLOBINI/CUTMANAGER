[CmdletBinding(DefaultParameterSetName='Sign')]
param(
    [Parameter(Mandatory, ParameterSetName='Sign')][Alias('SetupPath')][string]$ExePath,
    [Parameter(ParameterSetName='Sign')][string]$ReceiptPath,
    [Parameter(Mandatory, ParameterSetName='Check')][switch]$Check,
    [string]$ConfigPath
)
$ErrorActionPreference = 'Stop'

if (-not $ConfigPath) {
    $ConfigPath = $env:CUTMANAGER_SIGNING_CONFIG
    if (-not $ConfigPath) { $ConfigPath = $env:PRINTSTUDIO_SIGNING_CONFIG }
    if (-not $ConfigPath) { $ConfigPath = Join-Path $PSScriptRoot '../userdata/release-signing/config.json' }
}
if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
    throw 'Configurazione firma mancante. Indica il file creato da Gestione Release di PrintStudio 8i.'
}
$config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($config.schema -ne 1 -or $config.enabled -ne $true) {
    throw 'La configurazione di firma deve usare lo schema 1 ed essere attiva.'
}

function Find-SignTool {
    $command = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    if (${env:ProgramFiles(x86)}) {
        $sdk = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits/10/bin'
        $versions = Get-ChildItem -LiteralPath $sdk -Directory -ErrorAction SilentlyContinue |
            Where-Object Name -Match '^\d+\.\d+\.\d+\.\d+$' |
            Sort-Object { [version]$_.Name } -Descending
        foreach ($version in $versions) {
            $tool = Join-Path $version.FullName 'x64/signtool.exe'
            if (Test-Path -LiteralPath $tool -PathType Leaf) { return $tool }
        }
    }
    throw 'SignTool non disponibile. Servono i Signing Tools del Windows SDK.'
}

$tool = Find-SignTool
$description = if ($Check) { 'CutManager' } else { [IO.Path]::GetFileNameWithoutExtension($ExePath) }
$signArguments = @('sign', '/fd', 'SHA256', '/td', 'SHA256', '/tr', 'http://timestamp.acs.microsoft.com',
    '/d', $description)
switch ($config.provider) {
    'certificate' {
        if ($config.store -notin @('CurrentUser','LocalMachine') -or $config.thumbprint -notmatch '^[a-fA-F0-9]{40}$') {
            throw 'Indica archivio Windows e impronta SHA-1 del certificato Code Signing.'
        }
        $certificate = Get-Item -LiteralPath "Cert:/$($config.store)/My/$($config.thumbprint)" -ErrorAction SilentlyContinue
        $eku = $certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' } | Select-Object -First 1
        $codeSigning = if ($eku) {
            $usage = [Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($eku, $eku.Critical)
            @($usage.EnhancedKeyUsages | ForEach-Object Value)
        }
        $now = Get-Date
        if (-not $certificate -or -not $certificate.HasPrivateKey -or $certificate.NotAfter -le $now -or
                $certificate.NotBefore -gt $now -or $codeSigning -notcontains '1.3.6.1.5.5.7.3.3') {
            throw 'Certificato Code Signing non disponibile, non valido o senza chiave privata.'
        }
        $chain = [Security.Cryptography.X509Certificates.X509Chain]::new()
        try {
            if (-not $chain.Build($certificate)) { throw 'La catena del certificato non è attendibile.' }
        } finally { $chain.Dispose() }
        $signArguments += @('/sha1', $config.thumbprint)
        if ($config.store -eq 'LocalMachine') { $signArguments += '/sm' }
    }
    'artifact' {
        $uri = $null
        if (-not [Uri]::TryCreate([string]$config.endpoint, [UriKind]::Absolute, [ref]$uri) -or
                $uri.Scheme -ne 'https' -or -not $uri.IsDefaultPort -or $uri.UserInfo -or $uri.Query -or
                $uri.Fragment -or $uri.AbsolutePath -ne '/' -or $uri.Host -notmatch '^[a-z0-9-]+\.codesigning\.azure\.net$') {
            throw 'Endpoint Azure Artifact Signing non valido.'
        }
        foreach ($name in @('account','profile')) {
            if ($config.$name -notmatch '^[a-zA-Z0-9_-]{1,100}$') { throw 'Account o profilo di firma Azure non valido.' }
        }
        if (-not $config.dlib -or -not (Test-Path -LiteralPath $config.dlib -PathType Leaf)) {
            throw 'Indica Azure.CodeSigning.Dlib.dll dei Client Tools Microsoft.'
        }
        $dlib = (Resolve-Path -LiteralPath $config.dlib).Path
        $dllSignature = Get-AuthenticodeSignature -LiteralPath $dlib
        if ($dllSignature.Status -ne 'Valid' -or $dllSignature.SignerCertificate.Subject -notmatch 'Microsoft Corporation') {
            throw 'La libreria di firma Azure deve avere una firma Microsoft valida.'
        }
    }
    default { throw 'Provider di firma non supportato.' }
}
if ($Check) {
    Write-Output "Prerequisiti locali di firma verificati ($($config.provider))."
    return
}

$setup = (Resolve-Path -LiteralPath $ExePath).Path
$name = [IO.Path]::GetFileName($setup)
if ($name -notin @('CutManagerSetup.exe','CutManager.exe','LicenseEngine.exe','PanelTools.exe')) { throw 'Eseguibile non previsto dalla release CutManager.' }
if (-not $ReceiptPath) { $ReceiptPath = Join-Path (Split-Path -Parent $setup) 'windows-signing.json' }
if ($name -eq 'LicenseEngine.exe' -and (Get-AuthenticodeSignature -LiteralPath $setup).Status -eq 'Valid') {
    & $tool verify /pa /v $setup | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Firma esistente del motore di licenza non verificata.' }
    return
}
$metadata = $null
try {
    if ($config.provider -eq 'artifact') {
        $metadata = Join-Path ([IO.Path]::GetTempPath()) ('cutmanager-signing-'+[guid]::NewGuid().ToString('N')+'.json')
        $settings = [ordered]@{
            Endpoint = $config.endpoint
            CodeSigningAccountName = $config.account
            CertificateProfileName = $config.profile
            CorrelationId = [guid]::NewGuid().ToString()
        }
        if ($config.azureCliOnly -eq $true) {
            $settings.ExcludeCredentials = @(
                'EnvironmentCredential', 'WorkloadIdentityCredential', 'ManagedIdentityCredential',
                'SharedTokenCacheCredential', 'VisualStudioCredential', 'VisualStudioCodeCredential',
                'AzurePowerShellCredential', 'AzureDeveloperCliCredential', 'InteractiveBrowserCredential'
            )
        }
        [IO.File]::WriteAllText($metadata, ($settings | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
        $signArguments += @('/dlib', $dlib, '/dmdf', $metadata)
    }
    & $tool @signArguments $setup | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Firma Authenticode non riuscita.' }
    & $tool verify /pa /v /tw $setup | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'SignTool non ha convalidato la firma e la marcatura temporale.' }
    $signature = Get-AuthenticodeSignature -LiteralPath $setup
    if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate -or
            ($config.provider -eq 'certificate' -and $signature.SignerCertificate.Thumbprint -ne $config.thumbprint)) {
        throw 'Firma, editore o marcatura temporale non validi.'
    }
    if ($config.publisher -and $signature.SignerCertificate.GetNameInfo(
            [Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false) -ine $config.publisher) {
        throw 'Il firmatario effettivo non coincide con quello configurato.'
    }
    $receipt = [ordered]@{
        file = [IO.Path]::GetFileName($setup)
        provider = $config.provider
        publisher = $signature.SignerCertificate.Subject
        status = 'Valid'
        sha256 = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $receipt | ConvertTo-Json | Set-Content -LiteralPath $ReceiptPath -Encoding UTF8
} finally {
    if ($metadata -and (Test-Path -LiteralPath $metadata)) { Remove-Item -LiteralPath $metadata }
}
