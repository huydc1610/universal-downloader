import time
from pathlib import Path

import httpx

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import (
    AccessDeniedError,
    JobCancelledError,
    JobPausedError,
    NetworkError,
    NotFoundError,
    RateLimitedError,
)
from universal_downloader.core.models.download import ResolvedResource
from universal_downloader.core.ports.transport import (
    CancelToken,
    DownloadedFile,
    ProgressReporter,
    TransportManifest,
)

HTTP_TRANSPORT_MANIFEST = TransportManifest(
    transport_id="http",
    display_name="Direct HTTP/HTTPS Transport",
    version="1.0.0",
    capabilities=frozenset({Capability.DIRECT_FILE, Capability.RESUME}),
)


class HttpTransport:
    manifest = HTTP_TRANSPORT_MANIFEST

    def __init__(self, chunk_size: int = 65536, timeout_seconds: float = 30.0) -> None:
        self._chunk_size = chunk_size
        self._timeout_seconds = timeout_seconds

    def supports(self, resource: ResolvedResource) -> bool:
        return resource.transport_id == "http"

    def download(
        self,
        resource: ResolvedResource,
        destination: Path,
        progress: ProgressReporter,
        cancel_token: CancelToken,
        cookie_file_path: str | None = None,
        browser_profile: str | None = None,
    ) -> DownloadedFile:
        destination.parent.mkdir(parents=True, exist_ok=True)
        existing_size = destination.stat().st_size if destination.exists() else 0
        headers = dict(resource.headers)
        resuming = existing_size > 0 and resource.supports_resume
        if resuming:
            headers["Range"] = f"bytes={existing_size}-"

        start_time = time.monotonic()
        bytes_written_this_run = 0
        try:
            with (
                httpx.Client(follow_redirects=True, timeout=self._timeout_seconds) as client,
                client.stream("GET", resource.url, headers=headers) as response,
            ):
                    status = response.status_code
                    if status in {401, 403}:
                        raise AccessDeniedError(
                            f"Server returned HTTP {status}.", status_code=status
                        )
                    if status in {404, 410}:
                        raise NotFoundError(
                            f"Resource returned HTTP {status}.", status_code=status
                        )
                    if status == 429:
                        raise RateLimitedError()
                    if status == 416 and resuming:
                        total = existing_size
                        progress.update(total, total, 0.0, 0.0)
                        return DownloadedFile(
                            path=destination,
                            resource_role=resource.resource_role,
                            mime_type=response.headers.get("content-type"),
                            size_bytes=total,
                        )
                    if status >= 500:
                        raise NetworkError(f"Server returned HTTP {status}.")

                    if resuming and status == 206:
                        mode = "ab"
                        current_offset = existing_size
                    else:
                        mode = "wb"
                        current_offset = 0

                    content_len_raw = response.headers.get("content-length")
                    chunk_total = (
                        int(content_len_raw)
                        if content_len_raw and content_len_raw.isdigit()
                        else None
                    )
                    total_bytes = (
                        (current_offset + chunk_total)
                        if chunk_total is not None
                        else resource.expected_size_bytes
                    )

                    with destination.open(mode) as handle:
                        for chunk in response.iter_bytes(chunk_size=self._chunk_size):
                            if cancel_token.is_cancelled:
                                raise JobCancelledError(str(destination))
                            if cancel_token.is_paused:
                                raise JobPausedError(str(destination))
                            if not chunk:
                                continue
                            handle.write(chunk)
                            handle.flush()
                            current_offset += len(chunk)
                            bytes_written_this_run += len(chunk)
                            elapsed = max(time.monotonic() - start_time, 0.001)
                            speed = bytes_written_this_run / elapsed
                            eta = (
                                ((total_bytes - current_offset) / speed)
                                if total_bytes and speed > 0
                                else None
                            )
                            progress.update(current_offset, total_bytes, speed, eta)
        except (JobCancelledError, JobPausedError, AccessDeniedError, NotFoundError, RateLimitedError):
            raise
        except httpx.HTTPError as exc:
            raise NetworkError(f"HTTP download interrupted: {exc}") from exc

        if (
            resource.expected_size_bytes is not None
            and destination.stat().st_size < resource.expected_size_bytes
        ):
            raise NetworkError(
                f"Incomplete transfer: received {destination.stat().st_size} of {resource.expected_size_bytes} bytes."
            )

        return DownloadedFile(
            path=destination,
            resource_role=resource.resource_role,
            size_bytes=destination.stat().st_size,
        )
