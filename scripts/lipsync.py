"""Lip-sync every line of a Bhojpuri skit with SadTalker (Apache-2.0), on CPU.

    .venv-lipsync/bin/python scripts/lipsync.py SADTALKER_DIR jobs.json

jobs.json: {"items": [{"image": ".../scene_000.jpg", "audio": ".../shot_000.wav",
                       "out": ".../lip_000.mp4"}], "size": 256, "expression": 1.3}

Loads the models once and runs every line: the speaker's mouth and face move
with their own voice, pasted back into the full picture ("full" mode), head
held still so the cartoon stays where FLUX drew it. A line whose picture has
no face SadTalker can find is skipped (src/skit.py keeps its bounce animation),
never a reason to fail the run. Runs in its own Python 3.10 environment
(requirements-lipsync.txt): SadTalker pins old numpy and torch.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path


def main() -> int:
    root, jobs_path = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    jobs = json.loads(jobs_path.read_text(encoding="utf-8"))
    os.chdir(root)
    sys.path.insert(0, str(root))
    import torch
    from src.facerender.animate import AnimateFromCoeff
    from src.generate_batch import get_data
    from src.generate_facerender_batch import get_facerender_data
    from src.test_audio2coeff import Audio2Coeff
    from src.utils.init_path import init_path
    from src.utils.preprocess import CropAndExtract

    torch.set_num_threads(os.cpu_count() or 4)
    size, preprocess, device = int(jobs.get("size", 256)), "full", "cpu"
    started = time.time()
    paths = init_path(str(root / "checkpoints"), str(root / "src" / "config"), size, False,
                      preprocess)
    crop = CropAndExtract(paths, device)
    a2c = Audio2Coeff(paths, device)
    render = AnimateFromCoeff(paths, device)
    print(f"Lip-sync models ready in {time.time() - started:.0f}s", flush=True)

    done = 0
    for n, item in enumerate(jobs["items"]):
        t0 = time.time()
        work = Path(item["out"]).with_suffix("")
        shutil.rmtree(work, ignore_errors=True)
        (work / "first").mkdir(parents=True)
        try:
            coeff0, crop_pic, crop_info = crop.generate(item["image"], str(work / "first"),
                                                        preprocess, source_image_flag=True,
                                                        pic_size=size)
            if coeff0 is None:
                print(f"[{n}] no face found, skipped", flush=True)
                continue
            batch = get_data(coeff0, item["audio"], device, None, still=True)
            coeff = a2c.generate(batch, str(work), 0, None)
            data = get_facerender_data(coeff, crop_pic, coeff0, item["audio"], 2, None, None,
                                       None, expression_scale=float(jobs.get("expression", 1.3)),
                                       still_mode=True, preprocess=preprocess, size=size)
            result = render.generate(data, str(work), item["image"], crop_info, enhancer=None,
                                     background_enhancer=None, preprocess=preprocess,
                                     img_size=size)
            shutil.move(result, item["out"])
            done += 1
            print(f"[{n}] lip-synced in {time.time() - t0:.0f}s", flush=True)
        except Exception:  # noqa: BLE001 - one bad line keeps its bounce animation
            print(f"[{n}] failed:\n{traceback.format_exc()[-800:]}", flush=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    print(f"Lip-sync: {done}/{len(jobs['items'])} lines in {(time.time() - started) / 60:.1f} min",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
