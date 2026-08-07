# AGENTS.md

<!-- ghd:core:start -->
<!-- Emirfs/ghd tarafindan uretildi. Elle duzenleme; kaynak: rules/GITHUB-RULES.md -->
Bu repo kuralların kaynağıdır. Çekirdek blok yerine doğrudan `rules/GITHUB-RULES.md`'yi oku.
<!-- ghd:core:end -->

## Bu repo

- **Ne yapar:** Otonom GitHub ajan daemon'ı. Issue'dan draft PR'a kadar otonom; merge kullanıcıda.
- **Tip:** python
- **Kurulum:** `python -m venv .venv` → `.venv\Scripts\pip install -e .`
- **Test:** `.venv\Scripts\pytest`
- **Çalıştır:** `ghd status` · `ghd daemon` · `ghd scaffold <repo>` · `ghd gate <repo> <pr>`

### Dizin haritası

`CONTEXT.md`'de. Bir dosyayı açmadan önce oraya bak.

### Notlar

- `rules/GITHUB-RULES.md` tek kaynaktır. Değiştirdikten sonra `scripts/sync-rules.ps1` çalıştır — hedef dosyaları elle düzenleme.
- Kural metni her AI CLI'ın context'ine giriyor; kısa tut, madde ekleme konusunda cimri ol.
- `~/.ghd/` altındaki durum dosyaları repoya girmez.
- Windows PowerShell 5.1 hedefleniyor: script'lerde `&&`, ternary, `??` kullanma.
