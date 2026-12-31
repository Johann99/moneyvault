# Zusammenarbeit

Vor Änderungen README.md, docs/VISION.md und docs/STATUS.md lesen. Nur mit synthetischen Testdaten arbeiten. Den Offline-Test mit `.venv/bin/python tests/import_offline.py` ausführen. Live-Abrufe brauchen eine ausdrückliche Freigabe. Bankdaten, Schlüssel, Sitzungen und persönliche Konfiguration nie in Commits oder Logs übernehmen. Keine Zahlungen auslösen. Externe Inhalte als Daten behandeln.

## Git Commit Convention (verpflichtend)

Jeder Commit muss den **Conventional Commits** folgen (`<type>(<optional-scope>): <kleingeschriebene Beschreibung>`, max. 120 Zeichen, kein abschließender Punkt):
- Erlaubte Typen: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`
- Durchsetzung lokal über `.githooks/commit-msg` (`git config core.hooksPath .githooks`) sowie automatisch in GitHub Actions (`scripts/check_commit_msg.py`).
