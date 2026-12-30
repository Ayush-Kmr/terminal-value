# CLAUDE.md: Terminal Value (automated YouTube channel)

Claude Code loads this file on every prompt. It sets the working rules and
the architecture. History and the reasons behind decisions are in
`PROJECT.md`. Where the two differ, the code and config win, then this file.
Last checked against the code: 2026-12-30. **Terminal Value is the only channel**: the Bhojpuri comedy
channel's setup was removed on 2026-12-30 (Ayush's decision; the last commit with it is `1d0a0eb`).

---

## 0. Rules for every task (read first)

1. **The owner is Ayush** (GitHub `Ayush-Kmr`, PUBLIC repo `Ayush-Kmr/terminal-value`: no secrets or personal data in commits).
   - They are not deeply technical: give plain answers and copy-paste steps.
   - Push only with the `Ayush-Kmr` gh account, never `ayushkumar-glitch`.
2. **GitHub `main` is the source of truth.**
   - Bot commits ("chore: … history [skip ci]") land on it several times a day. Always `git fetch` first, and rebase before pushing.
   - `~/terminal-value` (no git) is an old copy. Its `.env` holds working local keys, but never edit code there.
3. **Code changes go through a worktree**, never `git add -A` in this checkout:
   1. Make a worktree from `origin/main`: `git worktree add ../tv-x origin/main -b x`.
   2. Edit, test, commit and `git push origin HEAD:main`.
   3. Update this checkout: `git pull --rebase --autostash`.
   4. Remove the worktree and its branch.
4. **Secrets:**
   - Keys live only in GitHub secrets (and the old local `.env`).
   - Never type Ayush's keys or passwords into web forms. Never print a secret.
   - There is no local `CF_ACCOUNT_ID`.
5. **Test before changing anything that publishes:**
   - Use the workflow's `no_upload` input of the Episode workflow, or `--no-upload` locally.
   - Mock-test new logic with `~/code/terminal-value/.venv/bin/python` (Python 3.12). Plain `python3` is 3.9.
   - There is no test suite. Scratch tests go in the session scratchpad.
6. **Published videos:** actions that change public state need Ayush's OK unless they asked for them: deleting, unlisting, rescheduling, retitling.
   - To clear a scheduled release, set `status.publishAt` to `None` explicitly. Leaving the field out does not clear it.
   - `videos.update` replaces the whole `status` part: keep `KEEP_STATUS` (see `upload.set_privacy`).
7. **Comments in code explain why**, usually with a date and the evidence (audit, test run ID). Keep that style. Config values carry their reasons as comments; update the comment when you change a value.
8. **After a change:** append a dated line to the memory file `terminal-value-youtube-project.md`. Update `PROJECT.md` §2/§7/§8 when the cadence, the numbers or the to-dos change. **Update this file in the same commit** when you change the architecture, a schedule, a key config value or an open item.

---

## 1. What this repo is

One repo, run from GitHub Actions, makes one faceless channel with AI:

| | **Terminal Value** |
|---|---|
| Handle / ID | `@terminalvaluedoc` · `UCm1uFmKTwjzhIAUeYC0NcZQ` |
| Content | US business, markets and Washington news explainers |
| Config / entry | `config.yaml` · `main.py` → `src/*` |
| Workflow | `.github/workflows/episode.yml` |
| History | `data/history.json` |
| Token | `YT_REFRESH_TOKEN` |
| Voice | Kokoro-82M (`scripts/kokoro_tts.py`, `.venv-kokoro`) |

Everything is meant to be free:
- **LLMs:** free tiers.
- **Pictures:** Cloudflare's free tier, 10,000 neurons a day.
- **Voice models:** open models run on the GitHub runner.

`upload.check_channel` refuses to upload when the token's channel isn't the config's `channel.channel_id`.

---

## 2. Schedule (the config is the truth; PROJECT.md §2 is partly stale)

The workflow crons at `30 3 * * *` UTC. GitHub often starts them hours late (around 11:30 UTC).

| Day | What |
|---|---|
| Every day (Sundays too since 2026-12-10) | **3 "Today's Number" Shorts** at 12:30, 16:15 and 19:30 ET (`format.short.per_day: 3`, strategy 2026-11-27). News stories take the latest free slots (`day_slot(latest=True)`). On weekends one is a "How X makes money" Short (`second: money`, `second_days: [saturday, sunday]`, from `data/money.yaml`), which takes 12:30. |
| Long videos | **Paused** (audit 2026-12-10: the last 3 got 4–10 views, 3–21% watched): `format.long.days: []`. To restart, set `[sunday]` again (`every_weeks: 2`, `week_anchor`, `with_shorts: 0` are kept); restart when a Short passes 1,000 views or the channel reaches ~500 subscribers. While paused, Shorts carry `format.short.more_line` (subscribe + Shorts tab) instead of a deep-dive link. |

Timing logic (`src/upload.py`):
- **`publish_day`:** "today" means channel time now + 4 h.
- **`day_slot`:** the earliest free slot that day, at least 20 min from now. If every slot has gone, it returns `None` and the video goes **public at once**. It never spills into the next day.
- **`made_on`:** counts the day's uploads, so a restarted run tops the day up instead of doubling it.
- **`is_long_day`:** whether today is in `format.long.days` and, with `every_weeks`, a whole number of `every_weeks` weeks from `week_anchor`.

---

## 3. English pipeline (`main.py`)

`run()` routes the day:
- `todays_kind` returns `shorts`, `long` or `done`.
- `--reach` runs the report.
- Before producing, it calls `engage.post_questions` (a question comment under videos that have gone public).

### Shorts day: `run_shorts_day` → `make_shorts` → `produce_short`
1. **Stories:**
   - `queued(args,"shorts",n)` comes first: entries from `data/queue.yaml`, skipped once their `queue` key `"shorts:<topic>"` is in history.
   - Then `fresh_or_queue` → `trends.pick`.
   - `with_stock` inserts the 2nd Short (money, question or stock). Spares (`trending.spares: 5`) replace a failed story; when they run out before the day's 3 Shorts are made, `refill` asks the picker once more (2026-12-30).
   - Today's queued topics go to the picker as covered (`trends.pick(taken=…)`), and `drop_repeats` drops a story that `same_story` matches with an earlier one in the list or a Short made in the last 48 h (subject words, not exact topic strings; since 2026-12-11).
2. **`produce_short`:**
   1. Research with `research.build_news` and `validate_news`.
   2. `script.write` with `SHORT_BEAT`, about 25 s (`target_seconds: 25`, `words_per_minute: 140`).
   3. It is rewritten up to 3× unless all of these hold:
      - `hook_words ≤ 10`;
      - `not bare_open` (English only; since 2026-12-11): the first sentence has at least 5 words and a name or a word of the topic, never a bare "Ten percent.";
      - it is within the word limit;
      - `loops()` (the last line repeats a key word from the first);
      - `not names_loop` (never says "loop" or "back to the start");
      - `ends_clean`;
      - no `foreign_letters` (a script that still has them after the fact check is dropped for a spare; 25 Dec opened on "Eighty-six만 travelers").
      - Sentences are cut with `speech_text.sentences`, which keeps "U.S. banks" and "Dr. Smith" whole.
   4. `factcheck.check`, then `add_follow_line` (a follow ask before the last sentence).
   5. `voice.narrate_shots`, `assets.gather`, `render.build_picture`, `concat_with_audio`.
      - `build_picture`: with `visuals.cinematic.shorts: true` (since 2026-12-18) the picture is one camera over one board (`src/visuals/cinematic.py`, the vendored engine of the **cinematic-film** skill in `src/visuals/cine/`, MIT). Each shot is a pinned print (photos and stock clips cut square, clips keep playing) or a card; the camera whips between them, lands, pushes in; the spotlight dims the rest; the shot's number lands on its spoken word (impact + shake, from `shot["words"]`). Effects are synthesised (`cine/build_sfx.py`) and mixed under the voice (`sfx_volume`). No fades, so the loop holds. If it fails, `build_shot_clips` + `_join` as before.
      - Needs `skia-python` and, on Linux, `libgl1 libegl1 libfontconfig1` (episode.yml). Look at stills with `cinematic.probe(cfg, shots, workdir, times)` before changing the layout.
   6. `seo.titles` (max 70 characters, the number required, search style only since 2026-12-10; the on-screen headline is `screen_headline`, the part before a colon when it keeps the number), `set_title`, `seo.pick_delivered` (if no option matches the script, a title is written from the script, `title_from_script`, since 2026-12-18), then `shorts.standalone` (headline plate, captions, 58 s cap).
   7. Upload: `upload.upload`, `upload_captions`, `add_to_playlists`, `engage.localise` (es/hi titles), `state.record_episode`, and a Telegram report.

### Long day (Sunday): `produce`
1. **Story priority:**
   1. A queued long video whose `ahead_of_best_short` date has not passed.
   2. `best_short_story`: the week's most-viewed Short with ≥100 views. It passes `proven_hook` and `parent_url`.
   3. The next queued long video.
   4. `history_story` (`viral.py`) or `evergreen_story`, per `long_slot` (n % 4 → evergreen, history, evergreen, news).
   5. Today's trends.
   - If a story fails, the next 2 candidates are tried. A `VoiceError` aborts instead.
2. **History stories** (`story.history`) swap the beat spine to `structure.history_beats`, or to `biography_beats` when `collapse: false`.
3. **Steps:**
   1. research
   2. `hooks.generate_and_score`: 5–6 cold opens of 30–40 words. The "proven" strategy gets +8. The lint deducts for a rhetorical question, no number, a first sentence over 15 words, and more than 45 or fewer than 25 words.
   3. `script.write`: beat by beat (`structure.beats`), with lengthening retries to reach `min_minutes`.
   4. `factcheck`
   5. `quick_opening`: the cold open is split into shots of `opening_shot_words: 6`.
   6. `add_long_ctas`: spoken follow asks at minutes 1 and 4. Shots are then **renumbered**: both steps reuse shot numbers, and two shots with one number share one voice file (the 15 Nov long video failed on this).
   7. voice, visuals, render
   8. titles (max 90 characters; the "How It Collapsed" series suffix for history), description, chapters, tags
   9. `thumbnail.generate` plus 2 spare thumbnails for Studio's Test & Compare
   10. upload, thumbnail, captions, playlists, localise.

### Research (`src/research.py`): the trust gate
- **`build_news`:**
  1. `grounded_briefing`: Gemini with Google Search grounding. If that fails, OpenAI web search (`OPENAI_API_KEY` is **not set** yet).
  2. Plus `article_texts` (Bing news and trafilatura full text) and Google News headlines (`when:3d` unless history) and Wikipedia.
  3. Off-topic material is dropped (`on_topic`), then `NEWS_EXTRACT_PROMPT` turns the rest into a `FactBase`.
- **Hard gate:** at least `research.min_trusted: 2` sources from `research.trusted_sources`, or **1 when `history: true`**. Otherwise the call raises.
  - A news story covered by a single outlet fails the gate. Requeue it as a `history: true` queue entry framed as the wider, well-reported trend.
- **Titles:** a queued `title` stands only if every figure in it appears in the research (`seo._unsupported_numbers`).

### Topic picking (`src/trends.py`)
- **Sources:** Google Trends RSS and Google News RSS for `trending.regions` (US, MARKETS). The LLM ranks the candidates using `US_RULES`.
- **Priorities (audit 2026-12-30, ranks above the rest):** power in Washington first (19–26 Dec: median 333 views, everything else 91); foreign data leaks, commodity tariffs, visa statistics, bank falls and local budgets last. Storms are in `block_words`.
- **Earlier (audit 2026-12-11):** Washington against business with a named person or agency comes first (median 153 views); at most one Nvidia story in two days. Earnings recaps, market recaps, price explainers, data releases with no named person, previews, deals and layoffs come last. The MARKETS news query asks for Washington, the Fed, Nvidia and the regulators (no longer prices, rent and layoffs).
- **Blocking:** `trending.block_words` (elections, sports) is checked in code. `trending.avoid` is passed to the prompt.
- **Cooldown:** 10 days (`cooldown_days`).

---

## 4. (removed 2026-12-30: the Bhojpuri skit pipeline)

## 5. Modules (`src/`)

| Module | Job / key facts |
|---|---|
| `config.py` | `load()` reads `config.yaml`. `Config.get_path("a.b.c")`. `portrait(cfg)` gives the 9:16 config (`visuals.short=True`, short palette and fonts). `latin_only`, `language_rules`. |
| `llm.py` | `call` / `json_call` fail over **Gemini** (`gemini-flash-latest`, then `-lite`) → **Groq** (auto-ranked; 8k TPM budget) → **Grok** → **GPT**. A model that hits 429/404/504 is skipped for the rest of the run. `json_call` re-prompts on bad JSON and keeps the complete items of a cut-off array. |
| `voice.py` | Providers: `kokoro`, `clone` (Chatterbox, `.venv-voice`), `elevenlabs`. Details below the table. |
| `speech_text.py` | `spoken()`: figures written out as words, and finance shorthand expanded for TTS (Hindi numbers too). |
| `captions.py` | Word-by-word captions from Whisper word timings. "Caption News" style for English Shorts (one keyword on a honey-coloured block). Devanagari through `visuals.fonts.caption` and libraqm. Also writes the `.srt`. |
| `visuals/cinematic.py` | The cinematic camera for Shorts (see §3, step 5). `visuals/cine/` holds the skill's engine, `build_sfx.py` and `prep_assets.py` unchanged (MIT, `LICENSE` there); update them by copying from `~/.claude/skills/cinematic-film/scripts/`. |
| `render.py` | ffmpeg assembly. `XFADE=0.4` s overlaps; the "News Package" layer (strap, bug, tabs) on long videos; Ken Burns on stills. `pick_music` is chosen by the story; `music_credit` writes the CC credit. |
| `shorts.py` | `finish()` adds the headline plate and captions and caps at **58 s**. `standalone()` is for Shorts rendered 9:16 from the start. `cut()` / `build_all()` cut Shorts from a long video (only used for a manual topic). |
| `assets.py`, `visuals/` | Visuals per shot. `motion.py`: stat, quote, timeline, chart and document cards, lower thirds, the News Package. `stock.py`: Wikimedia first for real people and places; Pixabay (Pexels has no key). `ai_images.py`: Cloudflare FLUX with a Pollinations fallback (English only). |
| `seo.py` | Title max 90 characters (long) and 70 (Short; subject and number in the first 40). Lint covers clickbait words, the subject coming first, unsupported numbers (whole numbers since 2026-12-11), −40 for "<X> News:" titles, and +15/−15 for a searched phrase in the first 40 characters / none at all. A Short's summary gets its number into the first 125 characters (`_number_first`); "date of the reporting" facts are dropped. `keywords.for_story` rejects "<x> news" suggestions and numbers the story lacks. Also `pick_delivered`; a description built from parts (summary, chapters, facts, CTA, sources, credits, AI disclosure); 3 hashtags; tags; chapters ("Label: subject"). |
| `thumbnail.py` | `story_layout` and others. The thumbnail never repeats the title's figure or words. A queue entry can fix `thumb_text`, `thumb_figure` and `thumb_entity`. |
| `upload.py` | Data API v3 (see §2). `title_series` regex playlists ("Why Is It So Expensive?", "How It Makes Money"); `topic_playlists` by whole-word match; language playlists. `_safe` strips `<` and `>` and limits by bytes (Devanagari is 3 bytes a character). |
| `engage.py` | `post_questions`: the question comment, with a link to the deep dive. `localise`: es/hi titles and subtitles (`localize.languages`; each caption costs 400 quota units). |
| `gate.py` | Telegram: `notify` never raises. The topic and review gates exist but are off (`gates.*: false`). |
| `state.py` | Loads and saves the history file for the channel. `record_episode`, `latest_long_url`, `covered_companies`. Episode keys: `company`, `title`, `video_id`, `kind` (short/long), `day`, `queue`, `hook`, `question`, `deep_dive`, …; plus `stats`. |
| `factcheck.py` | `fix_claims` (Shorts, since 2026-12-31): the model compares every line with the research, so numbers in words, wrong dates and accusations told as fact are corrected, dropped or the story refused. Then: Lines with a figure or name not in the research are rewritten or dropped; at most 25% of shots may be lost. Cards lose figures the research lacks. |
| `hooks.py`, `script.py` | See §3. `channel/voice.md` (house style: numbers, attribution, no advice, no rhetorical openers) is pasted into every prompt; `channel/visual-identity.md` too. |
| `reach.py` | Weekly report: stats, retention, drop-off, traffic sources, countries, YPP progress. Writes `reports/reach-report*.md` and the history `stats`. |
| `viral.py`, `keywords.py`, `topics.py`, `newsletter.py` | Proven-demand search (subjects only, never copying); YouTube autocomplete keywords; the old documentary mode (`mode: documentary`); the weekly newsletter draft. |

**`voice.py` details:**
- Each provider speaks one take per shot (`audio/shot_NNN.mp3`), and shot durations come from the real audio.
- **Whisper check** (Groq `whisper-large-v3-turbo`) compares each take with its line:
  - The bar is `voice.match_ok` (0.82); looser takes get `voice.check_rounds` retakes, each with a fresh seed, and the best take is kept.
  - Kokoro is deterministic, so it gets 0 rounds; it still uses the transcripts for caption timing.
- `shot["match"]` and `shot["words"]` are set for each take.
- In Shorts, the last shot ends where its voice ends, so the loop has no gap.
- `VoiceError` is an unrecoverable failure: the run aborts.

---

## 6. Workflows and secrets

| Workflow | When | Does |
|---|---|---|
| `episode.yml` | daily 03:30 UTC, or by hand | English. Inputs: `topic`, `region` (US/MARKETS), `kind` (auto/long/shorts), `publish` (slot/now), `count`, `no_upload`. Artifact `episode-N`. Commits `data/history.json` **even when the run fails** (`if: always()`). |
| `watchdog.yml` | 13:00 and 20:00 UTC | `scripts/watchdog.py` restarts `episode.yml` if it uploaded nothing in 20 h. `scripts/health.py` sends the evening Telegram report. |
| `reach.yml` | Mon 03:15 UTC | `main.py --reach`. |
| `telegram.yml` | hourly at :17 | `scripts/telegram_bot.py --poll`: slash commands with the channel's numbers. |
| By hand | | `brand.yml` (`scripts/brand_channel.py`: banner, About, keywords, watermark), `publish-now.yml`, `doctor.yml` (tests every key), `tags.yml` (`clean_tags.py`), `unlist.yml` (`unlist_language.py`, `backfill_series.py`), `link-long.yml` (`link_long.py`), `competitors.yml`, `telegram-check.yml`. |

**Running workflows:**
- Dispatch: `gh workflow run episode.yml -R Ayush-Kmr/terminal-value --ref main -f no_upload=true`.
- Watch with `gh run view <id> --log | grep …`. Download an artifact with `gh run download <id>`.
- A gh network error is usually transient: retry with `-R` and `--ref`.

**Secrets:**
- LLMs: `GEMINI_API_KEY`, `GROQ_API_KEY`, `XAI_API_KEY`, `OPENAI_API_KEY` (missing).
- Pictures: `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `PIXABAY_API_KEY`, `PEXELS_API_KEY` (blank).
- YouTube: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`. (`YT_REFRESH_TOKEN_TA` and `HF_TOKEN` belonged to the removed channel; nothing reads them.)
- Other: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, optional `ELEVENLABS_*`.
- Tokens come from `scripts/get_youtube_token.py`.

---

## 7. Data and content files

- **`data/queue.yaml`**: stories that go ahead of the automatic picks, under `long:` and `shorts:`.
  - Fields: `topic`, `title`, `angle`, `search_query`, `keywords`, `history`, `wiki_title`, `collapse`, `not_before`, `not_after` (drops a missed event Short), `ahead_of_best_short`, `proven_hook`, `proven_views`, `thumb_text`, `thumb_figure`, `thumb_entity`.
  - An entry leaves the queue once its `"<kind>:<topic>"` key is in history.
- **`data/money.yaml`**: "How X makes money" Shorts (fixed titles of at most 40 characters; consumer-known names first since 2026-12-10; India topics under `parked:`, which the pipeline does not read). **`data/evergreen.yaml`**: explainer topics for long videos and question Shorts. Both are tracked by `queue` keys (`money-short:`, `evergreen-short:`).
- **`data/history.json`**: written by the bot. Never hand-edit while a run is going.
- **Prose files:**
  - `channel/voice.md`, `channel/visual-identity.md`: prompt inputs.
  - `docs/STRATEGY.md`, `docs/SEO-PLAYBOOK.md`: background.
  - `reports/`: written by the bot.
- **`assets/`:**
  - `fonts/`: Barlow Condensed, IBM Plex Mono, Inter Tight, Archivo.
  - `music/`: Kevin MacLeod CC beds, credited in `audio.credits`.
  - `brand/`, `voice/` (clone references).
- **`output/`:** the local build folder (gitignored). One folder per video:
  - English: `YYYY-MM-DD-short-<slug>` or `YYYY-MM-DD-<slug>`.
  - Each holds `research.json`, `script.json`, `shots.json`, `metadata.json`, `audio/`, `assets/`, `short.mp4` / `final.mp4`.

**Local runs** (local keys are in `~/terminal-value/.env`, so copy or source them; real runs happen in Actions):
```bash
.venv/bin/python main.py --no-upload
.venv/bin/python main.py --topic "Fed rate cut" --region US --no-upload
```

---

## 8. Lessons that shaped the code (don't undo them)

**English Shorts:**
- Shorts of 21–28 s held 60–110% of viewers; 42–44 s ones held 30%. Keep them short, with a hook of at most 8–10 words and a loop ending.
- Bare-number openings ("Ten percent.", "Two years.") held a median 50% of the Short vs 64% for 9+ word ones (reach report 2026-12-07). Since 2026-12-11 `SHORT_BEAT` runs number (who + number + when, 6–9 words) → twist → what happened → answer → your money → loop line.
- Standalone Shorts beat cuts from long videos about 5 to 1.
- Winning topics: market shocks with big numbers, the AI bubble, AI money, and money Shorts (Kalshi held 91%). Price explainers did worst.
- 4–13 Nov: Nvidia/AI with a named leader, Washington power stories and national disruptions won (463–1,025 views); oil/Middle East and lesser-known single stocks lost (61–87 views, 43–48% watched). In `US_RULES`.
- About 1 subscriber per 1,000 Short views: the follow lines now state a promise (daily market story, Sunday deep dive) instead of a plea.
- 2026-12-18: the follow line causes no drop, but only ~45% of viewers reach it; the biggest loss is seconds 4-8. One (shortest) follow line; the Short script makes line 2 raise the stakes and line 3 skip backstory.
- 2026-12-18: `tighten_opening` rewrites only a first sentence still over 10 words after the three script rewrites (most runs ended with 13-18-word openings). It keeps the main number (the first shot's stat card) and prefers a version that loops; if none passes, the script is left as it was.

- 2026-12-30: Short median by upload date: 86 (27 Nov–10 Dec) → 47 (11–18 Dec) → **162** (19–27 Dec) after the Washington-first picks. The same-story check must ignore series and function words: "2026 biggest numbers" and "in" had been dropping good stories, and 4 days in two weeks posted 1–2 Shorts instead of 3.

**English long videos:**
- They lose most viewers in the first tenth. Hence the 30–40-word cold open, cuts within 3 s, and follow asks at minutes 1 and 4.

**Pictures:**
- Square pictures left blurred bands over a quarter of the screen, hence the tall FLUX.2 models.
- Cloudflare's daily allowance can run out mid-run.

**YouTube API:**
- At most 3 uploads a day trigger subscriber notifications, hence at most 3 videos a day.
- Captions cost 400 quota units each. The daily quota is 10,000.
- The API cannot set end screens, the Shorts related-video link, pinned comments, the profile picture or the handle. Those need Studio.

**General:**
- A slot that has already gone means publish now, never tomorrow.
- History is committed even on a failed run: a run that uploaded 3 Shorts and then failed lost them from history, so later runs made more (7 public on 13 Nov) and the best-Short pick could not see the winners. 14 entries were backfilled on 16 Nov (`backfilled` field).
- One failed item gives way to a spare, so the day's count is kept.

---

## 9. Open items (2026-12-30)

- [ ] Gemini's search-grounded briefing failed with 429 on all six runs checked from 23 to 30 Dec 2026, so research runs on article text and headlines only. `OPENAI_API_KEY` (missing) would be the fallback: Ayush to decide, it is paid.
- [ ] Old Bhojpuri channel (`UC5QnQWBbS5AVKvgxsZl4V3w`): its YouTube videos, the `skit-archive` GitHub release (83 clips), the `YT_REFRESH_TOKEN_TA` / `HF_TOKEN` secrets and the `wip/lipsync` branch are still there. Deleting them cannot be undone: needs Ayush's OK.
- [ ] **Audit 2026-12-10** (`reports/audit-2026-12-10.md`). Check on about 4 Jan: Short median 90+, search 20%+ of views, suggested 5%+, 25+ subscribers in 28 days. Queued: Oracle results Short 15 Dec, Micron 18 Dec (date unconfirmed), "2026's Biggest Numbers" 27–31 Dec. Retitled 3 mismatched Shorts on 10 Dec (`9b5pLym6VKA`, `R4kghVb5Kfk`, `KLmUeAnwXQE`); their es/hi localised titles are still the old ones. By hand in Studio: related-video links on Shorts, business email in About.
- [ ] **About 6 Jan:** compare Shorts from 31 Dec on with the 162 median, and check that every day has 3.

## 10. Session log

- 2026-12-30: Bhojpuri channel removed; Terminal Value: same-story fix, refill round, Washington-first picks, storm block, "U.S." and foreign-letter opening fixes, new follow line.
- 2026-12-30 (later): Short titles name the person or agency in the first 40 characters (−25 otherwise) and prefer, no longer require, a number (−10). Telegram bot: a stale YouTube connection crashed the daily summary on 29 Dec; clients are now renewed after 5 min and reconnect once, a failed summary is retried, and it is one message instead of three.
- 2026-12-31: claim check added. The old check read only digits, while scripts spell numbers as words: a test build said a company "moved four billion dollars of restricted chips on Friday" (research: $4.6 billion imported over years; the transfer is alleged).
