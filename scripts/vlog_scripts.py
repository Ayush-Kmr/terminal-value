"""The @ayushisup video plans, for the Telegram bot (/script, /shots, ...).

The plans live in a separate private repo. The workflow checks it out with a
read-only key into AYUSHISUP_DIR; `refresh` pulls before every answer, so a
plan pushed a minute ago is what the bot sends. Never print plan text here:
this repo's workflow logs are public.
"""
from __future__ import annotations

import html
import os
import re
import subprocess
from pathlib import Path

COMMANDS = [
    ("ayush", "Ayush's channel: all planned videos"),
    ("script", "Voice-over script, newest video (or /script 1)"),
    ("shots", "Before you go + shots to film (or /shots 1)"),
    ("details", "Title, thumbnail, Shorts, description (or /details 1)"),
]
PARTS = {"script": ("script",), "shots": ("before", "shots"),
         "details": ("title", "thumbnail", "3 shorts", "shorts", "description")}


def root() -> Path | None:
    d = os.getenv("AYUSHISUP_DIR")
    return Path(d) if d and (Path(d) / "videos").is_dir() else None


def refresh() -> None:
    d = root()
    if d:
        subprocess.run(["git", "-C", str(d), "pull", "-q", "--ff-only"], timeout=40,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def plans() -> dict[int, Path]:
    """{video number: plan.md}, from folders named like 01-noida-2am."""
    d = root()
    found = {int(m.group(1)): p for p in (d.glob("videos/*/plan.md") if d else [])
             if (m := re.match(r"(\d+)-", p.parent.name))}
    return dict(sorted(found.items()))


def name(p: Path) -> str:
    return p.read_text(encoding="utf-8").split("\n", 1)[0].lstrip("# ").strip()


def status(p: Path) -> str:
    m = re.search(r"^\*\*Status:\*\*\s*(.+)$", p.read_text(encoding="utf-8"), re.M)
    return m.group(1).strip() if m else "planned"


def sections(text: str) -> list[tuple[str, str]]:
    bits = re.split(r"^## (.+)$", text, flags=re.M)
    return list(zip(bits[1::2], bits[2::2]))


def to_html(md: str) -> str:
    """Markdown to Telegram HTML. Tags never span lines: long replies are split there."""
    out = []
    for line in md.strip().splitlines():
        s = html.escape(line.rstrip(), quote=False)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        if m := re.match(r"#{2,4} (.+)", s):
            s = f"<b>{m.group(1)}</b>"
        elif s.startswith("&gt;"):
            s = f"🎙 <i>{s[4:].strip()}</i>"
        elif m := re.match(r"- \[( |x)\] (.+)", s):
            s = ("☑️ " if m.group(1) == "x" else "▫️ ") + m.group(2)
        elif s.startswith("- "):
            s = "• " + s[2:]
        out.append(s)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def reply(word: str, arg: str = "") -> str:
    refresh()
    have = plans()
    if not have:
        return "No video plans found. The private repo may not be connected."
    if word == "ayush":
        return ("🎬 <b>Ayush Kumar: planned videos</b>\n\n"
                + "\n".join(f"<b>{html.escape(name(p), quote=False)}</b>\n{html.escape(status(p), quote=False)}"
                            f"\n/script {k} · /shots {k} · /details {k}" for k, p in have.items()))
    number = int(arg) if arg.isdigit() else max(have)
    if number not in have:
        return f"There is no video {number}. Planned: {', '.join(map(str, have))}"
    p = have[number]
    wanted = [(h, b) for h, b in sections(p.read_text(encoding="utf-8"))
              if h.lower().startswith(PARTS[word])]
    body = "\n\n".join(f"<b>{html.escape(h, quote=False).upper()}</b>\n{to_html(b)}" for h, b in wanted)
    return f"🎬 <b>{html.escape(name(p), quote=False)}</b>\n\n" + (body or "That part is not written yet.")


def snapshot() -> dict[int, str]:
    return {k: p.read_text(encoding="utf-8") for k, p in plans().items()}


def news(before: dict[int, str]) -> tuple[dict[int, str], str]:
    """(state now, message about new or changed plans, or "")."""
    refresh()
    now = snapshot()
    lines = [f"{'🆕 New' if k not in before else '✏️ Updated'}: <b>{html.escape(t.split(chr(10), 1)[0].lstrip('# '), quote=False)}</b>"
             f"\n/script {k} · /shots {k} · /details {k}" for k, t in now.items() if before.get(k) != t]
    return now, "\n\n".join(lines)
