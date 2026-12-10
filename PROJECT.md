# PROJECT.md: the whole project in one file

> **Read this first when coming back to the project** (for people and for Claude).
> Last updated: **2026-11-10**, after commit `4942e88`.
> - Setup steps are in `SETUP.md`.
> - The reasons for the niche are in `docs/STRATEGY.md`.
> - `README.md` is older. Where it disagrees with this file, this file is right (for example, the cadence).

---

## 1. What this is

This one repo runs two YouTube channels automatically from GitHub Actions. There are no faces, and the videos are made with AI tools.

| | **Terminal Value** (English) | **Bhojpuri AI Comedy** |
|---|---|---|
| Handle | `@terminalvaluedoc` | `@BhojpuriAIComedyShorts` |
| Channel ID | `UCm1uFmKTwjzhIAUeYC0NcZQ` | `UC5QnQWBbS5AVKvgxsZl4V3w` (this was the Tamil channel, rebranded on 2026-11-08) |
| Content | Explainers on US business and market news | Cartoon family comedy skits in Bhojpuri |
| Config | `config.yaml` | `config.yaml`, with `channels/bh.yaml` laid over it (`CHANNEL=bh`) |
| Code path | `main.py` → `src/*` | `main.py --skit` → `src/skit.py` |
| History | `data/history.json` | `data/history.bh.json` |
| Token secret | `YT_REFRESH_TOKEN` | `YT_REFRESH_TOKEN_BH`, falling back to `YT_REFRESH_TOKEN_TA` |

- Owner: Ayush (GitHub `Ayush-Kmr`, private repo `Ayush-Kmr/terminal-value`).
- GitHub `main` is the source of truth. Run `git pull` before working.
- `~/terminal-value` (without git) is an old copy. **Do not edit it.**

## 2. The weekly plan (strategy 2026-11-27; it replaces every earlier cadence)

| Day | English | Bhojpuri |
|---|---|---|
| **Long videos: paused** (audit 2026-12-10; `format.long.days: []`) | None. The last 3 got 10, 4 and 7 views. Restart (`days: [sunday]`) when a Short passes 1,000 views or the channel reaches ~500 subscribers. The year review becomes the "2026's Biggest Numbers" Shorts series, 27–31 Dec. | No long video any more (`days: []` in `channels/bh.yaml`; both compilations got 0 views). |
| **Every day** | **3 "Today's Number" Shorts** at 12:30, 16:15 and 19:30 ET. Weekdays: all trending (AI and Big Tech money first). Weekends: one is a "How Does X Actually Make Money?" Short from `data/money.yaml` (`second: money`, `second_days: [saturday, sunday]`). | **2 skits** every day at 12:30 and 19:30 IST, all from the idea bank (trending-chart skits off, `skit.trending.per_day: 0`). |

How the timing works (`src/upload.py`):
- **`publish_day`:** "today" means channel time now + 4 h. The 03:30 UTC cron really starts at about 11:30 UTC, roughly 8 hours late.
- **`day_slot`:** gives the earliest free slot **on that day only**. If every slot that day has passed, the video goes **public at once**. It never spills into the next day.
- **`made_on`:** counts what was already uploaded for the day, so a restarted run tops the day up instead of doubling it.
- **`is_long_day`:** reads `format.long.days: [sunday]`, then `every_weeks` counted from `week_anchor`. On that day `format.long.with_shorts: 0`.

## 3. Workflows (`.github/workflows/`)

| Workflow | When | What |
|---|---|---|
| `episode.yml` | Daily, cron 03:30 UTC (actually starts about 11:30 UTC), or run by hand | The English channel: a long video or Shorts. Inputs include topic, region and no-upload. |
| `bhojpuri.yml` | Daily, cron 03:30 UTC, or run by hand | The Bhojpuri channel (split out 2026-11-14): skits, or the weekly long video. Own concurrency group; `GEMINI_API_KEY_BH` if set. Inputs: premise, publish, count, no-upload. |
| `watchdog.yml` | Daily 13:00 UTC | Did both channels get their videos today? If not, it restarts what is missing (20 h window). |
| `reach.yml` | Mondays 03:15 UTC | Reach report into `reports/` and the history files. |
| `telegram.yml` | Hourly at :17 | Telegram bot: numbers and pipeline state for both channels. |
| `brand.yml` | By hand | Applies the banner, avatar, watermark, About text and keywords. |
| `publish-now.yml` | By hand | Publishes everything still waiting for its slot. |
| `doctor.yml` | By hand | Tests every API key with one small call. |
| `tags.yml`, `unlist.yml`, `telegram-check.yml` | By hand | Clean tags, unlist a language, send one test Telegram message. |

**Secrets:**
- LLM keys: `GEMINI_API_KEY`, `GROQ_API_KEY`, `XAI_API_KEY`, `OPENAI_API_KEY`.
- Pictures: `CF_ACCOUNT_ID`, `CF_API_TOKEN` (Cloudflare FLUX), `PIXABAY_API_KEY`, `PEXELS_API_KEY` (blank; new keys are paused).
- YouTube: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, `YT_REFRESH_TOKEN_BH` / `_TA`.
- Telegram: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
- Indic voice: `HF_TOKEN`.
- `ELEVENLABS_*` is optional and not used by default.
- **Never type Ayush's keys or passwords into web forms.**

## 4. How an English video is made (`main.py`)

1. **Pick the topic.**
   - `src/trends.py` reads Google Trends and Google News. `US_RULES` ranks market shocks, AI money and giant deals first, and puts price explainers last.
   - `data/queue.yaml` stories go ahead of the automatic picks. On Sunday, `best_short_story` beats the queue.
2. **Research:** `src/research.py` builds a sourced fact base. The script may use only those facts.
3. **Hook:** `src/hooks.py` writes cold opens and scores them.
   - It writes **6 cold opens**. The 6th is the "proven" strategy, built on the best Short's first line, which gets +8 score.
4. **Script and fact check:** `src/script.py` writes the script beat by beat, with shots. `src/factcheck.py` checks it against the research.
5. **Retention edits in `main.py`:**
   - `quick_opening`: the cold open is cut into shots of at most 9 words, so the picture changes within 5 s.
   - `add_long_ctas`: spoken follow asks go in at about 1 and 4 minutes (`format.long.cta_lines`).
   - `add_follow_line`: Shorts get a follow line before their last sentence.
   - `ends_clean`: Shorts with cut-off endings are rewritten.
6. **Voice:** `src/voice.py` uses Kokoro (`scripts/kokoro_tts.py`), with a lexicon in `voice.kokoro.lexicon`.
7. **Pictures:** `src/assets.py` and `src/visuals/` make data cards and use Wikimedia photos and FLUX stills.
8. **Captions and render:** `src/captions.py` makes word-by-word captions. `src/render.py` assembles with ffmpeg. `src/shorts.py` builds the Shorts at 9:16.
9. **Packaging:** `src/seo.py` writes titles, descriptions, tags and chapters ("Label: subject"). `src/thumbnail.py` makes the thumbnail.
10. **Upload:** `src/upload.py` uploads and checks the token matches the channel. `src/engage.py` posts a question comment with a link to the deep dive. Shorts link `state.latest_long_url`.
11. **Report:** Telegram reports the result through `src/gate.py`. The gates are off by default (`gates.*`).

**LLM:** the failover order is Gemini → Groq → Grok → GPT (`src/llm.py`). Gemini often hits its 429 quota, and the Groq fallback works.

## 5. How a Bhojpuri skit is made (`src/skit.py`)

- **Characters** (`channels/bh.yaml`):
  - Lallan Chacha (voice: Rohit)
  - Phoolmati Chachi (voice: Divya)
  - Bablu (voice: Aman)
  - **Fufa Ji** (Rohit, slow and nasal, colour #2F9E44; added on 2026-11-10)
- **Ideas:** these come from `data/bhojpuri_ideas.yaml`, which has dated festival ideas and a `lead:` field (the lead speaks the first line), and from India trending topics.
- **Series:** each lead has a numbered series (`skit.series`).
  - Title format: `head 😂 | <series> भाग N | keyword | phrase`.
  - Series names: ललन चाचा के कांड, चाची के जलवा, बबलू के जुगाड़, फूफा जी.
  - After the punchline, the lead says a follow line, "follow for भाग N+1" (`skit.follow_lines`). The rimshot stays on the punchline.
- **Voice and picture:**
  - Voice: Indic Parler-TTS (`scripts/indic_tts.py`).
  - Pictures: Cloudflare FLUX.
  - Animation: `src/animate.py`, with talking animation and name tags.
  - Captions use the Baloo 2 font. Sound effects come from `scripts/make_sfx.py`. The comedy music beds are by Kevin MacLeod.
- **Weekly long video:**
  - Every skit is archived as an asset of the GitHub release **`skit-archive`** (needs `GH_TOKEN`).
  - On Sunday, `weekly()` compiles 6–24 clips into 16:9 with a blurred background. It adds chapters, a PIL thumbnail and the question "which part was funniest".
- **Language fields** in YouTube are `hi`, because `bho` fails YouTube's validation.

## 6. Where things are

```
main.py                 entry point: --topic --region --kind --count --no-upload --no-shorts --reach --skit --publish
config.yaml             English channel and shared settings (format.long / format.short, upload, voice, trending)
channels/bh.yaml        Bhojpuri overrides: characters, series, skit.*, publish times, About text
channel/voice.md        house voice, pasted into every script prompt
data/                   queue.yaml, evergreen.yaml, bhojpuri_ideas.yaml, history*.json (written by the bot; commits say [skip ci])
src/                    pipeline modules (section 4 and 5)
scripts/                one-off and helper tools (doctor, brand, tokens, TTS runners, watchdog, telegram bot, publish_now)
assets/                 brand art, fonts, music, sfx
reports/                reach reports and newsletter draft (bot-written)
docs/                   STRATEGY.md, SEO-PLAYBOOK.md, BHOJPURI-WEEK-PLAN.md
```

**Local run** (needs a filled-in `.env`):

```bash
.venv/bin/python main.py --no-upload
.venv/bin/python main.py --topic "Fed rate cut" --region US --no-upload
CHANNEL=bh .venv/bin/python main.py --skit --no-upload
```

## 7. Numbers and audit state (2026-11-10)

**English:**
- 75 videos and 6 subscribers (0.09% of 6,504 views in 28 days).
- Long videos get 0–51 views and are 16–24% watched.
- The winners are market-crash, AI-bubble and India-impact Shorts (300–619 views). The best is `aUPucp6nUpQ`, the $2.5T AI sell-off, with 619 views.
- Traffic: 57% Shorts feed, 37% search, 1% suggested.

**Bhojpuri:**
- Median 6 views and 0 comments. The audience was inherited from the Tamil channel.
- Bhojpuri hits elsewhere are live-action family-relation series (e.g. Fufa Ji 3, 18M views) and numbered "Part 2" videos.

**Audit grades:** English **D** (SEO C, performance D, strategy C−, monetisation F). Bhojpuri **F**.

**Shipped from the audit:**
- `aa0788c`, `321c781`, `d8118f9`: follow lines, Bhojpuri series and Fufa Ji, links to the long video, chapter labels, `ends_clean`, skit question comments, and 3 English Shorts tagged.
- `4942e88`: the long-video hook work (proven opening, fast cuts, follow asks at 1 and 4 min).

**Plan for Sunday 15 Nov (English long, $2.5T AI sell-off):**
- Use the Shock/Contradiction hook.
- Only these facts are verified: S&P 500 −4.4%, Dow −1,833 points (−3.4%), Nasdaq −5.5% and 11.9% below its high, about $2.5T wiped off Nasdaq Composite value, and worries over AI infrastructure and data-centre power.

### Audit 2026-11-25 and strategy 2026-11-27
- **English:** 114 videos, 14 subscribers, median 51 views, 10,063 views in 28 days (71% Shorts feed, 23% search, 2% suggested), 50% US. Long videos: median ~20 views, 6-15% left at half-way, 12 of 4,000 watch hours. Grades: SEO C, performance C-, strategy D+, monetisation F; overall **D**.
- **Bhojpuri:** 55 videos, 2 subscribers, median 10 views, skits ~20% watched; unlisted Tamil Shorts out-viewed the comedy. Overall **F**. Minimum-effort trial to ~25 Dec: pause if the skit median is still under 30.
- **Shipped:** 3 Shorts a day at 12:30/16:15/19:30 ET, long every other Sunday from a ≥300-view Short, number-first "Today's Number" opening, weekend money Shorts, AI/Big Tech priority in the picker, no "Why X Stock Moved" fallback, duplicate-title guard, hashtag casing and `#stocks`, long titles under 60 characters penalised; Bhojpuri 2-part titles, channel hashtags, a different weekly title, no trending-chart skits, no long day.
- **Targets for 25 Dec:** English Short median 60+, 25+ subscribers in 28 days; Bhojpuri skit median 30+.

### Audit 2026-12-10 (/youtube audit + ideate)
- **English:** 148 videos, 14 subscribers (+10/−2 in 28 days, 0.12% of 8,148 views), Short median **51.5 → 76** after the 27 Nov strategy, Shorts 54.5% watched. Traffic: Shorts feed 81%, search 15% (was 23%, 37%), suggested 2%. Long videos 4–10 views. Grades: SEO D, performance C, strategy C, monetisation F; overall **D+** (was D). Full report: `reports/audit-2026-12-10.md`.
- **Shipped:** Short titles up to 70 characters with the number required and no "curious" style; summary/hashtag fixes (`#TodaysNumber`); long videos paused and the Enron deep-dive link replaced by subscribe + Shorts tab; picker rules (named-leader test, never bend a story into the niche); Oracle/Micron results Shorts and the year-end series queued; money.yaml re-ranked, India topics parked; 3 mismatched Shorts retitled.
- **Targets for ~4 Jan:** Short median 90+, search 20%+, suggested 5%+, 25+ subscribers in 28 days.

## 8. Open items and to-dos

- [ ] **Newsletter:** set up a Substack (Ayush, by hand) and add its signup link to `channel.links` in `config.yaml` and to a pinned comment. `src/newsletter.py` already drafts it weekly.
- [ ] **Micron's December results date is unconfirmed** (17 Dec in most calendars, 23 Dec in one); the money Short is queued for 14 Dec and the results Short for 18 Dec (`not_after` drops it if Micron has not reported).
- [ ] **By hand in Studio (audit 2026-12-10):** set each Short's related video to the cluster winner (Nvidia → `Nvidia Stock Clash in White House Room`; Washington/tariffs → `Kevin Hassett Departure Rumors Explained`; disruptions → the FAA ground stop); add a business email to About; re-run the Brand workflow so the About text drops the Sunday deep dive.

- [ ] **Lip-sync work in progress (SadTalker, CPU) is not committed.** It lives only in the working tree, with a backup in `git stash` "lipsync-wip".
  - Files: `scripts/lipsync.py`, `requirements-lipsync.txt`, and changes to `episode.yml`, `.gitignore`, `channels/bh.yaml`, `src/animate.py`, `src/skit.py`.
  - **Do not commit it by accident.** Commit those files on purpose when the work is finished and tested.
- [ ] **After Sunday 15 Nov**, check the long video's retention in Studio. If more than 20% of viewers leave in the first 15 s, rebuild the opening. Also check that the Bhojpuri weekly compilation was published.
- [ ] Re-run `/youtube analyze` (it was due on 2026-11-11).
- [ ] Things the API can't do, which need Studio by hand: end screens, the Shorts related-video link, pinned comments.
- [ ] Deleting the old Tamil videos is destructive and **needs Ayush's OK.** (17 were unlisted and 10 playlists made private.)
- [ ] Optional: Ayush recording his own voice for the first 30 s of the Sunday long video. AI narration retains noticeably less.
- [ ] Optional: the Pixabay video endpoint as a stock-video source.

## 9. Rules for working on this repo

- Ayush is not deeply technical. Give step-by-step instructions and plain answers.
- Never put API keys or passwords into web forms. Keys live only in GitHub secrets and `.env`.
- Commit only the files you changed. Check `git status` first, because the lip-sync files sit uncommitted (section 8).
- Bot commits ("chore: … history [skip ci]") land on `main` often, so pull or rebase before pushing.
- Test with the Episode workflow's no-upload input (or `--no-upload` locally) before changing anything that publishes.
- Update **section 2, 7 and 8 of this file** whenever the cadence, the numbers or the to-dos change.

## 10. Change log (short)

| Date | Change |
|---|---|
| 2026-10-10 | Project started: English business documentaries, Telegram gates, under $30 a month. |
| 2026-10-20 | Overhaul: English first, real-article research, Whisper QA, burned-in captions, slot schedule. |
| 2026-11-04 | Long videos on Tue and Fri; the Tamil channel picked its own stories; competitor analysis. |
| 2026-11-08 | **The Tamil channel became Bhojpuri AI Comedy** (cartoon skits). |
| 2026-11-20 | Audit: English back to 4 trending Shorts/day (2/day + money Short fell to median ~10 views); picker ranks earnings recaps, game business, generic AI-trade recaps last; Bhojpuri cuts a garbled middle line instead of dropping the skit (`294983a`, `02e563b`). |
| 2026-11-27 | **Strategy: "Today's Number", 3 Shorts a day, long every other Sunday; Bhojpuri 2 skits daily, no long day.** From the 2026-11-25 audit (/youtube audit, strategy, calendar, hook). |
| 2026-11-27 | **Story picker asks for 3 spare stories (was 1)**: runs on 21, 23-25 Nov lost 1-3 Shorts each to the 2-trusted-source check with no spare left. `trending.spares`. |
| 2026-11-27 | **Event Shorts queued: Fed decision + Broadcom results (10 Dec), November CPI (11 Dec).** No fixed titles (the title must carry the real figure); new queue field `not_after` drops them if their day is missed. |
| 2026-12-10 | **Audit: long videos paused, Short titles 70 characters with the number, Shorts link to subscribe + Shorts tab, picker rules, Oracle/Micron/year-end Shorts queued, money.yaml re-ranked, 3 Shorts retitled.** `reports/audit-2026-12-10.md`. |
| 2026-11-10 | **New cadence: Sunday 1 long video, Mon–Sat 4 Shorts, on both channels.** Audit fixes, Fufa Ji, series, hook work (`de761fa` … `4942e88`). |
