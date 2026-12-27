from dataclasses import dataclass, field


@dataclass
class AppError(Exception):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, object] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "details": dict(self.details),
        }


class UnsupportedApiVersionError(AppError):
    def __init__(self, version: str) -> None:
        super().__init__(
            code="ERR_UNSUPPORTED_API_VERSION",
            message=f"Unsupported API version: {version}",
            retryable=False,
            details={"api_version": version},
        )


class InvalidUrlError(AppError):
    def __init__(self, message: str, url: str = "") -> None:
        super().__init__(
            code="ERR_INVALID_URL",
            message=message,
            retryable=False,
            details={"url": url},
        )


class UnsupportedSourceError(AppError):
    def __init__(self, message: str = "No downloadable content was identified for this URL.") -> None:
        super().__init__(
            code="ERR_UNSUPPORTED_SOURCE",
            message=message,
            retryable=False,
        )


class AmbiguousProviderError(AppError):
    def __init__(self, provider_ids: list[str]) -> None:
        super().__init__(
            code="ERR_AMBIGUOUS_PROVIDER",
            message="Multiple providers matched this link with equal confidence.",
            retryable=False,
            details={"provider_ids": provider_ids},
        )


class LivestreamUnsupportedError(AppError):
    def __init__(self, status: str) -> None:
        super().__init__(
            code="ERR_LIVESTREAM_UNSUPPORTED",
            message=f"Livestream in state '{status}' cannot be downloaded in MVP. Retry after the broadcast finishes.",
            retryable=False,
            details={"livestream_status": status},
        )


class LoginRequiredError(AppError):
    def __init__(self, message: str = "This item requires account authentication. Configure a browser profile or cookies.txt file.") -> None:
        super().__init__(
            code="ERR_LOGIN_REQUIRED",
            message=message,
            retryable=False,
        )


class AccessDeniedError(AppError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        details: dict[str, object] = {}
        if status_code is not None:
            details["status_code"] = status_code
        super().__init__(
            code="ERR_ACCESS_DENIED",
            message=message,
            retryable=False,
            details=details,
        )


class NotFoundError(AppError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        details: dict[str, object] = {}
        if status_code is not None:
            details["status_code"] = status_code
        super().__init__(
            code="ERR_NOT_FOUND",
            message=message,
            retryable=False,
            details=details,
        )


class RateLimitedError(AppError):
    def __init__(self, message: str = "Source returned HTTP 429 Too Many Requests.") -> None:
        super().__init__(
            code="ERR_RATE_LIMITED",
            message=message,
            retryable=True,
        )


class NetworkError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="ERR_NETWORK",
            message=message,
            retryable=True,
        )


class NoCompatibleFormatError(AppError):
    def __init__(self, message: str = "Requested format is no longer available and no compatible fallback exists.") -> None:
        super().__init__(
            code="ERR_NO_COMPATIBLE_FORMAT",
            message=message,
            retryable=False,
        )


class MissingToolError(AppError):
    def __init__(self, tool_name: str) -> None:
        super().__init__(
            code="ERR_MISSING_TOOL",
            message=f"Required media processing tool '{tool_name}' was not found or is incompatible.",
            retryable=False,
            details={"tool": tool_name},
        )


class DiskSpaceError(AppError):
    def __init__(self, message: str = "Insufficient disk space for download.") -> None:
        super().__init__(
            code="ERR_DISK_SPACE",
            message=message,
            retryable=False,
        )


class PermissionDeniedError(AppError):
    def __init__(self, path: str) -> None:
        super().__init__(
            code="ERR_PERMISSION_DENIED",
            message=f"Destination folder is not writable: {path}",
            retryable=False,
            details={"path": path},
        )


class ConfirmationRequiredError(AppError):
    def __init__(self, message: str = "Explicit user confirmation is required before queueing downloads.") -> None:
        super().__init__(
            code="ERR_CONFIRMATION_REQUIRED",
            message=message,
            retryable=False,
        )


class CapabilityUnsupportedError(AppError):
    def __init__(self, missing_capabilities: list[str]) -> None:
        super().__init__(
            code="ERR_CAPABILITY_UNSUPPORTED",
            message="Selected preset requires capabilities not supported by this source.",
            retryable=False,
            details={"missing_capabilities": missing_capabilities},
        )


class JobPausedError(AppError):
    def __init__(self, job_id: str) -> None:
        super().__init__(
            code="ERR_JOB_PAUSED",
            message=f"Job paused: {job_id}",
            retryable=False,
            details={"job_id": job_id},
        )


class JobCancelledError(AppError):
    def __init__(self, job_id: str) -> None:
        super().__init__(
            code="ERR_JOB_CANCELLED",
            message=f"Job cancelled: {job_id}",
            retryable=False,
            details={"job_id": job_id},
        )
