"""Cinematic camera: one continuous camera over one board, for Shorts (and long videos if switched on).

Built on the film engine of the cinematic-film skill (github.com/Moh4696/cinematic-skill, MIT;
vendored unchanged in visuals/cine). Instead of cutting from shot to shot, every shot is laid on
one board as a print or a card, and a single camera travels between them:

  * each shot is one cluster on the board; the camera whips to it (with motion blur and a
    whoosh), lands about 0.15 s after it drops in, and pushes in slowly while the line is read
  * a spotlight keeps the shot being narrated lit and dims the rest (one hero per line)
  * stock clips keep playing inside their print; cards keep their own entrance (count-ups)
  * the line's number lands on the spoken word: a low impact and a small camera shake
  * every sound is synthesised by the engine (pops, whooshes, impacts): nothing to license

The picture is rendered here (silent) and the effects track written next to it; render.py lays
the narration, music and effects over it, and shorts.finish adds the headline and captions as
before. A Short starts on its hook at full brightness and ends without a fade, so it still loops.

Switch: visuals.cinematic.shorts / visuals.cinematic.long (config.yaml). Any failure here falls
back to the cut-based render, so a broken frame never costs the day's upload.
"""
from __future__ import annotations

import json
import logging
import math
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from ..config import ROOT, Config
from . import motion

log = logging.getLogger(__name__)

CINE = Path(__file__).resolve().parent / "cine"
WHIP = 0.45          # seconds the camera spends travelling between two shots
LAND = 0.15          # the camera settles this long after a shot starts
FILL = 0.84          # share of the frame the hero fills when the camera lands (0.88 pushed into the captions)
PUSH = 1.07          # slow push-in over a shot
HERO_W = 3400        # world units: the width of every print and card
# Photos and clips are cut to this width:height. On a 9:16 Short a 16:9 print filled a third of
# the height and left the board empty (probe stills 2026-12-18); a square one fills the band
# between the headline plate (top ~560 px) and the captions (~1500 px).
PRINT_ASPECT = 1.0
# A word that carries the line's figure: the hit lands on it.
NUMBER_WORD = re.compile(
    r"\d|%|\$|percent|hundred|thousand|million|billion|trillion|^(one|two|three|four|five|six|seven|"
    r"eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b",
    re.I)


def enabled(cfg: Config) -> bool:
    w, h = cfg.get_path("visuals.resolution", [1920, 1080])
    return bool(cfg.get_path(f"visuals.cinematic.{'shorts' if h > w else 'long'}", False))


def _opts(cfg: Config) -> dict:
    return {"look": "slate", "sfx_volume": 0.45, "workers": 0, **(cfg.get_path("visuals.cinematic", {}) or {})}


# ---------------------------------------------------------------- the plan (plain data)

def _ff(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {res.stderr[-1500:]}")


def _image_size(path: Path) -> tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def _clip_frames(src: Path, dest: Path, seconds: float, fps: int, aspect: float) -> list[str]:
    """A stock clip as a frame sequence, long enough for its shot (looped if the clip is short)."""
    dest.mkdir(parents=True, exist_ok=True)
    crop = f"crop='min(iw,ih*{aspect})':'min(ih,iw/{aspect})'"
    _ff(["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", str(src), "-t", f"{seconds:.3f}",
         "-vf", f"fps={fps},{crop},scale='min(1400,iw)':-2,eq=contrast=1.06:saturation=0.95",
         "-q:v", "3", str(dest / "f_%04d.jpg")])
    return sorted(p.name for p in dest.glob("f_*.jpg"))


def _grade_still(src: Path, dest: Path, aspect: float) -> None:
    from PIL import Image

    from .cine import prep_assets
    with Image.open(src) as im:
        im = im.convert("RGB")
        w, h = im.size
        cw, ch = min(w, int(h * aspect)), min(h, int(w / aspect))
        im = im.crop(((w - cw) // 2, (h - ch) // 2, (w - cw) // 2 + cw, (h - ch) // 2 + ch))
        if max(im.size) > 2400:
            im.thumbnail((2400, 2400), Image.LANCZOS)
        prep_assets.grade(im, "photo", "natural").save(dest, quality=93)


def _fonts(cfg: Config, fonts_dir: Path) -> None:
    """The channel's own type for the engine's font roles."""
    fonts_dir.mkdir(parents=True, exist_ok=True)
    roles = {"cond": cfg.get_path("visuals.fonts.display"), "label": cfg.get_path("visuals.fonts.body"),
             "labelm": cfg.get_path("visuals.fonts.body")}
    for role, rel in roles.items():
        src = ROOT / str(rel or "")
        if rel and src.suffix.lower() in (".ttf", ".otf") and src.exists() and "Variable" not in src.name:
            shutil.copyfile(src, fonts_dir / f"{role}{src.suffix.lower()}")


def _hit_time(shot: dict, start: float) -> float | None:
    """When the line's figure is spoken (video time), from the voice check's word timings."""
    for w in shot.get("words") or []:
        if NUMBER_WORD.search(str(w.get("word", "")).strip(" ,.!?\"'")):
            return start + float(w["start"])
    return None


def plan(cfg: Config, shots: list[dict], workdir: Path) -> dict:
    """Everything the render needs, as plain data in <workdir>/cine/plan.json, so each render
    worker can rebuild the same film on its own."""
    from .cine import prep_assets

    opts = _opts(cfg)
    w, h = (int(v) for v in cfg.get_path("visuals.resolution", [1080, 1920]))
    fps = int(cfg.get_path("visuals.fps", 30))
    proj = workdir / "cine"
    prep = proj / "assets" / "prep"
    prep.mkdir(parents=True, exist_ok=True)
    prep_assets.textures(prep)
    _fonts(cfg, proj / "fonts")

    aspect = float(opts.get("print_aspect", PRINT_ASPECT)) if h > w else 16 / 10
    heroes, t = [], 0.0
    for shot in shots:
        start, seconds = t, float(shot.get("duration", 5.0))
        t += seconds
        asset = Path(shot["asset"]) if shot.get("asset") else None
        if asset is None or not asset.exists():
            continue                    # its time goes to the shot before it
        key = f"s{int(shot.get('index', len(heroes))):03d}"
        frames = motion.frames_dir(asset)
        hero = {"key": key, "start": start, "end": t, "hit": _hit_time(shot, start)}
        if asset.suffix.lower() == ".mp4":
            names = _clip_frames(asset, prep / key, seconds + WHIP + 0.5, fps, aspect)
            if not names:
                continue
            hero.update(kind="clip", frames=[f"{key}/{n}" for n in names],
                        size=_image_size(prep / key / names[0]))
        elif frames:                    # a card with its entrance (count-up, rise)
            dest = prep / key
            dest.mkdir(exist_ok=True)
            names = sorted(p.name for p in frames.glob("f_*.png"))
            for n in names:
                shutil.copyfile(frames / n, dest / n)
            hero.update(kind="card", frames=[f"{key}/{n}" for n in names],
                        size=_image_size(dest / names[-1]))
        elif _image_size(asset) == (w, h):  # a finished card, drawn for this frame
            shutil.copyfile(asset, prep / f"{key}.png")
            hero.update(kind="card", frames=[f"{key}.png"], size=(w, h))
        else:                           # a photograph or an AI still
            _grade_still(asset, prep / f"{key}.jpg", aspect)
            hero.update(kind="photo", frames=[f"{key}.jpg"], size=_image_size(prep / f"{key}.jpg"))
        heroes.append(hero)
    if not heroes:
        raise RuntimeError("no shot has a picture")
    spec = {"w": w, "h": h, "fps": fps, "duration": t, "look": opts["look"], "heroes": heroes}
    (proj / "plan.json").write_text(json.dumps(spec, indent=1))
    return spec


# ---------------------------------------------------------------- the film

def _layout(i: int) -> tuple[float, float, float]:
    """Cluster centre and roll for shot i: a gentle zigzag down the board, so every whip moves
    differently and the neighbours peek in at the edges."""
    x = i * HERO_W * 1.32
    y = (1 if i % 2 else -1) * 900 + (i // 2 % 2) * 500
    rot = (-1.4, 1.1, -0.6, 1.6, -1.0, 0.7)[i % 6]
    return x, y, rot


def build(spec: dict):
    """The engine Film for a plan."""
    from .cine import engine as E

    class Frames(E.Print):
        """A print whose picture plays a frame sequence (a stock clip or a card's entrance) from
        the moment it lands, then holds the last frame. Only the frame on screen stays decoded."""

        def __init__(self, frames, fps, *a, **kw):
            super().__init__(frames[0], *a, **kw)
            self.frames, self.fps = frames, fps

        def draw(self, c, res, t):
            n = int(E.clamp((t - self.t_in) * self.fps, 0, len(self.frames) - 1))
            key = self.frames[n]
            if key != self.key:
                res.imgs.pop(self.key, None)
                self.key = key
            super().draw(c, res, t)

    w, h, fps, total = spec["w"], spec["h"], spec["fps"], spec["duration"]
    film = E.Film(total, fps=fps, look=spec["look"])
    film.fade_in = film.fade_out = 0.0          # a Short opens on its hook and loops
    view_w, view_h = 3840.0, 3840.0 * h / w     # world units in frame at zoom 1

    last = None
    for i, hero in enumerate(spec["heroes"]):
        x, y, rot = _layout(i)
        iw, ih = hero["size"]
        aspect = iw / ih
        card = hero["kind"] == "card"
        border = 0.0 if card else 0.03
        outer_w = HERO_W * (1 + 2 * border)
        outer_h = HERO_W / aspect + 2 * border * min(HERO_W, HERO_W / aspect)
        zoom = FILL * min(view_w / outer_w, view_h / outer_h)
        t_in = -1.0 if i == 0 else hero["start"] - 0.2
        film.add(Frames(hero["frames"], fps, x, y, HERO_W, rot=rot * (0.5 if card else 1),
                        t_in=t_in, border=border, pin=not card, aspect=aspect))
        radius = math.hypot(outer_w, outer_h) * 0.55
        start, end = hero["start"], hero["end"]
        land = 0.0 if i == 0 else start + LAND
        if last is not None:            # the whip: leave the last hero, breathe out, arrive
            lx, ly, lz = last
            film.cam(start - WHIP + 0.15, lx, ly, lz * PUSH, 0.0)
            film.focus(start - WHIP + 0.15, lx, ly, radius, 0.5)
            mid = min(lz, zoom) * 0.7
            film.cam(start - 0.05, (lx + x) / 2, (ly + y) / 2, mid, rot * 0.5)
            film.focus(start - 0.05, (lx + x) / 2, (ly + y) / 2, radius * 2.2, 0.2)
        film.shot(land, x, y, zoom, rot * 0.35, radius=radius, strength=0.55)
        drift = 60 if i % 2 else -60
        hold = max(end - WHIP + 0.15, land + 0.4)
        if i == len(spec["heroes"]) - 1:
            hold = total + 0.5
        film.shot(hold, x + drift, y - 40, zoom * PUSH, rot * 0.2, radius=radius, strength=0.55)
        last = (x + drift, y - 40, zoom)
        if hero.get("hit") is not None and start <= hero["hit"] < end:
            film.cue("boom" if i == 0 else "impact", hero["hit"], 0.45 if i == 0 else 0.35)
            film.shake(hero["hit"], 10.0, 0.3)
    film.room_tone = [[0, total]]
    return film


def _renderer(spec: dict, proj: Path):
    from .cine import engine as E
    film = build(spec)
    r = E.Renderer(film, spec["w"], spec["h"], SimpleNamespace(prep=proj / "assets" / "prep", dir=proj))
    # The engine caps pictures for a 4K world seen from afar; here one picture fills the frame.
    r.res.scale = max(r.res.scale, 1.0)
    return film, r


def _worker(args: tuple) -> tuple[int, int]:
    proj, f0, f1, out = args
    proj = Path(proj)
    spec = json.loads((proj / "plan.json").read_text())
    film, r = _renderer(spec, proj)
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{r.W}x{r.H}", "-r", str(film.fps), "-i", "-", "-c:v", "libx264",
                           # An intermediate: shorts.finish encodes the Short again. At "medium"
                           # the encoders, not the drawing (0.13 s a frame), took most of the
                           # 7.5 min of a 29 s test render (2026-12-18).
                           "-preset", "veryfast", "-crf", "16", "-threads", "2",
                           "-pix_fmt", "yuv420p", str(out)],
                          stdin=subprocess.PIPE)
    for n in range(f0, f1):
        ff.stdin.write(r.frame(n).tobytes())
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError(f"ffmpeg failed for {out}")
    return f0, f1


def _workers(w: int, h: int, asked: int) -> int:
    if asked:
        return asked
    try:
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except (ValueError, OSError, AttributeError):
        ram = 7.0
    per = 0.7 + 1.5 * w * h / (3840 * 2160)     # GB per worker and its encoder
    return max(1, min(int(ram * 0.6 / per), (os.cpu_count() or 2), 6))


def probe(cfg: Config, shots: list[dict], workdir: Path, times: list[float]) -> list[Path]:
    """Stills at the given times, for looking at the film before rendering it."""
    from PIL import Image
    spec = plan(cfg, shots, workdir)
    proj = workdir / "cine"
    film, r = _renderer(spec, proj)
    out = []
    for ts in times:
        p = proj / f"probe_{ts:06.2f}.png"
        Image.fromarray(r.frame(round(ts * film.fps))).save(p)
        out.append(p)
    return out


def render(cfg: Config, shots: list[dict], workdir: Path) -> tuple[Path, Path | None]:
    """The silent picture (workdir/silent.mp4) and the effects track (cine/audio/sfx.wav)."""
    spec = plan(cfg, shots, workdir)
    proj = workdir / "cine"
    film = build(spec)

    sfx: Path | None = None
    try:
        (proj / "sfx_cues.json").write_text(json.dumps(
            {"duration": film.duration, "cues": film.all_cues(), "room_tone": film.room_tone}))
        (proj / "audio").mkdir(exist_ok=True)
        subprocess.run([sys.executable, str(CINE / "build_sfx.py"), "--project", str(proj)],
                       check=True, capture_output=True, text=True)
        sfx = proj / "audio" / "sfx.wav"
    except Exception as exc:  # noqa: BLE001 - the picture is worth keeping without its effects
        log.warning("Cinematic sound effects failed: %s", exc)

    n = round(spec["duration"] * spec["fps"])
    k = max(1, min(_workers(spec["w"], spec["h"], int(_opts(cfg)["workers"])), n // 30 or 1))
    chunks = proj / "chunks"
    shutil.rmtree(chunks, ignore_errors=True)
    chunks.mkdir()
    bounds = [n * i // k for i in range(k + 1)]
    jobs = [(str(proj), bounds[i], bounds[i + 1], str(chunks / f"c{i:03d}.mp4")) for i in range(k)]
    log.info("Cinematic render: %d frames at %dx%d on %d workers", n, spec["w"], spec["h"], k)
    if k == 1:
        _worker(jobs[0])
    else:
        with mp.get_context("spawn").Pool(k) as pool:
            list(pool.imap_unordered(_worker, jobs))
    lst = chunks / "list.txt"
    lst.write_text("".join(f"file '{Path(j[3]).resolve()}'\n" for j in jobs))
    silent = workdir / "silent.mp4"
    _ff(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c", "copy", str(silent)])
    shutil.rmtree(chunks, ignore_errors=True)
    for hero in spec["heroes"]:         # the frame sequences are only needed for the render
        shutil.rmtree(proj / "assets" / "prep" / hero["key"], ignore_errors=True)
    return silent, sfx
