"""Trending-topic discovery.

Pulls what people are searching for and reading right now in each priority
region, then has the model choose the one story worth a video. Regions and
their weights live in config.yaml under `trending`.

Sources (all keyless):
  - Google Trends daily search trends, per country
  - Google News top stories, per country
  - Google News search, for regions Trends does not cover (China)
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests

from . import llm, state
from .config import Config

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (compatible; TerminalValue/1.0)"
HT = "{https://trends.google.com/trending/rss}"


def _get(url: str, params: dict | None = None) -> ET.Element | None:
    try:
        r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        return ET.fromstring(r.content)
    except Exception as exc:  # noqa: BLE001
        log.warning("Feed failed %s: %s", url, exc)
        return None


def _traffic(text: str) -> int:
    """'20,000+' -> 20000"""
    digits = "".join(c for c in (text or "") if c.isdigit())
    return int(digits) if digits else 0


def search_trends(geo: str, limit: int = 10) -> list[dict[str, Any]]:
    root = _get("https://trends.google.com/trending/rss", {"geo": geo})
    out: list[dict[str, Any]] = []
    if root is None:
        return out
    for item in root.iter("item"):
        news = [
            f"{n.findtext(HT + 'news_item_title', '')} ({n.findtext(HT + 'news_item_source', '')})"
            for n in item.findall(HT + "news_item")
        ]
        out.append({
            "term": item.findtext("title", "").strip(),
            "searches": _traffic(item.findtext(HT + "approx_traffic", "")),
            "headlines": news[:3],
        })
    out.sort(key=lambda t: t["searches"], reverse=True)
    return out[:limit]


def news_headlines(hl: str, gl: str, query: str | None = None,
                   limit: int = 12) -> list[dict[str, str]]:
    """Top stories for a country, or a search when `query` is given."""
    ceid = f"{gl}:{hl.split('-')[0]}"
    params = {"hl": hl, "gl": gl, "ceid": ceid}
    if query:
        url = "https://news.google.com/rss/search"
        params["q"] = query
    else:
        url = "https://news.google.com/rss"
    root = _get(url, params)
    out: list[dict[str, str]] = []
    if root is None:
        return out
    for item in root.iter("item"):
        title = item.findtext("title", "").strip()
        source = item.findtext("source", "").strip()
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3]
        out.append({"title": title, "source": source,
                    "date": item.findtext("pubDate", ""),
                    "url": item.findtext("link", "")})
        if len(out) >= limit:
            break
    return out


def gather(cfg: Config) -> list[dict[str, Any]]:
    """One block of raw signals per configured region."""
    blocks = []
    for region in cfg.get_path("trending.regions", []):
        code = region["code"]
        block: dict[str, Any] = {
            "region": code, "name": region.get("name", code),
            "weight": region.get("weight", 0.5),
            "language": region.get("language", "en"),
            "searches": [], "headlines": [],
        }
        if region.get("trends_geo"):
            block["searches"] = search_trends(region["trends_geo"])
        news = region.get("news") or {}
        if news:
            block["headlines"] = news_headlines(
                news.get("hl", "en-US"), news.get("gl", "US"), news.get("query"))
        log.info("Trends %s: %d searches, %d headlines",
                 code, len(block["searches"]), len(block["headlines"]))
        blocks.append(block)
    return blocks


US_AUDIENCE = "the United States"
US_RULES = """- Choose American and global business stories: markets, big tech and AI,
  the Fed, tariffs, giant deals and IPOs, and the companies behind them. A
  foreign story qualifies when it moves world markets or American money.
- What this channel's viewers watch most (audit 2026-11-10): MARKET SHOCKS
  with a big number (a $2.5T AI sell-off: 619 views, a 5.5% market fall),
  the AI bubble and AI money, and giant deals or rulings that hit a famous
  company (Reliance, SpaceX, IDBI: 170-540 views). Rank these first.
- Shorts 4-13 Nov (/youtube analyze 2026-11-16): the winners were Nvidia and
  AI stories with a named leader or a big number (Nvidia in the White House:
  952 views; Jensen Huang: 463), Washington power stories (Kevin Hassett: 574)
  and national disruptions that hit ordinary Americans (FAA ground stop,
  13,000 flights: 1,025 views, 84% watched). Rank these first.
- Rank last: oil and Middle East supply stories (72-87 views, 43% watched),
  a lesser-known single company's stock move (Arista: 67), and small index
  moves told as a recap (Nasdaq down 2.9%: 61).
- Audit 2026-11-20, rank last as well: routine earnings recaps of a
  familiar retailer or media company (Target 1 view, Disney 9, Home Depot
  36), video-game business stories (GTA 6 sales and price: 0-15 views),
  and a generic "AI trade" or market-mood recap without one named trigger
  (0-41 views). A single dramatic event with a named person, company or
  agency and a big number is what this audience watches.
- Everyday price explainers ("why is X so expensive") did worst (27-95
  views): choose one only when that price is itself today's big news.
- Strategy 2026-11-27: the channel is one daily series, "Today's Number",
  about the day's biggest AI and Big Tech money move (Nvidia, the AI
  sell-off, data centres, Fed and tariff shocks hitting US markets). Among
  stories of similar size, the one inside that niche wins. Every pick needs
  a named company, person or agency AND one big number for the first line.
- Audit 2026-12-10 (Short medians by cluster): Nvidia or Jensen Huang 137
  views, Washington against business (the White House, the Fed chair race,
  tariffs, Congress hearings, an agency like the FAA hitting a famous company
  or ordinary Americans) 123, generic AI or Big Tech news with no single
  name 49, price explainers 45, games 15.
- Audit 2026-12-11 (Shorts 1 Nov-11 Dec): Washington against business
  (Trump, the White House, Congress, the Fed chair race, an agency taking on
  a company) is now the best cluster at 153 views; Nvidia has worn out (462
  in mid-November, 109 since 24 Nov). Rank FIRST a named person or agency
  of Washington clashing with business or moving money, with one number.
  It must still be a MONEY story: a company, a market, prices, taxes or
  jobs at stake (a federal shutdown of organ-transplant groups is not; test
  run 48786152459). At most ONE Nvidia or Jensen Huang story in any two days; skip Nvidia when
  it was covered yesterday. Rank LAST, with the clusters below: a Fed or
  economic data release with no named person (60 views; "Trump vs Powell"
  is fine, "CPI rose 0.3%" is not), a preview of an event due later ("ahead
  of the Fed"), company results (42), market or sector recaps (61) and deals
  or layoffs (52).
- Audit 2026-12-30 (Shorts of 19-26 Dec), and it outranks the rules above:
  stories about POWER IN WASHINGTON had a median of 333 views, everything
  else 91. The winners: 103 Trump nominees confirmed (1,042), Howard Lutnick's
  testimony (893), the disputed $25M Red Cross headquarters sale (746), House
  Democrats hiring a counsel to look into Trump's business deals (403), a $6B
  arms package (392), the secret 40-minute review of a federal rule (359), the
  farm bill (349). Rank FIRST a named person, agency or chamber of Washington
  using its power: a deal, a sale, a hearing, a signing, a confirmation, a
  court order, with one number and somebody who objects. At least half of the
  stories you return should be of this kind when the signals have them.
  Rank LAST: data leaks abroad (40), commodity tariffs with no company
  viewers know (47), visa statistics (73), bank or sector falls (91), and
  city or state budgets.
- One Short per story: never pick an event, company or data release that the
  covered list already has from the last two days, even under another name
  ("Fed decision" = "Federal Reserve rate decision"), unless a new number
  has broken since.
- The named-leader test: the first line can say who did what and the number
  ("Jensen Huang lost $X", not "AI stocks fell"). All five of the channel's
  best Shorts pass it. Skip a story that cannot.
- Never bend a story into the niche. A cybersecurity story is a cybersecurity
  story: putting Nvidia in its title ("Why Is Wall Street Dumping Nvidia?",
  audit 2026-12-10) misleads viewers and YouTube suppresses mismatches.
- Rank last as well: single earnings recaps of lesser-known companies
  (CrowdStrike 23 views, Salesforce 28) and India-only stories (India is 4%
  of this channel's views).
- Frame the story around the size of the money and what happens next. A big
  open question beats a recap."""

PICK_PROMPT = """You are the commissioning editor of a YouTube explainer channel
whose audience is in {audience}. Today is {today}. Choose the {n} best stories
for today's video from the live signals below.

How to rank:
{rules}
- Region weight: {weights}.
- Prefer stories that are BOTH searched and covered by several outlets today.
- We cover a viral video's subject from our own reporting and never reuse the
  video, its script or its title.
- Prefer stories with a "why" worth explaining for {minutes} minutes: a
  decision, a number, a conflict of interests, a consequence. A bare sports
  score, a film trailer, a celebrity birthday or a single-word search with no
  story behind it is not a video.
- The story must be explainable from what reputable outlets have already
  reported. Nothing that is still only rumour.

Never choose (these are unsafe to cover without a human editor):
{avoid}

What this channel's own viewers watched most (same kinds of subject do well;
never repeat the story itself):
{own}

Already covered recently, do not repeat:
{covered}

LIVE SIGNALS
{signals}

Return a JSON array of {n} objects, best first:
  topic         - short English name of the story, as a headline writer would label it
  region        - one of: {codes}
  angle         - the one question the video answers, in one sentence
  why_trending  - what happened in the last 24-48 hours
  search_query  - 3-6 English words that find news coverage of exactly this story
  wiki_title    - English Wikipedia article title for the main person/place/organisation, or ""
  keywords      - 6-10 search keywords people would type for this story
  score         - 0-100"""


def _as_list(reply: Any) -> list[dict[str, Any]]:
    """Models sometimes wrap the array in an object, or return one story alone."""
    if isinstance(reply, dict):
        if reply.get("topic"):
            return [reply]
        reply = next((v for v in reply.values() if isinstance(v, list)), [])
    return [r for r in reply if isinstance(r, dict)] if isinstance(reply, list) else []


def blocked(cand: dict[str, Any], words: list[str]) -> str:
    """The first banned word in a story's text, or "". A hard stop behind the
    model's own judgement, which has let a congressional race through."""
    text = " ".join(str(cand.get(k, "")) for k in
                    ("topic", "angle", "why_trending", "search_query", "keywords")).lower()
    return next((w for w in words if re.search(rf"\b{re.escape(w.lower())}\b", text)), "")


STOCK_PROMPT = """Choose today's best stock move for a 28-second YouTube Short for
American viewers. People search "<company> stock" the moment such news breaks, and
big channels ignore smaller names.

Headlines from the last day:
{headlines}

Choose ONE real, listed US company:
- smaller or mid-sized: not Apple, Microsoft, Nvidia, Amazon, Alphabet, Meta or Tesla
- the share price moved sharply for a clear reported reason
- not a penny stock, a crypto token or a takeover rumour
- not any of these, already covered: {covered}

We explain what happened and why. We never say whether to buy, sell or hold.

Return one JSON object:
  company       - the name viewers search, 1-2 words
  angle         - the one question the Short answers
  search_query  - 3-6 words that find reporting on exactly this
  why_trending  - what happened"""


def stock_move(cfg: Config) -> dict[str, Any] | None:
    """Today's stock story for a Short, or None: this is a bonus, never a reason
    to lose a run."""
    query = ('"stock soars" OR "stock plunges" OR "shares surge" OR "shares tumble" '
             'OR "shares jump" OR "stock falls" when:1d')
    try:
        heads = news_headlines("en-US", "US", query, limit=30)
        covered = state.covered_companies(state.load(), cfg.get_path("trending.cooldown_days", 10))
        pick = llm.json_call(STOCK_PROMPT.format(
            headlines="\n".join(f"- {h['title']} ({h['source']})" for h in heads),
            covered=", ".join(sorted(covered)) or "none"), temperature=0.3)
        name = str(pick.get("company") or "").strip()
        topic = f"{name} stock"
        if not name or topic.lower() in covered:
            return None
        if blocked(pick, cfg.get_path("trending.block_words", []) or []):
            return None
    except Exception as exc:  # noqa: BLE001
        log.warning("Stock pick unavailable: %s", str(exc)[:160])
        return None
    log.info("Stock Short today: %s", topic)
    return {"topic": topic, "company": topic, "stock": name, "region": "MARKETS", "language": "en",
            "angle": pick.get("angle", ""), "search_query": pick.get("search_query") or topic,
            "why_trending": pick.get("why_trending", ""), "wiki_title": "",
            "keywords": [topic, f"{topic} news", f"why is {topic} moving"]}


def own_winners(st: dict[str, Any], limit: int = 6,
                regions: list[str] | None = ("US", "MARKETS")) -> str:
    """Best-performing stories first, from the numbers the weekly report saves
    (only those of `regions`; empty = every region)."""
    eps = [e for e in st.get("episodes", []) if (e.get("stats") or {}).get("views")
           and (not regions or e.get("region") in regions)]
    eps.sort(key=lambda e: e["stats"]["views"], reverse=True)
    return "\n".join(f"- {e['stats']['views']:,} views: {e.get('title', '')}"
                     for e in eps[:limit]) or "- (no numbers yet)"


def pick(cfg: Config, n: int = 4, taken: list[str] | None = None) -> list[dict[str, Any]]:
    """Ranked candidate stories, each tagged with region and narration language.
    `taken`: stories already booked for today (the queue), shown as covered."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    blocks = gather(cfg)
    if not any(b["searches"] or b["headlines"] for b in blocks):
        raise RuntimeError("No trend feeds responded")

    lines: list[str] = []
    from . import viral
    hits = viral.recent(cfg)
    if hits:
        lines.append("## Biggest videos on YouTube this week")
        lines += [f"- VIRAL {v['views']:,} views: {v['title']}" for v in hits]
        lines.append("")
    for b in blocks:
        lines.append(f"## {b['name']} ({b['region']}, weight {b['weight']})")
        for s in b["searches"]:
            heads = "; ".join(h for h in s["headlines"] if h.strip(" ()"))
            lines.append(f"- SEARCHED {s['searches']:,}+: {s['term']} | {heads}")
        for h in b["headlines"]:
            lines.append(f"- NEWS: {h['title']} ({h['source']})")
        lines.append("")

    st = state.load()
    covered = sorted(state.covered_companies(st, cfg.get_path("trending.cooldown_days", 10))
                     | {t.strip().lower() for t in taken or [] if t.strip()})
    regions = {r["code"]: r for r in cfg.get_path("trending.regions", [])}
    tz = ZoneInfo(cfg.get_path("channel.timezone", "Asia/Kolkata"))

    prompt = (
        PICK_PROMPT.format(
            audience=cfg.get_path("trending.audience", US_AUDIENCE),
            rules=str(cfg.get_path("trending.audience_rules", US_RULES)).strip(),
            today=f"{datetime.now(tz):%A %d %B %Y}", n=n,
            minutes=cfg.get_path("format.long.target_minutes", 6),
            weights=", ".join(f"{c} {r.get('weight', 0.5)}" for c, r in regions.items()),
            avoid="\n".join(f"- {a}" for a in cfg.get_path("trending.avoid", [])),
            covered="\n".join(f"- {c}" for c in covered) or "- (nothing yet)",
            own=own_winners(st, regions=cfg.get_path("trending.own_regions", ["US", "MARKETS"])),
            signals="\n".join(lines)[:24000],
            codes=", ".join(regions),
        )
    )
    ranked = []
    for _ in range(3):
        ranked = _as_list(llm.json_call(prompt, temperature=0.4))
        if ranked:
            break
        log.warning("Trend picker reply had no stories; asking again")
    if not ranked:
        raise RuntimeError("Trend picker returned nothing")

    out = []
    for cand in ranked:
        if not cand.get("topic"):
            continue
        hit = blocked(cand, cfg.get_path("trending.block_words", []) or [])
        if hit:
            log.warning("Dropped %r: mentions %r", cand["topic"], hit)
            continue
        if cand["topic"].strip().lower() in covered:
            continue
        region = cand.get("region") if cand.get("region") in regions else next(iter(regions))
        cand["region"] = region
        cand["language"] = regions[region].get("language", "en")
        cand["company"] = cand["topic"]          # the gate and history use this key
        out.append(cand)
    if not out:
        raise RuntimeError("Every trending candidate was already covered")
    log.info("Trending pick: %s [%s/%s] score %s", out[0]["topic"], out[0]["region"],
             out[0]["language"], out[0].get("score"))
    return out
