# ghd

Otonom GitHub ajan daemon'ı. Issue'dan PR'a kadar her şeyi yapar, merge kararını sana bırakır.

Bu makinede çalışan dört AI CLI'ı (Claude Code, Codex, OpenCode, OMP) tek bir GitHub kural setine bağlar, `Emirfs/*` repolarını izler ve iş çıkarır.

## Ne yapar

- **Kural dağıtımı** — tek kaynaktan (`rules/GITHUB-RULES.md`) dört CLI'a ve her repoya `AGENTS.md` yazar.
- **İskelet standardı** — tüm projeleri aynı dosya yapısına getirir (`docs/ tools/ assets/ reference/ archive/`).
- **Otonom iş** — `agent:go` etiketli issue'yu izole worktree'de çözer, commit'ler, push'lar, draft PR açar.
- **Doküman senkronu** — README ve AGENTS.md bayatladığında düzeltme PR'ı açar.
- **safe-to-merge kapısı** — PR'ı 15 maddeden geçirir, commit status yazar, tek yapışkan yorum bırakır.
- **Review + revizyon** — PR'lara review yazar, senin yorumlarını yeni commit'e çevirir.

## Ne yapmaz

- `main`'e yazmaz. Merge etmez. Force-push atmaz.
- Senin çalışma dizinlerine dokunmaz — her iş `~/.ghd/wt/` altında ayrı worktree'de.

## Kurulum

```powershell
git clone https://github.com/Emirfs/ghd
cd ghd
python -m venv .venv
.venv\Scripts\pip install -e .
copy config.example.toml config.toml   # repo listesini ve motorları ayarla
.\scripts\sync-rules.ps1 -WhatIf       # neye dokunacağını gör
.\scripts\sync-rules.ps1               # kuralları dört CLI'a dağıt
```

Gereksinimler: Python ≥3.12, `gh` CLI (authenticated), `git`. Opsiyonel: `ollama` (offline triage).

## Kullanım

```powershell
ghd status                  # daemon durumu, aktif motorlar, kuyruk
ghd poll --dry-run          # GitHub'ı tara, üretilecek işleri listele (yazmaz)
ghd poll                    # tara ve işleri kuyruğa yaz
ghd labels <repo>           # agent:* etiketlerini oluştur (varsayılan dry-run)
ghd scaffold <repo>         # proje iskeletini uygula (varsayılan dry-run)
ghd scaffold --all          # Projects altındaki tüm Emirfs repolarını denetle
ghd audit --all             # katalog, Git, remote ve ghd uyumunu birlikte denetle
ghd new <repo>              # yeni repo planı (varsayılan dry-run)
ghd run <repo> <issue>      # tek işi elle tetikle
ghd gate <repo> <pr>        # safe-to-merge kapısını elle çalıştır
ghd undo <audit-id>         # bir eylemi revert PR'ı ile geri al
ghd daemon                  # sürekli döngü
```

Durdurmak için `~/.ghd/STOP` dosyasını oluştur. Daemon bir sonraki döngüde iş almayı bırakır.

## Yerleşim

Repo kod ve kuralları tutar. Durum makineye özeldir ve repoya girmez:

```
~/.ghd/
  state.sqlite   kuyruk + işlenmiş olay hash'leri
  audit.jsonl    her eylem tek satır (geri alma izi)
  wt/            worktree'ler
  STOP           kill switch
```

## Doküman

- `rules/GITHUB-RULES.md` — tüm ajanların uyduğu GitHub kuralları
- `rules/LAYOUT.md` — proje iskeleti standardı
- `rules/NEW-REPO.md` — yeni repo oluşturma ve ilk yayın kontrol listesi
- `docs/` — mimari, iş tipleri, sorun giderme
