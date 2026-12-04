"""Logs and audit text: a logging filter that redacts secrets from every record, and a scrubber for audit detail.

  install(logger=None)    add SecretFilter to the handlers of the app, audit and root loggers (idempotent)
  scrub_detail(text)      redact a string / dict for an audit row
The filter also redacts exception text and traces (it formats the record first, then replaces message and args).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from . import redact as _redact


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            clean, found = _redact.redact_text(msg, pii="grouped")
            if found:
                record.msg, record.args = clean, None
            if record.exc_info and record.exc_info[1] is not None:
                import traceback
                tb = "".join(traceback.format_exception(*record.exc_info))
                ctb, f2 = _redact.redact_text(tb, pii=False)
                if f2:
                    record.exc_info, record.exc_text = None, ctb
        except Exception:                                              # noqa: BLE001 - a log line must not fail the request; unredactable text is dropped
            record.msg, record.args, record.exc_info = "[log line withheld: could not be checked for credentials]", None, None
        return True


_FILTER = SecretFilter()


def install(logger: Optional[logging.Logger] = None) -> None:
    targets = [logger] if logger is not None else [logging.getLogger(), logging.getLogger("cox_eh"), logging.getLogger("cox_eh.audit"), logging.getLogger("daa"), logging.getLogger("copilot")]
    for lg in targets:
        if _FILTER not in lg.filters:
            lg.addFilter(_FILTER)
        for h in lg.handlers:
            if _FILTER not in h.filters:
                h.addFilter(_FILTER)


def scrub_detail(detail: Any) -> Any:
    try:
        out, _ = _redact.redact_obj(detail, pii="grouped")
        return out
    except Exception:                                                  # noqa: BLE001
        return "[withheld]"
