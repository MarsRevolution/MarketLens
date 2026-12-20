"""Trading-session boundaries and point-in-time publication rules."""
from bisect import bisect_left, bisect_right
from datetime import datetime, time, timedelta

from app.providers.bar_sources import CST

CLOSE = time(15)
FREEZE = time(15, 30)


def timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=CST)).astimezone(CST)


def boundary(day: str, at: time = CLOSE) -> datetime:
    return datetime.combine(timestamp(day).date(), at, tzinfo=CST)


def previous_session(day: str, sessions: list[str]) -> str | None:
    index = bisect_left(sessions, day)
    return sessions[index - 1] if 0 < index < len(sessions) and sessions[index] == day else None


def resolve_session(available: datetime, sessions: list[str]) -> str | None:
    day = available.date().isoformat()
    if not sessions or day < sessions[0]:
        return None
    index = bisect_right(sessions, day) if available.time() >= CLOSE else bisect_left(sessions, day)
    return sessions[index] if index < len(sessions) else None


def availability(version: dict) -> tuple[datetime | None, str | None]:
    precision = version["time_precision"]
    if precision in {"unknown", "estimated", "legacy"}:
        return None, {"estimated": "estimated_time", "legacy": "legacy_version"}.get(precision, "unknown_time")
    try:
        published = timestamp(version["published_at"])
        seen = timestamp(version["seen_at"])
    except ValueError:
        return None, "unknown_time"
    if published > seen:
        return None, "time_conflict"
    if seen - published > timedelta(hours=72):
        return None, "archive_backfill"
    if precision == "date":
        published = published.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return max(published, seen), None
