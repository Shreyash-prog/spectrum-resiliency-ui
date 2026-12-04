"""Model replies that must be JSON: validated against a Pydantic schema, with ONE bounded repair call.

  validate_uniform(parsed)  /  validate_s2tm(obj)   -> list of plain-language problems ([] = fine)
  parse_with_repair(text, parse, validate, actor, env, hint)
        parse(text) is the existing lenient parser. If validate(result) finds problems and the person's Claude is connected and the budget allows,
        ask Claude once to fix its own reply (the errors are given verbatim), parse again, and keep the repaired result only if it has fewer
        problems. The repair call is reserved against, and recorded in, the person's budget. Any failure falls back to the lenient result.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow")


class RawTest(_Loose):
    sql: str = Field(min_length=6)
    title: Optional[str] = None


class RawDisc(_Loose):
    message: Optional[str] = None
    evidence: Optional[str] = None
    recommendation: Optional[str] = None


class RawLogic(_Loose):
    row: str = Field(min_length=1)
    logic_sql: str = Field(min_length=1)


class RawS2tmDisc(_Loose):
    message: str = Field(min_length=3)


class S2tmReply(_Loose):
    discrepancies: List[RawS2tmDisc] = []
    logic: List[RawLogic] = []
    improvements: List[str] = []


def _problems(e: ValidationError, prefix: str = "") -> List[str]:
    out = []
    for err in e.errors()[:12]:
        loc = ".".join(str(x) for x in err["loc"])
        out.append(f"{prefix}{loc}: {err['msg']}")
    return out


def validate_uniform(parsed: Dict[str, Any]) -> List[str]:
    """For glean_prompt.parse_response results. 'none' (no JSON found) is the main problem; a test without SQL is the other."""
    if not isinstance(parsed, dict):
        return ["the reply was not an object"]
    if parsed.get("format") == "none":
        return ["no JSON object with a 'tests' or 'discrepancies' list was found in the reply"]
    out: List[str] = []
    for i, t in enumerate(parsed.get("tests") or []):
        try:
            RawTest.model_validate({"sql": t.get("sql") or "", "title": t.get("title")})
        except ValidationError as e:
            out += _problems(e, f"tests.{i}.")
    return out


def validate_s2tm(obj: Dict[str, Any]) -> List[str]:
    try:
        S2tmReply.model_validate(obj or {})
    except ValidationError as e:
        return _problems(e)
    if not obj or not (obj.get("discrepancies") or obj.get("logic") or obj.get("improvements")):
        return ["the reply held no discrepancies, logic or improvements"]
    return []


def repair_prompt(text: str, problems: List[str], hint: str) -> str:
    return ("Your previous reply could not be used as given. Fix it and answer again with ONLY the corrected JSON object (a ```json fence is fine), "
            "no commentary, keeping every correct item and changing only what the problems list requires.\n\n"
            f"Problems found:\n- " + "\n- ".join(problems[:12]) + f"\n\nExpected shape: {hint}\n\n=== YOUR PREVIOUS REPLY ===\n{text[:60000]}\n=== END ===")


def _complete_with_budget(actor: str, env: str, prompt: str, complete: Optional[Callable] = None) -> Optional[Dict[str, Any]]:
    """One no-tools call on the person's own engine (Claude or Kiro, app/ai/engine.py), reserved against and recorded in their usage.
    None when it may not run. `complete` (tests) replaces the engine with a plain callable, as before."""
    if not actor:
        return None
    if complete is not None:
        from . import budget
        est = budget.estimate(actor, "fast", "")
        ticket = budget.reserve(actor, est["usd"]) if not budget.override_active(actor) else "override"
        if ticket is None:
            return None
        try:
            r = complete(actor, prompt, system="You repair JSON replies. Output only the corrected JSON.", timeout=300, max_budget_usd=budget.run_cap(actor))
        except Exception:                                              # noqa: BLE001
            return None
        finally:
            budget.release(actor, ticket)
        try:
            budget.record(actor, env or "", None, "claude", r.get("cost_usd", 0), r.get("usage"), r.get("model"), "Repair a structured reply")
        except Exception:                                              # noqa: BLE001
            pass
        return r
    from ..ai import engine as ai_engine
    try:
        return ai_engine.complete(actor, prompt, system="You repair JSON replies. Output only the corrected JSON.", timeout=300, purpose="repair", env=env or "",
                                  reason="Repair a structured reply", mode="fast")
    except Exception:                                                  # noqa: BLE001 - not connected, not installed, refused, over budget: the lenient result stands
        return None


def parse_with_repair(text: str, parse: Callable[[str], Any], validate: Callable[[Any], List[str]], actor: str = "", env: str = "", hint: str = "",
                      complete: Optional[Callable] = None) -> Any:
    from . import trace
    first, failure = None, None
    try:
        first = parse(text)
        problems = validate(first)
    except ValueError as exc:                                          # the lenient parser could not read it at all
        failure, problems = exc, [str(exc)[:200] or "the reply could not be read"]
    if not problems:
        return first
    trace.count("repair_attempts", 1)
    r = _complete_with_budget(actor, env, repair_prompt(text, problems, hint), complete)
    second = None
    if r and r.get("text"):
        try:
            second = parse(r["text"])
        except Exception:                                              # noqa: BLE001
            second = None
    if second is not None and (failure is not None or len(validate(second)) < len(problems)):   # accepted only if it is actually better
        trace.count("repair_accepted", 1)
        return second
    if failure is not None:
        raise failure
    return first


UNIFORM_HINT = '{"summary": str, "tests": [{"title": str, "sql": "a SELECT statement", "expected": str, "severity": str}], "discrepancies": [{"message": str}], "assumptions": [str]}'
S2TM_HINT = '{"discrepancies": [{"rows": ["M001"], "type": str, "severity": str, "message": str, "recommendation": str}], "logic": [{"row": "M001", "logic_sql": str, "explanation": str}], "improvements": [str]}'
