"""Write each case's crop (with wall around it) for the normal model.
Run from backend/: uv run python <this> <out_dir>"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

from cases import cases, crop_box
from wall_analysis import volume_scan as vs

PAD = 0.5  # wall around the volume, as a share of its larger side


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for c in cases():
        H, W = c["mask"].shape
        x0, y0, x1, y1 = crop_box(c["mask"], PAD)
        cv2.imwrite(str(out / f"{c['name']}_rgb.png"), cv2.cvtColor(c["rgb"][y0:y1, x0:x1], cv2.COLOR_RGB2BGR))
        cv2.imwrite(str(out / f"{c['name']}_full.png"), cv2.cvtColor(c["rgb"], cv2.COLOR_RGB2BGR))
        cv2.imwrite(str(out / f"{c['name']}_mask.png"), c["mask"][y0:y1, x0:x1].astype(np.uint8) * 255)
        faces = [{**f, "polygon": None if f["polygon"] is None else (f["polygon"] - [x0, y0]).tolist()} for f in c["faces"]]
        meta = {"name": c["name"], "box": [int(x0), int(y0), int(x1), int(y1)], "size": [W, H],
                "f": vs._focal_px((W, H), None), "gravity": c["gravity"].tolist(), "faces": faces, "wall_deg": c["wall_deg"]}
        (out / f"{c['name']}.json").write_text(json.dumps(meta))
        print(c["name"], meta["box"], round(meta["f"]))


if __name__ == "__main__":
    main()
