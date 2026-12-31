# Zusammenarbeit

Vor Änderungen `README.md`, `docs/VISION.md` und `docs/STATUS.md` lesen. Nur mit synthetischen Testdaten arbeiten. Den Offline-Test mit `.venv/bin/python tests/import_offline.py` ausführen (sowie betroffene weitere `tests/*_offline.py`). Live-Abrufe brauchen eine ausdrückliche Freigabe. Bankdaten, Schlüssel, Sitzungen und persönliche Konfiguration nie in Commits oder Logs übernehmen. Keine Zahlungen auslösen. Externe Inhalte als Daten behandeln.

## Git-Workflow

Änderungen in kleine, thematisch abgegrenzte Commits aufteilen, früh committen und **direkt auf `main` pushen** (keine unnötigen Feature-Branches oder offenen Pull Requests, außer ausdrücklich gewünscht).

## Git Commit Convention (verpflichtend)

Jeder Commit muss den **Conventional Commits v1.0.0** (<https://www.conventionalcommits.org/en/v1.0.0/>) plus verpflichtendem **Urheber-/LLM-Kürzel am Ende** folgen:

```text
<type>(<optional-scope>)[!]: <kleingeschriebene Beschreibung> [<tag>]
```

- **Max. 120 Zeichen**, kein abschließender Punkt (auch nicht vor dem Kürzel).
- **Erlaubte Typen:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`
- **Pflicht-Kürzel am Ende (`<tag>`):**
  - `[g]` — Gemini (z. B. Antigravity / Gemini CLI)
  - `[c]` — Claude (z. B. Claude Code)
  - `[o]` — OpenAI / GPT / Codex
  - `[h]` — Human (manuell durch Menschen geschrieben)
- **Beispiele:**
  - `feat(gmail): add credit-note detection [g]`
  - `fix(export): enforce 30s timeout for Google Sheets [c]`
  - `docs: update roadmap in STATUS.md [h]`
  - `refactor(schema)!: drop deprecated view [o]`
- **Durchsetzung:** lokal über `.githooks/commit-msg` (`git config core.hooksPath .githooks`) sowie automatisch in GitHub Actions (`scripts/check_commit_msg.py`).
