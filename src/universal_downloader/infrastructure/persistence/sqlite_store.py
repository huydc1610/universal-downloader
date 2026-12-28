import json
import sqlite3
import threading
from pathlib import Path

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.common import (
    CollisionPolicy,
    ContentKind,
    JobState,
    LivestreamStatus,
    OutputKind,
    SubtitleFormat,
    SubtitleMode,
    ThumbnailMode,
)
from universal_downloader.core.models.download import (
    AppSettings,
    DownloadHistoryEntry,
    DownloadJob,
    Preset,
    SelectionConfig,
)
from universal_downloader.core.models.options import FormatOption, SubtitleOption
from universal_downloader.core.models.probe import DownloadableItem


def _selection_to_dict(config: SelectionConfig) -> dict[str, object]:
    return {
        "output_kind": str(config.output_kind),
        "format_name": config.format_name,
        "quality": config.quality,
        "codec_preference": config.codec_preference,
        "fps_preference": config.fps_preference,
        "audio_mode": config.audio_mode,
        "thumbnail_mode": str(config.thumbnail_mode),
        "crop_square_thumbnail": config.crop_square_thumbnail,
        "write_metadata": config.write_metadata,
        "subtitle_mode": str(config.subtitle_mode),
        "subtitle_format": str(config.subtitle_format),
        "subtitle_languages": list(config.subtitle_languages),
        "destination_dir": config.destination_dir,
        "filename_template": config.filename_template,
        "collision_policy": str(config.collision_policy),
        "provider_options": dict(config.provider_options),
    }


def _selection_from_dict(data: dict[str, object]) -> SelectionConfig:
    return SelectionConfig(
        output_kind=OutputKind(str(data["output_kind"])),
        format_name=str(data["format_name"]),
        quality=str(data.get("quality", "best")),
        codec_preference=str(data.get("codec_preference", "best")),
        fps_preference=str(data.get("fps_preference", "best")),
        audio_mode=str(data.get("audio_mode", "included")),
        thumbnail_mode=ThumbnailMode(str(data.get("thumbnail_mode", "embed"))),
        crop_square_thumbnail=bool(data.get("crop_square_thumbnail", False)),
        write_metadata=bool(data.get("write_metadata", True)),
        subtitle_mode=SubtitleMode(str(data.get("subtitle_mode", "none"))),
        subtitle_format=SubtitleFormat(str(data.get("subtitle_format", "srt"))),
        subtitle_languages=tuple(str(x) for x in data.get("subtitle_languages", [])),
        destination_dir=str(data.get("destination_dir", ".")),
        filename_template=(
            str(data["filename_template"])
            if data.get("filename_template") is not None
            else None
        ),
        collision_policy=CollisionPolicy(str(data.get("collision_policy", "rename"))),
        provider_options=dict(data.get("provider_options", {})),
    )


def _item_to_dict(item: DownloadableItem) -> dict[str, object]:
    return {
        "item_id": item.item_id,
        "source_url": item.source_url,
        "normalized_source_id": item.normalized_source_id,
        "content_kind": str(item.content_kind),
        "title": item.title,
        "artist_or_uploader": item.artist_or_uploader,
        "album": item.album,
        "release_year": item.release_year,
        "track_number": item.track_number,
        "playlist_index": item.playlist_index,
        "playlist_title": item.playlist_title,
        "duration_seconds": item.duration_seconds,
        "thumbnail_url": item.thumbnail_url,
        "preview_thumbnail_url": item.preview_thumbnail_url,
        "livestream_status": str(item.livestream_status),
        "available": item.available,
        "unavailable_reason": item.unavailable_reason,
        "formats": [
            {
                "format_id": f.format_id,
                "output_kind": str(f.output_kind),
                "container": f.container,
                "video_codec": f.video_codec,
                "audio_codec": f.audio_codec,
                "resolution": f.resolution,
                "bitrate_kbps": f.bitrate_kbps,
                "fps": f.fps,
                "language": f.language,
                "estimated_size_bytes": f.estimated_size_bytes,
                "is_approximate_size": f.is_approximate_size,
                "is_lossy_source": f.is_lossy_source,
            }
            for f in item.formats
        ],
        "subtitles": [
            {
                "language": s.language,
                "is_automatic": s.is_automatic,
                "formats": [str(sf) for sf in s.formats],
            }
            for s in item.subtitles
        ],
        "extensions": dict(item.extensions),
    }


def _item_from_dict(data: dict[str, object]) -> DownloadableItem:
    formats = tuple(
        FormatOption(
            format_id=str(f["format_id"]),
            output_kind=OutputKind(str(f["output_kind"])),
            container=str(f["container"]),
            video_codec=f.get("video_codec"),
            audio_codec=f.get("audio_codec"),
            resolution=f.get("resolution"),
            bitrate_kbps=f.get("bitrate_kbps"),
            fps=f.get("fps"),
            language=f.get("language"),
            estimated_size_bytes=f.get("estimated_size_bytes"),
            is_approximate_size=bool(f.get("is_approximate_size", False)),
            is_lossy_source=bool(f.get("is_lossy_source", True)),
        )
        for f in data.get("formats", [])
    )
    subtitles = tuple(
        SubtitleOption(
            language=str(s["language"]),
            is_automatic=bool(s.get("is_automatic", False)),
            formats=tuple(SubtitleFormat(str(sf)) for sf in s.get("formats", [])),
        )
        for s in data.get("subtitles", [])
    )
    return DownloadableItem(
        item_id=str(data["item_id"]),
        source_url=str(data["source_url"]),
        normalized_source_id=str(data["normalized_source_id"]),
        content_kind=ContentKind(str(data["content_kind"])),
        title=str(data.get("title", "Untitled")),
        artist_or_uploader=data.get("artist_or_uploader"),
        album=data.get("album"),
        release_year=data.get("release_year"),
        track_number=data.get("track_number"),
        playlist_index=data.get("playlist_index"),
        playlist_title=data.get("playlist_title"),
        duration_seconds=data.get("duration_seconds"),
        thumbnail_url=data.get("thumbnail_url"),
        preview_thumbnail_url=data.get("preview_thumbnail_url"),
        livestream_status=LivestreamStatus(str(data.get("livestream_status", "not_live"))),
        available=bool(data.get("available", True)),
        unavailable_reason=data.get("unavailable_reason"),
        formats=formats,
        subtitles=subtitles,
        extensions=dict(data.get("extensions", {})),
    )


class SqliteDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    batch_id TEXT,
                    provider_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    current_activity_step TEXT,
                    temp_path TEXT,
                    final_path TEXT NOT NULL,
                    bytes_downloaded INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    warnings_json TEXT NOT NULL,
                    error_code TEXT,
                    error_message TEXT,
                    item_json TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_batch ON jobs(batch_id);
                CREATE TABLE IF NOT EXISTS history (
                    entry_id TEXT PRIMARY KEY,
                    normalized_source_id TEXT NOT NULL,
                    output_kind TEXT NOT NULL,
                    format_name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    final_path TEXT NOT NULL,
                    file_size_bytes INTEGER,
                    completed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_history_dup
                    ON history(normalized_source_id, output_kind, format_name);
                CREATE TABLE IF NOT EXISTS presets (
                    preset_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    is_builtin INTEGER NOT NULL,
                    is_automatic INTEGER NOT NULL,
                    required_capabilities_json TEXT NOT NULL,
                    config_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class SqliteJobRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    def save(self, job: DownloadJob) -> None:
        with self._db._lock:
            self._db._conn.execute(
                """
                INSERT INTO jobs (
                    job_id, batch_id, provider_id, state, current_activity_step,
                    temp_path, final_path, bytes_downloaded, total_bytes, attempts,
                    warnings_json, error_code, error_message, item_json, config_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    batch_id = excluded.batch_id,
                    provider_id = excluded.provider_id,
                    state = excluded.state,
                    current_activity_step = excluded.current_activity_step,
                    temp_path = excluded.temp_path,
                    final_path = excluded.final_path,
                    bytes_downloaded = excluded.bytes_downloaded,
                    total_bytes = excluded.total_bytes,
                    attempts = excluded.attempts,
                    warnings_json = excluded.warnings_json,
                    error_code = excluded.error_code,
                    error_message = excluded.error_message,
                    item_json = excluded.item_json,
                    config_json = excluded.config_json,
                    updated_at = excluded.updated_at
                """,
                (
                    job.job_id,
                    job.batch_id,
                    job.provider_id,
                    str(job.state),
                    job.current_activity_step,
                    job.temp_path,
                    job.final_path,
                    job.bytes_downloaded,
                    job.total_bytes,
                    job.attempts,
                    json.dumps(list(job.warnings)),
                    job.error_code,
                    job.error_message,
                    json.dumps(_item_to_dict(job.item)),
                    json.dumps(_selection_to_dict(job.config)),
                    job.created_at,
                    job.updated_at,
                ),
            )
            self._db._conn.commit()

    def _row_to_job(self, row: sqlite3.Row) -> DownloadJob:
        total_bytes = row["total_bytes"]
        bytes_downloaded = int(row["bytes_downloaded"])
        progress = 100.0 if row["state"] == str(JobState.COMPLETED) else 0.0
        if total_bytes and total_bytes > 0 and row["state"] != str(JobState.COMPLETED):
            progress = min(100.0, (bytes_downloaded / total_bytes) * 100.0)
        return DownloadJob(
            job_id=str(row["job_id"]),
            batch_id=row["batch_id"],
            provider_id=str(row["provider_id"]),
            item=_item_from_dict(json.loads(str(row["item_json"]))),
            config=_selection_from_dict(json.loads(str(row["config_json"]))),
            final_path=str(row["final_path"]),
            state=JobState(str(row["state"])),
            current_activity_step=row["current_activity_step"],
            progress_percent=progress,
            bytes_downloaded=bytes_downloaded,
            total_bytes=total_bytes,
            temp_path=row["temp_path"],
            attempts=int(row["attempts"]),
            warnings=list(json.loads(str(row["warnings_json"]))),
            error_code=row["error_code"],
            error_message=row["error_message"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def get(self, job_id: str) -> DownloadJob | None:
        with self._db._lock:
            row = self._db._conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return self._row_to_job(row) if row else None

    def list_all(self) -> list[DownloadJob]:
        with self._db._lock:
            rows = self._db._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def list_by_batch(self, batch_id: str) -> list[DownloadJob]:
        with self._db._lock:
            rows = self._db._conn.execute(
                "SELECT * FROM jobs WHERE batch_id = ? ORDER BY created_at ASC",
                (batch_id,),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def delete(self, job_id: str) -> None:
        with self._db._lock:
            self._db._conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
            self._db._conn.commit()


class SqliteHistoryRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    def add(self, entry: DownloadHistoryEntry) -> None:
        with self._db._lock:
            self._db._conn.execute(
                """
                INSERT OR REPLACE INTO history (
                    entry_id, normalized_source_id, output_kind, format_name,
                    title, final_path, file_size_bytes, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.entry_id,
                    entry.normalized_source_id,
                    str(entry.output_kind),
                    entry.format_name.lower(),
                    entry.title,
                    entry.final_path,
                    entry.file_size_bytes,
                    entry.completed_at,
                ),
            )
            self._db._conn.commit()

    def _row_to_entry(self, row: sqlite3.Row) -> DownloadHistoryEntry:
        return DownloadHistoryEntry(
            entry_id=str(row["entry_id"]),
            normalized_source_id=str(row["normalized_source_id"]),
            output_kind=OutputKind(str(row["output_kind"])),
            format_name=str(row["format_name"]),
            title=str(row["title"]),
            final_path=str(row["final_path"]),
            file_size_bytes=row["file_size_bytes"],
            completed_at=str(row["completed_at"]),
        )

    def find_duplicate(
        self,
        normalized_source_id: str,
        output_kind: OutputKind,
        format_name: str,
    ) -> DownloadHistoryEntry | None:
        with self._db._lock:
            row = self._db._conn.execute(
                """
                SELECT * FROM history
                WHERE normalized_source_id = ?
                  AND output_kind = ?
                  AND format_name = ?
                ORDER BY completed_at DESC
                LIMIT 1
                """,
                (normalized_source_id, str(output_kind), format_name.strip().lower()),
            ).fetchone()
        return self._row_to_entry(row) if row else None

    def list_all(self, query: str | None = None) -> list[DownloadHistoryEntry]:
        with self._db._lock:
            if query:
                like = f"%{query.strip()}%"
                rows = self._db._conn.execute(
                    """
                    SELECT * FROM history
                    WHERE title LIKE ? OR final_path LIKE ?
                    ORDER BY completed_at DESC
                    """,
                    (like, like),
                ).fetchall()
            else:
                rows = self._db._conn.execute(
                    "SELECT * FROM history ORDER BY completed_at DESC"
                ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def clear(self) -> None:
        with self._db._lock:
            self._db._conn.execute("DELETE FROM history")
            self._db._conn.commit()


class SqlitePresetRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    def _row_to_preset(self, row: sqlite3.Row) -> Preset:
        caps = frozenset(
            Capability(str(c))
            for c in json.loads(str(row["required_capabilities_json"]))
        )
        return Preset(
            preset_id=str(row["preset_id"]),
            name=str(row["name"]),
            is_builtin=bool(row["is_builtin"]),
            is_automatic=bool(row["is_automatic"]),
            required_capabilities=caps,
            config=_selection_from_dict(json.loads(str(row["config_json"]))),
        )

    def list_all(self) -> list[Preset]:
        with self._db._lock:
            rows = self._db._conn.execute(
                "SELECT * FROM presets ORDER BY is_builtin DESC, name ASC"
            ).fetchall()
        return [self._row_to_preset(row) for row in rows]

    def get(self, preset_id: str) -> Preset | None:
        with self._db._lock:
            row = self._db._conn.execute(
                "SELECT * FROM presets WHERE preset_id = ?", (preset_id,)
            ).fetchone()
        return self._row_to_preset(row) if row else None

    def save(self, preset: Preset) -> None:
        with self._db._lock:
            self._db._conn.execute(
                """
                INSERT INTO presets (
                    preset_id, name, is_builtin, is_automatic,
                    required_capabilities_json, config_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(preset_id) DO UPDATE SET
                    name = excluded.name,
                    is_builtin = excluded.is_builtin,
                    is_automatic = excluded.is_automatic,
                    required_capabilities_json = excluded.required_capabilities_json,
                    config_json = excluded.config_json
                """,
                (
                    preset.preset_id,
                    preset.name,
                    int(preset.is_builtin),
                    int(preset.is_automatic),
                    json.dumps(sorted(str(c) for c in preset.required_capabilities)),
                    json.dumps(_selection_to_dict(preset.config)),
                ),
            )
            self._db._conn.commit()

    def delete(self, preset_id: str) -> None:
        with self._db._lock:
            self._db._conn.execute(
                "DELETE FROM presets WHERE preset_id = ? AND is_builtin = 0",
                (preset_id,),
            )
            self._db._conn.commit()


class SqliteSettingsRepository:
    def __init__(self, db: SqliteDatabase, default_download_dir: str) -> None:
        self._db = db
        self._default_download_dir = default_download_dir

    def load(self) -> AppSettings:
        with self._db._lock:
            row = self._db._conn.execute(
                "SELECT value_json FROM settings WHERE key = 'app_settings'"
            ).fetchone()
        if row is None:
            return AppSettings(default_download_dir=self._default_download_dir)
        data = json.loads(str(row["value_json"]))
        last_configs = {
            ContentKind(k): _selection_from_dict(v)
            for k, v in data.get("last_config_by_kind", {}).items()
        }
        return AppSettings(
            default_download_dir=str(
                data.get("default_download_dir", self._default_download_dir)
            ),
            max_concurrency=int(data.get("max_concurrency", 2)),
            max_retries=int(data.get("max_retries", 2)),
            collision_policy=CollisionPolicy(str(data.get("collision_policy", "rename"))),
            auto_download_enabled=bool(data.get("auto_download_enabled", False)),
            last_config_by_kind=last_configs,
            active_cookie_profile_id=data.get("active_cookie_profile_id"),
            cookie_file_path=data.get("cookie_file_path"),
            disabled_providers=tuple(str(p) for p in data.get("disabled_providers", [])),
            provider_priorities={
                str(k): int(v) for k, v in data.get("provider_priorities", {}).items()
            },
        )

    def save(self, settings: AppSettings) -> None:
        payload = {
            "default_download_dir": settings.default_download_dir,
            "max_concurrency": settings.max_concurrency,
            "max_retries": settings.max_retries,
            "collision_policy": str(settings.collision_policy),
            "auto_download_enabled": settings.auto_download_enabled,
            "last_config_by_kind": {
                str(k): _selection_to_dict(v)
                for k, v in settings.last_config_by_kind.items()
            },
            "active_cookie_profile_id": settings.active_cookie_profile_id,
            "cookie_file_path": settings.cookie_file_path,
            "disabled_providers": list(settings.disabled_providers),
            "provider_priorities": dict(settings.provider_priorities),
        }
        with self._db._lock:
            self._db._conn.execute(
                """
                INSERT INTO settings (key, value_json) VALUES ('app_settings', ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (json.dumps(payload),),
            )
            self._db._conn.commit()
