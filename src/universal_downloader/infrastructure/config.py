import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ToolStatus:
    name: str
    available: bool
    path: str | None = None
    version: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class EnvironmentStatus:
    app_data_dir: Path
    database_path: Path
    default_download_dir: Path
    ffmpeg: ToolStatus
    ffprobe: ToolStatus


def get_app_data_dir(override_dir: Path | None = None) -> Path:
    if override_dir is not None:
        return override_dir.expanduser().resolve()
    env_dir = os.environ.get("UNIVERSAL_DOWNLOADER_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return (Path(local_app_data) / "UniversalDownloader").resolve()
    return (Path.home() / ".local" / "share" / "universal-downloader").resolve()


def get_default_download_dir() -> Path:
    env_dir = os.environ.get("UNIVERSAL_DOWNLOADER_DOWNLOAD_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / "Downloads" / "UniversalDownloader").resolve()


def detect_tool(tool_name: str) -> ToolStatus:
    executable = shutil.which(tool_name)
    if not executable:
        return ToolStatus(
            name=tool_name,
            available=False,
            error=f"'{tool_name}' executable was not found on PATH.",
        )
    try:
        completed = subprocess.run(
            [executable, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        first_line = (completed.stdout or completed.stderr or "").splitlines()
        version_line = first_line[0].strip() if first_line else None
        if completed.returncode != 0:
            return ToolStatus(
                name=tool_name,
                available=False,
                path=executable,
                error=f"'{tool_name}' returned exit code {completed.returncode}.",
            )
        return ToolStatus(
            name=tool_name,
            available=True,
            path=executable,
            version=version_line,
        )
    except OSError as exc:
        return ToolStatus(
            name=tool_name,
            available=False,
            path=executable,
            error=str(exc),
        )
    except subprocess.TimeoutExpired:
        return ToolStatus(
            name=tool_name,
            available=False,
            path=executable,
            error=f"'{tool_name} -version' timed out.",
        )


def detect_environment(data_dir_override: Path | None = None) -> EnvironmentStatus:
    app_data = get_app_data_dir(data_dir_override)
    app_data.mkdir(parents=True, exist_ok=True)
    return EnvironmentStatus(
        app_data_dir=app_data,
        database_path=app_data / "state.db",
        default_download_dir=get_default_download_dir(),
        ffmpeg=detect_tool("ffmpeg"),
        ffprobe=detect_tool("ffprobe"),
    )
