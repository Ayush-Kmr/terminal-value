#!/usr/bin/env python3
"""Terminal Value — documentary pipeline.

    python main.py                          full run: trending topic -> video -> upload
    python main.py --topic "RBI repo rate" --region IN    make a video on a given story
    python main.py --publish slot           schedule for the next slot instead of posting at once
    python main.py --no-upload              build only, leave the files on disk
    python main.py --reach                  performance report only
"""
from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

from src import (assets, captions, engage, factcheck, gate, hooks, reach, render,
                 llm, research, script as script_mod, seo, shorts, state, thumbnail, upload,
                 voice)
from src.config import ROOT, Config, latin_only, load, portrait
from src.speech_text import foreign_letters, sentences

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s %(name)-18s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("pipeline")


def slug(text: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in text.lower()).strip("-")[:48]


def save_shots(shot_list: list[dict], workdir: Path) -> None:
    """The finished shot list, with picture paths relative to the build
    folder, kept with the build artifacts."""
    out = []
    for s in shot_list:
        s = dict(s)
        if s.get("asset"):
            try:
                s["asset"] = str(Path(s["asset"]).resolve().relative_to(workdir.resolve()))
            except ValueError:
                s["asset"] = None
        out.append(s)
    (workdir / "shots.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


def quick_opening(cfg, sc: dict, shot_list: list[dict]) -> list[dict]:
    """The cold open cut into shots of at most format.long.opening_shot_words,
    so the picture changes inside the first 5 seconds (retention guide: a
    pattern interrupt in the first 5 s = 23% higher retention; long videos
    here lost 35-70% of viewers in their first tenth)."""
    words = int(cfg.get_path("format.long.opening_shot_words", 9))
    first = next((b for b in sc.get("beats", []) if b.get("shots")), None)
    if not first or not words:
        return shot_list
    opening = script_mod.all_shots({"beats": [first]}, words)
    rest = [s for s in shot_list if s.get("beat") != first.get("id")]
    return [*opening, *rest]


def add_long_ctas(cfg, shot_list: list[dict]) -> list[dict]:
    """Spoken follow asks at about 1 and 4 minutes, never only at the end:
    ~60% of viewers are still there at 1 min, ~35% at 4 min, 16% at the end
    (retention guide)."""
    import copy

    lines = cfg.get_path("format.long.cta_lines", []) or []
    marks = cfg.get_path("format.long.cta_minutes", [1, 4]) or []
    if not lines or not marks:
        return shot_list
    wpm = float(cfg.get_path("format.long.words_per_minute", 140))
    out, said, k = [], 0, 0
    for shot in shot_list:
        out.append(shot)
        said += len((shot.get("narration") or "").split())
        if k < min(len(marks), len(lines)) and said >= marks[k] * wpm \
                and (shot.get("narration") or "").rstrip().endswith((".", "!", "?")):
            ask = copy.deepcopy(shot)
            ask.update({"narration": lines[k], "emphasis": "normal", "cta": True})
            out.append(ask)
            k += 1
    return out


def produce(cfg, story: dict, workdir: Path) -> dict:
    if story.get("history"):            # the story arc of the past, not of the news
        cfg = Config(copy.deepcopy(dict(cfg)))
        arc = "history_beats" if story.get("collapse", True) else "biography_beats"
        cfg["structure"]["beats"] = cfg["structure"][arc]
    company, angle = story["topic"], story.get("angle", "")
    language, region = story.get("language", "en"), story.get("region")
    kind = cfg.get_path("format.kind", "documentary")
    news = cfg.get_path("mode", "trending") == "trending"

    # ---- research -------------------------------------------------------
    if news:
        fb = research.build_news(cfg, story)
        warnings = research.validate_news(cfg, fb)
    else:
        fb = research.build(cfg, company, angle)
        warnings = research.validate(cfg, fb)
    (workdir / "research.json").write_text(
        json.dumps(fb.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- hook -----------------------------------------------------------
    hook = hooks.generate_and_score(company, angle, fb.facts, language, kind,
                                    story.get("proven_hook", ""), story.get("proven_views", 0))
    log.info("Hook (%d): %s", hook["winner"]["final_score"], hook["winner"]["text"][:110])

    # ---- script ---------------------------------------------------------
    sc = script_mod.write(cfg, fb, hook["winner"]["text"], language)
    sc, checked = factcheck.check(sc, fb)
    warnings = [*warnings, *checked]
    (workdir / "script.json").write_text(
        json.dumps(sc, indent=2, ensure_ascii=False), encoding="utf-8")
    shot_list = script_mod.all_shots(sc, int(cfg.get_path("format.long.max_shot_words", 20)))
    shot_list = quick_opening(cfg, sc, shot_list)
    shot_list = add_long_ctas(cfg, shot_list)
    # Both steps above reuse shot numbers (the opening is renumbered from 0, a
    # follow ask copies its shot), and two shots with one number share one
    # voice file: the Sunday 15 Nov long video failed three times on it.
    for i, shot in enumerate(shot_list):
        shot["index"] = i

    # ---- narration (sets real shot durations) ---------------------------
    shot_list = voice.narrate_shots(cfg, shot_list, workdir, region, language)
    log.info("Narration: %d characters", len(sc["full_narration"]))

    # ---- visuals --------------------------------------------------------
    credits = assets.gather(cfg, shot_list, workdir, company)

    # ---- render ---------------------------------------------------------
    clips = render.build_shot_clips(cfg, shot_list, workdir,
                                    headline=story.get("title") or company)
    video = render.concat_with_audio(cfg, clips, shot_list, workdir,
                                     render.pick_music(cfg, company))
    save_shots(shot_list, workdir)

    # ---- packaging ------------------------------------------------------
    best_fact = next((f.get("claim", "") for f in fb.facts if f.get("is_surprising")), "")
    fact_lines = [str(f.get("claim", "")) for f in fb.facts]
    title_opts = seo.titles(cfg, company, angle, best_fact, language, facts=fact_lines,
                            style=title_style())
    best = title_opts[0]
    title = set_title(story.get("title", ""), fact_lines, best["title"])
    title = seo.pick_delivered([title, *[o["title"] for o in title_opts[:5]]],
                               " ".join(s.get("narration", "") for s in shot_list))
    series = (cfg.get_path("upload.series_playlist")
              if story.get("history") and story.get("collapse", True) else "")
    if series and len(title) + len(series) + 3 <= 100:
        title = f"{title} | {series}"
    keywords = [str(k) for k in story.get("keywords", [])]
    chapter_text = seo.chapters(cfg, shot_list, company)
    # Each picture credited once, however many shots used it.
    attribution = "\n".join(dict.fromkeys(
        f"- {c['credit']} ({c['licence']}) {c.get('url','')}"
        for c in credits if c.get("needs_attribution")))
    desc = seo.description(
        cfg, best.get("summary") or fb.summary, chapter_text,
        [s if isinstance(s, dict) else s.__dict__ for s in fb.sources],
        [company, *keywords], language, facts=fact_lines, credits=attribution,
        music=render.music_credit(cfg, company))

    srt = captions.srt(shot_list, workdir / "captions.srt")

    # A real photograph of the subject beats an illustration on a thumbnail.
    stills = [s for s in shot_list
              if s.get("visual_type") in {"photo", "ai_still"} and s.get("asset")
              and Path(s["asset"]).suffix.lower() != ".mp4"]
    # Prefer a scene or an illustration to a photo found by a name: a named
    # search can return people who are not the story (a "CSI 300" search
    # brought back a politician's visit to an exchange).
    stills.sort(key=lambda s: (s.get("visual_type") == "photo"
                               and bool((s.get("visual_spec") or {}).get("search_terms")),
                               s.get("visual_type") != "photo"))
    backdrop = Path(stills[0]["asset"]) if stills else None
    thumb = thumbnail.generate(
        cfg,
        # A queued story may fix its own thumbnail words (/youtube thumbnail).
        {"company": company,
         "thumb_figure": story["thumb_figure"] if "thumb_figure" in story
         else best.get("thumb_figure", ""),     # "" = words only, no number
         "thumb_words": story.get("thumb_text") or best.get("thumb_text") or company,
         "title": title,
         "thumb_entity": series.upper() or story.get("thumb_entity")
         or best.get("thumb_entity", "")},
        backdrop, workdir / "thumbnail.jpg")
    # Two more to try in YouTube Studio's Test & Compare (it has no API).
    for n, option in enumerate(title_opts[1:3], 2):
        try:
            thumbnail.generate(cfg, {"company": company, "title": option["title"],
                                     "thumb_figure": option.get("thumb_figure", ""),
                                     "thumb_words": option.get("thumb_text") or company,
                                     "thumb_entity": series.upper() or option.get("thumb_entity", "")},
                               backdrop, workdir / f"thumbnail_{n}.jpg")
        except Exception as exc:  # noqa: BLE001
            log.warning("Spare thumbnail failed: %s", exc)

    runtime = sum(s["duration"] for s in shot_list)
    floor = float(cfg.get_path("format.long.min_minutes", 0))
    if floor and runtime < floor * 60:
        warnings = [*warnings, f"Long video is only {runtime / 60:.1f} min, under "
                               f"the {floor:g}-minute floor"]
    meta = {
        "company": company, "angle": angle, "title": title,
        "region": region, "language": language, "series": bool(series),
        "question": best.get("question", ""), "title_style": best.get("style", ""),
        "category_id": cfg.get_path("upload.category_explainer")
        if story.get("history") or story.get("evergreen") else None,
        "title_options": title_opts, "description": desc,
        "tags": seo.tags(company, keywords, language, extra=best.get("searches")),
        "chapters": chapter_text,
        "runtime": f"{int(runtime//60)}:{int(runtime%60):02d}",
        "word_count": sc["word_count"], "warnings": warnings,
        "video": str(video), "thumbnail": str(thumb), "captions": str(srt),
    }
    (workdir / "metadata.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    meta["_shots"] = shot_list
    return meta


# /youtube hook + script 2026-12-11. The 2026-11-27 rule (open on the bare
# number, at most 8 words) produced openings like "Ten percent." and "Two
# years.": a number with no subject that tells a scrolling viewer nothing.
# Reach report 2026-12-07: openings of 1-3 words held a median 50% of the
# Short (10 Shorts), 9+ words 64% (6); the audit saw share watched fall from
# 61% to 54.5% once the very short openings came in. The best opening, "One
# trillion dollars, gone in one day." (141%), already said what and when.
# Now: subject + number + when in 6-9 words, then a twist that the Short
# answers later (an open loop; the retention guide credits open loops with
# 68% higher completion), then the answer, then the viewer's stake.
SHORT_BEAT = {
    "id": "short",
    "label": "Short",
    "share": 1.0,
    "intent": ("A complete {seconds}-second explainer of this one story for someone who has "
               "not heard of it, in the channel's 'Today's Number' series. 6-9 shots of ONE "
               "sentence each, under 12 words, so the picture changes every few seconds. "
               "In this order:\n"
               "1. NUMBER (the first 3 seconds): ONE sentence of 6-9 words that names WHO or "
               "WHAT, the story's biggest number and WHEN in one or two words ('Friday', 'this "
               "week', 'in one day'; never a full date or a year), as a flat statement "
               "('<company> lost <amount> in one day.', '<agency> grounded <count> flights "
               "on Friday.'). Never a bare number on its own like 'Ten percent.' or 'Two "
               "years.': a number with no subject means nothing to someone scrolling. The "
               "number is never a year. A story with no number opens on its sharpest "
               "conflict, with the names.\n"
               "2. TWIST (by second 6): one short statement of what does not add up, which "
               "this Short answers later ('And it beat every forecast.', 'Nobody voted on "
               "it.'). A statement, never a question. It raises the stakes with a person, a "
               "rival or money ('The White House wants it back.', 'Workers pay the bill.'), "
               "never background or a definition.\n"
               "3. WHAT HAPPENED: 2-3 lines, who said or did what, with one more figure, "
               "each line an action (who did what). Never open on backstory ('Back in', 'Last "
               "year', 'Founded in', '<company> is a ...'). Everyday words, never jargon "
               "like 'free cash flow'.\n"
               "4. THE ANSWER: the reason behind the twist, said plainly, by about second 18.\n"
               "5. YOUR MONEY: one line on what it changes for a paycheck, prices, a loan or "
               "a 401(k). Explain, never advise.\n"
               "6. LAST SENTENCE: short, repeating the opening's subject or number, written "
               "to run straight into the FIRST sentence as one thought when the Short "
               "replays (last: 'All of it, in one number.' then first: '<company> lost "
               "<amount> in one day.'). It is a NEW sentence: never the first sentence "
               "repeated. Never say 'loop', 'looping', 'again' or 'back to "
               "the start': the replay must feel natural. "
               "No greeting, no sign-off, no 'subscribe'."),
}


def spoken_lines(sc: dict) -> str:
    return " ".join(s.get("narration") or "" for b in sc.get("beats", []) for s in b.get("shots", []))


def first_sentence(sc: dict) -> str:
    first = next((s.get("narration", "") for b in sc.get("beats", []) for s in b.get("shots", [])
                  if (s.get("narration") or "").strip()), "")
    return sentences(first)[0]


def hook_words(sc: dict) -> int:
    """Words in a script's first sentence."""
    return len(first_sentence(sc).split())


def bare_open(sc: dict, subject: str = "") -> bool:
    """The opening is a number with nobody attached ("Ten percent.", "Seven
    percent, gone.", "Thirty-three percent lost in eleven days."): under 5
    words, or no name and no word of the story's subject (hook 2026-12-11)."""
    import re
    first = first_sentence(sc)
    words = first.split()
    if len(words) < 5:
        return True
    # A capital after the first word is a name ("Nvidia", "U.S.", "FAA").
    named = any(re.match(r"[A-Z]", w) and not set(w.lower().strip(".,!'\"").split("-")) <= NUMBER_WORDS
                for w in words[1:])
    topic = {w for w in re.findall(r"[a-z]{4,}", subject.lower())} - {"stock", "stocks", "news",
                                                                      "today", "market", "price"}
    said = set(re.findall(r"[a-z]{4,}", first.lower()))
    return not (named or topic & said)


NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "thousand", "million", "billion", "trillion",
    "percent", "dollars", "half", "quarter",
}


def names_loop(sc: dict) -> bool:
    """The script says the quiet part out loud ("looping back to $28,000", test
    41813474477): the loop must be heard, never announced."""
    import re
    text = " ".join(s.get("narration", "") for b in sc.get("beats", [])
                    for s in b.get("shots", []))
    return bool(re.search(r"\bloop(s|ing|ed)?\b|back to the (start|beginning)", text, re.I))


def echoes_open(sc: dict) -> bool:
    """The last line is the first line again, word for word (test run
    48781155713, 2026-12-11): a loop by copy-paste, not a sentence that runs
    into the opening."""
    import re
    lines = [s.get("narration", "") for b in sc.get("beats", []) for s in b.get("shots", [])
             if (s.get("narration") or "").strip()]
    norm = lambda t: re.sub(r"[^a-z0-9 ]", "", t.lower()).split()
    return len(lines) > 1 and norm(lines[0]) == norm(lines[-1])


def ends_clean(sc: dict) -> bool:
    """The last sentence is finished (test 2026-11-10 ended on "...comes back
    to a hotter than expected")."""
    lines = [s.get("narration", "") for b in sc.get("beats", []) for s in b.get("shots", [])
             if (s.get("narration") or "").strip()]
    return bool(lines) and lines[-1].rstrip().endswith((".", "?", "!", "%", "\"", "'"))


def loops(sc: dict) -> bool:
    """The last line picks up a word or number from the first, so the Short replays."""
    import re

    lines = [s.get("narration", "") for b in sc.get("beats", []) for s in b.get("shots", [])
             if (s.get("narration") or "").strip()]
    if len(lines) < 2:
        return True
    key = lambda text: {w for w in re.findall(r"[a-z0-9]+", text.lower())
                        if len(w) > 4 or w.isdigit()}
    return bool(key(lines[0]) & key(lines[-1]))


TIGHTEN_PROMPT = """This is the first sentence of a YouTube Short. It runs {n} words; viewers
decide in the first 3 seconds, so it must be 6-9 words.

FIRST SENTENCE: {first}
THE REST OF THE SHORT: {rest}

Write 3 versions of the first sentence, each 6-9 words, as a flat statement that:
- names WHO or WHAT (the person, company or agency),
- keeps the SAME main number, written the same way as above,
- says WHEN in one or two words if the original does ('Thursday', 'this week'),
- says nothing that is not in the original sentence or the rest of the Short.
Drop the detail the rest of the Short already covers.
Return JSON: {{"options": ["...", "...", "..."]}}"""


def tighten_opening(sc: dict, subject: str = "") -> bool:
    """Rewrites only a first sentence over 10 words (test 50280544002: three
    whole-script rewrites all opened with 13-18 words and the last one went
    out). Keeps the main number, so the first shot's stat card still matches,
    and prefers a version that still loops into the last line. False when no
    version passes; the script is then left as it was."""
    import re
    shots = [s for b in sc.get("beats", []) for s in b.get("shots", [])
             if (s.get("narration") or "").strip()]
    first = first_sentence(sc)
    if not shots or len(first.split()) <= 10:
        return True
    nums = lambda t: ({w for w in re.findall(r"[a-z0-9.,]+", t.lower().replace("-", " "))
                       if w.strip(".,") in NUMBER_WORDS or re.search(r"\d", w)}
                      - {"percent", "dollars"})
    rest = " ".join(s["narration"] for s in shots)[len(first):].strip()
    try:
        got = llm.json_call(TIGHTEN_PROMPT.format(n=len(first.split()), first=first,
                                                  rest=rest[:1500]), temperature=0.3)
        options = [str(o).strip() for o in (got or {}).get("options") or [] if str(o).strip()]
    except Exception as exc:  # noqa: BLE001
        log.warning("Opening rewrite unavailable (%s)", exc)
        return False
    old = shots[0]["narration"]
    good = []
    for line in options:
        line = line if line.endswith((".", "!", "%")) else line + "."
        trial = {"beats": [{"shots": [{**shots[0], "narration": old.replace(first, line, 1)},
                                      *shots[1:]]}]}
        if 5 <= hook_words(trial) <= 10 and not bare_open(trial, subject) \
                and (not nums(first) or nums(first) & nums(line)) and not echoes_open(trial):
            good.append((not loops(trial), line))
    if not good:
        log.warning("No shorter opening kept the number; keeping %r", first)
        return False
    line = sorted(good, key=lambda g: g[0])[0][1]
    shots[0]["narration"] = old.replace(first, line, 1)
    sc["word_count"] = sum(len(s["narration"].split()) for s in shots)
    if "full_narration" in sc:
        sc["full_narration"] = " ".join(s["narration"] for s in shots)
    log.info("Opening cut from %d to %d words: %r", len(first.split()), len(line.split()), line)
    return True


def add_follow_line(cfg, sc: dict, seed: str) -> None:
    """A spoken follow line just before the last sentence, so the loop into the
    opening still works (audit 2026-11-10: 6 subscribers from 6,504 views;
    the description's 'subscribe' was the only ask)."""
    import copy
    import random

    lines = cfg.get_path("format.short.follow_lines", []) or []
    shots = [s for b in sc.get("beats", []) for s in b.get("shots", [])]
    if not lines or len(shots) < 3:
        return
    beat = next(b for b in reversed(sc["beats"]) if b.get("shots"))
    extra = copy.deepcopy(shots[-2])
    extra["narration"] = random.Random(seed).choice(lines)
    extra["emphasis"] = "normal"
    beat["shots"].insert(len(beat["shots"]) - 1, extra)
    sc["word_count"] = sc.get("word_count", 0) + len(extra["narration"].split())


def produce_short(cfg, story: dict, workdir: Path) -> dict:
    """One standalone Short on one story: research -> ~30s script -> render."""
    company, language = story["topic"], story.get("language", "en")
    seconds = int(cfg.get_path("format.short.target_seconds", 30))
    wpm = cfg.get_path("format.long.words_per_minute", 150)

    fb = research.build_news(cfg, story)
    warnings = research.validate_news(cfg, fb)
    (workdir / "research.json").write_text(
        json.dumps(fb.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    beat = {**SHORT_BEAT, "intent": SHORT_BEAT["intent"].format(seconds=seconds)}
    tall = portrait(cfg)          # drawn 9:16 from the start, not cropped later
    # Shorts change picture faster than long videos.
    tall["visuals"]["shot_seconds"] = cfg.get_path("format.short.shot_seconds",
                                                   cfg.get_path("visuals.shot_seconds"))
    # The first line decides whether the thumb keeps scrolling: a script whose
    # opening sentence runs long, or is a bare number, is written again (up to twice).
    for attempt in range(3):
        sc = script_mod.write(tall, fb, "", language, beats=[beat],
                              total_words=int(seconds / 60 * wpm))
        # No overrun: Shorts of 21-28 s held 60-110% of viewers, 42-44 s ones
        # 30% (reach report 2026-11-04).
        limit = int(seconds / 60 * wpm)
        bare = language == "en" and bare_open(sc, company)
        if hook_words(sc) <= 10 and not bare and sc["word_count"] <= limit and loops(sc) \
                and not names_loop(sc) and ends_clean(sc) and not echoes_open(sc) \
                and not (language == "en" and foreign_letters(spoken_lines(sc))):
            break
        log.info("Short has a %d-word opening (bare %s), %d words, loop %s; rewriting (%d)",
                 hook_words(sc), bare, sc["word_count"], loops(sc), attempt + 1)
        beat = {**beat, "intent": beat["intent"] + f" YOUR LAST DRAFT RAN {sc['word_count']} "
                f"WORDS WITH A {hook_words(sc)}-WORD FIRST SENTENCE"
                + (f" ('{first_sentence(sc)}', WHICH DOES NOT SAY WHO OR WHAT)" if bare else "")
                + f". THE LIMIT IS {limit} WORDS IN ALL; THE FIRST SENTENCE IS 6-9 WORDS AND NAMES "
                "WHO OR WHAT WITH THE NUMBER, AND NO FULL DATE. THE LAST SENTENCE IS NEW BUT REPEATS "
                "A KEY WORD OR NUMBER FROM THE FIRST. ENGLISH LETTERS ONLY; WRITE FOREIGN "
                "NUMBER UNITS OUT IN ENGLISH."}
    for b_ in sc["beats"]:              # a silent shot in a Short is dead air
        b_["shots"] = [s for s in b_.get("shots", []) if (s.get("narration") or "").strip()]
    if language == "en":
        tighten_opening(sc, company)
    (workdir / "script.json").write_text(
        json.dumps(sc, indent=2, ensure_ascii=False), encoding="utf-8")
    sc, checked = factcheck.check(sc, fb)
    warnings = [*warnings, *checked]
    if language == "en" and (odd := foreign_letters(spoken_lines(sc))):
        # A spare story takes over: a wrong number is worse than another topic.
        raise RuntimeError(f"Script has non-English letters {odd!r}")
    add_follow_line(cfg, sc, company)   # after the fact check: it is not a claim
    shot_list = voice.narrate_shots(
        tall, script_mod.all_shots(sc, int(cfg.get_path("format.short.max_shot_words", 12))),
        workdir, story.get("region"), language)
    assets.gather(tall, shot_list, workdir, company)
    clips, picture, sfx = render.build_picture(tall, shot_list, workdir)
    video = render.concat_with_audio(tall, clips, shot_list, workdir,
                                     render.pick_music(cfg, company), picture=picture, sfx=sfx)
    save_shots(shot_list, workdir)

    best_fact = next((f.get("claim", "") for f in fb.facts if f.get("is_surprising")), "")
    options = seo.titles(cfg, company, story.get("angle", ""), best_fact, language,
                         maxlen=seo.SHORT_TITLE_MAX, style=title_style(),
                         facts=[str(f.get("claim", "")) for f in fb.facts])
    best = options[0]
    keywords = [str(k) for k in story.get("keywords", [])]
    # The on-screen headline is the title itself: written to be understood
    # cold, where the 2-4 word thumbnail text often is not.
    best["title"] = set_title(story.get("title", ""),
                              [str(f.get("claim", "")) for f in fb.facts], best["title"])
    best["title"] = seo.pick_delivered([best["title"], *[o["title"] for o in options[:5]]],
                                       " ".join(s.get("narration", "") for s in shot_list),
                                       maxlen=seo.SHORT_TITLE_MAX)
    if story.get("stock") and "stock" not in best["title"].lower():
        full = f"{story['stock']} Stock: {best['title']}"
        # The old "Why X Stock Moved" fallback said nothing (Arista: 67 views,
        # audit 2026-11-25): a title too long with the prefix keeps its own words.
        if len(full) <= seo.SHORT_TITLE_MAX:
            best["title"] = full
    # Never the same title twice: "Why Google Stock Fell After a $51 Billion
    # Spending Spree" went up twice (audit 2026-11-25, 4 views each).
    best["title"] = seo.unused_title(best["title"], [o["title"] for o in options],
                                     [e.get("title", "") for e in state.load().get("episodes", [])])
    headline = latin_only(screen_headline(best["title"])) or best.get("thumb_text") or company
    short = shorts.standalone(cfg, video, shot_list, workdir,
                              headline, best["title"], language,
                              series=upload.title_series(cfg, best["title"]))
    lead = best.get("summary") or fb.summary
    if story.get("parent_url"):
        lead += f"\n\nWatch the full story: {story['parent_url']}"
    elif story.get("deep_dive"):
        lead += f"\n\nThis week's deep dive: {story['deep_dive']}"
    elif cfg.get_path("format.short.more_line"):
        lead += "\n\n" + str(cfg.get_path("format.short.more_line")).strip()
    short["description"] = seo.description(
        cfg, lead, "",
        [s if isinstance(s, dict) else s.__dict__ for s in fb.sources][:6],
        [company, *keywords], language,
        facts=[str(f.get("claim", "")) for f in fb.facts][:4],
        music=render.music_credit(cfg, company)) + " #shorts"
    short["captions"] = str(captions.srt(shot_list, workdir / "captions.srt"))
    short.update({"company": company, "hook": shot_list[0].get("narration", ""),
                  "tags": seo.tags(company, keywords, language, extra=best.get("searches")),
                  "language": language, "region": story.get("region"),
                  "warnings": warnings, "angle": story.get("angle", ""),
                  "question": best.get("question", ""), "title_style": best.get("style", ""),
                  "queue": story.get("queue", ""),
                  "parent_url": story.get("parent_url", "")})
    (workdir / "metadata.json").write_text(
        json.dumps(short, indent=2, ensure_ascii=False), encoding="utf-8")
    return short


def title_style() -> str:
    """Search titles only. The two styles took turns until the audit of
    2026-12-10 compared them: curious 56 vs search 56.5 median views, so the
    curious ones only gave up search words."""
    return "search"


def screen_headline(title: str) -> str:
    """The on-screen headline of a Short: the title up to its colon or dash
    when the full title is long (titles may run to 70 characters since the
    audit of 2026-12-10; the plate holds three lines)."""
    import re

    head = re.split(r"\s*(?::|\s[-–—]\s)\s*", title, maxsplit=1)[0]
    # The number is the series: never cut it off the screen.
    # A year is not the story's number ("December 2026: 25 Bps").
    figure = lambda t: re.search(r"\d", re.sub(r"\b(19|20)\d\d\b", "", t))
    keeps_number = bool(figure(head)) or not figure(title)
    return head if len(title) > 45 and len(head) >= 12 and keeps_number else title


def desc_lead(meta: dict) -> str:
    return meta["description"].split("\n\n")[0]


def manual_story(cfg, args) -> dict:
    regions = {r["code"]: r for r in cfg.get_path("trending.regions", [])}
    region = (args.region or next(iter(regions), "US")).upper()
    return {
        "topic": args.topic, "company": args.topic,
        "angle": args.angle or f"What is happening with {args.topic}, and why does it matter?",
        "region": region,
        "language": args.language or regions.get(region, {}).get("language", "en"),
        "search_query": args.topic, "wiki_title": "", "keywords": [args.topic],
    }


def candidates_for(cfg, args, n: int, taken: list[str] | None = None) -> list[dict]:
    """Ranked stories: a manual topic, today's trends, or documentary topics."""
    if args.topic:
        return [manual_story(cfg, args)]
    if cfg.get_path("mode", "trending") == "trending":
        from src import trends
        # Spares: about 1 story in 3 fails the 2-trusted-source check (audit
        # 2026-11-27: runs on 21, 23, 24, 25 Nov lost 1-3 Shorts each with only
        # one spare), so ask for three more than needed.
        return trends.pick(cfg, n=max(n + int(cfg.get_path("trending.spares", 3)), 4),
                           taken=taken)
    candidates = topics_or_die(cfg)
    for c in candidates:
        c.setdefault("topic", c.get("company"))
        c.setdefault("language", cfg.get_path("channel.language", "en"))
    return candidates


def long_slot(n: int) -> str:
    """What the nth long video is, after the queue: mostly stories that keep their
    audience for years, with news kept to one in four."""
    return ("evergreen", "history", "evergreen", "news")[n % 4]


def best_short_story(cfg, args) -> dict | None:
    """The weekly long video goes deep on the week's most watched Short: a
    subject viewers have already chosen (audit 2026-11-10: news longs got
    0-51 views while the best Shorts of each week got 300-600)."""
    if args.topic or not cfg.get_path("format.long.from_best_short", True):
        return None
    eps = state.load().get("episodes", [])
    since = datetime.now(upload.ZoneInfo("UTC")) - timedelta(days=7)
    week = [e for e in eps if e.get("kind") == "short" and e.get("video_id")
            and e.get("created_at") and datetime.fromisoformat(e["created_at"]) > since]
    done = {str(e.get("company", "")).lower() for e in eps if e.get("kind", "long") == "long"}
    week = [e for e in week if str(e.get("company", "")).lower() not in done]
    if not week:
        return None
    try:
        ids = [e["video_id"] for e in week][:50]
        views = {v["id"]: int(v["statistics"].get("viewCount", 0)) for v in
                 upload.client().videos().list(part="statistics", id=",".join(ids))
                 .execute().get("items", [])}
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not rank this week's Shorts: %s", str(exc)[:120])
        return None
    best = max(week, key=lambda e: views.get(e["video_id"], 0))
    if views.get(best["video_id"], 0) < int(cfg.get_path("format.long.best_short_min_views", 100)):
        return None
    log.info("Long video follows the week's best Short: %s (%d views)",
             best["company"], views[best["video_id"]])
    topic = best["company"]
    return {"topic": topic, "company": topic,
            "angle": f"The full story behind '{str(best.get('title', topic)).replace(' #shorts', '')}': what happened, "
                     "why, who wins and loses, and what comes next",
            "region": best.get("region", "US"), "language": best.get("language", "en"),
            "search_query": topic, "wiki_title": "", "keywords": [topic],
            "parent_url": f"https://youtu.be/{best['video_id']}",
            "proven_hook": best.get("hook") or str(best.get("title", "")).replace(" #shorts", ""),
            "proven_views": views[best["video_id"]]}


def history_story(cfg, args) -> dict | None:
    """Every format.long.history_every-th long video: a past business story
    already proven at a million views on YouTube."""
    if args.topic:
        return None
    eps = [e for e in state.load().get("episodes", []) if e.get("kind", "long") == "long"]
    if long_slot(len(eps)) != "history":
        return None
    from src import viral
    return viral.history_story(cfg)


def queued(args, kind: str, n: int) -> list[dict]:
    """The next stories from data/queue.yaml not yet uploaded."""
    import yaml

    path = ROOT / "data" / "queue.yaml"
    if args.topic or not path.exists() or not load().get_path("queue.enabled", True):
        return []           # the queue holds the main channel's stories
    used = {e.get("queue") for e in state.load().get("episodes", [])}
    out = []
    for item in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get(kind, []):
        key = f"{kind}:{item['topic']}"
        today = datetime.now().date().isoformat()
        if key in used or str(item.get("not_before", "")) > today \
                or str(item.get("not_after") or "9999") < today:
            continue        # not_after: an event Short that missed its day is dropped
        story = {"company": item["topic"], "region": "US", "language": "en", "wiki_title": "",
                 **item, "queue": key}
        story["history"] = item["topic"] if item.get("history") else ""
        out.append(story)
        if len(out) >= n:
            break
    return out


def set_title(fixed: str, facts: list[str], best: str) -> str:
    """A queued title stands only if the research supports every figure in it."""
    return fixed if fixed and not seo._unsupported_numbers(fixed, " ".join(facts)) else best


def evergreen_story(cfg, args) -> dict | None:
    """Every format.long.evergreen_every-th long video: the next unused topic
    from data/evergreen.yaml, written as an explainer rather than news."""
    import yaml

    path = ROOT / "data" / "evergreen.yaml"
    if args.topic or not path.exists():
        return None
    eps = [e for e in state.load().get("episodes", []) if e.get("kind", "long") == "long"]
    if long_slot(len(eps)) != "evergreen":
        return None
    used = {str(e.get("evergreen", "")).lower() for e in eps}
    for t in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("topics", []):
        if t["topic"].lower() not in used:
            return {"topic": t["topic"], "company": t["topic"], "angle": t["angle"],
                    "region": "US", "language": "en", "search_query": t["topic"],
                    "wiki_title": "", "keywords": list(t.get("search", []))[:4] or [t["topic"]],
                    "evergreen": t["topic"]}
    log.warning("Every evergreen topic has been used: add more to %s", path)
    return None


def todays_kind(cfg, args) -> str:
    """'long' on the weekly long-video day (Sunday), 'shorts' on the others,
    'done' when today's long video is already up (a restarted run)."""
    if args.kind != "auto":
        return args.kind
    day = upload.publish_day(cfg)
    if not upload.is_long_day(cfg, day):
        return "shorts"
    if upload.made_on(state.load().get("episodes", []), day, "long"):
        return "done"
    return "long"


def report(lines: list[str], video_id: str, wanted_public: bool) -> None:
    yt_status = upload.status(video_id)
    if wanted_public and yt_status.get("privacyStatus") != "public":
        lines.append("⚠️ YouTube kept it PRIVATE (status: "
                     f"{yt_status.get('privacyStatus')}). New API projects are locked to "
                     "private until Google approves the API audit form.")
    gate.notify("\n".join(lines), markdown=False)
    log.info("YouTube status for %s: %s", video_id, yt_status)


def evergreen_short(cfg, file: str = "evergreen.yaml",
                    prefix: str = "evergreen-short") -> dict | None:
    """The next topic from data/<file> not yet made as a Short."""
    import yaml

    path = ROOT / "data" / file
    if not path.exists():
        return None
    used = {e.get("queue") for e in state.load().get("episodes", [])}
    for t in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("topics", []):
        key = f"{prefix}:{t['topic']}"
        if key not in used:
            return {"topic": t["topic"], "company": t["topic"], "angle": t["angle"],
                    "region": "US", "language": "en", "search_query": t["topic"],
                    "wiki_title": "", "keywords": list(t.get("search", []))[:4] or [t["topic"]],
                    **({"title": t["title"]} if t.get("title") else {}),
                    "queue": key}
    return None


def with_stock(cfg, args, stories: list[dict]) -> list[dict]:
    """The second Short of the day. format.short.second:
    question (default) - a question people search for: a queued Short, else the
      next evergreen question. Audit 2026-11-04: the question Shorts (AI bubble,
      eggs, gas: 230/93/57 views) beat the single-stock ones (72/31/23).
    stock - the day's biggest stock move, as before.
    money - the next "How X makes money" topic from data/money.yaml (strategy
      2026-11-13: Kalshi held 91% and kept drawing search views)."""
    from src import trends

    second = cfg.get_path("format.short.second", "question")
    if args.topic or second == "none":
        return stories
    # Strategy 2026-11-27: only on format.short.second_days (weekends, when
    # there is little market news); other days are all trending stories.
    only = [d.lower() for d in cfg.get_path("format.short.second_days", []) or []]
    if only and upload.publish_day(cfg).strftime("%A").lower() not in only:
        return stories
    if second == "stock":
        move = trends.stock_move(cfg)
        if move:
            stories.insert(min(1, len(stories)), move)
        return stories
    if any(str(s.get("queue", "")).startswith(("shorts:", "evergreen-short:", "money-short:"))
           for s in stories[:2]):
        return stories                  # a queued question is already in today's two
    question = evergreen_short(cfg, "money.yaml", "money-short") if second == "money" \
        else evergreen_short(cfg)
    if question:
        stories.insert(min(1, len(stories)), question)
    return stories


def lead_of(short: dict) -> str:
    return short["description"].split("\n\n")[0]


def fresh_or_queue(cfg, args, n: int, kinds: tuple[str, ...],
                   taken: list[str] | None = None) -> list[dict]:
    """Today's picks. If the picker fails, a day with queued stories still runs.
    `taken`: today's queued topics, so the picker does not pick them too."""
    try:
        return candidates_for(cfg, args, n, taken)
    except Exception as exc:  # noqa: BLE001
        if not any(queued(args, k, 1) for k in kinds):
            raise
        log.warning("Story picker failed (%s); using the queue", str(exc)[:160])
        return []


# One Short per story (audit 2026-12-11): in 5 days 3 of 15 slots repeated a
# story already told: the Fed decision twice (279 then 79 views), Broadcom
# twice (97, 24), two CPI Shorts on one day. Topic strings differ ("Fed
# December rate decision", "Federal Reserve Rate Decision"), so the picker's
# exact-match cooldown missed them; these compare the subject words.
# Checked on the Shorts of 20 Nov-11 Dec: it catches those and the Nvidia
# and tariff repeats, and leaves "Trump TikTok" vs "Trump tariffs" apart.
REPEAT_STOP = {
    "the", "and", "for", "with", "after", "over", "into", "from", "what", "why", "how", "does",
    "makes", "make", "money", "actually", "news", "today", "latest", "new", "this", "that", "its",
    "stock", "stocks", "market", "markets", "shares", "price", "prices", "trading", "investors",
    "surge", "surges", "jump", "jumps", "rally", "rallies", "drop", "drops", "fall", "falls", "slide",
    "crash", "plunge", "rise", "rises", "soar", "soars", "slump", "rebound", "hits", "hit",
    "results", "earnings", "quarterly", "quarter", "report", "deal", "deals", "record",
    "billion", "million", "trillion", "percent", "dollar", "dollars", "explained", "impact",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "2025", "2026", "2027", "week", "day", "year",
    "layoffs", "jobs", "cuts", "us", "u.s", "tech", "big", "global", "world", "wall", "street",
    "america", "american", "economy",
    # Audit 2026-12-30: series words made "2026 biggest numbers: Trump vs the
    # Fed" the "same story" as "...: the FAA ground stop", and "in" alone dropped
    # a storm story as a repeat of "SpaceX shares placed in Trump Accounts".
    "biggest", "numbers", "number", "in", "of", "on", "to", "at", "by", "an", "as", "is", "it",
    "vs", "up", "or", "be", "out", "off", "are", "was", "has", "his", "her", "who", "will", "amid",
    "against", "about", "more", "than", "not", "all", "their", "before", "during", "under",
}
# Washington and the AI trade are the channel's beat (audit 2026-12-11), not
# one story: sharing only these never makes two stories the same.
REPEAT_COMMON = {"trump", "donald", "white", "house", "congress", "senate", "china", "chinese",
                 "tariff", "tariffs"}

def subject_words(topic: str) -> set[str]:
    import re
    t = topic.lower().replace("federal reserve", "fed").replace("inflation", "cpi")
    words = {w.strip(".'").removesuffix("'s") for w in re.findall(r"[a-z0-9][a-z0-9'.-]*", t)}
    return {w for w in words if len(w) >= 2 and w not in REPEAT_STOP and not w.isdigit()} - {"ai"}

def same_story(a: str, b: str) -> bool:
    shared = subject_words(a) & subject_words(b)
    return len(shared) >= 2 or bool(shared - REPEAT_COMMON)


def drop_repeats(stories: list[dict], hours: int = 48) -> list[dict]:
    """Stories in order, without one that tells the same story as an earlier
    one in the list or as a Short made in the last `hours`."""
    from datetime import timedelta, timezone
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    recent = []
    for e in state.load().get("episodes", []):
        try:
            when = datetime.fromisoformat(e.get("created_at", ""))
        except ValueError:
            continue
        if e.get("kind") == "short" and (when if when.tzinfo else when.replace(tzinfo=timezone.utc)) > cutoff:
            recent.append(e.get("company", ""))
    kept: list[dict] = []
    for s in stories:
        topic = s.get("topic") or s.get("company", "")
        twin = next((t for t in [*recent, *(k.get("topic") or k.get("company", "") for k in kept)]
                     if same_story(topic, t)), None)
        if twin:
            log.info("Skipping %r: same story as %r", topic, twin)
            continue
        kept.append(s)
    return kept


def run_shorts_day(cfg, args) -> int:
    """No long video today: one standalone Short on each of the top stories."""
    n = args.count or int(cfg.get_path("format.short.per_day", 4))
    if not args.count:
        n -= upload.made_on(state.load().get("episodes", []), upload.publish_day(cfg), "short")
        if n <= 0:
            log.info("Today's Shorts are already up")
            return 0
    first = queued(args, "shorts", n)
    stories = with_stock(cfg, args, first + fresh_or_queue(
        cfg, args, n, ("shorts",), [s.get("topic", "") for s in first]))
    if not args.topic:
        stories = drop_repeats(stories)
    return make_shorts(cfg, args, stories[:n], stories[n:], want=0 if args.topic else n)


def refill(cfg, args, n: int, tried: list[str]) -> list[dict]:
    """A second round of picks when the day's list runs out. Between 18 and 30
    Dec 2026, 4 days posted 1-2 Shorts instead of 3: every spare failed its
    research or was dropped as a repeat."""
    try:
        more = candidates_for(cfg, args, n, tried)
    except Exception as exc:  # noqa: BLE001
        log.warning("No second round of stories (%s)", str(exc)[:160])
        return []
    return [s for s in drop_repeats(more) if not any(same_story(s["topic"], t) for t in tried)]


def make_shorts(cfg, args, stories: list[dict], spares: list[dict] | None = None,
                want: int = 0) -> int:
    """One standalone Short per story, each at its own daily slot. A story that
    fails is replaced by the next spare, so one bad story does not lose a Short.
    `want`: how many Shorts the day needs; when the list runs out before that,
    the picker is asked once more (refill)."""
    n = max(len(stories), want)
    tried = [s["topic"] for s in [*stories, *(spares or [])]]
    refilled = not want
    day = upload.publish_day(cfg)
    queue = [*stories, *(spares or [])]
    st = state.load()
    # Slots already given to today's Shorts by an earlier run: a top-up run
    # once stacked three Shorts on 20:00 ET (2026-11-20).
    taken: list = [] if args.no_upload else upload.slots_taken(
        [e.get("video_id") for e in st.get("episodes", [])
         if e.get("day") == day.isoformat() and e.get("kind") == "short"])
    done, failures = [], []

    # Every Short points at the latest long video (audit 2026-11-10: long
    # videos got 0-51 views; Shorts are where the viewers are). Only while long
    # videos are made: with them paused (audit 2026-12-10) every Short sent
    # viewers to the Enron film (7 views, 3% watched); format.short.more_line
    # points them at the Shorts instead.
    deep_dive = state.latest_long_url(st) if cfg.get_path("format.long.days") else ""
    while len(done) < n:
        if not queue and not refilled:
            refilled = True
            queue = refill(cfg, args, n - len(done), tried)
        if not queue:
            break
        story, i = queue.pop(0), len(done)
        company = story["topic"]
        if deep_dive and not story.get("parent_url"):
            story["deep_dive"] = deep_dive
        workdir = ROOT / "output" / f"{datetime.now():%Y-%m-%d}-short-{slug(company)}"
        workdir.mkdir(parents=True, exist_ok=True)
        log.info("Short %d/%d: %s [%s/%s]", i + 1, n, company,
                 story.get("region"), story.get("language"))
        try:
            short = produce_short(cfg, story, workdir)
            if args.no_upload:
                done.append(f"{company} (built, not uploaded)")
                continue
            # Today's news story takes the latest free slot (20:00 ET): since 11 Nov the
            # evening Shorts got 28-945 views (middle ~240), the noon ones 20-155
            # (/youtube audit 2026-11-15). Search-driven money and question Shorts
            # take the earliest.
            lead = not str(story.get("queue", "")).startswith(("money-short:", "evergreen-short:"))
            when = None if args.publish == "now" else upload.day_slot(cfg, "short", day, taken,
                                                                         latest=lead)
            now = when is None          # every slot today has gone: public at once
            taken.append(when)
            sid = upload.upload(cfg, Path(short["path"]),
                                {"title": short["title"][:100], "language": short["language"],
                                 "description": short["description"], "tags": short["tags"]},
                                privacy="public" if now else "private", publish_at=when)
            upload.upload_captions(sid, Path(short["captions"]), short["language"])
            upload.add_to_playlists(cfg, sid, short["language"], company, short["title"],
                                    " ".join(short["tags"]))
            engage.localise(cfg, sid, short["title"], lead_of(short))
            state.record_episode(st, {
                "company": company, "angle": short["angle"], "title": short["title"],
                "region": short["region"], "language": short["language"],
                "video_id": sid, "kind": "short", "day": day.isoformat(),
                "publish_at": when.isoformat() if when else "",
                "warnings": short["warnings"],
                "question": short["question"], "parent_url": short["parent_url"],
                "deep_dive": story.get("deep_dive", ""), "hook": short.get("hook", ""),
                "title_style": short["title_style"], "queue": short["queue"],
            })
            state.save(st)
            lines = [f"✅ Short: {short['title']}", f"https://youtu.be/{sid}",
                     f"{short['region']} · {short['language']}",
                     "Published now" if now else f"Goes public {when:%a %d %b %H:%M}"]
            if short["warnings"]:
                lines.append("Research warnings: " + "; ".join(short["warnings"]))
            report(lines, sid, now)
            done.append(company)
        except Exception as exc:  # noqa: BLE001
            log.exception("Short on %s failed", company)
            failures.append(f"{company}: {type(exc).__name__}: {str(exc)[:200]}")

    if len(done) < n:
        raise RuntimeError(f"{n - len(done)} of {n} Shorts not made — " + " | ".join(failures))
    if failures:
        gate.notify("⚠️ Replaced with a spare story: " + " | ".join(failures), markdown=False)
    log.info("Shorts day done: %s", ", ".join(done))
    return 0


def run(args) -> int:
    cfg = load()
    args.publish = args.publish or cfg.get_path("upload.publish", "now")
    do_gates = not args.no_gates

    if args.reach:
        path = reach.report(cfg)
        print(path.read_text(encoding="utf-8"))
        return 0

    if not args.no_upload:
        engage.post_questions(cfg)

    kind = todays_kind(cfg, args)
    if kind == "shorts":
        return run_shorts_day(cfg, args)
    if kind == "done":
        log.info("Today's long video is already up, and a long day has no Shorts")
        return 0

    # Long day: the long video alone (format.long.with_shorts, 0 = no Shorts).
    n_shorts = 0 if args.no_shorts else int(args.count or cfg.get_path("format.long.with_shorts", 0))
    candidates = fresh_or_queue(cfg, args, 4 + n_shorts, ("long",))
    first = queued(args, "long", 1)
    # Sunday's one long video follows the week's best Short before anything
    # queued, unless the next queued story carries ahead_of_best_short: <date>
    # and that date has not passed (a one-off override, e.g. a story the best
    # Short got wrong; it lapses on its own if that day's run fails).
    today = datetime.now().date().isoformat()
    urgent = first[0] if first and str(first[0].get("ahead_of_best_short") or "") >= today \
        else None
    story = urgent or best_short_story(cfg, args) or (first[0] if first else None) \
        or history_story(cfg, args) \
        or evergreen_story(cfg, args) or candidates[0]
    if story.get("evergreen") or story.get("history"):
        log.info("Not today's news: %s", story["angle"])
    if do_gates and cfg.get_path("gates.topic_approval", False):
        story = gate.topic_gate(cfg, candidates)
    if story is None:
        log.info("No topic approved. Stopping — nothing produced.")
        return 0
    # A story that cannot be made gives way to the next one rather than losing
    # the day's video.
    meta, last_error = None, None
    for story in [story, *[c for c in candidates if c is not story][:2]]:
        company = story["topic"]
        workdir = ROOT / "output" / f"{datetime.now():%Y-%m-%d}-{slug(company)}"
        workdir.mkdir(parents=True, exist_ok=True)
        log.info("Producing %s [%s/%s] -> %s", company, story.get("region"),
                 story.get("language"), workdir)
        try:
            meta = produce(cfg, story, workdir)
            break
        except voice.VoiceError:
            raise                   # the next story would fail the same way
        except Exception as exc:  # noqa: BLE001
            log.exception("Long video on %s failed", company)
            last_error = exc
    if meta is None:
        raise last_error
    shot_list = meta.pop("_shots")
    video = Path(meta["video"])
    # Shorts are their own stories (the next ones down today's list): they
    # outperformed cuts from the long video about five to one. A manual topic
    # has no other stories, so its Shorts are cut from the long video.
    others = with_stock(cfg, args, queued(args, "shorts", n_shorts)
                        + [c for c in candidates if c["topic"] != company])
    short_stories, spare_stories = others[:n_shorts], others[n_shorts:]

    if args.no_upload:
        if n_shorts and not short_stories:
            shorts.build_all(cfg, video, shot_list, workdir, company, n_shorts,
                             meta["language"])
        log.info("Built %s (upload skipped)", video)
        if short_stories:
            make_shorts(cfg, args, short_stories, spare_stories)
        return 0

    # ---- optional review gate -------------------------------------------
    decision = "publish" if args.publish == "now" else "schedule"
    if do_gates and cfg.get_path("gates.final_review", False):
        decision = gate.review_gate(cfg, video, meta, meta["warnings"])
    if decision == "hold":
        log.info("Held at review. File is at %s", video)
        return 0

    day = upload.publish_day(cfg)
    publish_at = upload.day_slot(cfg, "long", day) if decision == "schedule" else None
    if publish_at is None:
        decision = "publish"        # the slot has gone (a late run): public now
    video_id = upload.upload(cfg, video, meta,
                             privacy="public" if decision == "publish" else "private",
                             publish_at=publish_at)
    upload.set_thumbnail(video_id, Path(meta["thumbnail"]))
    upload.upload_captions(video_id, Path(meta["captions"]), meta["language"])
    upload.add_to_playlists(cfg, video_id, meta["language"], company, meta["title"],
                            " ".join(meta["tags"]))
    if meta["series"]:
        upload.add_to_playlist(video_id, cfg.get_path("upload.series_playlist"))
    engage.localise(cfg, video_id, meta["title"], desc_lead(meta), Path(meta["captions"]))
    # A history film also gets a Short that sends viewers to it.
    if story.get("history") and n_shorts:
        short_stories.insert(min(1, len(short_stories)),
                             {**story, "parent_url": f"https://youtu.be/{video_id}"})
        spare_stories = short_stories[n_shorts:] + spare_stories
        short_stories = short_stories[:n_shorts]

    # ---- shorts ----------------------------------------------------------
    short_ids = []
    if n_shorts and not short_stories:
        built = shorts.build_all(cfg, video, shot_list, workdir, company, n_shorts,
                                 meta["language"], f"https://youtu.be/{video_id}")
        # Shorts go out after the long, at their own daily slots.
        after = publish_at or datetime.now(upload.ZoneInfo(
            cfg.get_path("channel.timezone", "Asia/Kolkata")))
        times = [t for t in upload.slots(cfg, "short", len(built) + 4) if t > after]
        for s, when in zip(built, times):
            try:
                direct = decision == "publish"
                sid = upload.upload(cfg, Path(s["path"]),
                                    {"title": s["title"][:100], "language": meta["language"],
                                     "description": s["description"], "tags": meta["tags"]},
                                    privacy="public" if direct else "private",
                                    publish_at=None if direct else when)
                short_ids.append(sid)
            except Exception as exc:  # noqa: BLE001
                log.warning("Short upload failed: %s", exc)

    st = state.load()
    state.record_episode(st, {
        "company": company, "angle": meta["angle"], "title": meta["title"],
        "region": meta["region"], "language": meta["language"],
        "video_id": video_id, "short_ids": short_ids, "kind": "long", "day": day.isoformat(),
        "question": meta["question"], "title_style": meta["title_style"],
        "queue": story.get("queue", ""),
        "evergreen": story.get("evergreen", ""), "history": story.get("history", ""),
        "runtime": meta["runtime"], "warnings": meta["warnings"],
    })
    state.save(st)

    lines = [
        f"✅ {meta['title']}",
        f"https://youtu.be/{video_id}",
        f"{meta['region']} · {meta['language']} · {meta['runtime']}",
        (f"Goes public {publish_at:%a %d %b %H:%M}" if publish_at else "Published now"),
    ]
    if meta["warnings"]:
        lines.append("Research warnings: " + "; ".join(meta["warnings"]))
    report(lines, video_id, decision == "publish")
    if short_stories:
        return make_shorts(cfg, args, short_stories, spare_stories)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic")
    ap.add_argument("--angle", default="")
    ap.add_argument("--region", help="US or MARKETS (with --topic)")
    ap.add_argument("--language", choices=["hi", "en"], help="override narration language")
    ap.add_argument("--publish", choices=["slot", "now"],
                    help="now: public as soon as it uploads; slot: schedule for the next "
                         "publish time. Default: upload.publish in config.yaml")
    ap.add_argument("--count", type=int, default=0,
                    help="how many Shorts to make (default: per_day); with --kind long, the Shorts made alongside it")
    ap.add_argument("--kind", choices=["auto", "long", "shorts"], default="auto",
                    help="auto: long on format.long.days, Shorts otherwise")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--no-gates", action="store_true")
    ap.add_argument("--no-shorts", action="store_true")
    ap.add_argument("--reach", action="store_true")
    args = ap.parse_args()

    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001
        log.exception("Run failed")
        gate.notify(f"❌ {load().get_path('channel.name', 'Terminal Value')} run failed: "
                    f"{type(exc).__name__}: {str(exc)[:500]}",
                    markdown=False)
        return 1


def topics_or_die(cfg):
    from src import topics
    candidates = topics.propose(cfg, n=6)
    if not candidates:
        raise RuntimeError("Topic generator returned nothing")
    return candidates


if __name__ == "__main__":
    sys.exit(main())
