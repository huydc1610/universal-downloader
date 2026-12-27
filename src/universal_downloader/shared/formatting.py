def format_bytes(num_bytes: int | None, approximate: bool = False) -> str:
    if num_bytes is None:
        return "Unknown"
    value = float(num_bytes)
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while value >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    formatted = f"{int(value)} {units[idx]}" if idx == 0 else f"{value:.1f} {units[idx]}"
    return f"~{formatted}" if approximate else formatted


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = round(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_speed(bytes_per_sec: float | None) -> str:
    if bytes_per_sec is None or bytes_per_sec <= 0:
        return "--"
    return f"{format_bytes(int(bytes_per_sec))}/s"


def parse_selection_expression(expr: str, total_items: int) -> list[int]:
    if total_items < 1:
        return []
    cleaned = expr.strip().lower()
    if cleaned in {"all", "*"}:
        return list(range(1, total_items + 1))
    if not cleaned:
        raise ValueError("Selection expression cannot be empty")
    selected: list[int] = []
    seen: set[int] = set()
    for part in cleaned.split(","):
        token = part.strip()
        if not token:
            raise ValueError(f"Invalid empty selection token in '{expr}'")
        if "-" in token:
            pieces = token.split("-")
            if len(pieces) != 2 or not pieces[0].isdigit() or not pieces[1].isdigit():
                raise ValueError(f"Invalid range '{token}'")
            start = int(pieces[0])
            end = int(pieces[1])
            if start < 1 or end > total_items or start > end:
                raise ValueError(f"Range '{token}' is out of bounds (1-{total_items})")
            for idx in range(start, end + 1):
                if idx not in seen:
                    seen.add(idx)
                    selected.append(idx)
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid item index '{token}'")
            idx = int(token)
            if idx < 1 or idx > total_items:
                raise ValueError(f"Index {idx} is out of bounds (1-{total_items})")
            if idx not in seen:
                seen.add(idx)
                selected.append(idx)
    return selected
