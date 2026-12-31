"""Optional, strictly opt-in Google Drive receipt archiver (least-privilege drive.file scope).

Uploads saved PDF/image receipts into a clean `<root_folder>/<YYYY>/` structure in Google Drive
and returns clickable `https://drive.google.com/file/d/<id>/view` links for DuckDB & Sheets.

Authentication options (outside Git, chmod 600):
- Google Service Account JSON (recommended for headless servers — reuse your Google Sheets service
  account by sharing one Drive folder with its email address).
- Or Desktop OAuth client credentials + token (`drive.file` scope only).
"""

import contextlib
import os
from pathlib import Path
import re
import secrets
import socket
from typing import Any, Dict, Optional, Tuple

from warehouse.ingest import WarehouseError

GDRIVE_FILE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]
# Service Accounts can only access folders explicitly shared with them, so they require
# `drive` scope (never exposes other user files) — note that Google enforces 0-byte quota
# for newly created Service Accounts on personal My Drive (Workspace Shared Drives or OAuth required).
GDRIVE_SERVICE_ACCOUNT_SCOPES = ["https://www.googleapis.com/auth/drive"]
DEFAULT_GDRIVE_TIMEOUT = 30
VALID_DRIVE_FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@contextlib.contextmanager
def _ipv4_only_context():
    orig_getaddrinfo = socket.getaddrinfo

    def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = _ipv4_getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = orig_getaddrinfo


def _check_private_file(path: Path, label: str, must_exist: bool = True) -> None:
    if path.is_symlink():
        raise WarehouseError(f"{label} must not be a symlink: {path.name}")
    if not path.exists():
        if must_exist:
            raise WarehouseError(f"{label} not found: {path.name}")
        return
    if not path.is_file():
        raise WarehouseError(f"{label} must be a regular file: {path.name}")
    if os.name == "posix":
        mode = path.stat().st_mode & 0o777
        if mode & 0o077:
            raise WarehouseError(
                f"{label} permissions are too open ({oct(mode)}). Run: chmod 600 {path}"
            )


def _escape_drive_query_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _build_drive_service(credentials_path: Path, token_path: Optional[Path] = None):
    _check_private_file(credentials_path, "Google Drive credentials", must_exist=True)
    try:
        import json

        cred_data = json.loads(credentials_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WarehouseError(f"Could not read Google Drive credentials JSON: {exc}") from exc

    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise WarehouseError(
            "Optional Google Drive dependencies are not installed. Install them with:\n"
            "  .venv/bin/python -m pip install -r requirements-gmail.txt"
        ) from exc

    if cred_data.get("type") == "service_account":
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_file(
            str(credentials_path), scopes=GDRIVE_SERVICE_ACCOUNT_SCOPES
        )
    else:
        if token_path is None:
            raise WarehouseError(
                "Desktop OAuth credentials require a token_path for Google Drive upload."
            )
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        if token_path.exists():
            _check_private_file(token_path, "Google Drive OAuth token", must_exist=False)
        creds = None
        if token_path.is_file():
            creds = Credentials.from_authorized_user_file(str(token_path), GDRIVE_FILE_SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(credentials_path), GDRIVE_FILE_SCOPES
                )
                creds = flow.run_local_server(port=0)
            token_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if token_path.parent.is_symlink():
                raise WarehouseError(f"Token directory must not be a symlink: {token_path.parent.name}")
            tmp_path = token_path.with_name(f".{token_path.name}.{secrets.token_hex(8)}.tmp")
            fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(creds.to_json())
                if os.name == "posix":
                    os.chmod(tmp_path, 0o600)
                tmp_path.replace(token_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise

    return build("drive", "v3", credentials=creds, cache_discovery=False)


class GoogleDriveReceiptArchiver:
    """Idempotently archives receipt files under `<root_folder_id>/<YYYY>/` in Google Drive."""

    def __init__(
        self,
        root_folder_id: str,
        credentials_path: Optional[Path] = None,
        token_path: Optional[Path] = None,
        ipv4_only: bool = False,
        drive_service: Any = None,
    ):
        cleaned_id = (root_folder_id or "").strip()
        if not cleaned_id or not VALID_DRIVE_FOLDER_ID_RE.fullmatch(cleaned_id):
            raise WarehouseError("Google Drive root_folder_id must be a valid alphanumeric/dash/underscore ID.")
        self.root_folder_id = cleaned_id
        self.credentials_path = Path(credentials_path).expanduser() if credentials_path else None
        self.token_path = Path(token_path).expanduser() if token_path else None
        self.ipv4_only = bool(ipv4_only)
        self._service = drive_service
        self._year_folders: Dict[str, str] = {}

    def _get_service(self):
        if self._service is None:
            if self.credentials_path is None:
                raise WarehouseError("Google Drive credentials_path is required.")
            self._service = _build_drive_service(self.credentials_path, self.token_path)
        return self._service

    def _ensure_year_folder(self, service: Any, year: str) -> str:
        safe_year = year if (len(year) == 4 and year.isdigit()) else "undated"
        if safe_year in self._year_folders:
            return self._year_folders[safe_year]

        q = (
            f"name = '{_escape_drive_query_literal(safe_year)}' "
            f"and mimeType = 'application/vnd.google-apps.folder' "
            f"and '{_escape_drive_query_literal(self.root_folder_id)}' in parents "
            f"and trashed = false"
        )
        resp = (
            service.files()
            .list(
                q=q,
                spaces="drive",
                fields="files(id, name)",
                pageSize=5,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        files = resp.get("files") or []
        if files and files[0].get("id"):
            folder_id = str(files[0]["id"])
        else:
            created = (
                service.files()
                .create(
                    body={
                        "name": safe_year,
                        "mimeType": "application/vnd.google-apps.folder",
                        "parents": [self.root_folder_id],
                    },
                    fields="id",
                    supportsAllDrives=True,
                )
                .execute()
            )
            folder_id = str(created["id"])
        self._year_folders[safe_year] = folder_id
        return folder_id

    def upload_receipt(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str,
        sha256: str,
        year: str,
    ) -> Tuple[str, str]:
        """Uploads a receipt if not already present (matched by sha256) and returns (file_id, url)."""
        ctx = _ipv4_only_context() if self.ipv4_only else contextlib.nullcontext()
        with ctx:
            service = self._get_service()
            folder_id = self._ensure_year_folder(service, year)

            # Idempotent check by appProperties.moneyvault_sha256
            q = (
                f"'{_escape_drive_query_literal(folder_id)}' in parents "
                f"and appProperties has {{ key='moneyvault_sha256' and value='{_escape_drive_query_literal(sha256)}' }} "
                f"and trashed = false"
            )
            existing = (
                service.files()
                .list(
                    q=q,
                    spaces="drive",
                    fields="files(id, webViewLink)",
                    pageSize=1,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
            existing_files = existing.get("files") or []
            if existing_files and existing_files[0].get("id"):
                fid = str(existing_files[0]["id"])
                url = str(existing_files[0].get("webViewLink") or f"https://drive.google.com/file/d/{fid}/view")
                return fid, url

            media: Any
            try:
                from googleapiclient.http import MediaInMemoryUpload

                media = MediaInMemoryUpload(data, mimetype=mime_type or "application/pdf", resumable=False)
            except ImportError:
                # Allows lightweight offline tests without googleapiclient installed
                media = {"bytes": data, "mimetype": mime_type or "application/pdf"}

            try:
                created = (
                    service.files()
                    .create(
                        body={
                            "name": filename,
                            "parents": [folder_id],
                            "appProperties": {"moneyvault_sha256": sha256},
                        },
                        media_body=media,
                        fields="id, webViewLink",
                        supportsAllDrives=True,
                    )
                    .execute()
                )
            except Exception as exc:
                if "storageQuotaExceeded" in str(exc):
                    raise WarehouseError(
                        "Google Drive rejected the upload (storageQuotaExceeded): newly created Google "
                        "Service Accounts have 0-byte quota on personal My Drive folders. Use a Google "
                        "Workspace Shared Drive, Desktop OAuth credentials (--gdrive-token), or rely on "
                        "local PDF archival (~/.config/moneyvault/receipts/) + clickable context_gmail_link."
                    ) from None
                raise
            fid = str(created["id"])
            url = str(created.get("webViewLink") or f"https://drive.google.com/file/d/{fid}/view")
            return fid, url
