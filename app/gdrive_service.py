"""Dual-mode Google Drive integration.

Mode 1 (gdrive_cli): Automatically used when `gdrive` CLI is installed and authenticated.
Mode 2 (oauth_rest): Automatically used in cloud deployments with Google OAuth tokens
                     (drive.file scope) via Google Drive REST API v3.
"""

from __future__ import annotations

import json
import mimetypes
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from app.config import settings
from app.google_photos_mcp import get_valid_access_token

DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,webViewLink"

MEDIA_MIME_PREFIXES = ("image/", "video/")


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", name.strip())
    return cleaned or f"drive_file_{uuid.uuid4().hex[:6]}"


class GoogleDriveService:
    def _cli_path(self) -> str | None:
        return shutil.which("gdrive")

    def _cli_logged_in(self) -> bool:
        cli = self._cli_path()
        if not cli:
            return False
        try:
            proc = subprocess.run(
                [cli, "auth", "status"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            combined = (proc.stdout or "") + (proc.stderr or "")
            return proc.returncode == 0 and "Logged in" in combined
        except Exception:
            return False

    def get_mode(self) -> str:
        if self._cli_logged_in():
            return "gdrive_cli"
        if get_valid_access_token():
            return "oauth_rest"
        return "unconfigured"

    def get_status(self) -> dict:
        mode = self.get_mode()
        folder_id = settings.gdrive_output_folder_id
        return {
            "connected": mode != "unconfigured",
            "mode": mode,
            "output_folder_name": settings.gdrive_output_folder_name,
            "output_folder_id": folder_id,
            "output_folder_url": f"https://drive.google.com/drive/folders/{folder_id}" if folder_id else None,
        }

    # --- Helpers for OAuth REST API v3 ---
    def _rest_request(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        timeout: int = 30,
    ) -> dict:
        token = get_valid_access_token()
        if not token:
            raise RuntimeError("尚未連接 Google Drive（請先完成 OAuth 授權或使用本機 gdrive CLI）。")
        hdrs = {"Authorization": f"Bearer {token}"}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Drive API HTTP {exc.code}: {body[:400]}") from exc

    # --- Public methods ---
    def list_folders(self, max_items: int = 25) -> list[dict]:
        mode = self.get_mode()
        if mode == "gdrive_cli":
            proc = subprocess.run(
                [
                    "gdrive",
                    "readonly",
                    "search",
                    "--type",
                    "folder",
                    "--order-by",
                    "modifiedTime desc",
                    "--max",
                    str(max_items),
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=25,
                check=True,
            )
            rows = json.loads(proc.stdout or "[]")
            return [
                {
                    "id": r.get("id", ""),
                    "name": r.get("name", ""),
                    "modifiedTime": r.get("modifiedTime", ""),
                }
                for r in rows
            ]
        if mode == "oauth_rest":
            q = "mimeType='application/vnd.google-apps.folder' and trashed=false"
            url = f"{DRIVE_API_BASE}/files?" + urllib.parse.urlencode(
                {
                    "q": q,
                    "pageSize": str(max_items),
                    "orderBy": "modifiedTime desc",
                    "fields": "files(id,name,modifiedTime)",
                }
            )
            resp = self._rest_request(url)
            return resp.get("files", [])
        raise RuntimeError("Google Drive 尚未連線。")

    def list_folder_media(self, folder_id: str) -> list[dict]:
        mode = self.get_mode()
        if mode == "gdrive_cli":
            proc = subprocess.run(
                ["gdrive", "readonly", "ls", folder_id, "--max", "100", "--json"],
                capture_output=True,
                text=True,
                timeout=25,
                check=True,
            )
            rows = json.loads(proc.stdout or "[]")
        elif mode == "oauth_rest":
            q = f"'{folder_id}' in parents and trashed=false"
            url = f"{DRIVE_API_BASE}/files?" + urllib.parse.urlencode(
                {
                    "q": q,
                    "pageSize": "100",
                    "fields": "files(id,name,mimeType,size,modifiedTime)",
                }
            )
            rows = self._rest_request(url).get("files", [])
        else:
            raise RuntimeError("Google Drive 尚未連線。")

        media = []
        for r in rows:
            mime = r.get("mimeType", "")
            if any(mime.startswith(p) for p in MEDIA_MIME_PREFIXES):
                media.append(
                    {
                        "id": r.get("id", ""),
                        "name": r.get("name", ""),
                        "mimeType": mime,
                        "kind": "video" if mime.startswith("video/") else "image",
                        "size": int(r.get("size") or 0),
                        "modifiedTime": r.get("modifiedTime", ""),
                    }
                )
        return media

    def download_file(self, file_id: str, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        mode = self.get_mode()
        if mode == "gdrive_cli":
            subprocess.run(
                ["gdrive", "readonly", "download", file_id, "--out", str(out_path)],
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )
            return out_path
        if mode == "oauth_rest":
            token = get_valid_access_token()
            if not token:
                raise RuntimeError("Google Drive token 失效。")
            url = f"{DRIVE_API_BASE}/files/{urllib.parse.quote(file_id)}?alt=media"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                out_path.write_bytes(resp.read())
            return out_path
        raise RuntimeError("Google Drive 尚未連線。")

    def import_folder_media(self, folder_id: str, dest_dir: Path, file_ids: list[str] | None = None) -> list[Path]:
        items = self.list_folder_media(folder_id)
        if file_ids:
            allowed = set(file_ids)
            items = [it for it in items if it["id"] in allowed]
        if not items:
            raise RuntimeError("此資料夾內找不到可匯入的照片或影片。")

        downloaded: list[Path] = []
        for it in items:
            safe_name = _safe_filename(it["name"])
            out_path = dest_dir / f"gd_{it['id'][:6]}_{safe_name}"
            if not out_path.is_file():
                self.download_file(it["id"], out_path)
            downloaded.append(out_path)
        return downloaded

    def ensure_output_folder(self, name: str | None = None) -> dict:
        folder_name = name or settings.gdrive_output_folder_name
        if settings.gdrive_output_folder_id:
            return {
                "folder_id": settings.gdrive_output_folder_id,
                "name": folder_name,
                "url": f"https://drive.google.com/drive/folders/{settings.gdrive_output_folder_id}",
            }

        mode = self.get_mode()
        if mode == "gdrive_cli":
            s = subprocess.run(
                [
                    "gdrive",
                    "readonly",
                    "search",
                    "--type",
                    "folder",
                    "--name-exact",
                    folder_name,
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
            found = json.loads(s.stdout or "[]")
            if found:
                fid = found[0]["id"]
            else:
                m = subprocess.run(
                    ["gdrive", "mutate", "mkdir", folder_name, "--json"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=True,
                )
                match = re.search(r"ID:\s*([A-Za-z0-9_-]+)", m.stdout)
                if not match:
                    data = json.loads(m.stdout)
                    fid = data["id"]
                else:
                    fid = match.group(1)
            settings.gdrive_output_folder_id = fid
            return {
                "folder_id": fid,
                "name": folder_name,
                "url": f"https://drive.google.com/drive/folders/{fid}",
            }

        if mode == "oauth_rest":
            q = f"mimeType='application/vnd.google-apps.folder' and name='{folder_name}' and trashed=false"
            url = f"{DRIVE_API_BASE}/files?" + urllib.parse.urlencode({"q": q, "fields": "files(id,name)"})
            found = self._rest_request(url).get("files", [])
            if found:
                fid = found[0]["id"]
            else:
                meta = json.dumps(
                    {"name": folder_name, "mimeType": "application/vnd.google-apps.folder"}
                ).encode("utf-8")
                created = self._rest_request(
                    f"{DRIVE_API_BASE}/files?fields=id,name",
                    method="POST",
                    headers={"Content-Type": "application/json"},
                    data=meta,
                )
                fid = created["id"]
            settings.gdrive_output_folder_id = fid
            return {
                "folder_id": fid,
                "name": folder_name,
                "url": f"https://drive.google.com/drive/folders/{fid}",
            }

        raise RuntimeError("Google Drive 尚未連線。")

    def upload_video(
        self,
        local_path: Path,
        folder_id: str | None = None,
        filename: str | None = None,
    ) -> dict:
        if not local_path.is_file():
            raise FileNotFoundError(f"找不到要上傳的影片檔: {local_path}")

        target_folder = folder_id or self.ensure_output_folder()["folder_id"]
        upload_name = filename or local_path.name
        mode = self.get_mode()

        if mode == "gdrive_cli":
            upload_src = local_path
            if upload_name != local_path.name:
                upload_src = local_path.parent / upload_name
                shutil.copy2(local_path, upload_src)
            proc = subprocess.run(
                ["gdrive", "mutate", "upload", str(upload_src), "--parent", target_folder],
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )
            match = re.search(r"ID:\s*([A-Za-z0-9_-]+)", proc.stdout)
            fid = match.group(1) if match else ""
            web_url = f"https://drive.google.com/file/d/{fid}/view" if fid else f"https://drive.google.com/drive/folders/{target_folder}"
            return {
                "file_id": fid,
                "name": upload_name,
                "folder_id": target_folder,
                "web_url": web_url,
                "folder_url": f"https://drive.google.com/drive/folders/{target_folder}",
            }

        if mode == "oauth_rest":
            boundary = f"studio_{uuid.uuid4().hex}"
            mime = mimetypes.guess_type(upload_name)[0] or "video/mp4"
            meta_json = json.dumps({"name": upload_name, "parents": [target_folder]}).encode("utf-8")
            file_bytes = local_path.read_bytes()
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            ).encode("utf-8") + meta_json + (
                f"\r\n--{boundary}\r\n"
                f"Content-Type: {mime}\r\n\r\n"
            ).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
            created = self._rest_request(
                DRIVE_UPLOAD_URL,
                method="POST",
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                data=body,
                timeout=120,
            )
            fid = created.get("id", "")
            return {
                "file_id": fid,
                "name": created.get("name", upload_name),
                "folder_id": target_folder,
                "web_url": created.get("webViewLink") or f"https://drive.google.com/file/d/{fid}/view",
                "folder_url": f"https://drive.google.com/drive/folders/{target_folder}",
            }

        raise RuntimeError("Google Drive 尚未連線。")


gdrive_service = GoogleDriveService()
