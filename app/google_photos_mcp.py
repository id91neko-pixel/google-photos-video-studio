"""Google Photos Picker API client + External Google Photos MCP Streamable HTTP bridge.

Note on Google Photos API changes (effective 2025-03-31):
- Legacy broad Library API read scopes are deprecated.
- Personal media access uses the official Google Photos Picker API
  (`https://photospicker.googleapis.com/v1`), where users explicitly pick items in Google's UI.
- Combined OAuth scopes below also request `drive.file` so a single login enables uploading
  finished videos directly into the user's Google Drive folder in cloud deployments.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from app.config import settings

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
PICKER_API_BASE = "https://photospicker.googleapis.com/v1"

OAUTH_SCOPES = [
    "https://www.googleapis.com/auth/photospicker.mediaitems.readonly",
    "https://www.googleapis.com/auth/drive.file",
]

MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "video/mp2t": ".ts",
}


def _safe_filename(name: str, fallback_ext: str = ".jpg") -> str:
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", name.strip())
    if not cleaned or cleaned in {".", ".."}:
        cleaned = f"media_{uuid.uuid4().hex[:8]}{fallback_ext}"
    if "." not in cleaned:
        cleaned += fallback_ext
    return cleaned


def _http_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
    form_body: dict[str, str] | None = None,
    timeout: int = 25,
) -> tuple[dict, dict[str, str]]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")

    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            if not raw.strip():
                return {}, resp_headers
            # Handle Streamable HTTP SSE payloads if an external MCP server responds with text/event-stream
            if "text/event-stream" in resp_headers.get("content-type", "") or raw.startswith("event:"):
                for line in reversed(raw.splitlines()):
                    if line.startswith("data:"):
                        payload = line[5:].strip()
                        if payload:
                            return json.loads(payload), resp_headers
                return {"raw": raw}, resp_headers
            return json.loads(raw), resp_headers
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} calling {url}: {body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"無法連線至 {url}: {exc.reason}") from exc


def _load_tokens() -> dict:
    if not settings.token_file.is_file():
        return {}
    try:
        return json.loads(settings.token_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_tokens(tokens: dict) -> None:
    settings.token_file.parent.mkdir(parents=True, exist_ok=True)
    settings.token_file.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
    try:
        os.chmod(settings.token_file, 0o600)
    except OSError:
        pass


def get_valid_access_token() -> str | None:
    tokens = _load_tokens()
    access_token = tokens.get("access_token")
    expires_at = float(tokens.get("expires_at", 0))
    if access_token and time.time() < expires_at - 60:
        return access_token

    refresh_token = tokens.get("refresh_token")
    if refresh_token and settings.oauth_configured:
        payload, _ = _http_json(
            GOOGLE_TOKEN_URL,
            method="POST",
            form_body={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if payload.get("access_token"):
            tokens["access_token"] = payload["access_token"]
            tokens["expires_at"] = time.time() + float(payload.get("expires_in", 3600))
            _save_tokens(tokens)
            return tokens["access_token"]
    return None


class ExternalMCPClient:
    """Streamable HTTP JSON-RPC 2.0 client compatible with savethepolarbears/google-photos-mcp."""

    def __init__(self, url: str, token: str = "") -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.session_id: str | None = None

    def _rpc(self, method: str, params: dict | None = None, req_id: int = 1) -> dict:
        if not self.url:
            raise RuntimeError("尚未設定 EXTERNAL_GPHOTOS_MCP_URL")
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        body = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        resp, resp_headers = _http_json(self.url, method="POST", headers=headers, json_body=body)
        if resp_headers.get("mcp-session-id"):
            self.session_id = resp_headers["mcp-session-id"]
        if "error" in resp:
            raise RuntimeError(f"External MCP error: {resp['error']}")
        return resp.get("result", resp)

    def initialize(self) -> dict:
        return self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "google-photos-video-studio", "version": "1.0.0"},
            },
            req_id=1,
        )

    def list_tools(self) -> list[dict]:
        if not self.session_id:
            self.initialize()
        res = self._rpc("tools/list", {}, req_id=2)
        return res.get("tools", [])

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        if not self.session_id:
            self.initialize()
        return self._rpc("tools/call", {"name": name, "arguments": arguments or {}}, req_id=3)


class GooglePhotosService:
    """Unified Google Photos Picker API + External MCP Bridge service."""

    def get_status(self) -> dict:
        tokens = _load_tokens()
        has_token = bool(get_valid_access_token())
        return {
            "oauth_configured": settings.oauth_configured,
            "connected": has_token,
            "has_refresh_token": bool(tokens.get("refresh_token")),
            "redirect_uri": settings.google_redirect_uri,
            "external_mcp_configured": bool(settings.external_gphotos_mcp_url),
            "external_mcp_url": settings.external_gphotos_mcp_url or None,
            "scopes": OAUTH_SCOPES,
            "api_note": "使用官方 Google Photos Picker API（支援 2025/03 後新政策，透過 Google 選取頁勾選照片與影片）。",
        }

    def get_auth_url(self, state: str = "") -> str:
        if not settings.oauth_configured:
            raise RuntimeError(
                "尚未設定 GOOGLE_CLIENT_ID 與 GOOGLE_CLIENT_SECRET。請參考部署說明建立 Google Cloud OAuth 憑證。"
            )
        params = {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": " ".join(OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state or uuid.uuid4().hex,
        }
        return f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"

    def exchange_code(self, code: str) -> dict:
        if not settings.oauth_configured:
            raise RuntimeError("尚未設定 GOOGLE_CLIENT_ID 與 GOOGLE_CLIENT_SECRET。")
        payload, _ = _http_json(
            GOOGLE_TOKEN_URL,
            method="POST",
            form_body={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if not payload.get("access_token"):
            raise RuntimeError(f"OAuth 換取 token 失敗: {payload}")
        existing = _load_tokens()
        merged = {
            "access_token": payload["access_token"],
            "refresh_token": payload.get("refresh_token") or existing.get("refresh_token", ""),
            "scope": payload.get("scope", " ".join(OAUTH_SCOPES)),
            "expires_at": time.time() + float(payload.get("expires_in", 3600)),
        }
        _save_tokens(merged)
        return {"connected": True, "scope": merged["scope"]}

    def _auth_headers(self) -> dict[str, str]:
        token = get_valid_access_token()
        if not token:
            raise RuntimeError("尚未完成 Google 相簿授權，請先點擊「連接 Google 相簿」。")
        return {"Authorization": f"Bearer {token}"}

    def create_picker_session(self) -> dict:
        resp, _ = _http_json(
            f"{PICKER_API_BASE}/sessions",
            method="POST",
            headers=self._auth_headers(),
            json_body={},
        )
        return {
            "session_id": resp.get("id", ""),
            "picker_uri": resp.get("pickerUri", ""),
            "media_items_set": bool(resp.get("mediaItemsSet", False)),
            "expire_time": resp.get("expireTime"),
            "polling_config": resp.get("pollingConfig"),
        }

    def get_picker_session(self, session_id: str) -> dict:
        resp, _ = _http_json(
            f"{PICKER_API_BASE}/sessions/{urllib.parse.quote(session_id)}",
            method="GET",
            headers=self._auth_headers(),
        )
        return {
            "session_id": resp.get("id", session_id),
            "picker_uri": resp.get("pickerUri", ""),
            "media_items_set": bool(resp.get("mediaItemsSet", False)),
            "expire_time": resp.get("expireTime"),
        }

    def list_picker_items(self, session_id: str) -> list[dict]:
        items: list[dict] = []
        page_token: str | None = None
        while True:
            query = {"sessionId": session_id, "pageSize": "100"}
            if page_token:
                query["pageToken"] = page_token
            url = f"{PICKER_API_BASE}/mediaItems?{urllib.parse.urlencode(query)}"
            resp, _ = _http_json(url, method="GET", headers=self._auth_headers())
            items.extend(resp.get("mediaItems", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def import_picker_session(self, session_id: str, dest_dir: Path) -> list[Path]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        headers = self._auth_headers()
        items = self.list_picker_items(session_id)
        if not items:
            raise RuntimeError("目前選取階段尚未勾選任何照片或影片。")

        downloaded: list[Path] = []
        for idx, item in enumerate(items):
            media_file = item.get("mediaFile") or {}
            base_url = media_file.get("baseUrl")
            if not base_url:
                continue
            mime = media_file.get("mimeType", "image/jpeg")
            is_video = mime.startswith("video/") or item.get("type") == "VIDEO"
            dl_url = f"{base_url}=dv" if is_video else f"{base_url}=d"
            fallback_ext = MIME_TO_EXT.get(mime, ".mp4" if is_video else ".jpg")
            raw_name = media_file.get("filename") or f"gphotos_{idx + 1}{fallback_ext}"
            out_path = dest_dir / f"gp_{uuid.uuid4().hex[:6]}_{_safe_filename(raw_name, fallback_ext)}"

            req = urllib.request.Request(dl_url, headers=headers)
            with urllib.request.urlopen(req, timeout=120) as resp:
                out_path.write_bytes(resp.read())
            downloaded.append(out_path)
        return downloaded

    def external_mcp_list_tools(self) -> list[dict]:
        client = ExternalMCPClient(settings.external_gphotos_mcp_url, settings.external_gphotos_mcp_token)
        return client.list_tools()

    def external_mcp_call(self, name: str, arguments: dict | None = None) -> dict:
        client = ExternalMCPClient(settings.external_gphotos_mcp_url, settings.external_gphotos_mcp_token)
        return client.call_tool(name, arguments)


google_photos_service = GooglePhotosService()
