"""MoGe-2 normals for each exported crop, given the crop's true horizontal FoV.
Run with the moge_env python: <python> <this> <crops_dir> <model id> <out_dir>
Writes <name>_normal.npy (H x W x 3, float16, MoGe's camera frame for the crop)."""
import json
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch
from moge.model.v2 import MoGeModel

torch.set_num_threads(12)
FULL = int(os.environ.get("FULL", 0))  # run on the whole photo, save only the crop's part


def main():
    crops, model_id, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    model = MoGeModel.from_pretrained(model_id).eval()
    for meta_path in sorted(crops.glob("*.json")):
        meta = json.loads(meta_path.read_text())
        rgb = cv2.cvtColor(cv2.imread(str(crops / f"{meta['name']}_{'full' if FULL else 'rgb'}.png")), cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        fov_x = float(np.degrees(2 * np.arctan(w / 2 / meta["f"])))
        t0 = time.perf_counter()
        with torch.no_grad():
            res = model.infer(torch.from_numpy(rgb).permute(2, 0, 1).float() / 255, fov_x=fov_x, use_fp16=False)
        dt = time.perf_counter() - t0
        normal = res["normal"].numpy()
        if FULL:
            x0, y0, x1, y1 = meta["box"]
            normal = normal[y0:y1, x0:x1]
        np.save(out / f"{meta['name']}_normal.npy", normal.astype(np.float16))
        print(f"{meta['name']}: {w}x{h} fov {fov_x:.1f} deg, {dt:.1f}s", flush=True)


if __name__ == "__main__":
    main()
