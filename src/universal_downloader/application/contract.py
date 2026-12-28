import subprocess
import sys
import threading
from dataclasses import asdict
from pathlib import Path

from universal_downloader.application.history_service import HistoryService
from universal_downloader.application.planning_service import PlanningService
from universal_downloader.application.preset_service import PresetService
from universal_downloader.application.probe_service import ProbeService
from universal_downloader.application.queue_service import QueueService
from universal_downloader.core.errors import AppError, UnsupportedApiVersionError
from universal_downloader.core.models.common import (
    CollisionPolicy,
    DuplicateAction,
    JobState,
    OutputKind,
    SubtitleFormat,
    SubtitleMode,
    ThumbnailMode,
)
from universal_downloader.core.models.download import (
    DownloadJob,
    DownloadPlan,
    SelectionConfig,
)
from universal_downloader.core.models.probe import ProbeResult
from universal_downloader.core.ports.environment import CredentialPort, EnvironmentPort
from universal_downloader.core.ports.persistence import SettingsRepository
from universal_downloader.core.registry import ComponentRegistry

API_VERSION = "1.0"


def _serialize_probe(result: ProbeResult) -> dict[str, object]:
    return {
        "provider_id": result.provider_id,
        "source_url": result.source_url,
        "normalized_url": result.normalized_url,
        "platform": result.platform,
        "content_kind": str(result.content_kind),
        "title": result.title,
        "uncertain": result.uncertain,
        "has_video_and_playlist_ambiguity": result.has_video_and_playlist_ambiguity,
        "login_required": result.login_required,
        "restriction_reason": result.restriction_reason,
        "estimated_total_bytes": result.estimated_total_bytes,
        "is_approximate_size": result.is_approximate_size,
        "is_partial_preview": bool(result.extensions.get("is_partial_preview", False)),
        "total_item_count": int(result.extensions.get("total_playlist_count") or len(result.items)),
        "highlighted_item_index": result.extensions.get("highlighted_item_index"),
        "timings": result.extensions.get("timings", {}),
        "capabilities": sorted(str(c) for c in result.capabilities),
        "warnings": list(result.warnings),
        "option_definitions": [
            {
                "key": o.key,
                "label": o.label,
                "value_type": o.value_type,
                "choices": list(o.choices),
                "default_value": o.default_value,
                "required_capability": str(o.required_capability)
                if o.required_capability
                else None,
                "visibility_rule": o.visibility_rule,
                "advanced": o.advanced,
            }
            for o in result.option_definitions
        ],
        "items": [
            {
                "item_id": i.item_id,
                "source_url": i.source_url,
                "normalized_source_id": i.normalized_source_id,
                "content_kind": str(i.content_kind),
                "title": i.title,
                "artist_or_uploader": i.artist_or_uploader,
                "album": i.album,
                "playlist_index": i.playlist_index,
                "duration_seconds": i.duration_seconds,
                "thumbnail_url": i.thumbnail_url,
                "preview_thumbnail_url": i.preview_thumbnail_url,
                "available": i.available,
                "unavailable_reason": i.unavailable_reason,
                "livestream_status": str(i.livestream_status),
                "width": i.extensions.get("width"),
                "height": i.extensions.get("height"),
                "original_ext": i.extensions.get("original_ext"),
                "mime_type": i.extensions.get("mime_type"),
                "media_type": i.extensions.get("media_type"),
                "preview_media_url": i.extensions.get("preview_media_url"),
                "alt_text": i.extensions.get("alt_text"),
                "author_handle": i.extensions.get("author_handle"),
                "post_date": i.extensions.get("post_date"),
                "formats": [asdict(f) for f in i.formats],
            }
            for i in result.items
        ],
    }


def _serialize_job(job: DownloadJob) -> dict[str, object]:
    return {
        "job_id": job.job_id,
        "batch_id": job.batch_id,
        "provider_id": job.provider_id,
        "item_id": job.item.item_id,
        "title": job.item.title,
        "state": str(job.state),
        "current_activity_step": job.current_activity_step,
        "progress_percent": job.progress_percent,
        "bytes_downloaded": job.bytes_downloaded,
        "total_bytes": job.total_bytes,
        "speed_bytes_per_sec": job.speed_bytes_per_sec,
        "eta_seconds": job.eta_seconds,
        "final_path": job.final_path,
        "attempts": job.attempts,
        "warnings": list(job.warnings),
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


def _parse_selection(raw: dict[str, object], default_dir: str) -> SelectionConfig:
    return SelectionConfig(
        output_kind=OutputKind(str(raw.get("output_kind", "audio"))),
        format_name=str(raw.get("format_name", "mp3")),
        quality=str(raw.get("quality", "320k")),
        codec_preference=str(raw.get("codec_preference", "best")),
        fps_preference=str(raw.get("fps_preference", "best")),
        audio_mode=str(raw.get("audio_mode", "included")),
        thumbnail_mode=ThumbnailMode(str(raw.get("thumbnail_mode", "embed"))),
        crop_square_thumbnail=bool(raw.get("crop_square_thumbnail", False)),
        write_metadata=bool(raw.get("write_metadata", True)),
        subtitle_mode=SubtitleMode(str(raw.get("subtitle_mode", "none"))),
        subtitle_format=SubtitleFormat(str(raw.get("subtitle_format", "srt"))),
        subtitle_languages=tuple(str(x) for x in raw.get("subtitle_languages", [])),
        destination_dir=str(raw.get("destination_dir") or default_dir),
        filename_template=raw.get("filename_template"),
        collision_policy=CollisionPolicy(str(raw.get("collision_policy", "rename"))),
        provider_options=dict(raw.get("provider_options", {})),
    )


class LocalCoreApiDispatcher:
    def __init__(
        self,
        registry: ComponentRegistry,
        environment: EnvironmentPort,
        settings_repo: SettingsRepository,
        credentials: CredentialPort,
        probe_service: ProbeService,
        planning_service: PlanningService,
        queue_service: QueueService,
        preset_service: PresetService,
        history_service: HistoryService,
    ) -> None:
        self._registry = registry
        self._environment = environment
        self._settings_repo = settings_repo
        self._credentials = credentials
        self._probe = probe_service
        self._planning = planning_service
        self._queue = queue_service
        self._presets = preset_service
        self._history = history_service
        self._probe_cache: dict[str, ProbeResult] = {}
        self._plan_cache: dict[str, DownloadPlan] = {}

    def handle_request(self, request: dict[str, object]) -> dict[str, object]:
        req_id = request.get("id")
        api_version = str(request.get("api_version") or "")
        try:
            if api_version != API_VERSION:
                raise UnsupportedApiVersionError(api_version)
            method = str(request.get("method") or "")
            params = request.get("params") or {}
            if not isinstance(params, dict):
                raise AppError("ERR_INVALID_PARAMS", "Request params must be an object.")
            result = self._dispatch(method, params)
            return {"api_version": API_VERSION, "id": req_id, "result": result}
        except AppError as exc:
            err = exc.to_dict()
            err["message"] = self._credentials.redact_secrets(str(err["message"]))
            if isinstance(err.get("details"), dict):
                err["details"] = self._credentials.redact_mapping(err["details"])
            return {"api_version": API_VERSION, "id": req_id, "error": err}
        except (OSError, RuntimeError, ValueError, TypeError, LookupError, ArithmeticError) as exc:
            return {
                "api_version": API_VERSION,
                "id": req_id,
                "error": {
                    "code": "ERR_INTERNAL",
                    "message": self._credentials.redact_secrets(str(exc)),
                    "retryable": False,
                    "details": {},
                },
            }

    def _dispatch(self, method: str, params: dict[str, object]) -> object:
        if method == "status":
            settings = self._settings_repo.load()
            summary = self._environment.status_summary()
            summary["api_version"] = API_VERSION
            summary["max_concurrency"] = settings.max_concurrency
            summary["providers"] = [
                {
                    "provider_id": p.manifest.provider_id,
                    "display_name": p.manifest.display_name,
                    "priority": p.manifest.priority,
                    "capabilities": sorted(str(c) for c in p.manifest.capabilities),
                }
                for p in self._registry.list_providers(include_disabled=True)
            ]
            summary["transports"] = [
                t.manifest.transport_id for t in self._registry.list_transports()
            ]
            summary["processors"] = [
                p.manifest.processor_id for p in self._registry.list_processors()
            ]
            return summary

        if method == "probe":
            url = str(params.get("url") or "")
            cred_id = params.get("credential_profile_id")
            include_entries = bool(params.get("include_entries", True))
            fast_preview = bool(params.get("fast_preview", False))
            playlist_start = int(params.get("playlist_start", 1))
            playlist_end_raw = params.get("playlist_end")
            playlist_end = int(playlist_end_raw) if playlist_end_raw is not None else None
            res = self._probe.probe(
                url,
                credential_profile_id=str(cred_id) if cred_id else None,
                include_entries=include_entries,
                fast_preview=fast_preview,
                playlist_start=playlist_start,
                playlist_end=playlist_end,
            )
            self._probe_cache[res.normalized_url] = res
            return _serialize_probe(res)

        if method == "plan":
            url = str(params.get("url") or "")
            probe_res = self._probe_cache.get(url)
            if probe_res is None or bool(probe_res.extensions.get("is_partial_preview", False)):
                probe_res = self._probe.get_cached_probe(url, require_full=True)
            if probe_res is None:
                probe_res = self._probe.probe(url, fast_preview=False)
                self._probe_cache[probe_res.normalized_url] = probe_res
            settings = self._settings_repo.load()
            raw_sel = params.get("selection_config") or {}
            config = _parse_selection(
                raw_sel if isinstance(raw_sel, dict) else {},
                settings.default_download_dir,
            )
            selection_expr = str(params.get("selection_expr", "all"))
            dup_raw = params.get("duplicate_decisions") or {}
            dup_decisions = (
                {str(k): DuplicateAction(str(v)) for k, v in dup_raw.items()}
                if isinstance(dup_raw, dict)
                else {}
            )
            confirmed = bool(params.get("confirmed", False))
            plan = self._planning.build_plan(
                probe_res,
                config,
                selection_expr=selection_expr,
                duplicate_decisions=dup_decisions,
                confirmed=confirmed,
            )
            self._plan_cache[plan.plan_id] = plan
            return {
                "plan_id": plan.plan_id,
                "item_count": len(plan.selected_items),
                "destination_dir": plan.destination_dir,
                "estimated_total_bytes": plan.estimated_total_bytes,
                "is_approximate_size": plan.is_approximate_size,
                "warnings": list(plan.warnings),
                "confirmed": plan.confirmed,
            }

        if method == "queue.add":
            plan_id = str(params.get("plan_id") or "")
            plan = self._plan_cache.get(plan_id)
            if plan is None:
                raise AppError("ERR_NOT_FOUND", f"Plan '{plan_id}' was not found.")
            confirmed = bool(params.get("confirmed", plan.confirmed))
            confirmed_plan = DownloadPlan(
                plan_id=plan.plan_id,
                probe_provider_id=plan.probe_provider_id,
                selected_items=plan.selected_items,
                config=plan.config,
                duplicate_decisions=plan.duplicate_decisions,
                destination_dir=plan.destination_dir,
                estimated_total_bytes=plan.estimated_total_bytes,
                is_approximate_size=plan.is_approximate_size,
                warnings=plan.warnings,
                confirmed=confirmed,
            )
            jobs = self._queue.enqueue_plan(confirmed_plan)
            if params.get("run_immediately", False):
                jobs = self._queue.process_pending(
                    batch_id=jobs[0].batch_id if jobs else None
                )
            return [_serialize_job(j) for j in jobs]

        if method == "queue.list":
            state_raw = params.get("state")
            batch_id = params.get("batch_id")
            state = JobState(str(state_raw)) if state_raw else None
            jobs = self._queue.list_jobs(
                state=state,
                batch_id=str(batch_id) if batch_id else None,
            )
            return [_serialize_job(j) for j in jobs]

        if method == "queue.pause":
            if params.get("batch_id"):
                return [
                    _serialize_job(j)
                    for j in self._queue.pause_batch(str(params["batch_id"]))
                ]
            job = self._queue.pause_job(str(params.get("job_id") or ""))
            return [_serialize_job(job)] if job else []

        if method == "queue.resume":
            if params.get("batch_id"):
                return [
                    _serialize_job(j)
                    for j in self._queue.resume_batch(str(params["batch_id"]))
                ]
            job = self._queue.resume_job(str(params.get("job_id") or ""))
            return [_serialize_job(job)] if job else []

        if method == "queue.cancel":
            if params.get("batch_id"):
                return [
                    _serialize_job(j)
                    for j in self._queue.cancel_batch(str(params["batch_id"]))
                ]
            job = self._queue.cancel_job(str(params.get("job_id") or ""))
            return [_serialize_job(job)] if job else []

        if method == "queue.delete":
            raw_ids = params.get("job_ids")
            if isinstance(raw_ids, list):
                count = self._queue.delete_jobs([str(x) for x in raw_ids])
                return {"deleted": count > 0, "deleted_count": count}
            deleted = self._queue.delete_job(str(params.get("job_id") or ""))
            return {"deleted": deleted, "deleted_count": 1 if deleted else 0}

        if method == "queue.clear":
            include_failed = bool(params.get("include_failed", True))
            count = self._queue.clear_finished_jobs(include_failed=include_failed)
            return {"deleted_count": count}

        if method == "queue.retry":
            jobs = self._queue.retry_jobs(
                job_id=str(params["job_id"]) if params.get("job_id") else None,
                batch_id=str(params["batch_id"]) if params.get("batch_id") else None,
                failed_only=bool(params.get("failed_only", True)),
            )
            return [_serialize_job(j) for j in jobs]

        if method == "queue.run":
            batch_id = str(params["batch_id"]) if params.get("batch_id") else None
            if params.get("sync", False):
                jobs = self._queue.process_pending(batch_id=batch_id)
                return {"started": True, "jobs": [_serialize_job(j) for j in jobs]}
            worker = threading.Thread(
                target=self._queue.process_pending,
                kwargs={"batch_id": batch_id},
                daemon=True,
            )
            worker.start()
            return {"started": True}

        if method == "presets.list":
            return [
                {
                    "preset_id": p.preset_id,
                    "name": p.name,
                    "is_builtin": p.is_builtin,
                    "is_automatic": p.is_automatic,
                    "required_capabilities": sorted(
                        str(c) for c in p.required_capabilities
                    ),
                    "output_kind": str(p.config.output_kind),
                    "format_name": p.config.format_name,
                    "quality": p.config.quality,
                    "thumbnail_mode": str(p.config.thumbnail_mode),
                    "write_metadata": p.config.write_metadata,
                    "subtitle_mode": str(p.config.subtitle_mode),
                    "destination_dir": p.config.destination_dir,
                }
                for p in self._presets.list_presets()
            ]

        if method == "presets.save":
            settings = self._settings_repo.load()
            raw_cfg = params.get("config") or {}
            cfg = _parse_selection(
                raw_cfg if isinstance(raw_cfg, dict) else {},
                settings.default_download_dir,
            )
            saved = self._presets.save_custom_preset(
                preset_id=str(params.get("preset_id") or ""),
                name=str(params.get("name") or ""),
                config=cfg,
                is_automatic=bool(params.get("is_automatic", False)),
            )
            return {"preset_id": saved.preset_id, "name": saved.name}

        if method == "presets.delete":
            preset_id = str(params.get("preset_id") or "")
            self._presets.delete_custom_preset(preset_id)
            return {"deleted": preset_id}

        if method == "history.list":
            query = params.get("query")
            entries = self._history.list_history(str(query) if query else None)
            return [
                {
                    "entry_id": e.entry_id,
                    "normalized_source_id": e.normalized_source_id,
                    "output_kind": str(e.output_kind),
                    "format_name": e.format_name,
                    "title": e.title,
                    "final_path": e.final_path,
                    "file_size_bytes": e.file_size_bytes,
                    "completed_at": e.completed_at,
                }
                for e in entries
            ]

        if method == "history.clear":
            self._history.clear_history()
            return {"cleared": True}

        if method == "config.get":
            settings = self._settings_repo.load()
            return {
                "default_download_dir": settings.default_download_dir,
                "max_concurrency": settings.max_concurrency,
                "max_retries": settings.max_retries,
                "collision_policy": str(settings.collision_policy),
                "auto_download_enabled": settings.auto_download_enabled,
                "active_cookie_profile_id": settings.active_cookie_profile_id,
                "cookie_file_configured": bool(settings.cookie_file_path),
            }

        if method == "config.set":
            settings = self._settings_repo.load()
            if "max_concurrency" in params and params["max_concurrency"] is not None:
                val = int(params["max_concurrency"])
                if val < 1:
                    raise AppError("ERR_INVALID_PARAMS", "max_concurrency must be >= 1.")
                settings.max_concurrency = val
            if "max_retries" in params and params["max_retries"] is not None:
                val = int(params["max_retries"])
                if val < 0:
                    raise AppError("ERR_INVALID_PARAMS", "max_retries must be >= 0.")
                settings.max_retries = val
            if params.get("default_download_dir"):
                settings.default_download_dir = str(params["default_download_dir"])
            if params.get("collision_policy"):
                settings.collision_policy = CollisionPolicy(str(params["collision_policy"]))
            if "auto_download_enabled" in params and params["auto_download_enabled"] is not None:
                settings.auto_download_enabled = bool(params["auto_download_enabled"])
            if "active_cookie_profile_id" in params:
                val_prof = params["active_cookie_profile_id"]
                settings.active_cookie_profile_id = str(val_prof) if val_prof else None
            if "cookie_file_path" in params:
                val_cookie = params["cookie_file_path"]
                settings.cookie_file_path = str(val_cookie) if val_cookie else None
            self._settings_repo.save(settings)
            return {
                "default_download_dir": settings.default_download_dir,
                "max_concurrency": settings.max_concurrency,
                "max_retries": settings.max_retries,
                "collision_policy": str(settings.collision_policy),
                "auto_download_enabled": settings.auto_download_enabled,
                "active_cookie_profile_id": settings.active_cookie_profile_id,
                "cookie_file_configured": bool(settings.cookie_file_path),
            }

        if method == "system.reveal_path":
            raw_path = str(params.get("path") or "").strip()
            if not raw_path:
                raise AppError("ERR_INVALID_PARAMS", "Path cannot be empty.")
            target = Path(raw_path).expanduser()
            if sys.platform.startswith("win"):
                if target.exists():
                    subprocess.Popen(["explorer", f"/select,{target}"])
                    return {"revealed": True, "path": str(target)}
                if target.parent.exists():
                    subprocess.Popen(["explorer", str(target.parent)])
                    return {"revealed": True, "path": str(target.parent)}
                raise AppError("ERR_NOT_FOUND", "File or folder no longer exists on disk.")
            if sys.platform == "darwin":
                if target.exists():
                    subprocess.Popen(["open", "-R", str(target)])
                    return {"revealed": True, "path": str(target)}
                if target.parent.exists():
                    subprocess.Popen(["open", str(target.parent)])
                    return {"revealed": True, "path": str(target.parent)}
                raise AppError("ERR_NOT_FOUND", "File or folder no longer exists on disk.")
            open_dir = target if target.is_dir() else target.parent
            if open_dir.exists():
                subprocess.Popen(["xdg-open", str(open_dir)])
                return {"revealed": True, "path": str(open_dir)}
            raise AppError("ERR_NOT_FOUND", "File or folder no longer exists on disk.")

        raise AppError("ERR_METHOD_NOT_FOUND", f"Unknown API method '{method}'.")
