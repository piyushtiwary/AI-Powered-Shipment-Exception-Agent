from datetime import UTC, datetime

from sqlalchemy import DateTime, String
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime]):
    """Bind aware instants as UTC and restore the zone SQLite cannot store."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("Timestamp requires a UTC offset")
        return value.astimezone(UTC)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class DelayReasons(TypeDecorator[tuple[str, ...]]):
    """Store one comparable key for each nonempty set of delay reasons."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect: Dialect) -> str:
        if not isinstance(value, (tuple, list, set, frozenset)) or not value:
            raise ValueError("Expected a nonempty collection of delay reasons")
        reasons = set(value)
        if not reasons <= {"ETA_BREACH", "STALE_TRACKING"}:
            raise ValueError("Unknown delay reason")
        return ",".join(sorted(reasons))

    def process_result_value(self, value: str | None, dialect: Dialect) -> tuple[str, ...] | None:
        if value is None:
            return None
        return tuple(value.split(","))
