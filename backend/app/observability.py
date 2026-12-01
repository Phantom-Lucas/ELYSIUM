"""Operational metadata only: never log query strings, credentials or conversation bodies."""

import json
import logging
import time
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler


class JsonFormatter(logging.Formatter):
    def format(self, record):
        values = {
            "time": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        for key in ("trace_id", "route", "method", "status", "duration_ms"):
            if hasattr(record, key):
                values[key] = getattr(record, key)
        return json.dumps(values, ensure_ascii=False)


def event_logger(settings):
    path = settings.runtime_dir / "logs"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    logger = logging.Logger("elysium.events", level=logging.INFO)
    output = TimedRotatingFileHandler(
        path / "events.jsonl",
        when="midnight",
        backupCount=settings.log_retention_days,
        encoding="utf-8",
        utc=True,
    )
    output.setFormatter(JsonFormatter())
    logger.addHandler(output)
    return logger


def prune_old_logs(settings):
    directory = settings.runtime_dir / "logs"
    if not directory.exists():
        return
    threshold = time.time() - settings.log_retention_days * 86400
    for path in directory.glob("events.jsonl.*"):
        if path.is_file() and path.stat().st_mtime < threshold:
            path.unlink()
