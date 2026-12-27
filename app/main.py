"""FastAPI server for Google Photos + Video Studio + Google Drive + Streamable HTTP MCP."""

from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import ROOT_DIR, settings
from app.gdrive_service import gdrive_service
from app.google_photos_mcp import google_photos_service
from app.mcp_server import handle_mcp_jsonrpc
from app.music_library import AUDIO_EXTENSIONS, MusicLibrary
from app.video_engine import (
    EFFECTS,
    TRANSITIONS,
    ClipSpec,
    EditSpec,
    generate_thumbnail,
    probe_media,
    render_short_video,
)

music_library = MusicLibrary(settings.music_dir)

app = FastAPI(title="Google 相簿短片剪輯室 Pro", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = ROOT_DIR / "static"
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Simple in-memory library & job registry
MEDIA_ITEMS: list[dict] = []
JOBS: dict[str, dict] = {}


def _sanitize_name(filename: str) -> str:
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", Path(filename).name.strip())
    return cleaned or f"upload_{uuid.uuid4().hex[:6]}"


def _register_media_path(path: Path, source: str) -> dict:
    # Avoid duplicating identical path entries
    for existing in MEDIA_ITEMS:
        if existing["path"] == str(path):
            return existing

    info = probe_media(path)
    media_id = uuid.uuid4().hex[:10]
    thumb_name = f"{media_id}.jpg"
    generate_thumbnail(info, settings.thumbs_dir / thumb_name)
    item = {
        "id": media_id,
        "name": info.path.name,
        "source": source,
        "path": str(info.path),
        "kind": info.kind,
        "width": info.width,
        "height": info.height,
        "duration": round(info.duration, 2),
        "fps": round(info.fps, 2),
        "has_audio": info.has_audio,
        "rotation": info.rotation,
        "thumbnail_url": f"/api/thumbnails/{thumb_name}",
        "file_url": f"/api/media/{media_id}/file",
    }
    MEDIA_ITEMS.append(item)
    return item


# --- Models ---
class DriveImportRequest(BaseModel):
    folder_id: str
    file_ids: list[str] | None = None
    clear_existing: bool = False


class ReorderRequest(BaseModel):
    order: list[str]


class ClipInput(BaseModel):
    media_id: str
    duration_sec: float | None = Field(default=None, ge=0.8, le=30.0)
    trim_start: float = Field(default=0.0, ge=0.0)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    original_volume: float = Field(default=1.0, ge=0.0, le=1.5)
    caption: str = ""
    transition_after: str | None = None
    transition_duration: float = Field(default=0.35, ge=0.15, le=1.2)
    effect: str = "none"


class RenderRequest(BaseModel):
    media_ids: list[str] | None = None
    timeline_clips: list[ClipInput] | None = None
    output_filename: str = "短片剪輯.mp4"
    duration: float = Field(default=5.0, ge=2.0, le=60.0)
    aspect_ratio: str = "auto"
    style: str = "dynamic"
    transition: str = "crossfade"
    effect: str = "none"
    title_text: str = ""
    audio_mode: str = "keep_fade"
    bgm_id: str | None = None
    bgm_volume: float = Field(default=0.55, ge=0.0, le=1.5)
    original_volume: float = Field(default=1.0, ge=0.0, le=1.5)
    fps: int = Field(default=30, ge=15, le=60)
    upload_to_gdrive: bool = True


# --- UI Route ---
@app.get("/")
async def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        return JSONResponse({"status": "ok", "message": "Static UI not found"})
    return FileResponse(str(index_file))


# --- Status & OAuth ---
@app.get("/api/status")
async def api_status():
    return {
        "google_photos": google_photos_service.get_status(),
        "google_drive": gdrive_service.get_status(),
        "media_count": len(MEDIA_ITEMS),
        "mcp_endpoint": "/mcp",
    }


@app.get("/api/auth/google/start")
async def auth_google_start():
    try:
        url = google_photos_service.get_auth_url()
        return {"auth_url": url}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/auth/google/callback")
async def auth_google_callback(code: str = Query(...), state: str = Query(default="")):
    try:
        google_photos_service.exchange_code(code)
        return RedirectResponse(url="/?auth=ok")
    except Exception as exc:
        return RedirectResponse(url=f"/?auth=error&msg={str(exc)[:120]}")


# --- Google Photos Picker API + External MCP Bridge ---
@app.post("/api/gphotos/picker/start")
async def gphotos_picker_start():
    try:
        return await asyncio.to_thread(google_photos_service.create_picker_session)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/gphotos/picker/{session_id}")
async def gphotos_picker_status(session_id: str):
    try:
        return await asyncio.to_thread(google_photos_service.get_picker_session, session_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/gphotos/picker/{session_id}/import")
async def gphotos_picker_import(session_id: str):
    try:
        paths = await asyncio.to_thread(
            google_photos_service.import_picker_session, session_id, settings.media_dir
        )
        added = []
        for p in paths:
            added.append(await asyncio.to_thread(_register_media_path, p, "google_photos"))
        return {"imported": added, "count": len(added)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/gphotos/external-mcp/tools")
async def gphotos_external_mcp_tools():
    try:
        tools = await asyncio.to_thread(google_photos_service.external_mcp_list_tools)
        return {"tools": tools}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Google Drive Routes ---
@app.get("/api/gdrive/folders")
async def gdrive_folders(max_items: int = 25):
    try:
        return {"folders": await asyncio.to_thread(gdrive_service.list_folders, max_items)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/gdrive/folders/{folder_id}/media")
async def gdrive_folder_media(folder_id: str):
    try:
        return {"media": await asyncio.to_thread(gdrive_service.list_folder_media, folder_id)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/gdrive/import")
async def gdrive_import(req: DriveImportRequest):
    try:
        if req.clear_existing:
            MEDIA_ITEMS.clear()
        paths = await asyncio.to_thread(
            gdrive_service.import_folder_media, req.folder_id, settings.media_dir, req.file_ids
        )
        added = []
        for p in paths:
            added.append(await asyncio.to_thread(_register_media_path, p, "google_drive"))
        return {"imported": added, "count": len(added)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Upload & Media Management ---
@app.post("/api/upload")
async def upload_media(files: list[UploadFile] = File(...)):
    added = []
    for f in files:
        safe = _sanitize_name(f.filename or "upload.bin")
        dest = settings.media_dir / f"up_{uuid.uuid4().hex[:6]}_{safe}"
        content = await f.read()
        dest.write_bytes(content)
        try:
            item = await asyncio.to_thread(_register_media_path, dest, "upload")
            added.append(item)
        except Exception as exc:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"{safe}: {exc}") from exc
    return {"uploaded": added, "count": len(added)}


@app.get("/api/media")
async def list_media():
    return {"items": MEDIA_ITEMS}


@app.delete("/api/media/{media_id}")
async def delete_media(media_id: str):
    for i, item in enumerate(MEDIA_ITEMS):
        if item["id"] == media_id:
            MEDIA_ITEMS.pop(i)
            return {"deleted": media_id, "remaining": len(MEDIA_ITEMS)}
    raise HTTPException(status_code=404, detail="找不到指定的素材")


@app.post("/api/media/reorder")
async def reorder_media(req: ReorderRequest):
    by_id = {item["id"]: item for item in MEDIA_ITEMS}
    reordered = [by_id[mid] for mid in req.order if mid in by_id]
    remaining = [item for item in MEDIA_ITEMS if item["id"] not in set(req.order)]
    MEDIA_ITEMS[:] = reordered + remaining
    return {"items": MEDIA_ITEMS}


@app.post("/api/media/clear")
async def clear_media():
    MEDIA_ITEMS.clear()
    return {"items": []}


@app.get("/api/media/{media_id}/file")
async def get_media_file(media_id: str):
    for item in MEDIA_ITEMS:
        if item["id"] == media_id:
            target = Path(item["path"])
            if target.is_file():
                return FileResponse(str(target))
    raise HTTPException(status_code=404, detail="找不到指定的媒體檔案")


@app.get("/api/transitions")
async def list_transitions():
    return {"transitions": TRANSITIONS}


@app.get("/api/effects")
async def list_effects():
    return {"effects": EFFECTS}


@app.get("/api/music")
async def list_music():
    return {"tracks": music_library.list_tracks()}


@app.post("/api/music/upload")
async def upload_music(file: UploadFile = File(...)):
    safe = _sanitize_name(file.filename or "music.mp3")
    ext = Path(safe).suffix.lower()
    if ext not in AUDIO_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支援的音訊格式：{ext}")
    track_id = f"custom_{uuid.uuid4().hex[:6]}_{Path(safe).stem}"
    dest = settings.music_dir / f"{track_id}{ext}"
    content = await file.read()
    dest.write_bytes(content)
    return {
        "track": {
            "id": track_id,
            "name": Path(safe).stem,
            "mood": "自訂上傳音樂",
            "bpm": 0,
            "duration_sec": 0,
            "color": "#10b981",
            "kind": "custom",
            "audio_url": f"/api/music/{track_id}/audio",
        }
    }


@app.get("/api/music/{track_id}/audio")
async def get_music_audio(track_id: str):
    path = await asyncio.to_thread(music_library.get_track_path, track_id)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="找不到指定的背景音樂")
    return FileResponse(str(path))


@app.delete("/api/music/{track_id}")
async def delete_music(track_id: str):
    if music_library.delete_custom_track(track_id):
        return {"deleted": track_id}
    raise HTTPException(status_code=404, detail="只能刪除自訂上傳的音樂")


@app.get("/api/thumbnails/{filename}")
async def get_thumbnail(filename: str):
    target = settings.thumbs_dir / Path(filename).name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="縮圖不存在")
    return FileResponse(str(target), media_type="image/jpeg")


@app.get("/api/outputs/{filename}")
async def get_output(filename: str):
    target = settings.outputs_dir / Path(filename).name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="輸出檔案不存在")
    return FileResponse(str(target), media_type="video/mp4", filename=target.name)


# --- Render Jobs ---
def _run_render_job(job_id: str, spec: EditSpec, upload_to_gdrive: bool) -> None:
    def on_progress(pct: float, msg: str) -> None:
        JOBS[job_id]["progress"] = round(min(0.99, max(0.0, pct)), 3)
        JOBS[job_id]["message"] = msg

    try:
        JOBS[job_id]["status"] = "running"
        result = render_short_video(spec, progress_cb=on_progress)
        result["video_url"] = f"/api/outputs/{result['filename']}"

        if upload_to_gdrive and gdrive_service.get_mode() != "unconfigured":
            on_progress(0.96, f"正在上傳至 Google 雲端硬碟「{settings.gdrive_output_folder_name}」…")
            result["gdrive"] = gdrive_service.upload_video(
                Path(result["output_path"]),
                filename=result["filename"],
            )
        JOBS[job_id]["progress"] = 1.0
        JOBS[job_id]["status"] = "done"
        JOBS[job_id]["message"] = "剪輯完成！"
        JOBS[job_id]["result"] = result
    except Exception as exc:
        JOBS[job_id]["status"] = "error"
        JOBS[job_id]["message"] = str(exc)
        JOBS[job_id]["error"] = str(exc)


@app.post("/api/render")
async def start_render(req: RenderRequest):
    by_id = {item["id"]: item for item in MEDIA_ITEMS}
    clip_specs: list[ClipSpec] | None = None
    selected: list[dict] = []

    if req.timeline_clips:
        clip_specs = []
        for c in req.timeline_clips:
            item = by_id.get(c.media_id)
            if not item:
                continue
            selected.append(item)
            clip_specs.append(
                ClipSpec(
                    path=Path(item["path"]),
                    duration_sec=c.duration_sec,
                    trim_start=c.trim_start,
                    speed=c.speed,
                    original_volume=c.original_volume,
                    caption=c.caption,
                    transition_after=c.transition_after,
                    transition_duration=c.transition_duration,
                    effect=c.effect or "none",
                )
            )
    elif req.media_ids:
        selected = [by_id[mid] for mid in req.media_ids if mid in by_id]
    else:
        selected = list(MEDIA_ITEMS)

    if not selected:
        raise HTTPException(status_code=400, detail="請先匯入或上傳至少 1 個照片／影片素材。")

    bgm_path: Path | None = None
    if req.bgm_id:
        bgm_path = await asyncio.to_thread(music_library.get_track_path, req.bgm_id)

    safe_name = _sanitize_name(req.output_filename)
    if not safe_name.lower().endswith(".mp4"):
        safe_name += ".mp4"
    out_path = settings.outputs_dir / safe_name

    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "progress": 0.0,
        "message": "已加入剪輯佇列…",
        "result": None,
        "error": None,
    }

    spec = EditSpec(
        media_paths=[Path(item["path"]) for item in selected],
        output_path=out_path,
        duration=req.duration,
        aspect_ratio=req.aspect_ratio,
        style=req.style,
        transition=req.transition,
        title_text=req.title_text,
        audio_mode=req.audio_mode,
        fps=req.fps,
        clip_specs=clip_specs,
        bgm_path=bgm_path,
        bgm_volume=req.bgm_volume,
        original_volume=req.original_volume,
        effect=req.effect or "none",
    )
    asyncio.create_task(asyncio.to_thread(_run_render_job, job_id, spec, req.upload_to_gdrive))
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="找不到剪輯任務")
    return job


# --- Streamable HTTP MCP Endpoint ---
@app.post("/mcp")
async def mcp_endpoint(request: Request):
    payload = await request.json()
    resp = await asyncio.to_thread(handle_mcp_jsonrpc, payload)
    if resp is None:
        return Response(status_code=202)
    return JSONResponse(resp)
