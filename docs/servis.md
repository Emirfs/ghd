# Windows Scheduled Task

`ghd` daemon'i Windows Scheduled Task ile kullanici oturum actiginda gizli baslatilabilir. Task yalnizca daemon'i bir kez baslatir; tarama araligini config'teki `poll_interval_seconds` yonetir.

## Kurulum

Repo kokunde Windows PowerShell 5.1 acin. `.venv` kurulmus olmali.

```powershell
.\tools\install-service.ps1 -WhatIf
.\tools\install-service.ps1
```

`running scripts is disabled on this system` hatasinda yalnizca acik PowerShell sureci icin izin verip yeniden deneyin; bu ayar kalici degildir:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Varsayilan config `config.example.toml` dosyasidir. Makineye ozel config kullanmak icin tam veya goreli yol verin:

```powershell
.\tools\install-service.ps1 -ConfigPath .\config.toml
```

Script ikinci calistirmada ayni `\ghd` task'ini gunceller. Ayni adda baska bir task varsa onu ezmez. Windows kayit icin yonetici hakki isterse script acik hata verir; PowerShell'i **Yonetici olarak calistir** ile acip komutu yeniden calistirin.

## Dogrulama

```powershell
Get-ScheduledTask -TaskName ghd -TaskPath '\'
Get-ScheduledTaskInfo -TaskName ghd -TaskPath '\'
```

Task eylemini ve yeniden baslatma ayarlarini incelemek icin:

```powershell
$task = Get-ScheduledTask -TaskName ghd -TaskPath '\'
$task.Actions
$task.Settings
```

Task sonraki oturum acmada baslar ve bilgisayar pildeyken de calisir. Kaydi degistirmeden elle test etmek icin `Start-ScheduledTask -TaskName ghd -TaskPath '\'` kullanilabilir.

## Durdurma

`~/.ghd/STOP` daemon kill switch'idir ve kurulum/kaldirma script'leri bu dosyaya dokunmaz:

```powershell
New-Item -ItemType File -Path (Join-Path $HOME '.ghd\STOP') -Force
Stop-ScheduledTask -TaskName ghd -TaskPath '\'
```

Tekrar calismaya izin vermek icin STOP dosyasini kaldirin:

```powershell
Remove-Item -LiteralPath (Join-Path $HOME '.ghd\STOP')
Start-ScheduledTask -TaskName ghd -TaskPath '\'
```

## Log ve sorun giderme

Gizli Scheduled Task'in stdout konsolu yoktur. Python stdout ve stderr akislari tamponlanmadan su dosyaya eklenir:

```text
~/.ghd/daemon.log
```

Son satirlari izleyin:

```powershell
Get-Content -LiteralPath (Join-Path $HOME '.ghd\daemon.log') -Tail 100 -Wait
```

- Task gorunmuyorsa `install-service.ps1 -WhatIf` ile Python ve config yollarini kontrol edin.
- `LastTaskResult` sifir degilse logu ve task bilgisini birlikte inceleyin: `Get-ScheduledTaskInfo -TaskName ghd -TaskPath '\'`.
- `0x80070005` veya `Access is denied` hatasinda PowerShell'i yonetici olarak acip kurulum/kaldirma komutunu yeniden calistirin.
- Daemon hemen cikiyorsa `.venv\Scripts\python.exe -u -m ghd.cli --config .\config.toml daemon` komutunu repo kokunde gorunur konsolda calistirin.
- Oturum acilisinda ag henuz hazir degilse daemon hatayi loglar ve bir sonraki tarama araliginda yeniden dener.
- STOP varken daemon is almaz. Devam etmek icin `~/.ghd/STOP` dosyasini kaldirin.

## Kaldirma

```powershell
.\tools\uninstall-service.ps1
```

Task yoksa script basarili ve degisikliksiz cikar. Yalnizca kendi yonettigi `\ghd` task'ini kaldirir; `~/.ghd`, log, kuyruk ve `STOP` dosyalarini korur.
