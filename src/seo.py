"""Packaging: titles, description, tags, chapters.

Titles are generated as a set, linted against hard rules, then scored — the
same approach as hooks, because packaging decides whether good research ever
gets watched.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from . import llm
from .config import Config, latin_only

log = logging.getLogger(__name__)

TITLE_MAX = 90          # 70-100 characters rank better in search; the subject
                        # leads, so a truncated title still says what it is
# Audit 2026-12-10: at 40, search's share of views fell 37% -> 23% -> 15% over
# three audits and Shorts titles shrank to a median of 36 characters (SEO
# playbook: 70-100 rank better). The feed still shows about 40, so the subject
# and the number must sit in the first 40 (_names_subject, the prompt).
SHORT_TITLE_MAX = 70
CLICKBAIT = [
    "you won't believe", "shocking", "insane", "destroyed", "exposed", "exposes",
    "destroys", "slams",
    "the truth about", "gone wrong", "!!!",
]

# "Today's Number" Shorts (audit 2026-12-10): only 3 of the 15 newest titles had
# a number on a numbers series, and the "curious" titles (usually number-less)
# got the same median as search titles (56 vs 56.5 views) while giving up the
# search words. Shorts get eight search titles, each carrying the number.
#
# Checked again 2026-12-30: Washington stories whose title names the person or
# agency in the first 40 characters had a median of 300 views (14 Shorts since
# 11 Dec), the others 68 (7). Before the number was required, titles without
# one did better inside the same kind of story (Washington 175 vs 79, the rest
# 61 vs 42). Small samples, so the number is now a preference, not a must.
SHORT_NUMBER_RULE = """- This is a Short. The first 40 characters say WHO did WHAT: the best-known
  person, agency or company in the story and the action ("Trump Sells Red
  Cross Headquarters for $25M", "Senate Confirms 103 Trump Nominees").
- Five of the eight carry the story's key number from the facts ("$2.5
  Trillion", "8%"); three leave it out and state the conflict in plain words.
  Never use a year or a date as the number, and never a side detail."""
# Names viewers of this channel click on, when the story is about them.
POWER = re.compile(r"\b(trump|white house|congress|senate|house (?:democrats|republicans|gop|passes|panel)|"
                   r"supreme court|federal reserve|fed|lutnick|bessent|hassett|powell|faa|ftc|sec|"
                   r"pentagon|treasury|justice department|doj)\b", re.I)
LONG_NUMBER_RULE = """- The title and thumbnail must combine into one idea, so let the thumbnail
  carry the number if the title carries the claim."""
SHORT_STYLES = 'Write all eight as "search" titles by the rules above.'
LONG_STYLES = """Write five
"search" titles by the rules above, and three "curious" ones for the feed: a short
plain question or statement under 60 characters that names the subject and makes
people need the answer, usually with no number ("Can Meta Actually Survive This?",
"Why Buffets Suddenly Disappeared")."""

# Words the title lint already refuses, softened in the summary too ("Nvidia
# breaking news exposes..." shipped in a description, audit 2026-12-10).
SUMMARY_SOFTEN = {"exposes": "shows", "exposed": "revealed", "slams": "criticises",
                  "destroys": "hits", "destroyed": "hit", "shocking": "striking",
                  "insane": "huge"}

TITLE_LANGUAGE = {
    "hi": ("Write the titles in Hindi (Devanagari script). Keep names of people, "
           "companies, countries and products in English/Latin letters when that is "
           "how Indians type them into search (e.g. RBI, Tesla, H-1B)."),
    "en": "Write the titles in English.",
}

TITLE_PROMPT = """Write 8 title options for a YouTube {kind}.

Subject: {company}
The question the video answers: {angle}
Strongest fact in the video: {fact}
Other facts in the video (any number in a title must come from these):
{facts}

{language}

WHAT PEOPLE TYPE INTO YOUTUBE SEARCH about this story (real search
suggestions, most searched first):
{searches}
Use the best-fitting phrase word for word, inside the first 40 characters, in
most of the titles. Leave out phrases that do not match what the video covers.

Rules:
- Between {minlen} and {maxlen} characters: longer titles carry more of the
  words people search for.
- Lead with the exact words people type into YouTube search for this story:
  the name of the person, company, place or event, plus the search word that
  goes with it ("Nvidia stock", "Boeing layoffs", "Fed rate cut",
  "US China trade deal"). Those words must be in the first 40 characters.
- Normal headline capitalisation: capitalise names and the main words. Search
  phrases arrive in lower case; never copy them that way.
- State or imply a specific claim or question. Promise only what the video delivers.
- No ALL CAPS words. No exclamation marks. No "shocking", "insane", "exposed".
- A number in the title is good when it is a real number from the research.
{number_rule}
- Every word must be plain English a viewer understands at a glance. Never
  use jargon or nicknames from the reporting (say "tunnel-boring machines",
  never "moles"). Read the title back: it must make sense to someone who has
  not seen the news.

Vary the strategy across the eight: the claim, the specific number, the open
question, the contradiction, the consequence for an ordinary viewer. {styles}

Return a JSON array of objects:
  title         - the title
  strategy      - which strategy
  style         - "search" or "curious"
  thumb_text    - 2-3 words for the thumbnail, in English (Latin letters). The
                  title already gives the facts; the thumbnail gives the STAKE or
                  the emotion, in words NOT used in the title (e.g. "BEAR MARKET",
                  "WHO PAYS?", "YOUR RATE RISES", "JOBS AT RISK").
  question      - one specific question to pin under the video, inviting viewers to
                  answer from their own life or opinion, in the title's language,
                  never financial advice (e.g. "Has a price rise changed what you buy?")
  thumb_entity  - who or where, 1-2 words, shown small as context ("CHINA",
                  "THE FED", "NVIDIA", "US-CHINA")
  thumb_figure  - one real figure from the research, at most 6 characters
                  ("-94%", "$4B", "37"), that is NOT already in the title, or ""
  summary       - two plain sentences describing the story, in the title's
                  language. The first sentence must START with the main search
                  term (the name of the person, company, place or event): it is
                  the only part of the description viewers see before "more".
                  Write it as a normal sentence with normal capitals ("Rising
                  costs in the US...", never "Rising cost of living usa is...").
                  The first sentence also carries the story's key number when
                  the facts have one. Never write "this video" or "the video"."""


def _lint(title: str, maxlen: int = TITLE_MAX) -> tuple[int, list[str]]:
    issues: list[str] = []
    score = 0
    low = title.lower()
    if len(title) >= maxlen * 2 // 3 and len(title) <= maxlen:
        score += 10                     # long enough to carry search words
    if len(title) > maxlen:
        score -= 20
        issues.append(f"{len(title)} chars (max {maxlen})")
    if len(title) < 12:
        score -= 30
        issues.append("too short")
    for phrase in CLICKBAIT:
        if phrase in low:
            score -= 25
            issues.append(f"clickbait: {phrase!r}")
    if re.search(r"\b[A-Z]{5,}\b", title):
        score -= 15
        issues.append("ALL CAPS word")
    if "!" in title:
        score -= 15
        issues.append("exclamation mark")
    if re.search(r"\d", title):
        score += 8
    # "<X> News:" titles (Quantum News, California Current News, November 23
    # News) got 38-61 views: the phrase names a feed, not the story (audit
    # 2026-12-11).
    if re.search(r"\bnews\s*[:|\-–]", low) or re.match(r"^[^:]{0,40}\bnews\b", low):
        score -= 40
        issues.append("'<X> News' title")
    # Long-video titles under 60 characters miss search words (70-100 rank
    # better, SEO playbook): "Why Trump Tariffs Are Unstoppable Right Now"
    # (43 chars) got 1 view (audit 2026-11-25).
    if maxlen >= TITLE_MAX and len(title) < 60:
        score -= 10
        issues.append(f"{len(title)} chars, short for a long video")
    return score, issues


def unused_title(title: str, options: list[str], used: list[str]) -> str:
    """The first of title, then options, never used before on this channel
    (case and a trailing #shorts ignored); the title itself if all were."""
    norm = lambda t: re.sub(r"\s*#shorts\s*$", "", str(t), flags=re.I).strip().lower()
    seen = {norm(t) for t in used if t}
    for t in [title, *options]:
        if t and norm(t) not in seen:
            return t
    return title


SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or",
               "the", "to", "vs", "with", "from", "is", "its", "over"}
ACRONYMS = {"ai", "ceo", "cfo", "ipo", "gdp", "cpi", "sec", "etf", "ev", "evs", "fbi", "irs",
            "ibm", "amd", "tsmc", "ups", "ftc", "doj", "nyse", "opec", "imf", "usa", "uk", "eu",
            "q1", "q2", "q3", "q4", "s&p", "at&t", "rbi", "idbi", "epfo", "ipl", "hdfc", "sbi",
            "tn", "tnpsc", "tneb", "tvk", "dmk", "lic", "upi", "emi", "gst", "pf", "lpg", "isro"}
SPELLED = {"openai": "OpenAI", "xai": "xAI", "spacex": "SpaceX", "tiktok": "TikTok",
           "youtube": "YouTube", "jpmorgan": "JPMorgan", "coreweave": "CoreWeave",
           "iphone": "iPhone", "chatgpt": "ChatGPT", "paypal": "PayPal", "ebay": "eBay",
           "bytedance": "ByteDance", "linkedin": "LinkedIn"}


def headline_case(title: str) -> str:
    """Search phrases come back in lower case and models copy them. A title that
    is mostly lower case gets headline capitals; a cased one is left alone."""
    words = title.split(" ")
    alpha = [w for w in words if w[:1].isalpha()]
    if not title.isascii() or not alpha:
        return title
    # A mostly cased title still gets its acronyms and stray lower-case words
    # fixed ("Ai trade Sinks With..." shipped on 2026-11-20).
    cased = sum(w[0].isupper() for w in alpha) * 2 >= len(alpha)

    def fix(word: str, first: bool) -> str:
        if word.startswith("#"):
            return word
        m = re.match(r"^([^\w&]*)([\w&.'-]*)(.*)$", word)
        lead, core, tail = m[1], m[2], m[3]
        low = core.lower().rstrip("'s") if core.lower().endswith("'s") else core.lower()
        rest = core[len(low):] if core.lower().startswith(low) else ""
        if low in SPELLED:
            core = SPELLED[low] + rest
        elif low in ACRONYMS and not (cased and low == "ups"):
            core = low.upper() + rest
        elif core.islower() and (first or core not in SMALL_WORDS):
            core = core[:1].upper() + core[1:]
        return lead + core + tail

    return " ".join(fix(w, i == 0) for i, w in enumerate(words))


STOP = {"the", "and", "for", "with", "near", "new", "over", "into", "from", "its",
        "why", "how", "what", "after", "amid", "says", "news"}


def _names_subject(title: str, subject: str) -> bool:
    """The thing people search for must lead: a title that never says what
    it is about cannot rank or be understood in a feed."""
    head = title[:40].lower()
    words = [w for w in re.split(r"[^\w]+", subject.lower()) if len(w) > 2 and w not in STOP]
    return not words or any(w in head for w in words[:3])


def _unsupported_numbers(text: str, evidence: str) -> list[str]:
    """Figures in a title or thumbnail that the research never mentions."""
    plain = evidence.replace(",", "")
    # Whole numbers only: "23" passed because "2023" was in the research
    # (audit 2026-12-11, "November 23 News: ...").
    return [n for n in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))
            if not re.search(rf"(?<![\d.]){re.escape(n)}(?!\d)", plain)]


def titles(cfg: Config, company: str, angle: str, best_fact: str,
           language: str = "en", maxlen: int = TITLE_MAX,
           facts: list[str] | None = None, style: str = "search") -> list[dict[str, Any]]:
    from . import keywords

    facts = [f for f in (facts or []) if f][:12]
    evidence = " ".join(str(x) for x in [company, angle, best_fact, *facts])
    searches = keywords.for_story(company, language, context=evidence)
    short = maxlen <= SHORT_TITLE_MAX
    options = llm.json_call(
        TITLE_PROMPT.format(
            company=company, angle=angle, fact=best_fact, maxlen=maxlen,
            number_rule=SHORT_NUMBER_RULE if short else LONG_NUMBER_RULE,
            styles=SHORT_STYLES if short else LONG_STYLES,
            facts="\n".join(f"- {f}" for f in facts) or "(none)",
            kind=cfg.get_path("format.kind", "documentary"), minlen=maxlen * 2 // 3,
            searches="\n".join(f"- {s}" for s in searches) or "(none found)",
            language=TITLE_LANGUAGE.get(language, TITLE_LANGUAGE["en"])),
        temperature=0.9,
    )
    out = []
    for o in options:
        if not isinstance(o, dict) or not o.get("title"):
            continue
        o["title"] = headline_case(str(o["title"]).strip())
        adj, issues = _lint(o["title"], maxlen)
        if not _names_subject(o["title"], company):
            adj -= 30
            issues.append("subject not named in the first 40 characters")
        # "Today's Number" (strategy 2026-11-27): a Short title carries the
        # story's number when the research has one. The no-upload test of
        # 2026-11-26 shipped "AI Stock Plunge and Fed Rate Pressures" while the
        # script opened on "12 percent". -40, not -15 (audit 2026-12-10): -15
        # still passed the -20 style filter below, so number-less titles won.
        # -10 since 2026-12-30: see SHORT_NUMBER_RULE.
        if short and not re.search(r"\d", o["title"]) \
                and re.search(r"\d", " ".join(facts)):
            adj -= 10
            issues.append("no number, though the research has one")
        if short and POWER.search(f"{company} {angle}") and not POWER.search(o["title"][:40]):
            adj -= 25
            issues.append("the person or agency is not in the first 40 characters")
        # The searched phrase in the first 40 characters (audit 2026-12-11:
        # "The Fed Just Ruined Hopes for Cheap Debt" missed "fed rate", the
        # phrase people typed that day; search is down to 12% of views).
        head = o["title"][:40].lower()
        if any(s.lower() in head for s in searches[:3]):
            adj += 15
        elif searches and not any(s.lower() in o["title"].lower() for s in searches):
            adj -= 15
            issues.append("no searched phrase")
        made_up = _unsupported_numbers(o["title"], evidence)
        if made_up:
            adj -= 60
            issues.append(f"number not in research: {', '.join(made_up)}")
        o["thumb_text"] = latin_only(o.get("thumb_text", "")) or latin_only(company)
        o["thumb_entity"] = latin_only(str(o.get("thumb_entity", "")))[:16]
        o["thumb_figure"] = latin_only(str(o.get("thumb_figure", "")))[:6]
        if _unsupported_numbers(o["thumb_figure"], evidence):
            o["thumb_figure"] = ""
        out.append({**o, "lint_score": adj, "issues": issues})
    if not out:
        raise RuntimeError("Title generator returned nothing usable")
    out.sort(key=lambda t: (len(t["title"]) <= maxlen,     # the limit comes before everything
                            t.get("style") == style and t["lint_score"] > -20,
                            t["lint_score"], len(t["title"])), reverse=True)
    for t in out:
        t["searches"] = searches
        t["summary"] = _clean_summary(t.get("summary", ""))
        t["summary"] = _proper_case(t["summary"], company, facts)
        if short:
            t["summary"] = _number_first(t["summary"], best_fact, facts)
        t["summary"] = t["summary"][:1].upper() + t["summary"][1:]
    return out


def _number_first(summary: str, fact: str, facts: list[str] | None = None) -> str:
    """The number inside the first 125 characters, the part a Short's
    description shows (Shorts playbook). None of the 12 newest descriptions had
    it there (audit 2026-12-11): a later sentence with a figure moves up, or
    the video's strongest fact leads when no sentence has one."""
    if re.search(r"\d", summary[:125]):
        return summary
    sentences = re.split(r"(?<=[.!?])\s+", summary.strip())
    for i, s in enumerate(sentences[1:], 1):
        if re.search(r"\d", s):
            return " ".join([s, *sentences[:i], *sentences[i + 1:]])
    # The strongest fact, else the first short fact with a figure (test run
    # 48786152459: the strongest fact had no number).
    for f in [fact, *(facts or [])]:
        f = str(f or "").strip()
        if re.search(r"\d", f) and len(f) <= 160 and "date of the report" not in f.lower():
            return f"{f.rstrip('.')}. {summary}"
    return summary


def _clean_summary(text: str) -> str:
    """The description's first lines. A second sentence that starts "The video
    investigates..." is dropped (a lone one loses the words instead), and the
    clickbait words the title lint refuses are softened (audit 2026-12-10)."""
    sentences = re.split(r"(?<=[.!?])\s+", str(text).strip())
    about = re.compile(r"^(this|the) video (\w+ )?", re.I)
    kept = [s for s in sentences if not about.match(s)]
    if not kept:
        kept = [about.sub("", s) for s in sentences]
    out = " ".join(s for s in kept if s).strip()
    for word, plain in SUMMARY_SOFTEN.items():
        out = re.sub(rf"\b{word}\b", plain, out, flags=re.I)
    return out


def _proper_case(text: str, company: str, facts: list[str] | None = None) -> str:
    """Names copied from a lower-case search phrase get their capitals back:
    "Arista networks stock climbed", "cost of living usa" (2026-11-04 uploads)."""
    if company and not company.islower():
        text = re.sub(re.escape(company), company, text, flags=re.I)
    # Names the research writes with a capital in mid-sentence, and never in
    # lower case, get it back too: "Federal reserve rate explained..." opened
    # a description on 2026-12-10 ("The Federal Reserve raised..." in the facts).
    names: dict[str, str] = {}
    lower: set[str] = set()
    sentences = [x for f in facts or [] for x in re.split(r"(?<=[.!?:;])\s+", str(f))]
    for sentence in sentences:
        for i, w in enumerate(re.findall(r"[A-Za-z][A-Za-z'-]+", sentence)):
            if w.islower():
                lower.add(w)
            elif i and w[0].isupper() and w[1:].islower() and len(w) > 2 \
                    and w.lower() not in SMALL_WORDS:
                names.setdefault(w.lower(), w)
    for low, word in names.items():
        if low not in lower:
            text = re.sub(rf"\b{re.escape(low)}\b", word, text)
    # re.I: a summary opened "Ai bubble market concerns..." (audit 2026-12-10)
    # because only lower-case "ai" was matched.
    return re.sub(r"\b(usa|uk|ai|fed|rbi|ceo|ipo|gdp)\b",
                  lambda m: m[1].upper() if m[1].lower() != "fed" else "Fed", text,
                  flags=re.I)


def chapters(cfg: Config, shots: list[dict], subject: str = "") -> str:
    """Chapter marks at beat boundaries. YouTube needs 00:00 as the first.
    Each label carries the subject: keyword-rich chapters are what search and
    the key-moments panel match (SEO playbook)."""
    subject = subject.strip()[:40]
    labels = {b["id"]: b.get("label", b["id"].replace("_", " ").capitalize())
              for b in cfg.get_path("structure.beats", [])}
    labels.update(cfg.get_path("labels.chapters", {}) or {})
    lines, t, seen = [], 0.0, set()
    for shot in shots:
        beat = shot.get("beat")
        if beat and beat not in seen:
            seen.add(beat)
            label = labels.get(beat, beat)
            if subject and subject.lower() not in label.lower():
                label = f"{label}: {subject}"
            lines.append(f"{int(t)//60:02d}:{int(t)%60:02d} {label}")
        t += float(shot.get("duration", 5))
    # YouTube ignores chapters unless there are at least three, 10s+ apart.
    return "\n".join(lines) if len(lines) >= 3 else ""


def hashtags(cfg: Config, keywords: list[str], language: str, text: str = "") -> str:
    """Three, because only the first three show above the title: the subject, its
    category, and what the channel is. Specific tags reach people looking for that
    subject; "#viral" and the like only blur what the video is about."""
    from . import upload

    tags = []
    # Phrases with figures in them make unreadable hashtags (#Rbi550Repo).
    keywords = [k for k in keywords if not re.search(r"\d", k)] or keywords
    # The first short phrase, the subject; long ones make unreadable tags.
    # At most 2 words / 20 letters: "#CybersecurityStocksVulnerability" pushed
    # a Short's hashtag line past YouTube's 60 characters (audit 2026-12-10).
    letters = lambda k: len(re.sub(r"[^0-9A-Za-zऀ-ॿ]", "", k))
    short = [k for k in keywords if len(k.split()) <= 2 and letters(k) <= 20]
    # Else the first two words of the subject ("cybersecurity stocks").
    short = short or [" ".join(k.split()[:2]) for k in keywords
                      if letters(" ".join(k.split()[:2])) <= 20]
    for k in short[:1] or keywords[:1]:
        # headline_case, not str.title(): .title() made #RbiRepoRateDecision
        # and #AiStocks (audit 2026-11-25).
        word = re.sub(r"[^0-9A-Za-zऀ-ॿ]", "",
                      " ".join(w[:1].upper() + w[1:] for w in headline_case(k).split())
                      if k.isascii() else k)
        if word and f"#{word}" not in tags:
            tags.append(f"#{word}")
    names = cfg.get_path("upload.hashtags", {}) or {}
    topic = next((names[n] for n in upload.topic_playlists(cfg, text, *keywords)
                  if n in names), cfg.get_path("upload.hashtag_default", "#business"))
    if topic not in tags:
        tags.append(topic)
    # The third tag says what the channel is; upload.hashtag_channel overrides
    # the generic #businessnews (audit 2026-11-25).
    tags.append({"hi": "#hindinews"}.get(
        language, cfg.get_path("upload.hashtag_channel", "#businessnews")))
    # " #shorts" is appended after these: keep the whole line within 60.
    while len(" ".join(tags)) > 51 and len(tags) > 1:
        tags.pop(0)
    return " ".join(tags)


def description(cfg: Config, summary: str, chapter_text: str, sources: list[dict],
                keywords: list[str], language: str = "en", facts: list[str] | None = None,
                credits: str = "", tags_extra: list[str] | None = None,
                topic_text: str = "", music: str = "") -> str:
    """Built from parts rather than generated: the sources and the disclosure
    must be exact, and a model asked to copy them verbatim sometimes does not.
    Order: summary, chapters, key facts, call to action, sources, credits,
    disclosure, then the hashtags last."""
    heads = cfg.get_path("labels.description", {}) or {}
    parts = [summary.strip()]
    if chapter_text:
        parts.append(heads.get("chapters", "CHAPTERS") + "\n" + chapter_text)
    # "The date of the reporting is Friday, December 11, 2026." is not a fact
    # about the story (test run 48781155713).
    facts = [f.strip() for f in (facts or []) if f and f.strip()
             and not re.search(r"\bdate of (the )?(report|reporting|publication)\b", f, re.I)]
    if facts:
        # The facts the video is built on: real words for search to match,
        # and the viewer can check them against the sources below.
        label = {"hi": "मुख्य तथ्य"}.get(language, "KEY FACTS")
        parts.append(label + "\n" + "\n".join(f"• {f}" for f in facts[:7]))
    if cfg.get_path("channel.cta"):
        links = [str(x) for x in cfg.get_path("channel.links", []) or [] if x]
        # A link the summary already carries (format.short.more_line) is not
        # repeated: the subscribe link showed twice on 2026-12-10.
        links = [x for x in links
                 if not any(u in summary for u in re.findall(r"https?://\S+", x))]
        parts.append("\n".join([cfg.get_path("channel.cta").strip(), *links]))

    lines = []
    for s in sources[:12]:
        title, url = s.get("title", "Source"), s.get("url", "")
        # News-aggregator redirect links run to hundreds of characters.
        lines.append(f"- {title}" + (f" — {url}" if url and len(url) < 120 else ""))
    if lines:
        parts.append(heads.get("sources", "SOURCES") + "\n" + "\n".join(lines))
    if credits:
        parts.append("IMAGE CREDITS\n" + credits)

    if music:
        parts.append(music)
    parts.append(cfg.get_path("channel.disclosure", "").strip())
    # The topic tag matches the story's subject and keywords, not the summary:
    # a TikTok settlement Short got #interestrates from a passing mention of
    # rates (audit 2026-12-10).
    tail = hashtags(cfg, keywords + list(tags_extra or []), language, topic_text)
    body = "\n\n".join(p for p in parts if p)
    # Trim the body, never the hashtags: they must close the description.
    return body[:4880 - len(tail)] + "\n\n" + tail


def tags(company: str, keywords: list[str], language: str = "en",
         extra: list[str] | None = None) -> list[str]:
    """A handful of distinct terms. Tags barely affect ranking any more; the
    old "<topic> explained / news / hindi" variants only padded the list.
    `extra` (search phrases in the channel's own script) goes first."""
    base = [*(extra or [])[:10], company, *keywords[:6]]
    base.append("news explained")
    if language == "hi":
        base += ["hindi news"]
    out, total, seen = [], 0, set()
    for t in base[:14]:
        t = str(t).strip()[:60]
        if not t or t.lower() in seen:
            continue
        if total + len(t) + 1 > 480:
            break
        seen.add(t.lower())
        out.append(t)
        total += len(t) + 1
    return out


DELIVERS_PROMPT = """A viewer clicks a video because of its title and leaves if
the video is about something else. Below is what the video actually says, then
candidate titles. For each title, answer whether the narration delivers what
the title promises: the same subject, and an answer to the question it asks.
A title about grocery prices is NOT delivered by narration mostly about
childcare or health insurance, even if both are "cost of living". A title that
names a company, person or agency is delivered only when the narration is
mainly about that name: "Why Is Wall Street Dumping Nvidia?" is NOT delivered
by narration mostly about cybersecurity stocks that mentions chip makers once.

NARRATION:
{narration}

TITLES:
{titles}

Return JSON: {{"delivers": [true or false for each title, in order]}}"""


FROM_SCRIPT_PROMPT = """Write one YouTube Shorts title for the narration below.
Rules: at most {maxlen} characters; the subject (who or what) in the first 40 characters; the
narration's main number written in digits (9, 3.7%, $120 Billion); say only what the narration
says, nothing from outside it; no clickbait words; Title Case.
Return JSON: {{"title": "..."}}

NARRATION:
{narration}"""


def title_from_script(narration: str, maxlen: int) -> str:
    """A title written from the script itself, for when no title option matches
    it. Empty when the model fails or breaks the length or number rule."""
    try:
        got = llm.json_call(FROM_SCRIPT_PROMPT.format(maxlen=maxlen, narration=narration[:3000]),
                            temperature=0.2)
        title = str((got or {}).get("title") or "").strip().strip('"')
    except Exception as exc:  # noqa: BLE001
        log.warning("Title from script unavailable (%s)", exc)
        return ""
    return headline_case(title) if title and len(title) <= maxlen and re.search(r"\d", title) else ""


def pick_delivered(candidates: list[str], narration: str, maxlen: int = 0) -> str:
    """The first title the script really delivers (review of 2026-11-04: a
    queued groceries title went out on a script about other household costs).
    One model call checks all of them; if it fails, the first title stands."""
    titles = [t for t in dict.fromkeys(candidates) if t]
    if len(titles) < 2 or not narration.strip():
        return titles[0] if titles else ""
    try:
        got = llm.json_call(DELIVERS_PROMPT.format(
            narration=narration[:6000],
            titles="\n".join(f"{n}. {t}" for n, t in enumerate(titles, 1))), temperature=0.0)
        marks = list((got or {}).get("delivers") or [])
    except Exception as exc:  # noqa: BLE001
        log.warning("Title check unavailable (%s)", exc)
        return titles[0]
    for title, ok in zip(titles, marks):
        if ok is True or str(ok).lower() == "true":
            if title != titles[0]:
                log.warning("Title %r does not match the script; using %r", titles[0], title)
            return title
    # Reach 2026-12-17: "Stellantis: 1,900% Sales Jump Explained by Carvana
    # Buyout" went out on a script about nine plants halting production (19
    # views). With maxlen set, a title is written from the script instead.
    own = title_from_script(narration, maxlen) if maxlen else ""
    if own:
        log.warning("No title option matched the script; wrote %r from it", own)
        return own
    log.warning("No title option matched the script; keeping %r", titles[0])
    return titles[0]
