from pathlib import Path
from typing import Protocol

from universal_downloader.application.history_service import HistoryService
from universal_downloader.core.errors import (
    AppError,
    JobCancelledError,
    JobPausedError,
)
from universal_downloader.core.events import (
    EventBus,
    JobCancelled,
    JobCompleted,
    JobPaused,
    ThrottledProgressEmitter,
)
from universal_downloader.core.models.common import JobState, OutputKind
from universal_downloader.core.models.download import DownloadJob, ProcessorStep
from universal_downloader.core.models.probe import ProviderContext
from universal_downloader.core.ports.environment import CredentialPort, FilesystemPort
from universal_downloader.core.ports.persistence import (
    JobRepository,
    SettingsRepository,
)
from universal_downloader.core.ports.processor import ProcessorContext
from universal_downloader.core.ports.transport import CancelToken, DownloadedFile
from universal_downloader.core.registry import ComponentRegistry


class PipelineRunner(Protocol):
    def run(
        self,
        initial_files: list[DownloadedFile],
        steps: tuple[ProcessorStep, ...],
        context: ProcessorContext,
    ) -> list[DownloadedFile]: ...


class _JobProgressReporter:
    def __init__(
        self,
        job: DownloadJob,
        emitter: ThrottledProgressEmitter,
    ) -> None:
        self._job = job
        self._emitter = emitter

    def update(
        self,
        bytes_downloaded: int,
        total_bytes: int | None,
        speed_bytes_per_sec: float | None = None,
        eta_seconds: float | None = None,
    ) -> None:
        self._job.bytes_downloaded = bytes_downloaded
        if total_bytes is not None:
            self._job.total_bytes = total_bytes
        self._job.speed_bytes_per_sec = speed_bytes_per_sec
        self._job.eta_seconds = eta_seconds
        if self._job.total_bytes and self._job.total_bytes > 0:
            self._job.progress_percent = min(
                99.0, (bytes_downloaded / self._job.total_bytes) * 100.0
            )
        self._emitter.emit(
            job_id=self._job.job_id,
            state=self._job.state,
            current_activity_step=self._job.current_activity_step,
            progress_percent=self._job.progress_percent,
            bytes_downloaded=self._job.bytes_downloaded,
            total_bytes=self._job.total_bytes,
            speed_bytes_per_sec=self._job.speed_bytes_per_sec,
            eta_seconds=self._job.eta_seconds,
        )


def _check_control(job_id: str, cancel_token: CancelToken) -> None:
    if cancel_token.is_cancelled:
        raise JobCancelledError(job_id)
    if cancel_token.is_paused:
        raise JobPausedError(job_id)


def _cleanup_part_files(part_path: Path) -> None:
    part_path.unlink(missing_ok=True)
    for extra in part_path.parent.glob(f"{part_path.name}.*"):
        if extra.is_file():
            extra.unlink(missing_ok=True)


class DownloadService:
    def __init__(
        self,
        registry: ComponentRegistry,
        pipeline: PipelineRunner,
        job_repo: JobRepository,
        settings_repo: SettingsRepository,
        history_service: HistoryService,
        filesystem: FilesystemPort,
        credentials: CredentialPort,
        event_bus: EventBus,
        progress_emitter: ThrottledProgressEmitter,
    ) -> None:
        self._registry = registry
        self._pipeline = pipeline
        self._job_repo = job_repo
        self._settings_repo = settings_repo
        self._history = history_service
        self._filesystem = filesystem
        self._credentials = credentials
        self._event_bus = event_bus
        self._emitter = progress_emitter

    def execute_job(self, job: DownloadJob, cancel_token: CancelToken) -> DownloadJob:
        if not job.item.available:
            job.transition_to(JobState.SKIPPED, "Item unavailable")
            if job.item.unavailable_reason:
                job.warnings.append(job.item.unavailable_reason)
            self._job_repo.save(job)
            return job

        _check_control(job.job_id, cancel_token)

        provider = self._registry.get_provider(job.provider_id)
        if provider is None:
            raise AppError(
                code="ERR_UNSUPPORTED_SOURCE",
                message=f"Provider '{job.provider_id}' is not available.",
                retryable=False,
            )

        settings = self._settings_repo.load()
        profile_id, cookie_file, browser_profile = self._credentials.resolve(
            None,
            settings.cookie_file_path,
            settings.active_cookie_profile_id,
        )
        context = ProviderContext(
            credential_profile_id=profile_id,
            cookie_file_path=cookie_file,
            browser_profile=browser_profile,
        )
        resolved = provider.resolve(
            job.item,
            job.config,
            context,
            destination_path=Path(job.final_path),
        )
        _check_control(job.job_id, cancel_token)
        for warning in resolved.warnings:
            if warning not in job.warnings:
                job.warnings.append(warning)

        final_path = Path(resolved.final_output_path)
        job.final_path = str(final_path)
        expected_total = sum(
            r.expected_size_bytes or 0 for r in resolved.resources
        ) or None
        self._filesystem.ensure_writable_and_space(final_path.parent, expected_total)

        part_path = self._filesystem.temp_part_path(final_path)
        job.temp_path = str(part_path)
        if part_path.exists():
            job.bytes_downloaded = part_path.stat().st_size
        job.attempts += 1
        job.error_code = None
        job.error_message = None
        job.transition_to(JobState.DOWNLOADING, "Downloading")
        self._job_repo.save(job)
        self._emitter.emit(
            job_id=job.job_id,
            state=job.state,
            current_activity_step=job.current_activity_step,
            progress_percent=job.progress_percent,
            bytes_downloaded=job.bytes_downloaded,
            total_bytes=job.total_bytes,
            speed_bytes_per_sec=None,
            eta_seconds=None,
            force=True,
        )

        reporter = _JobProgressReporter(job, self._emitter)
        downloaded_files: list[DownloadedFile] = []

        try:
            for idx, resource in enumerate(resolved.resources):
                _check_control(job.job_id, cancel_token)

                transport = self._registry.get_transport_for(resource)
                is_primary = resource.resource_role == "primary" or (
                    idx == 0 and job.config.output_kind == OutputKind.THUMBNAIL_ONLY
                )
                dest = (
                    part_path
                    if is_primary
                    else part_path.with_name(f"{part_path.name}.{resource.resource_role}{idx}")
                )
                try:
                    downloaded = transport.download(
                        resource=resource,
                        destination=dest,
                        progress=reporter if is_primary else _NullProgressReporter(),
                        cancel_token=cancel_token,
                        cookie_file_path=cookie_file,
                        browser_profile=browser_profile,
                    )
                    _check_control(job.job_id, cancel_token)
                    downloaded_files.append(downloaded)
                except (JobPausedError, JobCancelledError):
                    raise
                except Exception as exc:
                    _check_control(job.job_id, cancel_token)
                    if is_primary:
                        raise
                    safe_msg = self._credentials.redact_secrets(str(exc))
                    job.warnings.append(
                        f"Secondary asset ({resource.resource_role}) unavailable: {safe_msg}"
                    )

            _check_control(job.job_id, cancel_token)
            job.transition_to(JobState.POSTPROCESSING, "Post-processing")
            self._job_repo.save(job)
            self._emitter.emit(
                job_id=job.job_id,
                state=job.state,
                current_activity_step=job.current_activity_step,
                progress_percent=99.0,
                bytes_downloaded=job.bytes_downloaded,
                total_bytes=job.total_bytes,
                speed_bytes_per_sec=None,
                eta_seconds=None,
                force=True,
            )

            def on_activity(label: str) -> None:
                _check_control(job.job_id, cancel_token)
                job.current_activity_step = label
                self._emitter.emit(
                    job_id=job.job_id,
                    state=job.state,
                    current_activity_step=label,
                    progress_percent=99.0,
                    bytes_downloaded=job.bytes_downloaded,
                    total_bytes=job.total_bytes,
                    speed_bytes_per_sec=None,
                    eta_seconds=None,
                    force=True,
                )

            proc_context = ProcessorContext(
                item=job.item,
                selection=job.config,
                final_output_path=final_path,
                warnings=list(job.warnings),
                activity_callback=on_activity,
            )
            processed = self._pipeline.run(
                downloaded_files, resolved.processor_steps, proc_context
            )
            _check_control(job.job_id, cancel_token)
            job.warnings = proc_context.warnings
            for f in downloaded_files:
                if f.resource_role != "primary" and f.path.exists() and f.path != final_path:
                    f.path.unlink(missing_ok=True)

            final_size = (
                final_path.stat().st_size
                if final_path.exists()
                else (processed[0].size_bytes if processed else job.bytes_downloaded)
            )
            job.bytes_downloaded = final_size or job.bytes_downloaded
            job.total_bytes = final_size or job.total_bytes
            job.progress_percent = 100.0
            job.speed_bytes_per_sec = 0.0
            job.eta_seconds = 0.0
            job.transition_to(JobState.COMPLETED, "Completed")
            self._job_repo.save(job)
            self._history.record_completion(job, final_size)
            self._event_bus.publish(
                JobCompleted(
                    job_id=job.job_id,
                    final_path=job.final_path,
                    warnings=tuple(job.warnings),
                )
            )
            return job
        except JobPausedError:
            if cancel_token.is_cancelled:
                _cleanup_part_files(part_path)
                if job.state != JobState.CANCELLED:
                    job.transition_to(JobState.CANCELLED, "Cancelled")
                    self._job_repo.save(job)
                self._event_bus.publish(JobCancelled(job_id=job.job_id))
                return job
            if part_path.exists():
                job.bytes_downloaded = part_path.stat().st_size
            if job.state != JobState.PAUSED:
                job.transition_to(JobState.PAUSED, "Paused")
                self._job_repo.save(job)
            self._event_bus.publish(JobPaused(job_id=job.job_id))
            return job
        except JobCancelledError:
            _cleanup_part_files(part_path)
            if job.state != JobState.CANCELLED:
                job.transition_to(JobState.CANCELLED, "Cancelled")
                self._job_repo.save(job)
            self._event_bus.publish(JobCancelled(job_id=job.job_id))
            return job


class _NullProgressReporter:
    def update(
        self,
        bytes_downloaded: int,
        total_bytes: int | None,
        speed_bytes_per_sec: float | None = None,
        eta_seconds: float | None = None,
    ) -> None:
        return None
