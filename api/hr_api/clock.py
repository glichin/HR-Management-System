from datetime import UTC, datetime


def truncate_to_ms(value: datetime) -> datetime:
    return value.replace(microsecond=value.microsecond // 1000 * 1000)


def utc_now() -> datetime:
    """Now in UTC, cut to the milliseconds the timestamptz(3) columns keep."""
    return truncate_to_ms(datetime.now(UTC))


def to_iso_instant(value: datetime) -> str:
    """ADR-0007 wire format, e.g. 2026-11-18T09:30:00.000Z."""
    if value.tzinfo is None:
        raise ValueError("An instant needs a time zone")
    utc = value.astimezone(UTC).replace(tzinfo=None)
    return utc.isoformat(timespec="milliseconds") + "Z"
