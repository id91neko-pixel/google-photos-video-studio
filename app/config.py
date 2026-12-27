"""Configuration loader (stdlib only, no python-dotenv required)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT_DIR / ".env")


@dataclass
class Settings:
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = int(os.getenv("PORT", "8080"))
    base_url: str = os.getenv("BASE_URL", "http://localhost:8080").rstrip("/")

    # Google OAuth 2.0 (for Google Photos Picker API + Cloud Drive REST upload)
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
    google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    google_redirect_uri: str = os.getenv(
        "GOOGLE_REDIRECT_URI",
        f"{os.getenv('BASE_URL', 'http://localhost:8080').rstrip('/')}/api/auth/google/callback",
    )

    # Optional external Google Photos MCP server (e.g. savethepolarbears/google-photos-mcp)
    external_gphotos_mcp_url: str = os.getenv("EXTERNAL_GPHOTOS_MCP_URL", "").rstrip("/")
    external_gphotos_mcp_token: str = os.getenv("EXTERNAL_GPHOTOS_MCP_TOKEN", "")

    # Google Drive output folder
    gdrive_output_folder_id: str = os.getenv(
        "GDRIVE_OUTPUT_FOLDER_ID", "12PJ1ntGZ9ha0JchgG8TrUsZ7dygSMIsM"
    )
    gdrive_output_folder_name: str = os.getenv(
        "GDRIVE_OUTPUT_FOLDER_NAME", "google 相簿影片生成器"
    )

    # Workspace directories
    data_dir: Path = Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data")))

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbnails"

    @property
    def outputs_dir(self) -> Path:
        return self.data_dir / "outputs"

    @property
    def music_dir(self) -> Path:
        return self.data_dir / "music"

    @property
    def token_file(self) -> Path:
        return self.data_dir / "google_tokens.json"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self.music_dir.mkdir(parents=True, exist_ok=True)

    @property
    def oauth_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)


settings = Settings()
settings.ensure_dirs()
