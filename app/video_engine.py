"""Real H.264/AAC MP4 editing engine using PyAV + Pillow (no NumPy / ffmpeg binary required)."""

from __future__ import annotations

import array
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import av
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".ts", ".mts", ".m2ts"}

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

SAMPLE_RATE = 44100
CHANNELS = 2


@dataclass
class MediaInfo:
    path: Path
    kind: str  # "image" | "video"
    width: int
    height: int
    duration: float = 0.0
    fps: float = 0.0
    has_audio: bool = False
    rotation: int = 0  # CCW degrees needed to make video upright (matches PyAV frame.rotation)

    @property
    def aspect_ratio(self) -> float:
        return self.width / self.height if self.height > 0 else 1.0

    def to_dict(self) -> dict:
        return {
            "name": self.path.name,
            "kind": self.kind,
            "width": self.width,
            "height": self.height,
            "duration": round(self.duration, 2),
            "fps": round(self.fps, 2),
            "has_audio": self.has_audio,
            "rotation": self.rotation,
        }


TRANSITIONS: list[dict] = [
    {"id": "crossfade", "name": "淡入淡出", "short": "淡入", "icon": "◐"},
    {"id": "slide_left", "name": "左滑切換", "short": "左滑", "icon": "←"},
    {"id": "slide_right", "name": "右滑切換", "short": "右滑", "icon": "→"},
    {"id": "wipe_left", "name": "向左擦除", "short": "擦除", "icon": "▤"},
    {"id": "zoom_in", "name": "縮放推進", "short": "縮放", "icon": "⊕"},
    {"id": "fade_black", "name": "黑場過渡", "short": "黑場", "icon": "▪"},
    {"id": "cut", "name": "俐落硬切", "short": "硬切", "icon": "│"},
]

EFFECTS: list[dict] = [
    {"id": "none", "name": "原圖無濾鏡", "short": "原圖", "icon": "○", "css": "none"},
    {"id": "warm", "name": "暖陽金", "short": "暖陽", "icon": "☀", "css": "sepia(0.28) saturate(1.18) brightness(1.04)"},
    {"id": "cool", "name": "清新冷藍", "short": "冷藍", "icon": "❄", "css": "hue-rotate(12deg) saturate(1.05) contrast(1.04)"},
    {"id": "vintage", "name": "復古底片", "short": "復古", "icon": "🎞", "css": "sepia(0.45) contrast(0.95) brightness(0.98)"},
    {"id": "bw", "name": "經典黑白", "short": "黑白", "icon": "◑", "css": "grayscale(1) contrast(1.12)"},
    {"id": "vivid", "name": "鮮明色彩", "short": "鮮明", "icon": "✦", "css": "saturate(1.42) contrast(1.08)"},
    {"id": "cinematic", "name": "電影對比", "short": "電影", "icon": "◈", "css": "contrast(1.22) saturate(0.88) brightness(0.96)"},
    {"id": "vignette", "name": "暗角柔焦", "short": "暗角", "icon": "◉", "css": "contrast(1.08) brightness(0.95)"},
]


@dataclass
class ClipSpec:
    path: Path
    duration_sec: float | None = None
    trim_start: float = 0.0
    speed: float = 1.0
    original_volume: float = 1.0
    caption: str = ""
    transition_after: str | None = None
    transition_duration: float = 0.35
    effect: str = "none"


@dataclass
class EditSpec:
    media_paths: list[Path]
    output_path: Path
    duration: float = 5.0
    aspect_ratio: str = "auto"  # "auto" | "9:16" | "16:9" | "1:1"
    style: str = "dynamic"  # "dynamic" | "story" | "clean_blur"
    transition: str = "crossfade"  # default transition id
    title_text: str = ""
    audio_mode: str = "keep_fade"  # "keep_fade" | "mute"
    fps: int = 30
    clip_specs: list[ClipSpec] | None = None
    bgm_path: Path | None = None
    bgm_volume: float = 0.55
    original_volume: float = 1.0
    effect: str = "none"


@dataclass
class Segment:
    info: MediaInfo
    frames_count: int
    start_sec: float = 0.0  # for video segments
    zoom_dir: int = 1  # 1 = zoom in, -1 = zoom out
    pan_dir: int = 1
    meta: dict = field(default_factory=dict)


def _extract_display_matrix_rotation(stream) -> int:
    """Fallback rotation parser from stream metadata or display_matrix side data."""
    meta_rot = stream.metadata.get("rotate")
    if meta_rot:
        try:
            # Metadata rotate is CW degrees in older containers; PIL rotate is CCW
            return -int(round(float(meta_rot)))
        except ValueError:
            pass
    coded_sd = getattr(stream.codec_context, "coded_side_data", None) or {}
    dm = coded_sd.get("display_matrix")
    if dm and len(dm) >= 20:
        try:
            a, b, _, c, d = struct.unpack_from("<5i", dm, 0)
            angle_rad = math.atan2(c, a)
            deg = int(round(math.degrees(angle_rad) / 90.0)) * 90
            return -deg
        except Exception:
            pass
    return 0


def _open_image_rgb(path: Path, max_dim: int | None = None) -> Image.Image:
    with Image.open(path) as im:
        if max_dim and im.format == "JPEG":
            try:
                im.draft("RGB", (max_dim, max_dim))
            except Exception:
                pass
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            if max_dim and max(rgba.size) > max_dim:
                rgba.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            # Composite transparent graphics on crisp white background
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            return Image.alpha_composite(bg, rgba).convert("RGB")
        rgb = im.convert("RGB")
        if max_dim and max(rgb.size) > max_dim:
            rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        return rgb


def _rotate_frame_image(img: Image.Image, rotation_ccw: int) -> Image.Image:
    norm = rotation_ccw % 360
    if norm == 0:
        return img
    if norm == 90:
        return img.transpose(Image.Transpose.ROTATE_90)
    if norm == 180:
        return img.transpose(Image.Transpose.ROTATE_180)
    if norm == 270:
        return img.transpose(Image.Transpose.ROTATE_270)
    return img.rotate(rotation_ccw, expand=True)


def probe_media(path: Path) -> MediaInfo:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        with Image.open(path) as im:
            w, h = im.size
            try:
                orient = im.getexif().get(274, 1)
                if orient in (5, 6, 7, 8):
                    w, h = h, w
            except Exception:
                pass
        return MediaInfo(path=path, kind="image", width=w, height=h)

    if ext in VIDEO_EXTENSIONS:
        with av.open(str(path)) as container:
            vstream = next(
                (s for s in container.streams if s.type == "video" and s.codec_context is not None),
                None,
            )
            if vstream is None:
                raise ValueError(f"影片檔案不含影像串流: {path.name}")
            has_audio = any(
                s.type == "audio" and s.codec_context is not None for s in container.streams
            )
            duration = float(container.duration / av.time_base) if container.duration else 0.0
            if duration <= 0 and vstream.duration and vstream.time_base:
                duration = float(vstream.duration * vstream.time_base)
            fps = float(vstream.average_rate) if vstream.average_rate else 30.0
            w = vstream.codec_context.width
            h = vstream.codec_context.height

            rotation = 0
            try:
                for frame in container.decode(video=0):
                    fr = getattr(frame, "rotation", 0) or 0
                    rotation = int(round(fr))
                    break
            except Exception:
                rotation = _extract_display_matrix_rotation(vstream)
            if rotation == 0:
                rotation = _extract_display_matrix_rotation(vstream)

            norm = abs(rotation) % 180
            if norm == 90:
                w, h = h, w

            return MediaInfo(
                path=path,
                kind="video",
                width=w,
                height=h,
                duration=max(duration, 0.1),
                fps=fps if fps > 0 else 30.0,
                has_audio=has_audio,
                rotation=rotation,
            )

    raise ValueError(f"不支援的媒體格式: {path.name}")


def generate_thumbnail(info: MediaInfo, dest: Path, max_size: int = 360) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if info.kind == "image":
        im = _open_image_rgb(info.path, max_dim=max_size * 2)
    else:
        with av.open(str(info.path)) as container:
            target_t = min(0.8, info.duration * 0.25)
            try:
                container.seek(int(target_t * av.time_base))
            except Exception:
                pass
            frame_img = None
            for frame in container.decode(video=0):
                fr = getattr(frame, "rotation", info.rotation) or info.rotation
                frame_img = _rotate_frame_image(frame.to_image().convert("RGB"), int(round(fr)))
                break
            if frame_img is None:
                frame_img = Image.new("RGB", (320, 320), (35, 33, 30))
            im = frame_img
    im.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    im.save(dest, format="JPEG", quality=84)
    return dest


def _resolve_canvas_size(infos: list[MediaInfo], aspect_ratio: str) -> tuple[int, int]:
    if aspect_ratio == "9:16":
        return 1080, 1920
    if aspect_ratio == "16:9":
        return 1920, 1080
    if aspect_ratio == "1:1":
        return 1080, 1080

    # "auto": follow first video's orientation if present, otherwise first media
    ref = next((m for m in infos if m.kind == "video"), infos[0])
    ar = ref.aspect_ratio
    if ar < 0.85:
        return 1080, 1920
    if ar > 1.2:
        return 1920, 1080
    return 1080, 1080


def _ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _cover_crop(img: Image.Image, target_w: int, target_h: int, zoom: float = 1.0, pan_x: float = 0.5, pan_y: float = 0.5) -> Image.Image:
    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h) * max(1.0, zoom)
    new_w = max(target_w, int(round(src_w * scale)))
    new_h = max(target_h, int(round(src_h * scale)))
    resized = img.resize((new_w, new_h), Image.Resampling.BILINEAR if zoom > 1.0 else Image.Resampling.LANCZOS)
    max_x = max(0, new_w - target_w)
    max_y = max(0, new_h - target_h)
    left = int(round(max_x * max(0.0, min(1.0, pan_x))))
    top = int(round(max_y * max(0.0, min(1.0, pan_y))))
    return resized.crop((left, top, left + target_w, top + target_h))


def _make_blur_backdrop(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    small_w = max(64, target_w // 8)
    small_h = max(64, target_h // 8)
    bg = _cover_crop(img, small_w, small_h, zoom=1.08)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=6))
    bg = ImageEnhance.Brightness(bg).enhance(0.58)
    bg = ImageEnhance.Color(bg).enhance(0.9)
    return bg.resize((target_w, target_h), Image.Resampling.BILINEAR)


def _prepare_photo_layer(
    img: Image.Image,
    target_w: int,
    target_h: int,
    style: str,
    progress: float,
    zoom_dir: int,
    pan_dir: int,
    blur_bg_cache: Image.Image | None = None,
) -> Image.Image:
    eased = _ease_in_out(progress)
    src_ar = img.width / img.height if img.height else 1.0
    dst_ar = target_w / target_h
    mismatch = max(src_ar / dst_ar, dst_ar / src_ar)

    # Always preserve full content with clean framed card on blur backdrop when style is clean_blur
    # or when aspect ratio differs strongly (prevents cropping sticker text or portraits).
    if style == "clean_blur" or mismatch > 1.42:
        bg = blur_bg_cache if blur_bg_cache is not None else _make_blur_backdrop(img, target_w, target_h)
        canvas = bg.copy()
        zoom = 1.0 + 0.055 * (eased if zoom_dir > 0 else (1.0 - eased))
        pad_ratio = 0.90 if mismatch > 1.42 else 0.92
        max_w = int(target_w * pad_ratio * zoom)
        max_h = int(target_h * pad_ratio * zoom)
        scale = min(max_w / img.width, max_h / img.height)
        fg_w = max(1, int(round(img.width * scale)))
        fg_h = max(1, int(round(img.height * scale)))
        fg = img.resize((fg_w, fg_h), Image.Resampling.BILINEAR)
        x = (target_w - fg_w) // 2
        y = (target_h - fg_h) // 2

        # Soft rounded frame + subtle drop shadow
        radius = max(16, int(min(target_w, target_h) * 0.028))
        shadow = Image.new("RGBA", (fg_w + 36, fg_h + 36), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        sdraw.rounded_rectangle((18, 22, fg_w + 18, fg_h + 22), radius=radius, fill=(0, 0, 0, 125))
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=10))
        canvas_rgba = canvas.convert("RGBA")
        canvas_rgba.alpha_composite(shadow, (max(0, x - 18), max(0, y - 14)))

        mask = Image.new("L", (fg_w, fg_h), 0)
        mdraw = ImageDraw.Draw(mask)
        mdraw.rounded_rectangle((0, 0, fg_w, fg_h), radius=radius, fill=255)
        canvas_rgba.paste(fg, (x, y), mask)
        return canvas_rgba.convert("RGB")

    zoom = 1.01 + 0.095 * (eased if zoom_dir > 0 else (1.0 - eased))
    pan_x = 0.5 + 0.045 * pan_dir * (eased - 0.5)
    pan_y = 0.5 - 0.03 * pan_dir * (eased - 0.5)
    return _cover_crop(img, target_w, target_h, zoom=zoom, pan_x=pan_x, pan_y=pan_y)


def _prepare_video_frame(
    img: Image.Image,
    target_w: int,
    target_h: int,
    style: str,
) -> Image.Image:
    src_ar = img.width / img.height if img.height else 1.0
    dst_ar = target_w / target_h
    mismatch = max(src_ar / dst_ar, dst_ar / src_ar)

    if style == "clean_blur" or mismatch > 1.48:
        bg = _make_blur_backdrop(img, target_w, target_h)
        fg = ImageOps.contain(img, (target_w, target_h), Image.Resampling.BILINEAR)
        x = (target_w - fg.width) // 2
        y = (target_h - fg.height) // 2
        bg.paste(fg, (x, y))
        return bg
    return _cover_crop(img, target_w, target_h, zoom=1.0)


def _build_timeline(
    infos: list[MediaInfo],
    spec: EditSpec,
    total_frames: int,
    trans_frames: int,
) -> list[Segment]:
    photos = [m for m in infos if m.kind == "image"]
    videos = [m for m in infos if m.kind == "video"]

    # Order clips based on style
    ordered: list[MediaInfo] = []
    if photos and videos:
        if spec.style == "story":
            split = max(1, len(photos) // 2)
            ordered = photos[:split] + videos + photos[split:]
        elif spec.style == "dynamic":
            # Crisp opener photos -> main video highlight -> rapid outro photos
            if len(photos) >= 2:
                intro_n = min(3, len(photos) // 2)
                ordered = photos[:intro_n] + videos + photos[intro_n:]
            else:
                ordered = videos + photos
        else:
            ordered = infos[:]
    else:
        ordered = infos[:]

    # Keep total clips sensible for short duration so each clip has clean visibility
    max_clips = max(2, int(spec.duration * 1.8))
    if len(ordered) > max_clips:
        ordered = ordered[:max_clips]

    n = len(ordered)
    if n == 1:
        m = ordered[0]
        start_s = 0.0
        if m.kind == "video" and m.duration > spec.duration:
            start_s = min(m.duration - spec.duration, m.duration * 0.15)
        return [Segment(info=m, frames_count=total_frames, start_sec=start_s, zoom_dir=1, pan_dir=1)]

    # Compute total frame budget including transition overlaps:
    # sum(seg.frames_count) - (n - 1) * t == total_frames
    # So we add overlap back to segment lengths.
    eff_trans = trans_frames if spec.transition != "cut" else 0
    # Guard so transitions never exceed 40% of average visible slice
    avg_visible = max(6, total_frames // n)
    eff_trans = min(eff_trans, max(0, avg_visible // 3))
    target_sum = total_frames + (n - 1) * eff_trans

    # Allocate visible time weights
    if photos and videos:
        video_share = 0.54 if spec.style == "dynamic" else (0.50 if spec.style == "story" else 0.52)
        total_vid_frames = int(round(total_frames * video_share))
        total_pho_frames = max(n - len(videos), total_frames - total_vid_frames)
        vid_each = max(12, total_vid_frames // len(videos))
        pho_each = max(8, total_pho_frames // len(photos))
        raw_visible = [vid_each if m.kind == "video" else pho_each for m in ordered]
    else:
        base = total_frames // n
        raw_visible = [base] * n

    # Normalize raw_visible to sum to exactly total_frames
    cur_sum = sum(raw_visible)
    diff = total_frames - cur_sum
    idx = 0
    step = 1 if diff > 0 else -1
    # Prefer adjusting video segments first if present
    adjust_order = [i for i, m in enumerate(ordered) if m.kind == "video"] + [
        i for i, m in enumerate(ordered) if m.kind == "image"
    ]
    while diff != 0:
        pos = adjust_order[idx % len(adjust_order)]
        if step < 0 and raw_visible[pos] <= 8:
            idx += 1
            continue
        raw_visible[pos] += step
        diff -= step
        idx += 1

    # Add overlap frames so after overlapping transitions total output is strictly total_frames
    segments: list[Segment] = []
    for i, m in enumerate(ordered):
        extra = eff_trans if i < n - 1 else 0
        seg_frames = raw_visible[i] + extra
        seg_dur = seg_frames / spec.fps
        start_s = 0.0
        if m.kind == "video" and m.duration > seg_dur + 0.1:
            start_s = min(max(0.0, m.duration - seg_dur - 0.05), m.duration * 0.18)
        segments.append(
            Segment(
                info=m,
                frames_count=seg_frames,
                start_sec=start_s,
                zoom_dir=1 if i % 2 == 0 else -1,
                pan_dir=1 if (i // 2) % 2 == 0 else -1,
                meta={"trans_out": extra, "visible_frames": raw_visible[i]},
            )
        )

    assert sum(s.frames_count for s in segments) - sum(s.meta["trans_out"] for s in segments[:-1]) == total_frames
    assert target_sum == sum(s.frames_count for s in segments)
    return segments


def _iter_video_segment_frames(
    seg: Segment,
    target_w: int,
    target_h: int,
    fps: int,
    style: str,
):
    """Yield decoded and resampled video frames at output fps one at a time."""
    needed = seg.frames_count
    end_sec = seg.start_sec + (needed / fps) + 0.35
    yielded = 0
    last_frame: Image.Image | None = None

    with av.open(str(seg.info.path)) as container:
        try:
            container.seek(int(seg.start_sec * av.time_base))
        except Exception:
            pass

        vstream = next(
            (s for s in container.streams if s.type == "video" and s.codec_context is not None),
            None,
        )
        if vstream is None:
            blank = Image.new("RGB", (target_w, target_h), (20, 20, 20))
            for _ in range(needed):
                yield blank
            return

        tb = float(vstream.time_base) if vstream.time_base else 1.0 / 30.0
        first_ts: float | None = None
        last_ts = seg.start_sec

        for frame in container.decode(video=0):
            ts = float(frame.pts * tb) if frame.pts is not None else (
                last_ts + 1.0 / max(seg.info.fps, 1.0)
            )
            last_ts = ts
            if ts < seg.start_sec - 0.08:
                continue
            if first_ts is None:
                first_ts = ts
            rel_t = ts - first_ts

            next_slot_t = yielded / fps
            if rel_t + 0.005 >= next_slot_t:
                fr_rot = int(round(getattr(frame, "rotation", seg.info.rotation) or seg.info.rotation))
                rgb = _rotate_frame_image(frame.to_image().convert("RGB"), fr_rot)
                prepared = _prepare_video_frame(rgb, target_w, target_h, style)
                last_frame = prepared
                yield prepared
                yielded += 1
                while yielded < needed and rel_t >= (yielded / fps) + (0.5 / fps):
                    yield prepared
                    yielded += 1

            if yielded >= needed or ts > end_sec + 1.0:
                break

    if last_frame is None:
        last_frame = Image.new("RGB", (target_w, target_h), (20, 20, 20))
    while yielded < needed:
        yield last_frame
        yielded += 1


def _decode_video_segment_frames(
    seg: Segment,
    target_w: int,
    target_h: int,
    fps: int,
    style: str,
) -> list[Image.Image]:
    """Decode and resample video frames at output fps for the exact segment length."""
    return list(_iter_video_segment_frames(seg, target_w, target_h, fps, style))


def _iter_segment_frames(
    seg: Segment,
    target_w: int,
    target_h: int,
    fps: int,
    style: str,
):
    """Yield frames for either an image segment or a video segment with low peak RAM."""
    if seg.info.kind == "image":
        # Downscale very high-MP photos (e.g. 50MP 8160x6144) before Ken Burns crop/zoom
        max_dim = max(target_w, target_h) + 320
        base_img = _open_image_rgb(seg.info.path, max_dim=max_dim)
        src_ar = base_img.width / base_img.height if base_img.height else 1.0
        dst_ar = target_w / target_h
        mismatch = max(src_ar / dst_ar, dst_ar / src_ar)
        bg_cache = (
            _make_blur_backdrop(base_img, target_w, target_h)
            if (style == "clean_blur" or mismatch > 1.42)
            else None
        )
        for fi in range(seg.frames_count):
            yield _prepare_photo_layer(
                base_img,
                target_w,
                target_h,
                style,
                fi / max(1, seg.frames_count - 1),
                seg.zoom_dir,
                seg.pan_dir,
                blur_bg_cache=bg_cache,
            )
    else:
        yield from _iter_video_segment_frames(seg, target_w, target_h, fps, style)


def _blend_frames(img_a: Image.Image, img_b: Image.Image, t: float, transition: str) -> Image.Image:
    t = max(0.0, min(1.0, t))
    if transition == "cut":
        return img_b if t >= 0.5 else img_a
    if transition in ("slide", "slide_left"):
        eased = _ease_out_cubic(t)
        w, h = img_a.size
        shift = int(round(w * eased))
        canvas = Image.new("RGB", (w, h))
        canvas.paste(img_a, (-shift, 0))
        canvas.paste(img_b, (w - shift, 0))
        return canvas
    if transition == "slide_right":
        eased = _ease_out_cubic(t)
        w, h = img_a.size
        shift = int(round(w * eased))
        canvas = Image.new("RGB", (w, h))
        canvas.paste(img_a, (shift, 0))
        canvas.paste(img_b, (-w + shift, 0))
        return canvas
    if transition == "wipe_left":
        eased = _ease_in_out(t)
        w, h = img_a.size
        split = max(0, min(w, int(round(w * (1.0 - eased)))))
        canvas = img_a.copy()
        if split < w:
            crop_b = img_b.crop((split, 0, w, h))
            canvas.paste(crop_b, (split, 0))
        return canvas
    if transition == "zoom_in":
        eased = _ease_in_out(t)
        w, h = img_a.size
        zoom_a = _cover_crop(img_a, w, h, zoom=1.0 + 0.25 * eased)
        zoom_b = _cover_crop(img_b, w, h, zoom=1.18 - 0.18 * eased)
        return Image.blend(zoom_a, zoom_b, eased)
    if transition == "fade_black":
        black = Image.new("RGB", img_a.size, (0, 0, 0))
        if t < 0.5:
            return Image.blend(img_a, black, _ease_in_out(t * 2.0))
        return Image.blend(black, img_b, _ease_in_out((t - 0.5) * 2.0))
    return Image.blend(img_a, img_b, _ease_in_out(t))


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_title_overlay(img: Image.Image, text: str, alpha: float) -> Image.Image:
    if not text.strip() or alpha <= 0.01:
        return img
    w, h = img.size
    font_size = max(28, int(min(w, h) * 0.056))
    font = _load_font(font_size)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pad_x = int(font_size * 0.72)
    pad_y = int(font_size * 0.42)
    box_w = min(w - 64, tw + pad_x * 2)
    box_h = th + pad_y * 2
    bx0 = (w - box_w) // 2
    # Place cleanly in lower-third safe zone
    by0 = int(h * 0.76) - box_h // 2
    bx1 = bx0 + box_w
    by1 = by0 + box_h

    bg_alpha = int(175 * alpha)
    txt_alpha = int(250 * alpha)
    radius = box_h // 2
    draw.rounded_rectangle((bx0, by0, bx1, by1), radius=radius, fill=(21, 20, 18, bg_alpha))
    draw.rounded_rectangle((bx0, by0, bx1, by1), radius=radius, outline=(217, 119, 54, int(130 * alpha)), width=2)
    tx = (w - tw) // 2 - bbox[0]
    ty = by0 + (box_h - th) // 2 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=(243, 239, 230, txt_alpha))

    base = img.convert("RGBA")
    return Image.alpha_composite(base, overlay).convert("RGB")


def _decode_audio_slice_pcm(
    path: Path,
    start_sec: float,
    needed_bytes: int,
    loop: bool = False,
) -> bytes:
    """Decode audio from any container supported by PyAV into stereo s16le 44100Hz PCM bytes."""
    raw_chunks = bytearray()
    try:
        while len(raw_chunks) < needed_bytes:
            prev_len = len(raw_chunks)
            with av.open(str(path)) as container:
                astream = next(
                    (s for s in container.streams if s.type == "audio" and s.codec_context is not None),
                    None,
                )
                if astream is None:
                    break
                if start_sec > 0 and prev_len == 0:
                    try:
                        container.seek(int(start_sec * av.time_base))
                    except Exception:
                        pass
                resampler = av.AudioResampler(format="s16", layout="stereo", rate=SAMPLE_RATE)
                tb = float(astream.time_base) if astream.time_base else 1.0 / SAMPLE_RATE
                for frame in container.decode(audio=astream.index):
                    ts = float(frame.pts * tb) if frame.pts is not None else start_sec
                    if prev_len == 0 and start_sec > 0 and ts + 0.05 < start_sec:
                        continue
                    for out_frame in resampler.resample(frame):
                        raw_chunks.extend(bytes(out_frame.planes[0]))
                    if len(raw_chunks) >= needed_bytes:
                        break
            if not loop or len(raw_chunks) == prev_len:
                break
    except Exception:
        pass
    if len(raw_chunks) >= needed_bytes:
        return bytes(raw_chunks[:needed_bytes])
    return bytes(raw_chunks) + bytes(needed_bytes - len(raw_chunks))


def _extract_audio_pcm(
    segments: list[Segment],
    total_duration: float,
    audio_mode: str,
    bgm_path: Path | None = None,
    bgm_volume: float = 0.55,
    original_volume: float = 1.0,
) -> bytes:
    """Return mixed stereo s16le PCM bytes at 44100Hz (original audio + optional BGM)."""
    total_frames = int(round(total_duration * SAMPLE_RATE))
    total_samples = total_frames * CHANNELS
    needed_bytes = total_samples * 2

    if audio_mode == "mute" and bgm_path is None:
        return bytes(needed_bytes)

    mix_accum = array.array("f", [0.0]) * total_samples
    has_any = False

    # 1. Original video audio aligned to each video segment's timeline position
    if audio_mode != "mute" and original_volume > 0.01:
        # Compute start frame offset for each segment (accounting for transition overlaps)
        timeline_cursor_frames = 0
        fps_guess = 30.0
        if segments and segments[0].meta.get("fps"):
            fps_guess = float(segments[0].meta["fps"])
        for si, seg in enumerate(segments):
            seg_vis = int(seg.meta.get("visible_frames", seg.frames_count))
            if seg.info.kind == "video" and seg.info.has_audio:
                seg_vol = float(seg.meta.get("original_volume", 1.0)) * float(original_volume)
                if seg_vol > 0.01:
                    seg_start_sample = int(round((timeline_cursor_frames / fps_guess) * SAMPLE_RATE)) * CHANNELS
                    seg_dur_sec = seg.frames_count / fps_guess
                    seg_need_bytes = max(0, int(round(seg_dur_sec * SAMPLE_RATE)) * CHANNELS * 2)
                    pcm = _decode_audio_slice_pcm(seg.info.path, seg.start_sec, seg_need_bytes, loop=False)
                    if any(pcm):
                        has_any = True
                        src = array.array("h")
                        src.frombytes(pcm)
                        seg_frames = len(src) // CHANNELS
                        s_fade = min(int(0.18 * SAMPLE_RATE), seg_frames // 4)
                        limit = min(len(src), total_samples - seg_start_sample)
                        for idx in range(0, max(0, limit)):
                            fi = idx // CHANNELS
                            env = 1.0
                            if s_fade > 0:
                                if fi < s_fade:
                                    env = fi / s_fade
                                elif fi > seg_frames - s_fade:
                                    env = max(0.0, (seg_frames - 1 - fi) / s_fade)
                            mix_accum[seg_start_sample + idx] += src[idx] * seg_vol * env
            timeline_cursor_frames += seg_vis

    # 2. Optional Background Music (looped to fill total duration)
    if bgm_path is not None and bgm_path.is_file() and bgm_volume > 0.01:
        bgm_pcm = _decode_audio_slice_pcm(bgm_path, 0.0, needed_bytes, loop=True)
        if any(bgm_pcm):
            has_any = True
            bgm_samples = array.array("h")
            bgm_samples.frombytes(bgm_pcm)
            vol = float(bgm_volume)
            limit = min(len(bgm_samples), total_samples)
            for idx in range(limit):
                mix_accum[idx] += bgm_samples[idx] * vol

    if not has_any:
        return bytes(needed_bytes)

    fade_in = min(int(0.4 * SAMPLE_RATE), total_frames // 3)
    fade_out = min(int(0.65 * SAMPLE_RATE), total_frames // 3)
    out = array.array("h", [0]) * total_samples
    for fi in range(total_frames):
        env = 1.0
        if fade_in > 0 and fi < fade_in:
            env = fi / fade_in
        elif fade_out > 0 and fi >= total_frames - fade_out:
            env = (total_frames - 1 - fi) / fade_out
        base = fi * CHANNELS
        for ch in (0, 1):
            v = int(max(-32767.0, min(32767.0, mix_accum[base + ch] * env)))
            out[base + ch] = v
    return out.tobytes()


def _build_custom_timeline(
    infos: list[MediaInfo],
    clip_specs: list[ClipSpec],
    default_transition: str,
    fps: int,
) -> tuple[list[Segment], int]:
    """Build exact timeline segments from per-clip Filmora editor settings."""
    n = len(clip_specs)
    segments: list[Segment] = []
    total_visible_frames = 0

    for i, (m, cs) in enumerate(zip(infos, clip_specs)):
        default_dur = min(m.duration, 4.0) if m.kind == "video" else 3.0
        dur = float(cs.duration_sec) if cs.duration_sec and cs.duration_sec > 0 else default_dur
        dur = max(0.8, min(30.0, dur))
        start_s = max(0.0, float(cs.trim_start or 0.0))
        if m.kind == "video":
            if start_s >= m.duration - 0.3:
                start_s = max(0.0, m.duration - 1.0)
            max_avail = max(0.5, m.duration - start_s)
            dur = min(dur, max_avail)

        vis_frames = max(8, int(round(dur * fps)))
        trans_id = (cs.transition_after or default_transition or "crossfade").strip()
        if i < n - 1 and trans_id != "cut":
            t_dur = max(0.15, min(1.2, float(cs.transition_duration or 0.35)))
            t_frames = min(int(round(t_dur * fps)), max(2, vis_frames // 3))
        else:
            t_frames = 0

        segments.append(
            Segment(
                info=m,
                frames_count=vis_frames + t_frames,
                start_sec=start_s,
                zoom_dir=1 if i % 2 == 0 else -1,
                pan_dir=1 if (i // 2) % 2 == 0 else -1,
                meta={
                    "trans_out": t_frames,
                    "trans_type": trans_id,
                    "visible_frames": vis_frames,
                    "caption": (cs.caption or "").strip(),
                    "original_volume": max(0.0, min(1.5, float(cs.original_volume))),
                    "fps": fps,
                },
            )
        )
        total_visible_frames += vis_frames

    return segments, max(1, total_visible_frames)


def _apply_effect(img: Image.Image, effect_id: str) -> Image.Image:
    if not effect_id or effect_id == "none":
        return img
    if effect_id == "bw":
        return ImageOps.grayscale(img).convert("RGB")
    if effect_id == "vivid":
        out = ImageEnhance.Color(img).enhance(1.42)
        return ImageEnhance.Contrast(out).enhance(1.08)
    if effect_id == "cinematic":
        out = ImageEnhance.Color(img).enhance(0.84)
        out = ImageEnhance.Contrast(out).enhance(1.22)
        return ImageEnhance.Brightness(out).enhance(0.95)
    if effect_id == "warm":
        r, g, b = img.split()
        r = r.point(lambda x: min(255, int(x * 1.09)))
        b = b.point(lambda x: int(x * 0.88))
        out = Image.merge("RGB", (r, g, b))
        return ImageEnhance.Color(out).enhance(1.12)
    if effect_id == "cool":
        r, g, b = img.split()
        r = r.point(lambda x: int(x * 0.90))
        b = b.point(lambda x: min(255, int(x * 1.10)))
        out = Image.merge("RGB", (r, g, b))
        return ImageEnhance.Contrast(out).enhance(1.05)
    if effect_id == "vintage":
        r, g, b = img.split()
        r = r.point(lambda x: min(255, int(x * 1.08 + 10)))
        g = g.point(lambda x: min(255, int(x * 1.00 + 6)))
        b = b.point(lambda x: max(0, int(x * 0.80)))
        out = Image.merge("RGB", (r, g, b))
        out = ImageEnhance.Contrast(out).enhance(0.92)
        return ImageEnhance.Color(out).enhance(0.78)
    if effect_id == "vignette":
        w, h = img.size
        mask = Image.new("L", (w // 4, h // 4), 255)
        mdraw = ImageDraw.Draw(mask)
        mdraw.ellipse((-w // 20, -h // 20, w // 4 + w // 20, h // 4 + h // 20), fill=255)
        # Create darkened border mask
        outer = Image.new("L", (w // 4, h // 4), 105)
        inner = Image.new("L", (w // 4, h // 4), 0)
        idraw = ImageDraw.Draw(inner)
        idraw.ellipse((w // 32, h // 32, w // 4 - w // 32, h // 4 - h // 32), fill=255)
        inner = inner.filter(ImageFilter.GaussianBlur(radius=max(6, min(w, h) // 36)))
        vignette_mask = Image.composite(outer, Image.new("L", (w // 4, h // 4), 255), ImageChops.invert(inner))
        vignette_mask = vignette_mask.resize((w, h), Image.Resampling.BILINEAR)
        black = Image.new("RGB", (w, h), (10, 10, 12))
        return Image.composite(img, black, vignette_mask)
    return img


def render_short_video(
    spec: EditSpec,
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict:
    """Render an edited MP4 video from photos and/or videos using streaming encoding."""
    if not spec.media_paths and not spec.clip_specs:
        raise ValueError("請至少提供 1 個照片或影片素材。")

    if progress_cb:
        progress_cb(0.05, "正在分析素材尺寸、方向與音訊…")

    fps = max(15, min(60, int(spec.fps)))
    if spec.clip_specs:
        infos = [probe_media(cs.path) for cs in spec.clip_specs]
        segments, total_frames = _build_custom_timeline(infos, spec.clip_specs, spec.transition, fps)
        for seg, cs in zip(segments, spec.clip_specs):
            seg.meta["effect"] = (cs.effect or spec.effect or "none").strip()
        duration = total_frames / fps
    else:
        infos = [probe_media(p) for p in spec.media_paths]
        duration = max(2.0, min(60.0, float(spec.duration)))
        total_frames = int(round(duration * fps))
        trans_frames = min(int(round(0.28 * fps)), 10)
        segments = _build_timeline(infos, spec, total_frames, trans_frames)
        for seg in segments:
            seg.meta.setdefault("trans_type", spec.transition)
            seg.meta.setdefault("fps", fps)
            seg.meta.setdefault("original_volume", 1.0)
            seg.meta.setdefault("caption", "")
            seg.meta.setdefault("effect", spec.effect or "none")

    target_w, target_h = _resolve_canvas_size(infos, spec.aspect_ratio)
    target_w -= target_w % 2
    target_h -= target_h % 2

    if progress_cb:
        progress_cb(0.12, "正在抽取並混音音訊軌道（含背景音樂）…")

    pcm_bytes = _extract_audio_pcm(
        segments,
        total_frames / fps,
        spec.audio_mode,
        bgm_path=spec.bgm_path,
        bgm_volume=spec.bgm_volume,
        original_volume=spec.original_volume,
    )

    title = spec.title_text.strip()
    title_end = min(total_frames, int(round(min(duration * 0.55, 2.6) * fps))) if title else 0
    fade_frames = max(1, int(round(0.35 * fps)))

    spec.output_path.parent.mkdir(parents=True, exist_ok=True)
    frame_idx = 0
    last_encoded_img: Image.Image | None = None

    with av.open(
        str(spec.output_path),
        mode="w",
        format="mp4",
        options={"movflags": "faststart"},
    ) as out:
        vstream = out.add_stream("libx264", rate=fps)
        vstream.width = target_w
        vstream.height = target_h
        vstream.pix_fmt = "yuv420p"
        vstream.options = {"crf": "22", "preset": "veryfast"}

        astream = out.add_stream("aac", rate=SAMPLE_RATE)
        astream.layout = "stereo"

        def emit_frame(img: Image.Image, caption: str = "") -> None:
            nonlocal frame_idx, last_encoded_img
            if frame_idx >= total_frames:
                return
            out_img = img
            if title and frame_idx < title_end:
                if frame_idx < fade_frames:
                    alpha = (frame_idx + 1) / fade_frames
                elif frame_idx > title_end - fade_frames:
                    alpha = (title_end - frame_idx) / fade_frames
                else:
                    alpha = 1.0
                out_img = _draw_title_overlay(out_img, title, alpha)
            elif caption:
                out_img = _draw_title_overlay(out_img, caption, 0.92)

            last_encoded_img = out_img
            vf = av.VideoFrame.from_image(out_img)
            vf.pts = frame_idx
            for pkt in vstream.encode(vf):
                out.mux(pkt)
            frame_idx += 1
            if progress_cb and frame_idx % 10 == 0:
                pct = 0.16 + 0.74 * (frame_idx / max(1, total_frames))
                progress_cb(pct, f"正在編碼影格 {frame_idx}/{total_frames}…")

        prev_tail: list[Image.Image] = []
        prev_trans_type: str = spec.transition
        for si, seg in enumerate(segments):
            if progress_cb:
                pct = 0.16 + 0.74 * (frame_idx / max(1, total_frames))
                progress_cb(pct, f"正在處理並編碼第 {si + 1}/{len(segments)} 段：{seg.info.path.name}")

            tail_needed = int(seg.meta.get("trans_out", 0)) if si < len(segments) - 1 else 0
            seg_caption = str(seg.meta.get("caption", "") or "")
            seg_effect = str(seg.meta.get("effect", "none") or "none")
            new_tail: list[Image.Image] = []
            overlap_total = len(prev_tail)
            blend_idx = 0
            seg_total = seg.frames_count

            for fi, raw_img in enumerate(_iter_segment_frames(seg, target_w, target_h, fps, spec.style)):
                img = _apply_effect(raw_img, seg_effect)
                if blend_idx < overlap_total:
                    blended = _blend_frames(
                        prev_tail[blend_idx],
                        img,
                        (blend_idx + 1) / (overlap_total + 1),
                        prev_trans_type,
                    )
                    emit_frame(blended, seg_caption if blend_idx >= overlap_total // 2 else "")
                    blend_idx += 1
                    continue

                if tail_needed > 0 and fi >= seg_total - tail_needed:
                    new_tail.append(img)
                else:
                    emit_frame(img, seg_caption)

            while blend_idx < overlap_total:
                emit_frame(prev_tail[blend_idx])
                blend_idx += 1
            prev_tail = new_tail
            prev_trans_type = str(seg.meta.get("trans_type", spec.transition))

        for img in prev_tail:
            emit_frame(img)
        if last_encoded_img is None:
            last_encoded_img = Image.new("RGB", (target_w, target_h), (20, 20, 20))
        while frame_idx < total_frames:
            emit_frame(last_encoded_img)

        for pkt in vstream.encode():
            out.mux(pkt)

        # Mux audio in 1024-sample AAC frames
        chunk_samples = 1024
        bytes_per_sample_frame = CHANNELS * 2
        pts = 0
        offset = 0
        while offset < len(pcm_bytes):
            end = min(len(pcm_bytes), offset + chunk_samples * bytes_per_sample_frame)
            chunk = pcm_bytes[offset:end]
            n_samp = len(chunk) // bytes_per_sample_frame
            if n_samp <= 0:
                break
            af = av.AudioFrame(format="s16", layout="stereo", samples=n_samp)
            af.sample_rate = SAMPLE_RATE
            af.pts = pts
            af.planes[0].update(chunk)
            for pkt in astream.encode(af):
                out.mux(pkt)
            pts += n_samp
            offset = end

        for pkt in astream.encode():
            out.mux(pkt)

    if progress_cb:
        progress_cb(0.95, "影片輸出完成，正在檢查檔案…")

    size_bytes = spec.output_path.stat().st_size
    segment_plan = [
        {
            "file": s.info.path.name,
            "kind": s.info.kind,
            "frames": s.frames_count,
            "visible_sec": round(s.meta.get("visible_frames", s.frames_count) / fps, 2),
            "start_sec": round(s.start_sec, 2),
            "transition_after": s.meta.get("trans_type", spec.transition),
        }
        for s in segments
    ]

    return {
        "output_path": str(spec.output_path),
        "filename": spec.output_path.name,
        "duration_sec": round(total_frames / fps, 2),
        "width": target_w,
        "height": target_h,
        "fps": fps,
        "frames": total_frames,
        "size_bytes": size_bytes,
        "segment_plan": segment_plan,
    }
