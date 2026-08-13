<#
.SYNOPSIS
  ghd daemon'ini kullanici oturumunda calisan Scheduled Task olarak kurar.

.PARAMETER ConfigPath
  ghd yapilandirma dosyasi. Varsayilan: repo kokundeki config.example.toml.

.PARAMETER WhatIf
  Plani gosterir; dizin veya Scheduled Task olusturmaz.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string] $ConfigPath
)

$ErrorActionPreference = 'Stop'

$TaskName = 'ghd'
$TaskPath = '\'
$ManagedDescription = 'ghd daemon (managed by tools/install-service.ps1)'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PythonPath = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$PowerShellPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$StateDir = Join-Path $env:USERPROFILE '.ghd'
$LogPath = Join-Path $StateDir 'daemon.log'

if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $RepoRoot 'config.example.toml'
}

if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    if (-not $WhatIfPreference) {
        throw "Repo sanal ortam Python'u bulunamadi: $PythonPath`nOnce .venv kurulumunu tamamlayin."
    }
    Write-Warning "Repo sanal ortam Python'u bulunamadi: $PythonPath"
}
else {
    $PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
}
if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
    if (-not $WhatIfPreference) {
        throw "Config bulunamadi: $ConfigPath"
    }
    Write-Warning "Config bulunamadi: $ConfigPath"
    $ConfigPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ConfigPath)
}
else {
    $ConfigPath = (Resolve-Path -LiteralPath $ConfigPath).Path
}
$UserId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

function ConvertTo-SingleQuotedLiteral {
    param([string] $Value)
    return $Value.Replace("'", "''")
}

$PythonLiteral = ConvertTo-SingleQuotedLiteral $PythonPath
$ConfigLiteral = ConvertTo-SingleQuotedLiteral $ConfigPath
$LogLiteral = ConvertTo-SingleQuotedLiteral $LogPath
$DaemonCommand = "& '$PythonLiteral' -u -m ghd.cli --config '$ConfigLiteral' daemon *>> '$LogLiteral'; " +
    'exit $LASTEXITCODE'
$ActionArguments = '-NoProfile -NonInteractive -WindowStyle Hidden -Command "' +
    ($DaemonCommand -replace '"', '`"') + '"'

$ExistingTask = Get-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -ErrorAction SilentlyContinue
if ($ExistingTask -and $ExistingTask.Description -ne $ManagedDescription) {
    throw "'$TaskPath$TaskName' adinda yonetilmeyen bir Scheduled Task var; guvenlik icin degistirilmedi."
}

Write-Host "`nScheduled Task: $TaskPath$TaskName" -ForegroundColor Cyan
Write-Host "Kullanici     : $UserId"
Write-Host "Python        : $PythonPath"
Write-Host "Config        : $ConfigPath"
Write-Host "Log           : $LogPath"
Write-Host "Tetikleyici   : kullanici oturum actiginda (tek tetikleyici)"
Write-Host "Yeniden baslat: hata sonrasi 1 dakika, en fazla 999 deneme"

if ($PSCmdlet.ShouldProcess($StateDir, 'log dizinini olustur')) {
    if (-not (Test-Path -LiteralPath $StateDir)) {
        New-Item -ItemType Directory -Path $StateDir -Force | Out-Null
    }
}

$Action = New-ScheduledTaskAction -Execute $PowerShellPath -Argument $ActionArguments
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$Principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable
$Task = New-ScheduledTask `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description $ManagedDescription

if ($PSCmdlet.ShouldProcess("$TaskPath$TaskName", 'Scheduled Task kaydet veya guncelle')) {
    try {
        Register-ScheduledTask `
            -TaskName $TaskName `
            -TaskPath $TaskPath `
            -InputObject $Task `
            -Force | Out-Null
    }
    catch {
        if ($_.Exception -is [System.UnauthorizedAccessException] -or
            $_.Exception.Message -match 'Access is denied|0x80070005') {
            throw "Scheduled Task kaydedilemedi: yonetici hakki gerekiyor. PowerShell'i Yonetici olarak calistirip komutu yeniden deneyin."
        }
        throw
    }
    Write-Host "Kaydedildi    : $TaskPath$TaskName" -ForegroundColor Green
}

if ($WhatIfPreference) {
    Write-Host "`nWhatIf modu - dizin ve Scheduled Task degistirilmedi." -ForegroundColor Yellow
}
Write-Host ""
