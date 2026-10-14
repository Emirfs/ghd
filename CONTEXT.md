# CONTEXT
Durum: OLU (-> ghd kural seti 2026-09-09'da tamamen kaldirildi; repolarda ghd blogu yok)

`ghd` — otonom GitHub ajan daemon'ı. Bir işe başlamadan önce bu haritayı oku, sonra sadece ilgili dosyayı aç.

## Harita

| Yol | Ne var |
|---|---|
| `rules/GITHUB-RULES.md` | **Tek kaynak.** Tüm ajanların uyduğu GitHub kuralları. Buradan 4 CLI'a ve her repoya dağıtılır. |
| `rules/LAYOUT.md` | Proje iskeleti standardı. `scaffold` bunu uygular. |
| `rules/NEW-REPO.md` | Yeni repo kararları, yerel kayıt, ilk yayın ve doğrulama standardı. |
| `rules/AGENTS.template.md` | Repo içi `AGENTS.md` iskeleti. `{{CORE}}` ve `{{...}}` yer tutucuları doldurulur. |
| `rules/templates/` | Proje tipi başına `README` / `CONTEXT` / `.gitignore` şablonları. |
| `scripts/sync-rules.ps1` | Kuralları Claude / Codex / OpenCode / OMP / Gemini'ye dağıtır. Idempotent, `-WhatIf` destekli. |
| `src/ghd/` | Daemon. Modül başına tek sorumluluk (aşağıda). |
| `tools/install-service.ps1` | Windows logon Scheduled Task kurulumu; pilde de çalışır. |
| `tests/` | pytest. Öncelik `guard` ve `gate` kurallarında. |
| `docs/` | Mimari, iş tipleri, sorun giderme. |
| `assets/` | Proje ve GHeimdall marka görselleri. |
| `config.example.toml` | Yapılandırma şablonu. `config.toml` makineye özel, versiyonlanmaz. |

## `src/ghd/` modülleri

| Dosya | Sorumluluk |
|---|---|
| `config.py` | `config.toml` yükleyici + varsayılanlar, `agent:*` etiket tanımları |
| `gh.py` | `gh` CLI sarmalayıcısı — tüm GitHub erişimi buradan |
| `poll.py` | GitHub'ı tarar, iş üretir |
| `queue.py` | sqlite kuyruk + dedupe (döngü kırıcı) |
| `dispatch.py` | iş tipi → motor eşlemesi + koşum. Şu an uçtan uca bağlı tek tip: `review` |
| `worktree.py` | izole git worktree yönetimi (`~/.ghd/wt/`, klonlar `~/.ghd/repos/`) |
| `publish.py` | yorum yazımı, review yayını, etiket. Gate raporu yapışkan (yerinde güncellenir), review her koşumda yeni yorum |
| `gate.py` | safe-to-merge kontrolleri + commit status |
| `docs.py` | README / AGENTS.md bayatlık taraması |
| `doctor.py` | Config, GitHub, motor, state, kuyruk ve Scheduled Task sağlık kontrolleri |
| `scaffold.py` | proje iskeleti: eksikleri üret, `git mv` önerileri, gerekçeli yol muafiyetleri |
| `projects.py` | `PROJECTS.json` katalog yükleme, doğrulama ve kayıt ekleme |
| `repo_new.py` | dry-run varsayılanlı yeni repo planı ve oluşturma akışı |
| `fleet.py` | katalog, yerel Git, origin ve scaffold filo denetimi |
| `guard.py` | komut + yol + secret denylist. Komut listesinin kaynağı `rules/GITHUB-RULES.md` madde 6 |
| `engines/` | CLI sarmalayıcıları: codex, claude, omp, opencode, ollama. Süreç başlatan tek yer |

## Repo dışı durum

Makineye özel her şey `~/.ghd/` altında, repoya girmez:
`state.sqlite` · `audit.jsonl` · `wt/` (worktree'ler) · `STOP` (kill switch)

## Değişmez kurallar

- Ajan `main`'e yazmaz, merge etmez, force-push atmaz.
- Her olay `(repo, number, updated_at, tip)` hash'i ile `seen_events`'e yazılır — aynı olay ikinci kez iş üretmez. İş başına tek deneme; başarısızsa `blocked`.
- Hiçbir motor API anahtarı okumaz — her biri kendi CLI oturumunu kullanır. Yeni motor eklemek `config.toml`'a bir tablo yazmaktır.
- Motorun çıktısı GitHub'a yazılmadan önce sır taramasından geçer; motor prompt'undaki bir sırrı geri yazamaz.
- Ajanın kendi yorumu iş üretmez: yazar sahip **ve** gövde `bot_marker` ile başlıyorsa olay atlanır.
- Ajan kullanıcının çalışma dizinlerine dokunmaz — her iş `~/.ghd/wt/` altında.
- `rules/GITHUB-RULES.md` değişirse `sync-rules.ps1` çalıştırılır; hedef dosyalar elle düzenlenmez.
