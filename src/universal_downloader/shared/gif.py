def estimate_gif_warning(
    duration_seconds: float | None,
    width: int | None = None,
    height: int | None = None,
    fps: int = 30,
    max_width: int = 720,
) -> str | None:
    dur = duration_seconds or 0.0
    if dur <= 0:
        return None
    eff_width = min(width or max_width, max_width)
    eff_height = height or round(eff_width * 9 / 16)
    est_bytes = dur * max(1, min(fps, 30)) * eff_width * eff_height * 0.12
    if dur > 20.0 or est_bytes > 18 * 1024 * 1024:
        est_mb = round(est_bytes / (1024 * 1024), 1)
        return (
            f"Estimated GIF size is large (~{est_mb} MB for {dur:.1f}s at {fps} fps, max {max_width}px). "
            "Consider lowering FPS/width or choosing original MP4."
        )
    return None
