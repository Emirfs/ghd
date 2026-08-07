<#
.SYNOPSIS
  install-service.ps1 tarafindan yonetilen ghd Scheduled Task'ini kaldirir.

.PARAMETER WhatIf
  Plani gosterir; Scheduled Task'i kaldirmaz.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param()

$ErrorActionPreference = 'Stop'

$TaskName = 'ghd'
$TaskPath = '\'
$ManagedDescription = 'ghd daemon (managed by tools/install-service.ps1)'
$Task = Get-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -ErrorAction SilentlyContinue

if (-not $Task) {
    Write-Host "Scheduled Task yok; degisiklik yapilmadi: $TaskPath$TaskName" -ForegroundColor DarkGray
    return
}
if ($Task.Description -ne $ManagedDescription) {
    throw "'$TaskPath$TaskName' adindaki Scheduled Task bu script tarafindan yonetilmiyor; kaldirilmadi."
}

if ($PSCmdlet.ShouldProcess("$TaskPath$TaskName", 'Scheduled Task kaldir')) {
    try {
        Unregister-ScheduledTask -TaskName $TaskName -TaskPath $TaskPath -Confirm:$false
    }
    catch {
        if ($_.Exception -is [System.UnauthorizedAccessException] -or
            $_.Exception.Message -match 'Access is denied|0x80070005') {
            throw "Scheduled Task kaldirilamadi: yonetici hakki gerekiyor. PowerShell'i Yonetici olarak calistirip komutu yeniden deneyin."
        }
        throw
    }
    Write-Host "Kaldirildi: $TaskPath$TaskName" -ForegroundColor Green
}

if ($WhatIfPreference) {
    Write-Host "WhatIf modu - Scheduled Task degistirilmedi." -ForegroundColor Yellow
}
