"""
Module: rule_engine_governed.runtime
Description: The two things a run reads from outside: the clock and the id generator.
            They are module attributes so a test can replace them and get a deterministic record.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime


def now_utc() -> datetime:
    return datetime.now(UTC)


def new_run_id() -> str:
    return uuid.uuid4().hex
