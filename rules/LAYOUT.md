# Proje İskeleti Standardı

`ghd scaffold` bu dosyayı uygular. Tek kaynak burasıdır.

Yeni repo oluşturma sırası, görünürlük ve kayıt kuralları için `rules/NEW-REPO.md` kullanılır.

## Zorunlu kök dosyaları

| Dosya | İçerik |
|---|---|
| `README.md` | insan için: ne yapar, nasıl kurulur, nasıl çalıştırılır |
| `AGENTS.md` | AI için: ortak kural bloğu + build/test komutları + repo notları |
| `CONTEXT.md` | dosya haritası — "önce bunu oku" |
| `CLAUDE.md` | tek satır: `AGENTS.md` |
| `.gitignore` | proje tipi şablonundan |

## Ortak dizinler

İçi doluysa oluşturulur. Boş dizin açılmaz.

| Dizin | Ne girer |
|---|---|
| `docs/` | `.md` dokümanlar, planlar, rehberler, tasarım notları |
| `tools/` | yardımcı script (`.py` `.js` `.ps1` `.bat` `.sh`) |
| `assets/` | görsel/medya (`.png` `.svg` `.jpg` `.mp3`, mockup) |
| `reference/` | datasheet, 3. parti doküman, şema PDF'i, diyagram |
| `archive/` | ölü/eski dosya — silinmez, buraya taşınır |

## Proje tipi tespiti ve dokunulmayanlar

Tespit sırayla; ilk eşleşen kazanır.

| Tip | İşaret dosyası | Dokunulmaz |
|---|---|---|
| `stm32` | `*.ioc` veya `.cproject` | `Core/ Drivers/ Debug/ Middlewares/ EWARM/ MDK-ARM/ STM32CubeIDE/ TouchGFX/ *.ioc .cproject .project .mxproject *.ld` |
| `flutter` | `pubspec.yaml` | `lib/ test/ android/ ios/ build/ .dart_tool/` |
| `android` | `build.gradle.kts` veya `build.gradle` | `app/ gradle/ .gradle/ build/` |
| `python` | `pyproject.toml` | `src/ tests/ .venv/` |
| `node` | `package.json` | `src/ dist/ node_modules/` |
| `kicad` | `*.kicad_pro` | kökteki `*.kicad_*`, `.history/` |
| `firebase` | `firebase.json` veya `.firebaserc` | `functions/ storage/ dataconnect/ public/` |
| `arduino` | `*.ino` | `.ino` dosyasının kendi dizini |
| `docs` | yukarıdakilerin hiçbiri yok, çoğunluk `.md` | — |

Dokunulmaz listedeki hiçbir yol taşınmaz, yeniden adlandırılmaz. Standart sadece bu listenin **dışındaki** dosyalara uygulanır.

## Taşıma kuralları

Kök dizindeki (ve tanınmayan üst düzey dizinlerdeki) dosyalar uzantıya göre yönlendirilir:

| Kalıp | Hedef |
|---|---|
| `*.md` (kök zorunlu dosyaları hariç) | `docs/` |
| `*.py *.js *.ps1 *.bat *.sh *.mjs` | `tools/` |
| `*.png *.jpg *.jpeg *.svg *.gif *.mp3 *.mp4 *.webp` | `assets/` |
| `*.pdf`, `datasheet/ diagrams/ dataset/` içerikleri | `reference/` |
| `old/ eski/ lessons/ plans/ backup/ deneme/`, `*.o *.bak *~` | `archive/` |

Taşıma her zaman `git mv` ile. `git log --follow` geçmişi göstermeye devam etmeli.

## Sınırlar

- Kaynak kod taşınmaz. Sadece doküman, script, medya, referans ve ölü dosya.
- Bir dosya derleme/paketleme yapılandırmasında adı geçiyorsa taşınmaz (`.cproject`, `pubspec.yaml`, `package.json`, `CMakeLists.txt`, `*.gradle*` içinde arama yapılır).
- Her `scaffold` koşumu varsayılan `--dry-run`. Uygulama repo başına ayrı PR açar.
- Standarda uyum derlemeyi, çalışmayı, araç zincirini veya gerekli dosya yolunu bozacaksa yol taşınmaz. Muafiyet repo kökündeki `.ghd-layout.toml` dosyasında gerekçesiyle kaydedilir:

```toml
[exemptions]
"legacy.ps1" = "Installer bu dosyayı repo kökünde arıyor"
```

- `ghd scaffold --all`, `Projects` altındaki `Emirfs` GitHub repolarının tamamını salt okunur denetler. Zorunlu kök dosyaları uyumluluk koşuludur. Taşımalar çalışma riski nedeniyle yalnız öneridir; uyumsuzluk sayılmaz ve repo başına gözden geçirilmeden uygulanmaz. Muaf yollar önerilerden de çıkarılır.
