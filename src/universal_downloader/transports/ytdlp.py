from pathlib import Path

import yt_dlp

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.errors import (
    AccessDeniedError,
    JobCancelledError,
    JobPausedError,
    LoginRequiredError,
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

YTDLP_TRANSPORT_MANIFEST = TransportManifest(
    transport_id="ytdlp",
    display_name="Media Stream Transport",
    version="1.0.0",
    capabilities=frozenset({Capability.AUDIO, Capability.VIDEO, Capability.LOGIN_REQUIRED}),
)


class YtDlpTransport:
    manifest = YTDLP_TRANSPORT_MANIFEST

    def supports(self, resource: ResolvedResource) -> bool:
        return resource.transport_id == "ytdlp"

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
        outtmpl = str(destination)

        def hook(data: dict[str, object]) -> None:
            if cancel_token.is_cancelled:
                raise JobCancelledError(str(destination))
            if cancel_token.is_paused:
                raise JobPausedError(str(destination))
            downloaded = int(data.get("downloaded_bytes") or 0)
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            total_int = int(total) if isinstance(total, (int, float)) else None
            speed = data.get("speed")
            eta = data.get("eta")
            progress.update(
                bytes_downloaded=downloaded,
                total_bytes=total_int,
                speed_bytes_per_sec=float(speed) if isinstance(speed, (int, float)) else None,
                eta_seconds=float(eta) if isinstance(eta, (int, float)) else None,
            )

        opts: dict[str, object] = {
            "quiet": True,
            "no_warnings": True,
            "outtmpl": outtmpl,
            "nopart": True,
            "overwrites": True,
            "progress_hooks": [hook],
        }
        if resource.format_id:
            opts["format"] = resource.format_id
        if cookie_file_path:
            opts["cookiefile"] = cookie_file_path
        elif browser_profile:
            opts["cookiesfrombrowser"] = (browser_profile,)

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([resource.url])
        except (JobCancelledError, JobPausedError):
            raise
        except yt_dlp.utils.DownloadError as exc:
            msg = str(exc)
            lower = msg.lower()
            if "429" in lower:
                raise RateLimitedError(msg) from exc
            if any(tok in lower for tok in ("login", "sign in", "cookies")):
                raise LoginRequiredError(msg) from exc
            if any(tok in lower for tok in ("401", "403", "blocked", "age")):
                raise AccessDeniedError(msg) from exc
            if any(tok in lower for tok in ("404", "410", "unavailable")):
                raise NotFoundError(msg) from exc
            raise NetworkError(msg) from exc

        actual_size = destination.stat().st_size if destination.exists() else 0
        return DownloadedFile(
            path=destination,
            resource_role=resource.resource_role,
            size_bytes=actual_size,
        )
