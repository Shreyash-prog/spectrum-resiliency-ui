"""Guardrails that keep credentials and personal data away from the model, the person's screen, files, logs and the audit trail.

  redact.py       the one redaction module: detectors, redact_text / redact_obj, finding types (never values)
  chat_guard.py   the chat chokepoints: input screening, refusals, injection flags, streamed-output scrubbing, tool-result scrubbing, rate limit
  sql_secrets.py  the SQL check for credential tables and columns (called by both SQL guards)
  files.py        generated files and reports: scrub content before it is rendered or written
  logs.py         a logging filter and an audit-detail scrubber
  net.py          outbound URL check (no internal addresses) for any tool that would ever fetch a URL
  prompt.py       the short non-negotiable security section both system prompts carry
See docs/guardrails.md.
"""
