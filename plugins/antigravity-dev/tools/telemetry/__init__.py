"""Stdlib-only telemetry storage, ingestion, and reporting for antigravity-dev."""

import sys

sys.dont_write_bytecode = True

from .schema import SCHEMA_VERSION, connect, get_schema_version, migrate, resolve_db_path

__all__ = [
    "SCHEMA_VERSION",
    "connect",
    "get_schema_version",
    "migrate",
    "resolve_db_path",
]
