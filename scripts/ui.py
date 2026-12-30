"""Launches the local CSRF-protected setup and sync Web UI on 127.0.0.1."""

import argparse
from pathlib import Path
import sys
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warehouse.config import default_base_dir  # noqa: E402
from warehouse.web_ui import create_server  # noqa: E402


def main() -> int:
    default_base = default_base_dir()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Local port on 127.0.0.1 (default: 8765)")
    parser.add_argument("--base-dir", type=Path, default=default_base, help="Local config directory")
    parser.add_argument("--db", type=Path, help="Path to local DuckDB file")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    args = parser.parse_args()

    server, state = create_server(ROOT, args.base_dir, db_path=args.db, port=args.port)
    url = f"http://127.0.0.1:{server.server_port}/?token={state.token}"
    print("MoneyVault · Local Web UI running on 127.0.0.1 (Press Ctrl+C to stop).")
    print("Open in browser:", url)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWeb UI stopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
