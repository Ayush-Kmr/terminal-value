"""Check a finished script against its own research before it is voiced.

Every figure and every full name in the narration, and every figure on a card,
must appear in the research. Lines that fail are rewritten once by the model
and checked again; a line that still fails is removed. A script that loses too
much is refused, and the run moves on to the next story.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from . import llm

log = logging.getLogger(__name__)
NUMBER = re.compile(r"\d+(?:\.\d+)?")
NAME = re.compile(r"\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)+\b")
MAX_LOST = 0.25         # share of shots a script may lose and still be used

REWRITE_PROMPT = """These lines from a video script contain a figure or a name that is
not in the research. Rewrite each line so it uses only what the research says.
If the research does not support the point, write a plainer sentence without
that figure or name. Keep each line about the same length, in plain English.

RESEARCH:
{evidence}

LINES:
{lines}

Return JSON: {{"lines": ["<line 1>", ...]}} with exactly {n} strings, in order."""


MIN_LINES = 4            # a Short with fewer true lines left is refused

CLAIMS_PROMPT = """You are the fact checker of a news channel. Compare every line of
this script with the research. Numbers in the script are often written as words.

RESEARCH:
{evidence}

LINES:
{lines}

A line FAILS when any of these is true:
- its number, unit, date or period differs from the research (a total over years
  told as one day; 576 said as "fifty-seven six"); rounding with "about", "nearly",
  "over" or "more than" is fine;
- it says a different person or body did something, or something else was done
  (imported is not smuggled, planned is not passed);
- it states as fact what the research gives as an accusation, a charge or a claim;
- it states a specific event, motive or reaction the research does not have
  ("Nobody expected it");
- it is garbled or not a complete, sensible sentence.
Everything else passes: general explanation ("Lower rates reduce mortgage payments"), and
a true line that is short, plain or could say more. Never fail a line for style or detail.

For a failing line write a replacement: true to the research, plain spoken English, a
complete sentence of at most 12 words, figures as words, same point if the research
supports it. Line 1 must be 6-9 words and name who or what with its number. The last
line must repeat a key word or number of line 1 without copying it.
Return JSON: {{"lines": [{{"n": 1, "ok": true, "why": "", "fix": ""}}, ...]}} with all {n} lines."""


def check_claims(shots: list[dict], source: str) -> list[dict]:
    """Shots whose line the research does not support, each with `fix`. The
    digit check below cannot see "four billion dollars ... on Friday": a test
    build of 30 Dec 2026 opened on that, while the research said $4.6 billion
    imported over years, and called the chips' transfer an allegation."""
    got = llm.json_call(CLAIMS_PROMPT.format(
        evidence=source[:9000], n=len(shots),
        lines="\n".join(f"{i}. {s['narration']}" for i, s in enumerate(shots, 1))),
        temperature=0.0)
    rows = got.get("lines") if isinstance(got, dict) else got
    marks = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and str(row.get("n", "")).isdigit():
            marks[int(row["n"])] = row
    if set(marks) != set(range(1, len(shots) + 1)):
        raise ValueError("the claim check did not mark every line")
    return [{"shot": s, "why": str(marks[i].get("why", "")), "fix": str(marks[i].get("fix") or "").strip()}
            for i, s in enumerate(shots, 1) if str(marks[i].get("ok")).lower() != "true"]


def fix_claims(script: dict, source: str) -> list[str]:
    """Corrects unsupported lines, checks again, and drops what still fails. A
    false first line, or fewer than MIN_LINES left, refuses the script. When the
    model cannot be reached the script is refused too: nobody else reads it
    before it is public."""
    live = lambda: [s for b in script["beats"] for s in b.get("shots", [])
                    if (s.get("narration") or "").strip()]
    shots = live()
    if not shots:
        return []
    fixed = 0
    for _ in range(2):
        bad = check_claims(shots, source)
        if not bad:
            break
        for b in bad:
            log.info("Claim check: %r fails (%s) -> %r", b["shot"]["narration"], b["why"][:140], b["fix"])
            if b["fix"]:
                b["shot"]["narration"] = b["fix"] if b["fix"][-1] in ".?!" else b["fix"] + "."
                fixed += 1
    else:
        bad = check_claims(shots, source)
    notes = [f"Claim check corrected {fixed} line(s)"] if fixed else []
    if bad:
        if any(b["shot"] is shots[0] for b in bad) or len(shots) - len(bad) < MIN_LINES:
            raise RuntimeError(f"Claim check failed: {bad[0]['shot']['narration']!r} ({bad[0]['why'][:120]})")
        drop = {id(b["shot"]) for b in bad}
        for beat in script["beats"]:
            beat["shots"] = [s for s in beat.get("shots", []) if id(s) not in drop]
        notes.append(f"Claim check removed {len(bad)} line(s)")
    return notes


def evidence(fb: Any) -> str:
    d = fb.to_dict() if hasattr(fb, "to_dict") else fb
    parts = {k: d.get(k) for k in ("company", "angle", "summary", "facts", "timeline",
                                   "financials", "quotes", "people")}
    return json.dumps(parts, ensure_ascii=False) + " " + str(d.get("material", ""))


def _bad_numbers(text: str, plain: str) -> list[str]:
    return [n for n in NUMBER.findall(text.replace(",", ""))
            if not re.search(rf"(?<![\d.]){re.escape(n)}(?!\d|\.\d)", plain)]


COMMON = {"united", "states", "america", "wall", "street", "white", "house", "supreme", "court",
          "federal", "reserve", "new", "york", "big", "tech", "last", "next", "this", "that", "the",
          "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january",
          "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"}


def _bad_names(text: str, low: str) -> list[str]:
    return [name for name in NAME.findall(text)
            if not all(w.lower() in low or w.lower() in COMMON for w in name.split())]


def problems(text: str, source: str) -> list[str]:
    return _bad_numbers(text, source.replace(",", "")) + _bad_names(text, source.lower())


def _clean_card(spec: dict, source: str) -> None:
    """A figure the research lacks comes off the card, whatever the voice says."""
    for key in ("value", "headline"):
        if spec.get(key) and _bad_numbers(str(spec[key]), source.replace(",", "")):
            spec[key] = ""


def check(script: dict, fb: Any) -> tuple[dict, list[str]]:
    source = evidence(fb)
    shots = [s for b in script["beats"] for s in b.get("shots", [])
             if (s.get("narration") or "").strip()]
    total = len(shots) or 1
    # Shorts only (one beat): a long script does not fit one check.
    claim_notes = fix_claims(script, source) if len(script["beats"]) == 1 else []
    shots = [s for b in script["beats"] for s in b.get("shots", [])
             if (s.get("narration") or "").strip()]
    for s in shots:
        _clean_card(s.get("visual_spec") or {}, source)
    bad = [s for s in shots if problems(s["narration"], source)]
    notes: list[str] = claim_notes
    if bad:
        log.info("Fact check: %d of %d lines need rewriting: %s", len(bad), total,
                 "; ".join(", ".join(problems(s["narration"], source))[:40] for s in bad[:5]))
        got = llm.json_call(REWRITE_PROMPT.format(
            evidence=source[:7000], n=len(bad),
            lines="\n".join(f"{i + 1}. {s['narration']}" for i, s in enumerate(bad))),
            temperature=0.2)
        got = got.get("lines") if isinstance(got, dict) else got
        if isinstance(got, list) and len(got) == len(bad):
            for s, line in zip(bad, got):
                if isinstance(line, str) and line.strip():
                    s["narration"] = line.strip()
    still = [s for s in shots if problems(s["narration"], source)]
    if len(still) > total * MAX_LOST:
        raise RuntimeError(f"Fact check failed: {len(still)} of {total} lines are not "
                           "supported by the research")
    if still:
        drop = {id(s) for s in still}
        for b in script["beats"]:
            b["shots"] = [s for s in b.get("shots", []) if id(s) not in drop]
        notes.append(f"Fact check removed {len(still)} unsupported line(s)")
    for b in script["beats"]:
        b["narration"] = " ".join(s.get("narration", "") for s in b.get("shots", []))
    script["full_narration"] = "\n\n".join(b["narration"] for b in script["beats"])
    script["word_count"] = len(script["full_narration"].split())
    log.info("Fact check passed: %d lines, %d rewritten, %d removed",
             total, len(bad), len(still))
    return script, notes
