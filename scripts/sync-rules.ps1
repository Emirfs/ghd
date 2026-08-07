<#
.SYNOPSIS
  Ortak GitHub kurallarini makinedeki tum AI CLI'larina dagitir.

.DESCRIPTION
  Tek kaynak: rules/GITHUB-RULES.md
  Hedefler: Claude Code, Codex, OpenCode, OMP (Oh My Pi), Gemini CLI

  Idempotent: ayni icerikte ikinci kez calistirildiginda hicbir dosyaya dokunmaz.
  Her yazimdan once <dosya>.ghd.bak alinir.

.PARAMETER WhatIf
  Hicbir dosyaya dokunmaz, ne yapacagini listeler.

.PARAMETER Only
  Sadece belirtilen hedeflere uygular: claude, codex, opencode, omp, gemini
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('claude', 'codex', 'opencode', 'omp', 'gemini')]
    [string[]] $Only
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$SourceFile = Join-Path $RepoRoot 'rules\GITHUB-RULES.md'
$Home_ = $env:USERPROFILE

if (-not (Test-Path $SourceFile)) {
    throw "Kaynak kural dosyasi bulunamadi: $SourceFile"
}

$Core = (Get-Content -Path $SourceFile -Raw -Encoding UTF8).TrimEnd()
$MarkerStart = '<!-- ghd:core:start -->'
$MarkerEnd = '<!-- ghd:core:end -->'
$Notice = '<!-- Emirfs/ghd tarafindan uretildi. Elle duzenleme; kaynak: rules/GITHUB-RULES.md -->'

$script:Changed = 0
$script:Skipped = 0

function Write-Result {
    param([string] $Target, [string] $Path, [string] $State)
    $color = 'DarkGray'
    if ($State -eq 'yazildi') { $color = 'Green' }
    if ($State -eq 'yazilacak') { $color = 'Yellow' }
    if ($State -eq 'atlandi') { $color = 'DarkYellow' }
    Write-Host ("  {0,-10} {1,-12} {2}" -f $Target, $State, $Path) -ForegroundColor $color
}

function Save-Backup {
    param([string] $Path)
    if (Test-Path $Path) {
        Copy-Item -Path $Path -Destination "$Path.ghd.bak" -Force
    }
}

# Dosyayi UTF8 (BOM'suz) yazar. Set-Content ANSI'ye dusebiliyor, o yuzden .NET.
function Write-Utf8 {
    param([string] $Path, [string] $Content)
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

# Hedef dosyada marker blogunu olusturur/gunceller, geri kalanina dokunmaz.
function Set-MarkerBlock {
    param([string] $Target, [string] $Path)

    $block = "$MarkerStart`n$Notice`n$Core`n$MarkerEnd"

    $existing = ''
    if (Test-Path $Path) {
        $existing = Get-Content -Path $Path -Raw -Encoding UTF8
    }

    if ($existing -match [regex]::Escape($MarkerStart)) {
        $pattern = '(?s)' + [regex]::Escape($MarkerStart) + '.*?' + [regex]::Escape($MarkerEnd)
        $updated = [regex]::Replace($existing, $pattern, { param($m) $block })
    }
    elseif ([string]::IsNullOrWhiteSpace($existing)) {
        $updated = "$block`n"
    }
    else {
        $updated = $existing.TrimEnd() + "`n`n$block`n"
    }

    if ($updated -eq $existing) {
        $script:Skipped++
        Write-Result $Target $Path 'degismedi'
        return
    }

    if ($PSCmdlet.ShouldProcess($Path, 'kural blogunu yaz')) {
        Save-Backup $Path
        Write-Utf8 $Path $updated
        $script:Changed++
        Write-Result $Target $Path 'yazildi'
    }
    else {
        Write-Result $Target $Path 'yazilacak'
    }
}

# Kural metnini oldugu gibi ayri bir dosyaya kopyalar.
function Set-FullCopy {
    param([string] $Target, [string] $Path)

    $content = "$Notice`n$Core`n"

    $existing = ''
    if (Test-Path $Path) { $existing = Get-Content -Path $Path -Raw -Encoding UTF8 }

    if ($existing -eq $content) {
        $script:Skipped++
        Write-Result $Target $Path 'degismedi'
        return
    }

    if ($PSCmdlet.ShouldProcess($Path, 'kural dosyasini kopyala')) {
        Save-Backup $Path
        Write-Utf8 $Path $content
        $script:Changed++
        Write-Result $Target $Path 'yazildi'
    }
    else {
        Write-Result $Target $Path 'yazilacak'
    }
}

function Test-Selected {
    param([string] $Name)
    if (-not $Only) { return $true }
    return ($Only -contains $Name)
}

Write-Host "`nKaynak: $SourceFile" -ForegroundColor Cyan
Write-Host "Hedefler:" -ForegroundColor Cyan

# --- Claude Code -------------------------------------------------------------
# Kural metni ayri dosyada; CLAUDE.md'ye sadece tek satirlik import eklenir.
# Boylece kural guncellemeleri CLAUDE.md'yi bir daha degistirmez (prompt cache korunur).
if (Test-Selected 'claude') {
    $claudeRules = Join-Path $Home_ '.claude\GITHUB-RULES.md'
    Set-FullCopy 'claude' $claudeRules

    $claudeMd = Join-Path $Home_ '.claude\CLAUDE.md'
    if (Test-Path $claudeMd) {
        $md = Get-Content -Path $claudeMd -Raw -Encoding UTF8
        if ($md -match '(?m)^@GITHUB-RULES\.md\s*$') {
            Write-Result 'claude' $claudeMd 'degismedi'
            $script:Skipped++
        }
        else {
            if ($PSCmdlet.ShouldProcess($claudeMd, 'import satiri ekle')) {
                Save-Backup $claudeMd
                Write-Utf8 $claudeMd ($md.TrimEnd() + "`n`n@GITHUB-RULES.md`n")
                $script:Changed++
                Write-Result 'claude' $claudeMd 'yazildi'
            }
            else {
                Write-Result 'claude' $claudeMd 'yazilacak'
            }
        }
    }
    else {
        Write-Result 'claude' $claudeMd 'atlandi'
    }
}

# --- Codex -------------------------------------------------------------------
if (Test-Selected 'codex') {
    $codexAgents = Join-Path $Home_ '.codex\AGENTS.md'
    if (Test-Path (Split-Path -Parent $codexAgents)) {
        Set-MarkerBlock 'codex' $codexAgents
    }
    else {
        Write-Result 'codex' $codexAgents 'atlandi'
    }
}

# --- Gemini CLI --------------------------------------------------------------
if (Test-Selected 'gemini') {
    $geminiMd = Join-Path $Home_ '.gemini\GEMINI.md'
    if (Test-Path (Split-Path -Parent $geminiMd)) {
        Set-MarkerBlock 'gemini' $geminiMd
    }
    else {
        Write-Result 'gemini' $geminiMd 'atlandi'
    }
}

# --- OMP (Oh My Pi) ----------------------------------------------------------
# Global AGENTS.md yolu belgelenmemis. Yazdiktan sonra dogrula:
#   omp -p "list the instruction files you loaded"
if (Test-Selected 'omp') {
    $ompAgents = Join-Path $Home_ '.omp\agent\AGENTS.md'
    if (Test-Path (Split-Path -Parent $ompAgents)) {
        Set-FullCopy 'omp' $ompAgents
    }
    else {
        Write-Result 'omp' $ompAgents 'atlandi'
    }
}

# --- OpenCode ----------------------------------------------------------------
# Kopya yok: config'teki instructions alani dogrudan tek kaynagi gosterir.
if (Test-Selected 'opencode') {
    $ocConfig = Join-Path $Home_ '.config\opencode\opencode.jsonc'
    if (Test-Path $ocConfig) {
        $raw = Get-Content -Path $ocConfig -Raw -Encoding UTF8
        $wanted = ($SourceFile -replace '\\', '/')
        $json = $raw | ConvertFrom-Json

        $current = @()
        if ($json.PSObject.Properties.Name -contains 'instructions') {
            $current = @($json.instructions)
        }

        if ($current -contains $wanted) {
            Write-Result 'opencode' $ocConfig 'degismedi'
            $script:Skipped++
        }
        else {
            $merged = @($current + $wanted | Where-Object { $_ })
            if ($json.PSObject.Properties.Name -contains 'instructions') {
                $json.instructions = $merged
            }
            else {
                $json | Add-Member -NotePropertyName 'instructions' -NotePropertyValue $merged
            }
            if ($PSCmdlet.ShouldProcess($ocConfig, 'instructions alanini ayarla')) {
                Save-Backup $ocConfig
                Write-Utf8 $ocConfig (($json | ConvertTo-Json -Depth 20) + "`n")
                $script:Changed++
                Write-Result 'opencode' $ocConfig 'yazildi'
            }
            else {
                Write-Result 'opencode' $ocConfig 'yazilacak'
            }
        }
    }
    else {
        Write-Result 'opencode' $ocConfig 'atlandi'
    }
}

Write-Host ""
Write-Host ("Degisen: {0}   Ayni: {1}" -f $script:Changed, $script:Skipped) -ForegroundColor Cyan
if ($WhatIfPreference) {
    Write-Host "WhatIf modu - hicbir dosyaya dokunulmadi." -ForegroundColor Yellow
}
Write-Host ""
