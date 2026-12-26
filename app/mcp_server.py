"""Built-in MCP Server (JSON-RPC 2.0) supporting both Streamable HTTP (`POST /mcp`) and stdio."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

from app.config import settings
from app.gdrive_service import gdrive_service
from app.google_photos_mcp import google_photos_service
from app.video_engine import EditSpec, render_short_video

MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {
    "name": "google-photos-video-studio-mcp",
    "version": "1.0.0",
}

TOOLS: list[dict] = [
    {
        "name": "studio_status",
        "description": "查詢 Google 相簿 Picker API、外部 Google Photos MCP 與 Google 雲端硬碟連線狀態。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "google_photos_start_picker",
        "description": "建立 Google Photos Picker 選取階段，回傳手機可開啟的 pickerUri 讓使用者勾選照片與影片。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "google_photos_poll_and_import",
        "description": "檢查 Google Photos Picker 階段是否完成勾選，並將選取的照片與影片下載匯入剪輯室。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Picker session ID"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "gdrive_list_media",
        "description": "列出指定 Google 雲端硬碟資料夾中的照片與影片檔案。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "folder_id": {"type": "string", "description": "Google Drive folder ID"},
            },
            "required": ["folder_id"],
        },
    },
    {
        "name": "gdrive_import_folder",
        "description": "將 Google 雲端硬碟資料夾中的照片與影片下載匯入至剪輯室工作區。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "folder_id": {"type": "string", "description": "Google Drive folder ID"},
                "file_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "選填：只匯入指定的檔案 ID 清單",
                },
            },
            "required": ["folder_id"],
        },
    },
    {
        "name": "render_short_video",
        "description": "將指定素材檔名或路徑剪輯輸出為 H.264/AAC MP4 短片（預設 5 秒）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "media_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "伺服器上的素材完整路徑清單；若省略則使用工作區 data/media 內現有素材。",
                },
                "output_filename": {"type": "string", "default": "short_edit.mp4"},
                "duration": {"type": "number", "default": 5.0, "description": "目標影片秒數（2–60）"},
                "aspect_ratio": {
                    "type": "string",
                    "enum": ["auto", "9:16", "16:9", "1:1"],
                    "default": "auto",
                },
                "style": {
                    "type": "string",
                    "enum": ["dynamic", "story", "clean_blur"],
                    "default": "dynamic",
                },
                "transition": {
                    "type": "string",
                    "enum": ["crossfade", "slide", "cut"],
                    "default": "crossfade",
                },
                "title_text": {"type": "string", "default": ""},
                "audio_mode": {"type": "string", "enum": ["keep_fade", "mute"], "default": "keep_fade"},
                "upload_to_gdrive": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "upload_video_to_gdrive",
        "description": "將剪輯完成的 MP4 影片上傳至「google 相簿影片生成器」Google 雲端硬碟資料夾。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_path": {"type": "string", "description": "本地或輸出資料夾中的影片檔名或完整路徑"},
                "filename": {"type": "string", "description": "選填：上傳後的檔名"},
                "folder_id": {"type": "string", "description": "選填：指定目標資料夾 ID"},
            },
            "required": ["video_path"],
        },
    },
]


def _text_result(data: dict | list, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
        "isError": is_error,
    }


def _call_tool(name: str, args: dict) -> dict:
    try:
        if name == "studio_status":
            return _text_result(
                {
                    "google_photos": google_photos_service.get_status(),
                    "google_drive": gdrive_service.get_status(),
                }
            )

        if name == "google_photos_start_picker":
            return _text_result(google_photos_service.create_picker_session())

        if name == "google_photos_poll_and_import":
            session_id = args["session_id"]
            sess = google_photos_service.get_picker_session(session_id)
            if not sess.get("media_items_set"):
                return _text_result({"status": "waiting_for_selection", "session": sess})
            paths = google_photos_service.import_picker_session(session_id, settings.media_dir)
            return _text_result(
                {"status": "imported", "files": [str(p) for p in paths], "count": len(paths)}
            )

        if name == "gdrive_list_media":
            return _text_result(gdrive_service.list_folder_media(args["folder_id"]))

        if name == "gdrive_import_folder":
            paths = gdrive_service.import_folder_media(
                args["folder_id"], settings.media_dir, args.get("file_ids")
            )
            return _text_result({"imported": [str(p) for p in paths], "count": len(paths)})

        if name == "render_short_video":
            raw_paths = args.get("media_paths")
            if raw_paths:
                media_paths = [Path(p) for p in raw_paths]
            else:
                media_paths = sorted(
                    p for p in settings.media_dir.iterdir() if p.is_file()
                )
            out_name = args.get("output_filename") or f"short_{uuid.uuid4().hex[:6]}.mp4"
            if not out_name.lower().endswith(".mp4"):
                out_name += ".mp4"
            out_path = settings.outputs_dir / Path(out_name).name
            spec = EditSpec(
                media_paths=media_paths,
                output_path=out_path,
                duration=float(args.get("duration", 5.0)),
                aspect_ratio=args.get("aspect_ratio", "auto"),
                style=args.get("style", "dynamic"),
                transition=args.get("transition", "crossfade"),
                title_text=args.get("title_text", ""),
                audio_mode=args.get("audio_mode", "keep_fade"),
            )
            result = render_short_video(spec)
            if args.get("upload_to_gdrive"):
                result["gdrive"] = gdrive_service.upload_video(out_path, filename=out_path.name)
            return _text_result(result)

        if name == "upload_video_to_gdrive":
            candidate = Path(args["video_path"])
            if not candidate.is_file():
                candidate = settings.outputs_dir / candidate.name
            uploaded = gdrive_service.upload_video(
                candidate,
                folder_id=args.get("folder_id"),
                filename=args.get("filename"),
            )
            return _text_result(uploaded)

        return _text_result({"error": f"Unknown tool: {name}"}, is_error=True)
    except Exception as exc:
        return _text_result({"error": str(exc)}, is_error=True)


def handle_mcp_jsonrpc(payload: dict) -> dict | None:
    """Handle one JSON-RPC 2.0 MCP request."""
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}

    # Notifications have no id and expect no JSON-RPC response body
    if method.startswith("notifications/") and req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        res = _call_tool(params.get("name", ""), params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": req_id, "result": res}

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def run_stdio_server() -> None:
    """Line-delimited JSON-RPC stdio loop for Claude Desktop / Cursor / Gemini CLI."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_mcp_jsonrpc(payload)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_server()
