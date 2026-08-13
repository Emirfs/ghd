# Yeni Repo Oluşturma Standardı

Bu kontrol listesi yeni `Emirfs` reposu oluşturulurken uygulanır. Amaç sonradan dosya taşımak değil, çalışan araç zincirini bozmadan ghd uyumunu ilk committen kurmaktır.

## 1. Kararları netleştir

- Repo adı kısa, açıklayıcı ve URL dostu `kebab-case` olmalı. Ürün veya araç zorunlu isim dayatıyorsa mevcut yazımı koru.
- Görünürlük açıkça seçilmeli; kullanıcı söylemediyse `private` kullan. Secret veya kişisel veri içerecek proje public oluşturulmaz.
- Yerel yol `~/Projects/<repo>` olmalı. Geçici klon, masaüstü veya indirilenler klasörü kalıcı çalışma dizini değildir.
- Default branch yeni repolarda `main` olmalı. Eski repolar sırf standarda uysun diye yeniden adlandırılmaz.
- Lisans kullanıcı tarafından seçilmeden eklenmez. Public repo lisanssız bırakılacaksa bunun bilinçli karar olduğu belirtilir.

## 2. Önce yerel iskeleti kur

İlk committen önce kökte şunlar bulunmalı:

- `README.md`: amaç, kurulum, kullanım ve temel gereksinimler
- `AGENTS.md`: ortak ghd kural bloğu, build/test/run komutları, repo notları
- `CONTEXT.md`: yalnız anlamlı yolların kısa haritası ve değişmezler
- `CLAUDE.md`: tek satır `AGENTS.md`
- `.gitignore`: proje tipine uygun secret, cache ve build çıktıları

Dil veya araç kendi iskeletini üretiyorsa önce resmi oluşturucu çalıştırılır; sonra ghd kök dosyaları eklenir. CubeIDE, Flutter, Android, Python ve benzeri araçların zorunlu dizinleri taşınmaz.

Boş ortak dizin oluşturulmaz. İçerik geldikçe `docs/`, `tools/`, `assets/`, `reference/` veya `archive/` kullanılır.

## 3. Güvenlik kapısı

İlk committen önce şunları denetle:

- `.env*`, private key, token, credential, bağlantı dizesi ve kişisel veri staged değil.
- `build/`, `Debug/`, `dist/`, `*.o`, `*.elf`, APK ve paket arşivleri staged değil; repo bilinçli olarak release artifact sürümlüyorsa istisna belgelenmiş.
- `.github/workflows/**` oluşturulmaz; mevcut token `workflow` scope taşımıyor.
- Yerel ayar dosyaları (`settings.local.*`, `local.properties`, session/cache/log) `.gitignore` altında.

## 4. Yerel kayda ekle

Repo `~/Projects/PROJECTS.json` içindeki `projects` listesine eklenir:

- Benzersiz `id`
- Klasörle birebir eşleşen göreli `path`
- İnsan tarafından okunur `name`
- Yalnız güçlü ve ayırt edici `aliases`
- Kod, ürün veya protokol terimlerinden oluşan `keywords`
- Ortak hafıza gerekiyorsa `memoryProject` ve repo kökünde `.mnemo-project`

Daemon bu repoyu izleyecekse `ghd/config.toml` içindeki `github.repos` listesine de eklenir. Public şablon olan `config.example.toml`, yalnız genel desteklenen repo listesi gerçekten değişiyorsa güncellenir.

## 5. GitHub oluşturma ve ilk yayın

1. `git init -b main`
2. Yalnız amaçlanan dosyaları tek tek stage et; `git add -A` kullanma.
3. İlk commit: `chore: initialize repository`
4. Görünürlük kararına uyan komutu kullan. Varsayılan:

   ```powershell
   gh repo create Emirfs/<repo> --private --source . --remote origin --push
   ```

   Kullanıcı açıkça public seçtiyse:

   ```powershell
   gh repo create Emirfs/<repo> --public --source . --remote origin --push
   ```

5. Default branch'e sonraki doğrudan commitler yasaktır. İlk committen sonraki her iş issue + görev branch'i + draft PR akışına girer.
6. Branch protection veya GitHub ayarı değiştirmek gerekirse kullanıcıdan açık onay al.

## 6. Son doğrulama

```powershell
ghd scaffold <repo>
ghd scaffold --all
git status --short
git status --short --ignored
git ls-files | Select-String -Pattern '(^|/)(\.env($|\.)|auth\.json$|local\.properties$|settings\.local\.|build/|Debug/|dist/)|\.(pem|key|p12|o|elf|apk)$'
git grep -n -I -E '(gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|BEGIN [A-Z ]*PRIVATE KEY)'
gh repo view --json nameWithOwner,visibility,defaultBranchRef
```

`git status --short --ignored` çıktısında yerel secret ve artifact kalıntılarını incele. Son iki tarama eşleşme vermemeli; bilinçli sürümlenen artifact istisnası varsa `README.md` veya `CONTEXT.md` içinde gerekçesi bulunmalı.

Kabul koşulları:

- `ghd scaffold <repo>` zorunlu kök dosyası önermiyor.
- Repo `PROJECTS.json` ile doğru çözümleniyor.
- Remote `Emirfs/<repo>` ve default branch `main`.
- Takip edilen dosyalarda secret veya gerekçesiz build çıktısı yok; ignore edilen yerel kalıntılar da gözden geçirilmiş.
- README komutları en az bir kez çalıştırılmış veya doğrulanamama nedeni yazılmış.

## İstisnalar

Standart derlemeyi, çalışmayı veya araç zincirini bozacaksa çalışma düzeni korunur. Gerekli yol muafiyeti `.ghd-layout.toml` içinde gerekçesiyle kaydedilir. Güvenlik kurallarına muafiyet verilmez.
