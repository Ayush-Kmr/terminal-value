#!/usr/bin/env python3
"""Bring the descriptions of Shorts already on the channel up to today's
rules (growth audit 2026-12-11; Ayush approved the backfill that day).

    python scripts/backfill_shorts_meta.py --dry-run   # list what would change
    python scripts/backfill_shorts_meta.py --limit 30  # apply, at most 30 videos

What changes, and only in the description (titles are left alone):
- "This week's deep dive: <link>" (89 Shorts sent viewers to long videos of
  4-51 views) becomes the Shorts-tab line of format.short.more_line, plus
  its subscribe line when the description has no subscribe link.
- The old call to action promising "a deep dive every Sunday" or "four
  Shorts a day" becomes today's channel.cta.
- "#stocks", repeated on every Short, leaves the hashtag line.
- "Ai" becomes "AI".
- FIXES: one-off corrections for single videos.

Each change costs 50 units of the 10,000-a-day YouTube quota, the same pool
the daily uploads use, so it stops at --limit and when the quota runs out.
Running it again only touches what is still old.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import upload  # noqa: E402
from src.config import load  # noqa: E402

# The cybersecurity Short retitled on 2026-12-10 still had Nvidia's hashtag.
FIXES = {"9b5pLym6VKA": [("#Nvidia ", "#Cybersecurity ")]}
DEEP_DIVE = re.compile(r"^This week's deep dive: https?://\S+[ \t]*$", re.M)
OLD_CTA = re.compile(r"^.*(deep dive (every|at)|four Shorts a day|Monday to Saturday).*$", re.M)
WRITABLE = ("title", "description", "categoryId", "tags", "defaultLanguage",
            "defaultAudioLanguage")


def seconds(iso: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    return sum(int(x or 0) * k for x, k in zip(m.groups(), (3600, 60, 1))) if m else 0


def fixed(cfg, vid: str, text: str) -> str:
    more = [ln for ln in str(cfg.get_path("format.short.more_line", "")).splitlines() if ln.strip()]
    cta = " ".join(str(cfg.get_path("channel.cta", "")).split())
    if DEEP_DIVE.search(text):
        lines = [ln for ln in more if "sub_confirmation" not in ln or "sub_confirmation" not in text]
        text = DEEP_DIVE.sub("\n".join(lines), text, count=1)
        text = DEEP_DIVE.sub("", text)
    if cta:
        text = OLD_CTA.sub(cta, text)
    parts = text.rsplit("\n", 1)
    if len(parts) == 2 and parts[1].startswith("#"):
        tags = [t for t in parts[1].split() if t.lower() != "#stocks"]
        text = parts[0] + "\n" + " ".join(tags)
    text = re.sub(r"\bAi\b", "AI", text)
    for old, new in FIXES.get(vid, []):
        text = text.replace(old, new)
    return re.sub(r"\n{3,}", "\n\n", text)


def main() -> int:
    dry = "--dry-run" in sys.argv
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10**6
    cfg = load()
    yt = upload.client()
    upload.check_channel(cfg, yt)
    uploads = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0][
        "contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while True:
        page = yt.playlistItems().list(part="contentDetails", playlistId=uploads,
                                       maxResults=50, pageToken=token).execute()
        ids += [i["contentDetails"]["videoId"] for i in page["items"]]
        token = page.get("nextPageToken")
        if not token:
            break
    changed = 0
    for start in range(0, len(ids), 50):
        items = yt.videos().list(part="snippet,contentDetails,status",
                                 id=",".join(ids[start:start + 50])).execute()["items"]
        for it in items:
            sn = it["snippet"]
            if seconds(it["contentDetails"].get("duration")) > 60 \
                    or it["status"]["privacyStatus"] != "public" \
                    or (sn.get("defaultLanguage") or "en") != "en":
                continue
            new = fixed(cfg, it["id"], sn.get("description", ""))
            if new == sn.get("description", ""):
                continue
            if changed >= limit:
                print(f"Stopped at --limit {limit}; run again for the rest.")
                return 0
            print(f"{'would fix' if dry else 'fixing'} {it['id']}: {sn['title'][:60]}")
            if not dry:
                body = {k: sn[k] for k in WRITABLE if k in sn}
                body["description"] = new
                try:
                    yt.videos().update(part="snippet",
                                       body={"id": it["id"], "snippet": body}).execute()
                except Exception as exc:  # noqa: BLE001
                    if "quota" in str(exc).lower():
                        print(f"Daily quota used up after {changed} videos; run again tomorrow.")
                        return 0
                    raise
            changed += 1
    print(f"{changed} Shorts {'would change' if dry else 'changed'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
