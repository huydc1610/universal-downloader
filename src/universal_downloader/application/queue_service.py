import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from universal_downloader.application.download_service import DownloadService
from universal_downloader.core.errors import AppError, ConfirmationRequiredError
from universal_downloader.core.events import EventBus, JobFailed, JobQueued
from universal_downloader.core.models.common import (
    CollisionPolicy,
    DuplicateAction,
    JobState,
)
from universal_downloader.core.models.download import (
    DownloadJob,
    DownloadPlan,
    SelectionConfig,
)
from universal_downloader.core.ports.environment import CredentialPort, FilesystemPort
from universal_downloader.core.ports.persistence import (
    JobRepository,
    SettingsRepository,
)
from universal_downloader.core.ports.transport import CancelToken


class QueueService:
    def __init__(
        self,
        job_repo: JobRepository,
        settings_repo: SettingsRepository,
        download_service: DownloadService,
        filesystem: FilesystemPort,
        credentials: CredentialPort,
        event_bus: EventBus,
        retry_backoff_seconds: float = 0.5,
    ) -> None:
        self._job_repo = job_repo
        self._settings_repo = settings_repo
        self._download_service = download_service
        self._filesystem = filesystem
        self._credentials = credentials
        self._event_bus = event_bus
        self._retry_backoff_seconds = retry_backoff_seconds
        self._tokens: dict[str, CancelToken] = {}
        self._active_jobs: dict[str, DownloadJob] = {}
        self._lock = threading.Lock()
        self.recover_on_startup()

    def recover_on_startup(self) -> None:
        for job in self._job_repo.list_all():
            if job.state in {
                JobState.DOWNLOADING,
                JobState.POSTPROCESSING,
                JobState.PROBING,
            }:
                if job.temp_path and Path(job.temp_path).exists():
                    job.bytes_downloaded = Path(job.temp_path).stat().st_size
                job.transition_to(JobState.PAUSED, "Recovered paused after restart")
                self._job_repo.save(job)

    def enqueue_plan(
        self,
        plan: DownloadPlan,
        is_automatic_preset: bool = False,
    ) -> list[DownloadJob]:
        if not plan.confirmed and not is_automatic_preset:
            raise ConfirmationRequiredError()

        batch_id = str(uuid.uuid4()) if len(plan.selected_items) > 1 else None
        jobs: list[DownloadJob] = []
        for item in plan.selected_items:
            decision = plan.duplicate_decisions.get(item.item_id)
            effective_config = plan.config
            if decision == DuplicateAction.OVERWRITE:
                effective_config = SelectionConfig(
                    output_kind=plan.config.output_kind,
                    format_name=plan.config.format_name,
                    quality=plan.config.quality,
                    codec_preference=plan.config.codec_preference,
                    fps_preference=plan.config.fps_preference,
                    audio_mode=plan.config.audio_mode,
                    thumbnail_mode=plan.config.thumbnail_mode,
                    crop_square_thumbnail=plan.config.crop_square_thumbnail,
                    write_metadata=plan.config.write_metadata,
                    subtitle_mode=plan.config.subtitle_mode,
                    subtitle_format=plan.config.subtitle_format,
                    subtitle_languages=plan.config.subtitle_languages,
                    destination_dir=plan.config.destination_dir,
                    filename_template=plan.config.filename_template,
                    collision_policy=CollisionPolicy.OVERWRITE,
                    provider_options=plan.config.provider_options,
                )

            rendered = self._filesystem.render_output_path(item, effective_config)
            target_path, should_skip = self._filesystem.resolve_collision_path(
                rendered, effective_config.collision_policy
            )
            if decision == DuplicateAction.SKIP or should_skip:
                state = JobState.SKIPPED
                step = "Skipped duplicate"
            elif not item.available:
                state = JobState.SKIPPED
                step = "Item unavailable"
            else:
                state = JobState.QUEUED
                step = "Queued"

            job = DownloadJob(
                job_id=str(uuid.uuid4()),
                batch_id=batch_id,
                provider_id=plan.probe_provider_id,
                item=item,
                config=effective_config,
                final_path=str(target_path),
                state=state,
                current_activity_step=step,
            )
            self._job_repo.save(job)
            self._event_bus.publish(
                JobQueued(
                    job_id=job.job_id,
                    batch_id=job.batch_id,
                    title=job.item.title,
                )
            )
            jobs.append(job)
        return jobs

    def list_jobs(
        self,
        state: JobState | None = None,
        batch_id: str | None = None,
    ) -> list[DownloadJob]:
        jobs = (
            self._job_repo.list_by_batch(batch_id)
            if batch_id
            else self._job_repo.list_all()
        )
        with self._lock:
            active_snapshot = dict(self._active_jobs)
        merged: list[DownloadJob] = []
        for job in jobs:
            live = active_snapshot.get(job.job_id)
            if live is not None:
                job.state = live.state
                job.current_activity_step = live.current_activity_step
                job.progress_percent = live.progress_percent
                job.bytes_downloaded = live.bytes_downloaded
                job.total_bytes = live.total_bytes
                job.speed_bytes_per_sec = live.speed_bytes_per_sec
                job.eta_seconds = live.eta_seconds
                job.warnings = list(live.warnings)
            merged.append(job)
        if state is not None:
            return [j for j in merged if j.state == state]
        return merged

    def pause_job(self, job_id: str) -> DownloadJob | None:
        job = self._job_repo.get(job_id)
        if job is None:
            return None
        with self._lock:
            token = self._tokens.get(job_id)
            live = self._active_jobs.get(job_id)
            if token is not None:
                token.request_pause()
                if live is not None:
                    live.current_activity_step = "Pausing..."
        if job.state == JobState.QUEUED or (
            token is None
            and job.state
            in {JobState.DOWNLOADING, JobState.POSTPROCESSING, JobState.PROBING}
        ):
            job.transition_to(JobState.PAUSED, "Paused")
            self._job_repo.save(job)
        return self._job_repo.get(job_id)

    def pause_batch(self, batch_id: str) -> list[DownloadJob]:
        updated: list[DownloadJob] = []
        for job in self._job_repo.list_by_batch(batch_id):
            res = self.pause_job(job.job_id)
            if res is not None:
                updated.append(res)
        return updated

    def resume_job(self, job_id: str) -> DownloadJob | None:
        job = self._job_repo.get(job_id)
        if job is None:
            return None
        with self._lock:
            if job_id in self._active_jobs and job_id not in self._tokens:
                self._active_jobs.pop(job_id, None)
        if job.state == JobState.PAUSED:
            job.transition_to(JobState.QUEUED, "Queued for resume")
            self._job_repo.save(job)
            with self._lock:
                live = self._active_jobs.get(job_id)
                if live is not None and live.state == JobState.PAUSED:
                    self._active_jobs.pop(job_id, None)
        return self._job_repo.get(job_id)

    def resume_batch(self, batch_id: str) -> list[DownloadJob]:
        updated: list[DownloadJob] = []
        for job in self._job_repo.list_by_batch(batch_id):
            res = self.resume_job(job.job_id)
            if res is not None:
                updated.append(res)
        return updated

    def cancel_job(self, job_id: str) -> DownloadJob | None:
        job = self._job_repo.get(job_id)
        if job is None:
            return None
        with self._lock:
            token = self._tokens.get(job_id)
            live = self._active_jobs.get(job_id)
            if token is not None:
                token.request_cancel()
        if job.state not in {JobState.COMPLETED, JobState.CANCELLED, JobState.SKIPPED}:
            if token is None and job.temp_path:
                temp = Path(job.temp_path)
                temp.unlink(missing_ok=True)
                for extra in temp.parent.glob(f"{temp.name}.*"):
                    if extra.is_file():
                        extra.unlink(missing_ok=True)
            job.transition_to(JobState.CANCELLED, "Cancelled")
            self._job_repo.save(job)
            with self._lock:
                if live is not None:
                    live.state = JobState.CANCELLED
                    live.current_activity_step = "Cancelled"
        return self._job_repo.get(job_id)

    def cancel_batch(self, batch_id: str) -> list[DownloadJob]:
        updated: list[DownloadJob] = []
        for job in self._job_repo.list_by_batch(batch_id):
            res = self.cancel_job(job.job_id)
            if res is not None:
                updated.append(res)
        return updated

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            if job_id in self._active_jobs:
                return False
        job = self._job_repo.get(job_id)
        if job is None:
            return False
        if job.state in {JobState.DOWNLOADING, JobState.POSTPROCESSING, JobState.PROBING}:
            return False
        if job.temp_path and job.state != JobState.COMPLETED:
            Path(job.temp_path).unlink(missing_ok=True)
        self._job_repo.delete(job_id)
        return True

    def delete_jobs(self, job_ids: list[str]) -> int:
        deleted = 0
        for job_id in job_ids:
            if self.delete_job(job_id):
                deleted += 1
        return deleted

    def clear_finished_jobs(self, include_failed: bool = True) -> int:
        target_states = {JobState.COMPLETED, JobState.CANCELLED, JobState.SKIPPED}
        if include_failed:
            target_states.add(JobState.FAILED)
        ids = [
            job.job_id
            for job in self._job_repo.list_all()
            if job.state in target_states
        ]
        return self.delete_jobs(ids)

    def retry_jobs(
        self,
        job_id: str | None = None,
        batch_id: str | None = None,
        failed_only: bool = True,
    ) -> list[DownloadJob]:
        if job_id:
            job = self._job_repo.get(job_id)
            targets = [job] if job else []
        elif batch_id:
            targets = self._job_repo.list_by_batch(batch_id)
        else:
            targets = self._job_repo.list_all()

        requeued: list[DownloadJob] = []
        for job in targets:
            if failed_only and job.state != JobState.FAILED:
                continue
            if job.state in {JobState.FAILED, JobState.PAUSED}:
                job.error_code = None
                job.error_message = None
                job.transition_to(JobState.QUEUED, "Queued for retry")
                self._job_repo.save(job)
                requeued.append(job)
        return requeued

    def _run_job_with_retries(self, job_id: str) -> DownloadJob:
        settings = self._settings_repo.load()
        max_retries = settings.max_retries
        attempt_index = 0
        while True:
            job = self._job_repo.get(job_id)
            if job is None or job.state != JobState.QUEUED:
                assert job is not None
                return job

            token = CancelToken()
            with self._lock:
                self._tokens[job_id] = token
                self._active_jobs[job_id] = job
            try:
                return self._download_service.execute_job(job, token)
            except AppError as exc:
                latest = self._job_repo.get(job_id)
                if token.is_cancelled or (latest and latest.state == JobState.CANCELLED):
                    if job.state != JobState.CANCELLED:
                        job.transition_to(JobState.CANCELLED, "Cancelled")
                        self._job_repo.save(job)
                    return job
                if token.is_paused:
                    if job.state != JobState.PAUSED:
                        job.transition_to(JobState.PAUSED, "Paused")
                        self._job_repo.save(job)
                    return job
                safe_message = self._credentials.redact_secrets(exc.message)
                if exc.retryable and attempt_index < max_retries:
                    attempt_index += 1
                    job.warnings.append(
                        f"Retry {attempt_index}/{max_retries} after transient error: {safe_message}"
                    )
                    if job.state != JobState.QUEUED:
                        job.transition_to(JobState.QUEUED, "Retrying")
                    self._job_repo.save(job)
                    if self._retry_backoff_seconds > 0:
                        time.sleep(self._retry_backoff_seconds * attempt_index)
                    continue
                job.error_code = exc.code
                job.error_message = safe_message
                if job.state not in {JobState.FAILED, JobState.CANCELLED, JobState.COMPLETED}:
                    job.transition_to(JobState.FAILED, "Failed")
                self._job_repo.save(job)
                self._event_bus.publish(
                    JobFailed(
                        job_id=job.job_id,
                        error_code=exc.code,
                        error_message=safe_message,
                        retryable=exc.retryable,
                    )
                )
                return job
            except (OSError, RuntimeError, ValueError, TypeError, LookupError, ArithmeticError) as exc:
                latest = self._job_repo.get(job_id)
                if token.is_cancelled or (latest and latest.state == JobState.CANCELLED):
                    if job.state != JobState.CANCELLED:
                        job.transition_to(JobState.CANCELLED, "Cancelled")
                        self._job_repo.save(job)
                    return job
                if token.is_paused:
                    if job.state != JobState.PAUSED:
                        job.transition_to(JobState.PAUSED, "Paused")
                        self._job_repo.save(job)
                    return job
                safe_message = self._credentials.redact_secrets(str(exc))
                job.error_code = "ERR_INTERNAL"
                job.error_message = safe_message
                if job.state not in {JobState.FAILED, JobState.CANCELLED, JobState.COMPLETED}:
                    job.transition_to(JobState.FAILED, "Failed")
                self._job_repo.save(job)
                self._event_bus.publish(
                    JobFailed(
                        job_id=job.job_id,
                        error_code="ERR_INTERNAL",
                        error_message=safe_message,
                        retryable=False,
                    )
                )
                return job
            finally:
                with self._lock:
                    self._tokens.pop(job_id, None)
                    self._active_jobs.pop(job_id, None)

    def process_pending(self, batch_id: str | None = None) -> list[DownloadJob]:
        settings = self._settings_repo.load()
        concurrency = max(1, settings.max_concurrency)
        with self._lock:
            running_ids = set(self._tokens.keys())
        pending = [
            j
            for j in self.list_jobs(state=JobState.QUEUED, batch_id=batch_id)
            if j.job_id not in running_ids
        ]
        if not pending:
            return []
        if concurrency == 1 or len(pending) == 1:
            return [self._run_job_with_retries(job.job_id) for job in pending]

        results: list[DownloadJob] = []
        with ThreadPoolExecutor(max_workers=min(concurrency, len(pending))) as pool:
            futures: list[Future[DownloadJob]] = [
                pool.submit(self._run_job_with_retries, job.job_id)
                for job in pending
            ]
            for fut in futures:
                results.append(fut.result())
        return results
