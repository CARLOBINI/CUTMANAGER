
param(
    [Parameter(Mandatory)][string]$Bootstrap,
    [Parameter(Mandatory)][string]$Catalog,
    [string]$Language = 'it',
    [switch]$Offline
)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms,System.Drawing,System.Net.Http
[Windows.Forms.Application]::EnableVisualStyles()

$it = $Language -eq 'it'
function Text([string]$Italian, [string]$English) { if ($it) { $Italian } else { $English } }

$data = Get-Content -LiteralPath $Catalog -Raw -Encoding UTF8 | ConvertFrom-Json
$local = [Environment]::GetFolderPath('LocalApplicationData')
$knownInstall = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{4F18C21C-E986-4A51-A9C0-EFE7D98B2B33}_is1' -ErrorAction SilentlyContinue
$script:worker = $null
$script:downloadLog = $null
$script:installedDestination = $null
$script:installedVersion = $null
$script:checks = @()
$client = [Net.Http.HttpClient]::new()
$client.Timeout = [TimeSpan]::FromSeconds(6)
$client.DefaultRequestHeaders.UserAgent.ParseAdd("CutManagerSetup/$($data.version)")

$form = [Windows.Forms.Form]::new()
$form.ClientSize = [Drawing.Size]::new(764, 600)
$form.MinimumSize = [Drawing.Size]::new(700, 540)
$form.AutoScaleMode = 'Dpi'
$form.StartPosition = 'CenterScreen'
$form.BackColor = [Drawing.Color]::White
$form.Font = [Drawing.Font]::new('Segoe UI', 9)
$form.Text = (Text 'CutManager - Installazione e aggiornamenti - Setup ' 'CutManager - Installation and updates - Setup ') + $data.version
$form.Icon = [Drawing.Icon]::ExtractAssociatedIcon($Bootstrap)

function Add-Control($Control, $X, $Y, $Width, $Height, $Anchor = 'Top,Left') {
    $Control.SetBounds($X, $Y, $Width, $Height)
    $Control.Anchor = $Anchor
    $form.Controls.Add($Control)
}
function Add-Label([string]$Caption, $X, $Y, $Width, $Height, $Anchor = 'Top,Left,Right') {
    $label = [Windows.Forms.Label]::new()
    $label.Text = $Caption
    Add-Control $label $X $Y $Width $Height $Anchor
    return $label
}
function Add-Button([string]$Caption, $X, $Y, $Width, $Height, $Anchor) {
    $button = [Windows.Forms.Button]::new()
    $button.Text = $Caption
    Add-Control $button $X $Y $Width $Height $Anchor
    return $button
}

$title = Add-Label 'CutManager' 26 18 710 54
$title.Font = [Drawing.Font]::new('Segoe UI', 25, [Drawing.FontStyle]::Bold)
$title.ForeColor = [Drawing.Color]::FromArgb(34, 79, 120)
$null = Add-Label (Text 'Aggiornamenti: riusa i componenti già scaricati. Nuovo computer: installazione completa. Le impostazioni e la licenza restano conservate.' 'Updates reuse verified components. A new computer receives a full installation. Settings and licensing are retained.') 25 78 719 40
$path = [Windows.Forms.TextBox]::new()
$path.Text = if ($knownInstall.InstallLocation) { $knownInstall.InstallLocation } else { Join-Path $local 'Programs\DevStudio\CutManager' }
Add-Control $path 25 126 620 27 'Top,Left,Right'
$browse = Add-Button (Text 'Cartella…' 'Folder…') 654 124 90 29 'Top,Right'
$null = Add-Label (Text 'Scegli una versione. La licenza viene verificata in CutManager.' 'Choose a version. CutManager verifies the licence when it starts.') 25 170 719 26

$list = [Windows.Forms.ListView]::new()
$list.View = 'Details'
$list.FullRowSelect = $true
$list.MultiSelect = $false
$list.HideSelection = $false
$list.GridLines = $true
[void]$list.Columns.Add((Text 'Versione' 'Version'), 125)
[void]$list.Columns.Add((Text 'Data versione' 'Release date'), 122)
[void]$list.Columns.Add((Text 'Disponibilità' 'Availability'), 203)
[void]$list.Columns.Add((Text 'Descrizione' 'Description'), 238)
Add-Control $list 25 214 719 238 'Top,Bottom,Left,Right'
$list.add_Resize({ $list.Columns[3].Width = [Math]::Max(130, $list.ClientSize.Width - 470) })
$status = Add-Label (Text 'Aggiornamento elenco…' 'Checking versions…') 25 468 719 29 'Bottom,Left,Right'
$progress = [Windows.Forms.ProgressBar]::new()
Add-Control $progress 25 506 719 20 'Bottom,Left,Right'
$refresh = Add-Button (Text 'Aggiorna elenco' 'Refresh list') 25 548 149 34 'Bottom,Left'
$install = Add-Button (Text 'Scarica e installa' 'Download and install') 418 548 188 34 'Bottom,Right'
$close = Add-Button (Text 'Chiudi' 'Close') 618 548 126 34 'Bottom,Right'
$form.AcceptButton = $install
$openFolder = Add-Button (Text 'Apri cartella' 'Open folder') 185 548 140 34 'Bottom,Left'
$openFolder.Visible = $false
$openFolder.add_Click({
    if ($script:installedDestination) { Invoke-Item -LiteralPath $script:installedDestination }
})

$openProgram = Add-Button (Text 'Apri programma' 'Open program') 418 548 188 34 'Bottom,Right'
$openProgram.Visible = $false
$openProgram.add_Click({
    try {
        $destination = $script:installedDestination
        $exe = Join-Path $destination 'CutManager.exe'
        if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
            throw (Text 'CutManager.exe non trovato nella cartella di installazione.' 'CutManager.exe was not found in the installation folder.')
        }
        Start-Process -FilePath $exe -WorkingDirectory $destination -ErrorAction Stop
        $form.Close()
    } catch {
        $status.Text = (Text 'Avvio non riuscito: ' 'Could not start CutManager: ') + $_.Exception.Message
    }
})

function Registered-Version {
    if (-not $path.Text -or -not [IO.Path]::IsPathRooted($path.Text)) { return '' }
    $marker = Join-Path $path.Text 'cutmanager-version.txt'
    if (Test-Path -LiteralPath $marker -PathType Leaf) { return (Get-Content -LiteralPath $marker -Raw).Trim() }
    if ($knownInstall.InstallLocation -and $knownInstall.InstallLocation.TrimEnd('\') -ieq $path.Text.TrimEnd('\')) {
        return $knownInstall.DisplayVersion
    }
    return ''
}
function Update-Availability {
    $installed = Registered-Version
    foreach ($row in $list.Items) {
        $state = if ($row.Tag.Available) { Text 'Installabile' 'Available' } elseif ($null -eq $row.Tag.Available) {
            Text 'Verifica…' 'Checking…'
        } else { Text 'Pacchetti non disponibili' 'Packages unavailable' }
        if ($installed -eq $row.Text) { $state += Text ' - in uso' ' - installed' }
        $row.SubItems[2].Text = $state
    }
    $pathAbsolute = $path.Text -and [IO.Path]::IsPathRooted($path.Text)
    $showOpen = -not $script:worker -and $script:installedDestination -and
        $script:installedDestination.TrimEnd('\') -ieq $path.Text.TrimEnd('\') -and
        $list.SelectedItems.Count -eq 1 -and $script:installedVersion -eq $list.SelectedItems[0].Text
    $install.Visible = -not $showOpen
    $openProgram.Visible = $showOpen
    $form.AcceptButton = if ($showOpen) { $openProgram } else { $install }
    $install.Enabled = -not $script:worker -and $pathAbsolute -and $list.SelectedItems.Count -eq 1 -and $list.SelectedItems[0].Tag.Available
}
function Refresh-Versions {
    if ($script:checks.Count -gt 0 -or $script:worker) { return }
    $selected = if ($list.SelectedItems.Count) { $list.SelectedItems[0].Text } else { $data.version }
    $list.Items.Clear()
    foreach ($release in $data.releases) {
        $row = $list.Items.Add([string]$release.version)
        [void]$row.SubItems.Add([string]$release.date)
        [void]$row.SubItems.Add('')
        [void]$row.SubItems.Add("CutManager $($release.version) - Windows 64 bit")
        $row.Tag = @{ Release = $release; Available = $null }
        if ($Offline) {
            $folder = Join-Path (Split-Path -Parent $Bootstrap) 'packages'
            $row.Tag.Available = @($release.packages | Where-Object { -not (Test-Path -LiteralPath (Join-Path $folder $_) -PathType Leaf) }).Count -eq 0
        } else {
            foreach ($package in $release.packages) {
                $uri = "$($data.packageUrl)/$package"
                $request = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::Head, $uri)
                $script:checks += [PSCustomObject]@{ Item = $row; Request = $request; Task = $client.SendAsync($request) }
            }
        }
        if ($release.version -eq $selected) { $row.Selected = $true; $row.Focused = $true }
    }
    $refresh.Enabled = $Offline
    if ($Offline) {
        $status.Text = Text 'Seleziona una versione per installarla dai pacchetti locali.' 'Select a version to install it from local packages.'
    } else {
        $status.Text = Text 'Verifica della disponibilità su DevSupport…' 'Checking availability on DevSupport…'
    }
    Update-Availability
}
function Complete-Refresh {
    if (-not $script:checks.Count -or @($script:checks | Where-Object { -not $_.Task.IsCompleted }).Count) { return }
    foreach ($check in $script:checks) {
        $ok = $false
        if ($check.Task.Status -eq 'RanToCompletion') {
            $response = $check.Task.Result
            $ok = $response.IsSuccessStatusCode
            $response.Dispose()
        }
        $check.Request.Dispose()
        if ($null -eq $check.Item.Tag.Available) { $check.Item.Tag.Available = $ok }
        else { $check.Item.Tag.Available = $check.Item.Tag.Available -and $ok }
    }
    $script:checks = @()
    $refresh.Enabled = $true
    if ($script:installedDestination) {
        $status.Text = (Text 'Installato in ' 'Installed in ') + $script:installedDestination
    } else {
        $status.Text = Text 'Scegli una versione dalla lista e premi Scarica e installa.' 'Choose a version and click Download and install.'
    }
    Update-Availability
}

$browse.add_Click({
    $picker = [Windows.Forms.FolderBrowserDialog]::new()
    $picker.SelectedPath = $path.Text
    try { if ($picker.ShowDialog($form) -eq 'OK') { $path.Text = $picker.SelectedPath } }
    finally { $picker.Dispose() }
})
$path.add_TextChanged({ Update-Availability })
$list.add_SelectedIndexChanged({ Update-Availability })
$refresh.add_Click({ Refresh-Versions })
$close.add_Click({ $form.Close() })
$form.add_FormClosing({ param($sender, $eventArgs) if ($script:worker -and -not $script:worker.HasExited) { $eventArgs.Cancel = $true } })
$install.add_Click({
    try {
        $destination = [IO.Path]::GetFullPath($path.Text)
        $appPath = Join-Path $destination 'CutManager.exe'
        if (@(Get-Process -Name CutManager -ErrorAction SilentlyContinue | Where-Object { $_.Path -ieq $appPath }).Count) {
            $status.Text = Text 'Chiudi CutManager dopo aver salvato il lavoro, poi riprova.' 'Save your work, close CutManager and try again.'
            return
        }
        $release = $list.SelectedItems[0].Tag.Release
        $script:downloadLog = Join-Path ([IO.Path]::GetTempPath()) ('CutManagerSetup-' + [Guid]::NewGuid().ToString('N') + '.log')
        $arguments = @('/WORKER', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
            ('/DIR="' + $destination.TrimEnd('\') + '"'), ('/VERSION=' + $release.version),
            ('/LOG="' + $script:downloadLog + '"'), ('/LANG=' + $Language))
        if ($Offline) { $arguments += '/OFFLINE' }
        $script:installedDestination = $null
        $script:installedVersion = $null
        $script:pendingDestination = $destination
        $script:pendingVersion = $release.version
        $openFolder.Visible = $false
        $script:worker = Start-Process -FilePath $Bootstrap -ArgumentList $arguments -WindowStyle Hidden -PassThru
        $install.Enabled = $false; $refresh.Enabled = $false; $path.Enabled = $false
        $browse.Enabled = $false; $list.Enabled = $false; $close.Enabled = $false
        $progress.Style = 'Marquee'
        $status.Text = Text 'Scaricamento e verifica dei componenti…' 'Downloading and verifying components…'
    } catch { $status.Text = $_.Exception.Message }
})

$timer = [Windows.Forms.Timer]::new()
$timer.Interval = 300
$timer.add_Tick({
    Complete-Refresh
    if (-not $script:worker) { return }
    $script:worker.Refresh()
    $lines = if (Test-Path -LiteralPath $script:downloadLog) { Get-Content -LiteralPath $script:downloadLog -Tail 30 -ErrorAction SilentlyContinue }
    if ($script:worker.HasExited) {
        $code = $script:worker.ExitCode
        $script:worker.Dispose()
        $script:worker = $null
        $progress.Style = 'Continuous'
        $progress.Value = if ($code -eq 0) { 100 } else { 0 }
        if ($code -eq 0) {
            $script:installedDestination = $script:pendingDestination
            $script:installedVersion = $script:pendingVersion
            $path.Text = $script:installedDestination
            $openFolder.Visible = $true
            $status.Text = (Text 'Installato in ' 'Installed in ') + $script:installedDestination
        } else {
            $status.Text = (Text 'Installazione non riuscita. Registro: ' 'Installation failed. Log: ') + $script:downloadLog
        }
        $refresh.Enabled = $true; $path.Enabled = $true
        $browse.Enabled = $true; $list.Enabled = $true; $close.Enabled = $true
        Update-Availability
    } elseif ($lines -match 'Installing the file\.') {
        $status.Text = Text 'Installazione dei file di CutManager…' 'Installing CutManager files…'
    }
})
$form.add_Shown({ Refresh-Versions; $timer.Start() })
try { [void]$form.ShowDialog() }
finally { $timer.Dispose(); $client.Dispose(); $form.Dispose() }
