# GitHub Kuralları

Bu metin `Emirfs/ghd` reposundaki `rules/GITHUB-RULES.md`'den üretilir. Elle düzenleme — kaynağı düzenle, `scripts/sync-rules.ps1` çalıştır.

Kullanıcıyla konuşma dili Türkçe. Commit mesajı, PR başlığı/gövdesi, kod yorumu İngilizce.

## 1. Kapsam

- GitHub işleri için `gh` CLI kullan. Hesap: `Emirfs`.
- Default branch'i varsayma — repolarda `main` ve `master` karışık:
  `gh repo view --json defaultBranchRef -q .defaultBranchRef.name`
- Token scope'u `gist, read:org, repo`. `workflow` scope **yok** → `.github/workflows/**` push edilemez.

## 2. Branch ve commit

- Default branch'e doğrudan commit **yok**. Her iş kendi branch'inde.
- Branch adı: `feat/…` `fix/…` `chore/…` `docs/…` `refactor/…`
- Conventional Commits. Konu satırı ≤50 karakter, emir kipi, sonda nokta yok.
  `fix(uart): drop stale frame on parity error`
- Her mantıksal adım ayrı commit. Bir commit = bir fikir.
- `git add -A` yok — değişen dosyaları tek tek ekle.
- `--no-verify` yasak. Hook düşerse hook'un şikayetini düzelt.

## 3. Issue

- Trivial olmayan her iş öncesi issue: `gh issue create`.
- Issue gövdesi: ne bozuk / ne isteniyor, nasıl tekrarlanır, kabul kriteri.
- PR gövdesinde bağla: `Closes #N`. Issue'yu elle kapatma, PR kapatsın.

## 4. Pull request

1. `gh pr create --draft --title "<conventional>" --body "…\n\nCloses #N"`
2. `gh pr diff` ile kendi diff'ini oku — kapsam dışı dosya var mı, debug kalıntısı var mı.
3. Temizse `gh pr ready`.
- **Merge etme.** Merge kararı kullanıcıda. `gh pr merge` çağırma.
- PR gövdesi diff'i gerçekten anlatsın; "various fixes" yasak.

## 5. Geri alma

| Durum | Doğru hamle |
|---|---|
| Commit push edilmiş | `git revert <sha>` |
| Merge commit'i | `git revert -m 1 <merge-sha>` |
| Commit'lenmemiş kirli ağaç | `git stash push -u` |
| Kaybolan commit | `git reflog` → `git branch kurtarma <sha>` |

`reset --hard` ile geçmiş silinmez, sorun büyür. Push edilmiş hiçbir şey force ile düzeltilmez.

## 6. Açık onay gerektiren komutlar

Kullanıcı o an açıkça istemedikçe çalıştırma — önce ne yapacağını ve neyi geri alınamaz kılacağını söyle:

`git push --force` · `--force-with-lease` · `git reset --hard` · `git clean -fdx` ·
push'lanmış branch'te `git rebase` · `git branch -D` · `git filter-repo` ·
`gh repo delete` · `gh pr merge` · branch protection değiştiren `gh api` çağrıları

## 7. Merge ve pull

- Güncelleme: `git pull --rebase --autostash`.
- Çakışmada **dur ve sor**. `-X ours` / `-X theirs` ile körlemesine çözme.
- Çakışmayı çözdükten sonra derle/test et, sonra devam et.

## 8. Revizyon ve review

- Review geri bildirimi **yeni commit** olur. Açık review varken force-push yok — satır yorumları kopar.
- Yorum bırakırken `gh pr review --comment` / `gh pr comment`.
- Review yazarken: her bulgu tek satır, konum + problem + düzeltme. Övgü yok.

## 9. Güvenlik

- Commit öncesi secret taraması: token, private key, `.env`, `auth.json`, bağlantı dizesi.
- Sır sızdıysa: önce anahtarı iptal ettir, sonra geçmişi temizle. Sadece silmek yetmez.
- `.github/workflows/**`, `*.pem`, `.env*` dosyalarına dokunma.
- Build çıktısı commit etme (`Debug/`, `build/`, `*.o`, `*.elf`) — repo bunları bilerek versiyonluyorsa istisna.

## 10. Proje iskeleti

Her repo aynı iskeleti kullanır. Kökte: `README.md` `AGENTS.md` `CONTEXT.md` `CLAUDE.md` `.gitignore`.
Ortak dizinler: `docs/` (md dokümanlar) · `tools/` (script) · `assets/` (görsel) · `reference/` (datasheet) · `archive/` (ölü dosya).

- Yeni dosyayı köke atma — yukarıdaki dizinlerden birine koy.
- Dosya taşırken `git mv` kullan, geçmiş kopmasın.
- Dil/araç dayattığı yapıya dokunma: CubeIDE `Core/ Drivers/ *.ioc`, Flutter `lib/`, Gradle `app/`, Python `src/ tests/`.
- Yapı değiştiyse `CONTEXT.md`'yi güncelle.

## 11. Yeni repo oluşturma

- Ayrıntılı kontrol listesi: `Emirfs/ghd` reposundaki `rules/NEW-REPO.md`.
- Yeni repo adı varsayılan `kebab-case`, yerel yolu `~/Projects/<repo>`, default branch'i `main` olur.
- Görünürlük açıkça belirtilmediyse `private`; lisans kullanıcı seçmeden eklenmez.
- Resmi dil/araç oluşturucusu önce çalıştırılır, sonra ghd kök dosyaları eklenir. Çalışan araç zinciri standarda uydurmak için taşınmaz.
- İlk committen önce `README.md`, `AGENTS.md`, `CONTEXT.md`, `CLAUDE.md`, `.gitignore` ve secret/build çıktısı kontrolü zorunlu.
- Repo `~/Projects/PROJECTS.json` içindeki `projects` ve `githubRepos` listelerine eklenir; daemon kapsamı bu tek kaynaktan gelir.
- İlk commit `chore: initialize repository`; sonraki işler issue + branch + draft PR akışını kullanır.
- Son kapı: `ghd scaffold <repo>`, `ghd scaffold --all` ve `ghd audit --all` hata vermemeli.

## 12. Şeffaf çalışma ve öğretici eşlik

- Nezaket/dolgu kalıpları yok ("Harika bir soru", "Elbette yapıyorum"); dil doğal, doğrudan ve teknik Türkçe.
- Kod yazmadan önce yöntemin **mantığını**, **neden seçildiğini** ve **getirisini** 2-3 cümleyle açıkla.
- Kritik mimari, algoritma veya kütüphane kararlarında seçenekleri ve donanım bedellerini (RAM, CPU, karmaşıklık) kullanıcıya sorarak ilerle.
- Kod içine bariz açıklamalar yerine; donanım kısıtlarını, mimari sebepleri ve kalıcı değişmezleri (invariants) yorum olarak bırak.
- Her kod değişikliğinden sonra terminalde değişen kritik satırları ve arkasındaki mühendislik gerekçesini kısaca göster.

## 13. 3-Vuruş Devre Kesici (Circuit Breaker)

- Bir hata veya düzeltme için arka arkaya 2 deneme başarısız olduysa **3. kez körlemesine kod yazmak yasaktır**.
- O ana kadarki hipotezi çürütülmüş kabul et ve tünel vizyonundan çık.
- Kullanıcıya: *"Hata X, denenen ve çalışmayan yollar Y. Kök neden için şu 3 alternatif ihtimal var"* şeklinde diferansiyel teşhis sun ve yönlendirme bekle.
