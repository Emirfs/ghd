# ghd

[English](README.md) | **Türkçe**

`ghd`, Emirfs GitHub repo filosunu izleyen ve yerel AI CLI'larini kontrollu GitHub islerine baglayan otonom ajan daemon'idir. Issue uygulama, PR review, review bulgularini duzeltme, dokuman senkronu ve onayli conflict cozumu akislari sunar. Commit ve draft PR uretebilir; default branch'e yazmaz ve merge etmez.

> Durum: aktif olarak gelistirilmiyor; referans tasarim olarak paylasiliyor. Son surum `0.1.0`. `implement`, `review`, `revise`, `docs_sync`, `conflict_proposal` ve `resolve_conflict` daemon'a baglidir. `triage`, `label` ve `fix_ci` olaylari algilanir ancak calistirilmaz; kuyrukta `blocked` olur. `gate`, `scaffold`, `audit`, `new` ve etiket kurulumu CLI ile elle calisir.

## Temel model

```text
PROJECTS.json + config.toml
          |
          v
GitHub poll -> olaydan is turetme -> SQLite kuyruk/dedupe
                                      |
                                      v
                            is tipi -> AI CLI motoru
                                      |
                                      v
                          guard -> GitHub'a yayin
```

- GitHub erisimi `gh` CLI veya opsiyonel GitHub App kimligiyle yapilir.
- AI erisimi API anahtariyla degil, kurulu CLI'larin kendi oturumlariyla yapilir.
- Her is tipi `config.toml` icinde bir motora eslenir: Codex, Claude Code, OpenCode, OMP veya Ollama.
- Kod degistiren isler kullanicinin repo dizininde degil, `~/.ghd/wt/` altindaki izole worktree'de calisir.
- GitHub yazmalari, motor komutlari, dosya yollari, diff ve sirlar guard katmanindan gecer.
- Ayni olay `(repo, numara, updated_at, is tipi)` anahtariyla bir kez islenir. Basarisiz is otomatik yeniden denenmez; `blocked` olur.
- Son karar insandadir: daemon default branch'e commit atmaz, merge etmez ve force-push kullanmaz.

## Gereksinimler

Core CLI ve daemon icin:

- Python `3.12` veya ustu.
- Git.
- GitHub CLI (`gh`) ve aktif GitHub oturumu.
- En az bir AI CLI ve o CLI icinde aktif oturum.
- Workspace katalogu: varsayilan `~/Projects/PROJECTS.json`.

Arka plan servisi kurulacaksa Windows ve Windows PowerShell 5.1 gerekir; servis scriptleri Windows Scheduled Task kullanir.

Python paketinin tek runtime bagimliligi `cryptography>=43` paketidir. Testler icin `pytest` gerekir.

Ornek arac kontrolleri:

```powershell
python --version
git --version
gh --version
gh auth status
codex --version       # secilen motora gore
omp --version         # secilen motora gore
ollama list           # opsiyonel yerel motor
```

## Kurulum

### 1. Repo ve Python ortami

```powershell
git clone https://github.com/Emirfs/ghd.git
cd ghd
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m pip install pytest
```

Editable kurulum `ghd` komutunu `.venv\Scripts` altina ekler. Sanal ortam aktive edilmediyse komutlari `.\.venv\Scripts\ghd.exe` ile calistirin. Aktive etmek icin:

```powershell
.\.venv\Scripts\Activate.ps1
```

### 2. GitHub oturumu

```powershell
gh auth login
gh auth status
```

Daemon varsayilan olarak bu oturumu kullanir ve token saklamaz. Alternatif GitHub App kurulumu icin `config.toml` icinde `app_id`, `app_private_key` ve `bot_login` verilebilir. Private key repo disinda, ornegin `~/.ghd/gheimdall.pem` altinda tutulmalidir.

### 3. Yapilandirma

```powershell
Copy-Item .\config.example.toml .\config.toml
```

`config.toml` makineye ozeldir ve versiyonlanmaz. Config arama sirasi:

1. `--config <yol>` ile verilen dosya.
2. Calisma dizinindeki `config.toml`.
3. `~/.ghd/config.toml`.
4. Dosya yoksa kod varsayilanlari. Bu durumda repo ve motor eslemesi bos kalacagi icin daemon kullanisli is yapamaz.

En onemli ayarlar:

```toml
[daemon]
poll_interval_seconds = 300
max_concurrent_jobs = 2
job_timeout_minutes = 20
state_dir = "~/.ghd"

[github]
owner = "Emirfs"
bot_marker = "<!-- gheimdall -->"
projects_file = "~/Projects/PROJECTS.json"

[engines]
implement = "codex"
review = "codex_review"
docs_sync = "omp"

[engines.codex]
bin = "codex"
extra_args = ["exec"]

[engines.codex_review]
bin = "codex"
model = "gpt-5.6-terra"
extra_args = ["exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral"]

[gate]
status_context = "ghd/safe-to-merge"
require_linked_issue = true
require_approval = false
max_changed_files = 40
max_changed_lines = 1500
```

`PROJECTS.json` icindeki `githubRepos` listesi daemon kapsamidir. Katalog dosyasi yoksa eski `github.repos = [...]` ayari fallback olarak okunur. Yeni repo eklerken hem `projects` kaydini hem `githubRepos` listesini guncelleyin.

Motor tablosu su alanlari destekler:

- `bin`: calistirilacak executable.
- `model`: modele verilecek ad.
- `extra_args`: CLI'ya eklenecek argumanlar.
- `model_flag`: varsayilan `--model`; bos deger modeli pozisyonel verir.
- `prompt_via_stdin`: prompt'u stdin ile yollar.
- `prompt_file_prefix`: prompt'u gecici dosyaya yazip `@<dosya>` gibi yollar.
- `env`: yalniz motor surecine eklenecek ortam degiskenleri.

Yeni motor sinifi yazmak gerekmez. Is tipini `[engines]` altinda motor adina esleyin, sonra `[engines.<ad>]` tablosunda CLI komutunu tanimlayin.

### 4. Ortak GitHub kurallarini dagitma

Tek kaynak `rules/GITHUB-RULES.md` dosyasidir. Script bu kurallari Claude Code, Codex, OpenCode, OMP ve Gemini CLI yapilandirmalarina dagitir:

```powershell
.\scripts\sync-rules.ps1 -WhatIf
.\scripts\sync-rules.ps1
```

Tek hedef icin:

```powershell
.\scripts\sync-rules.ps1 -Only opencode
.\scripts\sync-rules.ps1 -Only claude,codex
```

Script idempotent calisir, mevcut hedef dosyalarin ghd disindaki kisimlarini korur ve yazmadan once `.ghd.bak` yedegi alir. `rules/GITHUB-RULES.md` degistiginde script yeniden calistirilmalidir; uretilen hedef bloklar elle duzenlenmemelidir.

### 5. Repo etiketleri ve saglik kontrolu

```powershell
ghd labels --apply
ghd doctor
ghd status
ghd poll --dry-run
ghd daemon --once --dry-run
```

`ghd labels` varsayilan olarak yalniz plan gosterir. `--apply` su etiketleri izlenen repolarda olusturur veya gunceller:

- `agent:go`: issue uygulamasini tetikler.
- `agent:working`: is basladi.
- `agent:done`: draft PR acildi.
- `agent:blocked`: insan mudahalesi gerekiyor.
- `agent:resolve-conflict`: conflict cozumu icin acik onay.

`ghd doctor`; config, GitHub API, motor binary'leri, state dizini, SQLite kuyrugu ve Windows Scheduled Task durumunu salt okunur denetler. Scheduled Task henuz kurulmadiysa bu kontrol hata gosterebilir; once foreground testini tamamlayin.

## Calisma sekli

### Tarama ve kuyruk

Daemon her dongude izlenen tum acik issue ve PR'lari tek GitHub arama sorgusuyla toplar. Yorumlari, PR head SHA'sini, CI durumunu ve merge durumunu okuyup is uretir. Sonra:

1. Yeni isleri `~/.ghd/state.sqlite` kuyruguna yazar.
2. Daha once gorulen event hash'lerini atlar.
3. `max_concurrent_jobs` kadar isi FIFO sirayla alir. Adina ragmen mevcut kosum siralidir; ayar dongu basina azami is sayisidir.
4. Basarili isi `done`, basarisiz veya desteksiz isi `blocked` yapar.
5. STOP yoksa `poll_interval_seconds` bekleyip yeniden tarar.

`--dry-run` motor surecini ve GitHub yazmalarini kapatir. Poll ve kuyruk mantigi yine calisir; kalici deneme icin `ghd daemon --once --dry-run` yerine once `ghd poll --dry-run` kullanmak en temiz kontroldur.

### GitHub tetikleyicileri

| Olay | Uretilen is | Davranis |
|---|---|---|
| Issue'ya `agent:go` etiketi | `implement` | Izole worktree, motor, guard, commit, push, draft PR |
| Issue/PR yorumunda `/agent go` veya `/agent implement` | `implement` | Ayni uygulama akisi |
| PR'da yeni head SHA | `review` | Diff ve kurallari read-only review motoruna verir, yeni review yorumu yazar |
| ghd review yorumunda bulgu | `revise` | Ayni repo PR branch'ini izole worktree'de duzeltir, yeni commit push eder |
| Yorumda `/agent docs` | `docs_sync` | README/CONTEXT bayatligini tarar, gerekiyorsa draft PR acar |
| PR merge durumu `dirty` | `conflict_proposal` | Head/base SHA'ya bagli onay yorumu yazar |
| Proposal'a repo sahibi `rocket` reaksiyonu veya `agent:resolve-conflict` etiketi | `resolve_conflict` | Guncel SHA'lari dogrular, guarded merge ve test sonrasi mevcut PR branch'ine push eder |
| Govdesi kisa issue | `triage` | Algilanir; handler yok, simdilik `blocked` |
| Etiketsiz issue | `label` | Algilanir; handler yok, simdilik `blocked` |
| CI durumu `failure` olan PR | `fix_ci` | Algilanir; handler yok, simdilik `blocked` |

Yorum komutlari: `/agent go`, `/agent implement`, `/agent revize`, `/agent review`, `/agent triage`, `/agent label`, `/agent docs`.

Daemon kendi yorumlarinin yeni is uretmesini engeller. Yazar bot/owner kimligiyle eslesmeli ve yorum `bot_marker` ile baslamalidir. Review zinciri gibi kontrollu istisnalar marker icinden ozel olarak okunur.

### Implement akisi

1. Issue ve repo `CONTEXT.md` bilgisi okunur.
2. `rules/GITHUB-RULES.md`, proje baglami ve issue govdesi prompt'a eklenir.
3. Repo `~/.ghd/repos/` altinda tutulur, is worktree'si `~/.ghd/wt/` altinda acilir.
4. Motor yalniz bu worktree icinde kod ve test degistirir; git publish komutlarini motor calistirmaz.
5. Diff, yasak yol ve sir taramasindan gecer.
6. ghd `feat: resolve issue #N` commit'i atar, branch'i push eder ve draft PR acar.
7. Issue `agent:done` veya hata halinde `agent:blocked` etiketi alir.

### Review ve revise akisi

Review prompt'u repo kurallari, en fazla 4.000 karakter proje baglami, PR aciklamasi ve kirpilmis diff icerir. Diff prompt butcesi icin 12.000 karakterle sinirlidir; genel motor prompt'u en fazla 24.000 karakterdir. Motor yalniz davranis degistiren bulgulari `dosya:satir: problem. duzeltme.` biciminde verir.

Review her yeni PR head SHA icin bir kez uretilir ve yeni yorum olarak yayinlanir. Bulgular varsa `revise`, yorumun inceledigi SHA ile guncel PR head'ini karsilastirir. Fork PR, default branch head'i veya bayat review reddedilir. Duzeltme guarded diff sonrasi yeni commit olarak ayni PR branch'ine push edilir; force-push yoktur.

### Conflict cozumu

Conflict gorulunce ghd once SHA'lara bagli proposal yorumu yazar. Cozum ancak repo sahibi proposal'a `rocket` reaksiyonu verdiginde veya PR'a `agent:resolve-conflict` etiketi eklendiginde baslar. Is baslamadan head ve base SHA tekrar dogrulanir.

Desteklenen otomatik test secimi:

- `pyproject.toml`: `python -m pytest`
- `package.json`: `npm test -- --runInBand`
- `gradlew.bat`: `gradlew.bat test`

Bilinen test komutu yoksa veya test basarisizsa push yapilmaz.

## Safe-to-merge kapisi

`gate` AI kullanmaz; deterministik GitHub verileriyle PR'i degerlendirir:

```powershell
ghd gate ghd 42
ghd gate ghd 42 --apply
```

Varsayilan dry-run raporu terminale basar. `--apply` mevcut yapiskan gate yorumunu gunceller, head commit'e `ghd/safe-to-merge` status'u yazar ve `safe-to-merge`, `needs-work` veya `risky` etiketini ayarlar.

Kontroller:

- Conventional PR basligi.
- Aciklama ve ayara gore `Closes #N` veya `Refs #N` baglantisi.
- Merge conflict.
- Branch protection tarafindan zorunlu CI context'leri.
- Ayara gore approval.
- Bayat approval ve self-approval.
- CODEOWNERS approval'i.
- Diff icinde olasi secret.
- `.github/workflows/**`, `.env*` ve `*.pem` yasak yollari.
- `WIP`, `fixup!`, `squash!` commitleri.
- Dosya ve satir sayisi esikleri; esik asimi fail degil `risky` uyarisi uretir.

## CLI referansi

Tum komutlarda repo kokundeki config yerine baska dosya kullanilabilir:

```powershell
ghd --config ~/.ghd/config.toml status
```

| Komut | Aciklama | Yazma davranisi |
|---|---|---|
| `ghd status` | Config, motorlar, STOP ve kuyruk ozeti | Salt okunur |
| `ghd doctor` | Kurulum ve servis sagligi | Salt okunur |
| `ghd poll --dry-run` | GitHub olaylarindan cikacak isleri listeler | Kuyruga yazmaz |
| `ghd poll` | Yeni isleri SQLite kuyruguna ekler | Yalniz yerel state |
| `ghd daemon --once --dry-run` | Tek donguyu motorsuz/GitHub yazmasiz dener | Yerel kuyruk state'i degisebilir |
| `ghd daemon --once` | Tek gercek dongu | Motor ve GitHub yazabilir |
| `ghd daemon` | Surekli poll ve dispatch | Motor ve GitHub yazabilir |
| `ghd review <repo> <pr> [--show-prompt]` | Review planini gosterir | Varsayilan dry-run |
| `ghd review <repo> <pr> --apply` | Motoru calistirir, review yorumu yazar | GitHub'a yazar |
| `ghd run <repo> <issue>` | Issue uygulama planini gosterir | Varsayilan dry-run |
| `ghd run <repo> <issue> --apply` | Uygular, commit/push ve draft PR acar | Git/GitHub'a yazar |
| `ghd docs <repo>` | Dokuman senkron planini gosterir | Varsayilan dry-run |
| `ghd docs <repo> --apply` | Dokumani gunceller ve draft PR acar | Git/GitHub'a yazar |
| `ghd gate <repo> <pr>` | Merge gate raporu | Varsayilan dry-run |
| `ghd gate <repo> <pr> --apply` | Yorum, status ve etiket yazar | GitHub'a yazar |
| `ghd labels [repo]` | Agent etiketlerini planlar | Varsayilan dry-run |
| `ghd labels [repo] --apply` | Agent etiketlerini olusturur | GitHub'a yazar |
| `ghd scaffold <repo>` | Eksik iskelet ve tasima planini gosterir | Varsayilan dry-run |
| `ghd scaffold <repo> --apply` | Plani uygular ve degisiklikleri stage eder | Yerel repo |
| `ghd scaffold --all` | Katalogdaki Emirfs repolarini denetler | Salt okunur; `--apply` yasak |
| `ghd audit --all` | Katalog, yerel Git, origin ve scaffold uyumu | Salt okunur |
| `ghd new <ad> [--type ...]` | Yeni private repo planlar | Varsayilan dry-run |
| `ghd new <ad> --apply` | Yerel repo, katalog kaydi ve GitHub reposu olusturur | Yerel/GitHub |

Desteklenen `ghd new --type` degerleri: `docs`, `python`, `node`, `flutter`, `android`, `stm32`, `kicad`, `firebase`, `arduino`.

## Proje iskeleti ve katalog

`ghd scaffold`, `rules/LAYOUT.md` standardini uygular. Kokte `README.md`, `AGENTS.md`, `CONTEXT.md`, `CLAUDE.md`, `.gitignore`; uygun projelerde `docs/`, `tools/`, `assets/`, `reference/`, `archive/` dizinlerini bekler. Dil veya arac zincirinin zorunlu dizinlerini tasimaz.

```powershell
ghd scaffold my-repo
ghd scaffold my-repo --apply
git diff --cached

ghd scaffold --all
ghd audit --all
```

`scaffold --apply` commit atmaz; degisiklikleri stage eder ve incelemeyi kullaniciya birakir. `--all` modu guvenlik nedeniyle toplu uygulama yapmaz.

Yeni repo olusturma varsayilan olarak private ve dry-run'dir:

```powershell
ghd new sample-service --type python --description "Sample service"
ghd new sample-service --type python --description "Sample service" --apply
```

Yeni repo standardinin tam karar listesi `rules/NEW-REPO.md` dosyasindadir.

## Windows servisi

Foreground test basarili olduktan sonra daemon'i kullanici oturum acilisinda baslayan gizli Scheduled Task olarak kurun:

```powershell
.\tools\install-service.ps1 -ConfigPath .\config.toml -WhatIf
.\tools\install-service.ps1 -ConfigPath .\config.toml
```

Kurulan `\ghd` task'i:

- Repo `.venv\Scripts\python.exe` yorumlayicisini kullanir.
- Kullanici oturum actiginda baslar.
- Limited kullanici yetkisiyle calisir.
- Pilde baslayabilir ve pilde durmaz.
- Hata sonrasi bir dakika arayla yeniden baslar.
- Ayni anda ikinci instance acmaz.
- Stdout ve stderr'i `~/.ghd/daemon.log` dosyasina ekler.

Task'i dogrulamak ve elle baslatmak:

```powershell
Get-ScheduledTask -TaskName ghd -TaskPath '\'
Get-ScheduledTaskInfo -TaskName ghd -TaskPath '\'
Start-ScheduledTask -TaskName ghd -TaskPath '\'
ghd doctor
```

Daemon'i guvenli durdurmak:

```powershell
New-Item -ItemType File -Path (Join-Path $HOME '.ghd\STOP') -Force
Stop-ScheduledTask -TaskName ghd -TaskPath '\'
```

Yeniden baslatmak:

```powershell
Remove-Item -LiteralPath (Join-Path $HOME '.ghd\STOP')
Start-ScheduledTask -TaskName ghd -TaskPath '\'
```

Task'i kaldirmak:

```powershell
.\tools\uninstall-service.ps1 -WhatIf
.\tools\uninstall-service.ps1
```

Kaldirma scripti `~/.ghd` state, log, kuyruk ve STOP dosyasini silmez. Ayrintili servis rehberi: [`docs/servis.md`](docs/servis.md).

## State ve dosya yerlesimi

Repo kodu ve paylasilan kurallari tutar. Makineye ozel durum versiyonlanmaz:

```text
~/.ghd/
  config.toml       opsiyonel merkezi config
  state.sqlite      jobs + seen_events kuyrugu
  audit.jsonl       GitHub ve git eylem izi
  repos/            daemon tarafindan yonetilen yerel klonlar
  wt/               izole is worktree'leri
  daemon.log        Scheduled Task stdout/stderr
  gheimdall.pem     opsiyonel GitHub App private key
  STOP              kill switch
```

Repo icindeki ana kaynaklar:

```text
rules/GITHUB-RULES.md       ortak GitHub kurallarinin tek kaynagi
rules/LAYOUT.md             proje iskeleti standardi
rules/NEW-REPO.md           yeni repo standardi
scripts/sync-rules.ps1      AI CLI kural dagitimi
src/ghd/                    daemon ve CLI kaynak kodu
tools/install-service.ps1   Windows Scheduled Task kurulumu
tests/                      pytest testleri
config.example.toml         tam yapilandirma ornegi
```

## Guvenlik sinirlari

- Default branch'e dogrudan commit yok.
- Otomatik merge ve force-push yok.
- Kod motoru git commit, push veya PR komutu calistirmaz; publish adimlarini ghd yapar.
- Kod degisiklikleri izole worktree'de olur.
- Yasak komutlar, repo disina yazma, `.github/workflows/**`, `.env*`, `*.pem` ve secret benzeri diff icerigi reddedilir.
- Motor ciktilari GitHub'a yazilmadan once secret taramasindan gecer.
- Motor sureleri `job_timeout_minutes` ile sinirlidir.
- Conflict cozumu acik owner onayi, guncel head/base SHA kontrolu ve proje testi ister.
- Bir is tek deneme alir. Sessiz retry veya sinirsiz ajan dongusu yoktur.
- GitHub App private key kullanilirsa repoya konmaz; `~/.ghd` altinda tutulur.

## Gelistirme

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ghd.cli --version
.\.venv\Scripts\python.exe -m ghd.cli --config .\config.toml doctor
```

`rules/GITHUB-RULES.md` degisikliginden sonra:

```powershell
.\scripts\sync-rules.ps1 -WhatIf
.\scripts\sync-rules.ps1
```

Yapi degisikliginde `CONTEXT.md` haritasini guncelleyin. Windows scriptlerinde PowerShell 5.1 uyumlulugunu koruyun.

## Sorun giderme

**`config.toml bulunamadi`**

`Copy-Item .\config.example.toml .\config.toml` calistirin veya her komuta `--config` verin. Scheduled Task kurarken `-ConfigPath .\config.toml` kullanin.

**`gh CLI bulunamadi` veya GitHub API hatasi**

`gh auth status` ile oturumu kontrol edin. GitHub App kullaniyorsaniz app kurulumu, `app_id`, `bot_login` ve private key yolunu dogrulayin.

**`'<is>' isi icin motor eslenmemis` veya `<bin> bulunamadi`**

`[engines]` eslemesini ve `[engines.<ad>].bin` degerini kontrol edin. CLI'nin PATH'te ve kendi hesabinda oturum acmis olmasi gerekir. `ghd doctor` tum secili motorlari listeler.

**Daemon is almiyor**

`ghd status` calistirin. `~/.ghd/STOP` varsa kaldirin. `PROJECTS.json` icindeki `githubRepos` listesini, issue etiketini ve kuyruktaki `blocked` kayitlari kontrol edin.

**Is `blocked` oldu**

Bir is yalniz bir kez denenir. `ghd status` notu ve `~/.ghd/daemon.log` hata nedenini gosterir. Desteksiz `triage`, `label` ve `fix_ci` islerinin su an `blocked` olmasi beklenen davranistir.

**Scheduled Task baslamiyor**

```powershell
Get-ScheduledTaskInfo -TaskName ghd -TaskPath '\'
Get-Content -LiteralPath (Join-Path $HOME '.ghd\daemon.log') -Tail 100 -Wait
```

`0x80070005` veya `Access is denied` durumunda kurulum/kaldirma komutunu yonetici PowerShell'de calistirin. Script policy hatasinda yalniz mevcut terminal icin `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` kullanilabilir.

## Belgeler

- [`CONTEXT.md`](CONTEXT.md): kod haritasi ve degismezler.
- [`config.example.toml`](config.example.toml): tam config ve motor ornekleri.
- [`rules/GITHUB-RULES.md`](rules/GITHUB-RULES.md): ajanlarin GitHub kurallari.
- [`rules/LAYOUT.md`](rules/LAYOUT.md): repo iskeleti.
- [`rules/NEW-REPO.md`](rules/NEW-REPO.md): yeni repo akisi.
- [`docs/servis.md`](docs/servis.md): Windows Scheduled Task kurulumu ve loglar.
- [`docs/gheimdall.md`](docs/gheimdall.md): GitHub App kimligi ve marka bilgisi.
