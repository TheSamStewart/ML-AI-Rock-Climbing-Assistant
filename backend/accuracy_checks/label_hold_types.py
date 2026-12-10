"""DEV ONLY - a local page for labelling hold types on the field captures
(#43, slice 2). The labels are the answer key eval_hold_type.py scores the
classifiers against. Not used by the API.

Two passes (see the issue spec, "Contracts: slice 2, labelling"):
  pass 1  pre-filled with Haiku's answers; you confirm or correct each one.
          Writes field_captures/<capture>/hold_types.json
  pass 2  blind (no Haiku answers shown), a few days later, on ~3 captures.
          Writes field_captures/<capture>/hold_types_2.json

Each hold gets a type as mounted and a facing (docs/hold_types.md), plus a
"turned" tick when its type as mounted isn't what its shape suggests. Facing
is never pre-filled.

Every answer is saved straight away, so you can close the page and carry on
later. The server listens on 127.0.0.1 only and uses no extra packages.

Pass 1's pre-fill comes from eval_hold_type's saved answers (default: the temp
folder it writes to). Run that first if they're missing:
  uv run python -m accuracy_checks.eval_hold_type --parallel 5

Usage (from backend/):
  uv run python -m accuracy_checks.label_hold_types            # opens the browser
  uv run python -m accuracy_checks.label_hold_types --port 8800 --no-browser
"""

import argparse
import json
import math
import os
import re
import tempfile
import threading
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageDraw, ImageOps

from wall_analysis.hold_type_defs import (
    AS_MOUNTED, FACING_BETWEEN, FACING_DEFINITIONS, FACING_VOLUMES, FACINGS, HOLD_TYPE_DEFINITIONS, HOLD_TYPES,
    MACRO_VS_VOLUME,
)

ROOT = Path(__file__).resolve().parents[2]
CAPTURES = ROOT / "backend" / "field_captures"
DEFAULT_PREFILL = Path(tempfile.gettempdir()) / "eval_hold_type"
ASSET_CACHE = Path(tempfile.gettempdir()) / "label_hold_types"

PASS_FILES = {1: "hold_types.json", 2: "hold_types_2.json"}
FLAGS = ("unclear", "not_a_hold")
LABELLED_CLASSES = ("HOLD", "VOLUME")
#Suggested for the blind second pass: a mid-size wall, one with no volumes,
#and the busiest (spec Decisions, "Slice 2 labelling").
DOUBLE_LABEL = ("173154", "174106", "174447")
PREFILL_MODEL = "claude-haiku-5-5"

#The human sees more of the surroundings than Haiku's 25% padding, and a
#bigger picture: small jibs are upscaled so they're visible.
CROP_PAD_FRAC = 0.6
CROP_MIN_SIDE_PX = 48
CROP_OUT_PX = 480
OUTLINE_RGB = (255, 0, 255)
#Written into each capture's .built marker; bump it when the assets change so
#cached ones are rebuilt. 2: the context photo is full resolution, for zooming.
ASSETS_VERSION = "2"

_build_locks: dict[str, threading.Lock] = {}
_build_locks_guard = threading.Lock()
_save_lock = threading.Lock()


# ---------------------------------------------------------------- label files

def label_ids(detections: list[dict]) -> list[int]:
    """The ids that get a label: every HOLD and VOLUME, in detection order."""
    return [d["id"] for d in detections if d.get("class_name") in LABELLED_CLASSES]


def _empty_hold() -> dict:
    return {"type": None, "type2": None, "facing": None, "turned": False, "flag": None}


def validate_holds(holds: dict, ids: list[int]) -> dict:
    """Normalise the page's answers to {"<id>": {"type", "type2", "facing", "turned", "flag"}} for
    every id in `ids`. Missing ids come back unlabelled. Raises ValueError on
    anything the label file mustn't hold."""
    if not isinstance(holds, dict):
        raise ValueError("holds must be an object")
    known = {str(i) for i in ids}
    for key in holds:
        if str(key) not in known:
            raise ValueError(f"unknown hold id {key!r}")
    out = {}
    for i in ids:
        raw = holds.get(str(i), holds.get(i))
        if raw is None:
            out[str(i)] = _empty_hold()
            continue
        if not isinstance(raw, dict):
            raise ValueError(f"hold {i}: must be an object")
        t, t2, flag = raw.get("type"), raw.get("type2"), raw.get("flag")
        facing, turned = raw.get("facing"), raw.get("turned", False)
        if t is not None and t not in HOLD_TYPES:
            raise ValueError(f"hold {i}: unknown type {t!r}")
        if t2 is not None:
            if t2 not in HOLD_TYPES:
                raise ValueError(f"hold {i}: unknown type2 {t2!r}")
            if t is None:
                raise ValueError(f"hold {i}: type2 without a type")
            if t2 == t:
                raise ValueError(f"hold {i}: type2 equals type")
        if facing is not None:
            if facing not in FACINGS:
                raise ValueError(f"hold {i}: unknown facing {facing!r}")
            if t is None:
                raise ValueError(f"hold {i}: facing without a type")
            if t == "volume" and facing != "none":
                raise ValueError(f"hold {i}: a volume's facing is none")
        if not isinstance(turned, bool):
            raise ValueError(f"hold {i}: turned must be true or false")
        if turned and t is None:
            raise ValueError(f"hold {i}: turned without a type")
        if flag is not None:
            if flag not in FLAGS:
                raise ValueError(f"hold {i}: unknown flag {flag!r}")
            if t is not None or facing is not None or turned:
                raise ValueError(f"hold {i}: a flagged hold can't have a type, facing or turned")
        out[str(i)] = {"type": t, "type2": t2, "facing": facing, "turned": turned, "flag": flag}
    return out


def _done(h: dict) -> bool:
    """A type and a facing, or a flag. Holds from files written before facing
    existed have no facing, so they aren't done until they get one."""
    return (h.get("type") is not None and h.get("facing") is not None) or h.get("flag") is not None


def is_complete(holds: dict) -> bool:
    return all(_done(h) for h in holds.values())


def load_prefill(result_path: Path, ids: list[int]) -> dict[int, str | None]:
    """Haiku's type per id from an eval_hold_type result.json. Anything
    missing, unreadable or not one of HOLD_TYPES gives None."""
    found: dict[int, str | None] = {}
    try:
        result = json.loads(Path(result_path).read_text(encoding="utf-8"))
        for t in result.get("types") or []:
            if isinstance(t, dict) and isinstance(t.get("id"), int) and t["id"] not in found:
                found[t["id"]] = t.get("type") if t.get("type") in HOLD_TYPES else None
    except (OSError, ValueError, AttributeError):
        found = {}
    return {i: found.get(i) for i in ids}


def new_label_file(capture: str, pass_no: int, ids: list[int], prefill: dict[int, str | None]) -> dict:
    """A fresh label file. Pass 2 is blind, so it never carries a pre-fill."""
    if pass_no == 2:
        prefill = {}
    pre = {i: prefill.get(i) for i in ids}
    holds = {str(i): {**_empty_hold(), "prefill": pre[i]} for i in ids}
    prefilled = any(v is not None for v in pre.values())
    return {
        "capture": capture,
        "pass": pass_no,
        "prefilled": prefilled,
        "prefill_model": PREFILL_MODEL if prefilled else None,
        "updated_at": _now(),
        "complete": False,
        "holds": holds,
    }


def merge_answers(existing: dict, answers: dict) -> dict:
    """The saved file with the page's validated answers in it. The pre-fill
    stays the server's copy: the page can't change what it was shown."""
    holds = {}
    for key, h in answers.items():
        prefill = (existing.get("holds", {}).get(key) or {}).get("prefill")
        holds[key] = {**h, "prefill": prefill}
    return {**existing, "holds": holds, "complete": is_complete(answers), "updated_at": _now()}


def write_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------- captures

def capture_folders(root: Path = CAPTURES) -> dict[str, Path]:
    """Capture name -> folder, for folders with a capture.json. This set is
    the only thing the server accepts as a capture name."""
    return {p.name: p for p in sorted(root.iterdir()) if p.is_dir() and (p / "capture.json").exists()}


def _detections(folder: Path) -> list[dict]:
    return json.loads((folder / "capture.json").read_text(encoding="utf-8"))["detections"]


def _read_label_file(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def open_label_file(folder: Path, pass_no: int, prefill_dir: Path) -> dict:
    """The capture's label file for this pass, created (with the pre-fill
    copied in, for pass 1) the first time it's opened."""
    path = folder / PASS_FILES[pass_no]
    ids = label_ids(_detections(folder))
    with _save_lock:
        data = _read_label_file(path)
        if data is None:
            prefill = load_prefill(prefill_dir / folder.name / "result.json", ids)
            data = new_label_file(folder.name, pass_no, ids, prefill)
            write_atomic(path, data)
    return data


def progress(folder: Path, pass_no: int) -> dict | None:
    data = _read_label_file(folder / PASS_FILES[pass_no])
    if data is None:
        return None
    holds = data.get("holds") or {}
    done = sum(1 for h in holds.values() if _done(h))
    #Worked out, not read from the file: an older file says complete before
    #its holds have a facing.
    return {"done": done, "total": len(holds), "complete": done == len(holds)}


# ----------------------------------------------------------------------- images

def _bbox_px(det: dict, w: int, h: int) -> tuple[list[tuple[float, float]], float, float, float, float]:
    pts = [(p["x"] * w, p["y"] * h) for p in det.get("polygon") or []]
    if not pts:
        c = det["centroid"]
        pts = [(c["x"] * w, c["y"] * h)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return pts, min(xs), min(ys), max(xs), max(ys)


def _crop(image: Image.Image, det: dict) -> Image.Image:
    w, h = image.size
    pts, x0, y0, x1, y1 = _bbox_px(det, w, h)
    side = max(x1 - x0, y1 - y0, 1)
    side = max(side + 2 * CROP_PAD_FRAC * side, CROP_MIN_SIDE_PX)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left = int(max(0, math.floor(cx - side / 2)))
    top = int(max(0, math.floor(cy - side / 2)))
    right = int(min(w, max(left + 1, math.ceil(cx + side / 2))))
    bottom = int(min(h, max(top + 1, math.ceil(cy + side / 2))))
    crop = image.crop((left, top, right, bottom)).convert("RGB")
    scale = CROP_OUT_PX / max(crop.size)
    crop = crop.resize((max(1, round(crop.size[0] * scale)), max(1, round(crop.size[1] * scale))), Image.LANCZOS)
    if len(pts) >= 3:
        outline = [((x - left) * scale, (y - top) * scale) for x, y in pts]
        ImageDraw.Draw(crop).line(outline + [outline[0]], fill=OUTLINE_RGB, width=3)
    return crop


def build_assets(folder: Path, dest: Path) -> dict[str, list[float]]:
    """Writes crop_<id>.jpg per labelled hold and a full-resolution context.jpg
    to `dest` (once; reused after), and returns each hold's normalized box
    [x0, y0, x1, y1] for drawing on the context photo."""
    detections = [d for d in _detections(folder) if d.get("class_name") in LABELLED_CLASSES]
    boxes = {}
    for d in detections:
        _, x0, y0, x1, y1 = _bbox_px(d, 1, 1)
        boxes[str(d["id"])] = [x0, y0, x1, y1]

    with _build_locks_guard:
        lock = _build_locks.setdefault(folder.name, threading.Lock())
    with lock:
        marker = dest / ".built"
        if marker.exists() and marker.read_text() == ASSETS_VERSION:
            return boxes
        dest.mkdir(parents=True, exist_ok=True)
        capture = json.loads((folder / "capture.json").read_text(encoding="utf-8"))
        image = ImageOps.exif_transpose(Image.open(folder / capture["photo"]["file"]))
        image.load()
        for d in detections:
            _crop(image, d).save(dest / f"crop_{d['id']}.jpg", quality=90)
        image.convert("RGB").save(dest / "context.jpg", quality=85)
        marker.write_text(ASSETS_VERSION)
    return boxes


# ----------------------------------------------------------------------- server

_IMAGE_NAME = re.compile(r"^(crop_\d+|context)\.jpg$")


def make_handler(captures: dict[str, Path], prefill_dir: Path, cache: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  #quiet: one line per save is enough
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            #Only the images are cached: a cached page would hide changes to
            #the tool after a restart.
            self.send_header("Cache-Control", "max-age=3600" if ctype == "image/jpeg" else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json")

        def _capture_and_pass(self, name: str, query: dict) -> tuple[Path, int] | None:
            folder = captures.get(name)
            pass_raw = (query.get("pass") or ["1"])[0]
            if folder is None or pass_raw not in ("1", "2"):
                self._json(HTTPStatus.NOT_FOUND, {"error": "unknown capture or pass"})
                return None
            return folder, int(pass_raw)

        def do_GET(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            parts = [p for p in url.path.split("/") if p]
            try:
                if not parts:
                    self._send(HTTPStatus.OK, PAGE.encode(), "text/html; charset=utf-8")
                elif parts == ["api", "captures"]:
                    rows = []
                    for name, folder in captures.items():
                        rows.append({
                            "name": name,
                            "holds": len(label_ids(_detections(folder))),
                            "pass1": progress(folder, 1),
                            "pass2": progress(folder, 2),
                            "suggested_pass2": any(s in name for s in DOUBLE_LABEL),
                            "has_prefill": (prefill_dir / name / "result.json").exists(),
                        })
                    self._json(HTTPStatus.OK, {"captures": rows})
                elif len(parts) == 3 and parts[:2] == ["api", "capture"]:
                    found = self._capture_and_pass(parts[2], query)
                    if found is None:
                        return
                    folder, pass_no = found
                    boxes = build_assets(folder, cache / folder.name)
                    data = open_label_file(folder, pass_no, prefill_dir)
                    if pass_no == 2:  #blind: never send a pre-fill
                        for h in data["holds"].values():
                            h["prefill"] = None
                    dets = {str(d["id"]): d for d in _detections(folder)}
                    self._json(HTTPStatus.OK, {
                        "file": data,
                        "ids": label_ids(list(dets.values())),
                        "boxes": boxes,
                        "classes": {k: dets[k]["class_name"] for k in boxes},
                        "types": list(HOLD_TYPES),
                        "definitions": HOLD_TYPE_DEFINITIONS,
                        "macro_vs_volume": MACRO_VS_VOLUME,
                        "facings": list(FACINGS),
                        "facing_definitions": FACING_DEFINITIONS,
                        "as_mounted": AS_MOUNTED,
                        "facing_between": FACING_BETWEEN,
                        "facing_volumes": FACING_VOLUMES,
                    })
                elif len(parts) == 3 and parts[0] == "img" and parts[1] in captures and _IMAGE_NAME.match(parts[2]):
                    path = cache / parts[1] / parts[2]
                    if not path.exists():
                        self._json(HTTPStatus.NOT_FOUND, {"error": "not built yet"})
                        return
                    self._send(HTTPStatus.OK, path.read_bytes(), "image/jpeg")
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except Exception as e:  #a dev tool: show the error rather than drop the connection
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(e).__name__}: {e}"})

        def do_POST(self):
            #Read the body first, even for a request that's refused, so the
            #client isn't reset mid-send (seen on Windows).
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            raw = self.rfile.read(length) if length > 0 else b""
            url = urlparse(self.path)
            parts = [p for p in url.path.split("/") if p]
            if len(parts) != 3 or parts[:2] != ["api", "save"]:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            found = self._capture_and_pass(parts[2], parse_qs(url.query))
            if found is None:
                return
            folder, pass_no = found
            try:
                body = json.loads(raw or b"{}")
                ids = label_ids(_detections(folder))
                answers = validate_holds(body.get("holds"), ids)
            except (ValueError, AttributeError) as e:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return
            path = folder / PASS_FILES[pass_no]
            with _save_lock:
                existing = _read_label_file(path)
                if existing is None:
                    self._json(HTTPStatus.CONFLICT, {"error": "label file missing; reload the page"})
                    return
                data = merge_answers(existing, answers)
                write_atomic(path, data)
            self._json(HTTPStatus.OK, progress(folder, pass_no))

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--prefill", type=Path, default=DEFAULT_PREFILL,
                        help=f"eval_hold_type output folder with each capture's result.json (default {DEFAULT_PREFILL})")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    captures = capture_folders()
    missing = [n for n in captures if not (args.prefill / n / "result.json").exists()]
    if missing:
        print(f"No Haiku answers for {len(missing)} capture(s); pass 1 on those starts blank. "
              "Run accuracy_checks.eval_hold_type first to pre-fill them.")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(captures, args.prefill, ASSET_CACHE))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Labelling {len(captures)} captures at {url}  (Ctrl+C to stop; every answer is already saved)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hold labelling</title>
<style>
:root { --bg:#16181c; --panel:#20232a; --line:#333842; --text:#e8e8ea; --muted:#9aa0aa;
        --accent:#e040e0; --ok:#4caf7a; --warn:#e0a040; --sel:#3b6fd8; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.4 system-ui, sans-serif; }
a { color:#8ab4ff; }
header { display:flex; align-items:center; gap:12px; padding:10px 16px; border-bottom:1px solid var(--line); flex-wrap:wrap; }
header h1 { font-size:17px; margin:0; font-weight:600; }
.muted { color:var(--muted); }
button { background:var(--panel); color:var(--text); border:1px solid var(--line); border-radius:6px;
         padding:6px 10px; font:inherit; cursor:pointer; }
button:hover { border-color:#556; }
main { padding:12px 16px; }
table { border-collapse:collapse; width:100%; max-width:900px; }
th, td { text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); }
.bar { height:6px; background:var(--line); border-radius:3px; overflow:hidden; min-width:80px; }
.bar > i { display:block; height:100%; background:var(--ok); }
.views { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:12px; }
@media (max-width:800px) { .views { grid-template-columns:1fr; } }
.view { background:#000; border:1px solid var(--line); border-radius:8px; display:flex; align-items:center;
        justify-content:center; height:min(62vh,560px); overflow:hidden; position:relative; }
.view img { max-width:100%; max-height:100%; display:block; }
.view > * { transform-origin:0 0; }
.view.zoomed { cursor:grab; }
.view.zoomed:active { cursor:grabbing; }
.ctx { position:relative; display:inline-block; max-height:100%; }
.ctx img { max-height:min(62vh,560px); }
.box { position:absolute; border:3px solid var(--accent); box-shadow:0 0 0 2px #000; pointer-events:none; }
.keys { display:grid; grid-template-columns:repeat(5, minmax(0,1fr)); gap:6px; margin-top:12px; }
.keys button { text-align:left; padding:8px; }
.keys button kbd, .flags kbd { color:var(--muted); margin-right:6px; }
.keys button.t1 { background:var(--sel); border-color:var(--sel); }
.keys button.t2 { outline:2px dashed #9bb8ff; outline-offset:-4px; }
.keys button.pre { border-color:var(--warn); border-width:2px; }
.flags { display:flex; gap:6px; margin-top:6px; flex-wrap:wrap; }
.facings { display:flex; gap:12px; margin-top:8px; flex-wrap:wrap; align-items:center; }
.fgrid { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:4px; }
.fgrid button { text-align:left; padding:6px 8px; }
.facings button.on { background:var(--sel); border-color:var(--sel); }
.facings button.turned { background:var(--warn); color:#000; }
.flags button.on { background:var(--warn); color:#000; }
.status { margin-left:auto; display:flex; gap:12px; align-items:center; }
#saved.err { color:#ff7070; font-weight:600; }
.help { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:10px 14px; margin-top:12px; font-size:14px; }
.help dt { font-weight:600; } .help dd { margin:0 0 6px 0; color:var(--muted); }
.pill { font-size:12px; padding:1px 6px; border-radius:9px; background:var(--line); }
.done { color:var(--ok); }
</style></head><body>
<div id="app"></div>
<script>
const app = document.getElementById("app");
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const params = new URLSearchParams(location.search);

async function api(path, opts) {
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({error: r.statusText}));
  if (!r.ok) throw new Error(body.error || r.statusText);
  return body;
}

function bar(p) {
  if (!p) return '<span class="muted">not started</span>';
  const pct = p.total ? Math.round(100 * p.done / p.total) : 100;
  return `<div class="bar"><i style="width:${pct}%"></i></div><span class="${p.complete ? "done" : "muted"}">${p.done}/${p.total}${p.complete ? " ✓" : ""}</span>`;
}

async function index() {
  app.innerHTML = '<header><h1>Hold labelling</h1></header><main>Loading…</main>';
  const {captures} = await api("/api/captures");
  const total = captures.reduce((a, c) => a + c.holds, 0);
  const done = captures.reduce((a, c) => a + (c.pass1 ? c.pass1.done : 0), 0);
  app.innerHTML = `<header><h1>Hold labelling</h1><span class="muted">pass 1: ${done}/${total} holds</span></header><main>
  <p>Each hold gets a <b>type as mounted</b> (the grip a hand uses on it where it's bolted) and a <b>facing</b> (Q W E / A S D / Z X C, laid out like the directions; S = none; a volume is always none). Tick <b>turned</b> (T) when that type isn't what its shape suggests.<br>
  <b>Pass 1</b>: label every capture. Haiku's type is outlined in orange; press <kbd>Enter</kbd> if it's right, or the key for the right type. Facing is never pre-filled.<br>
  <b>Pass 2</b>: in a few days, label the ★ captures again. It's blind (no guesses shown) and doesn't look at pass 1.</p>
  <table><tr><th>Capture</th><th>Holds</th><th>Pass 1 (pre-filled)</th><th></th><th>Pass 2 (blind)</th><th></th></tr>
  ${captures.map(c => `<tr>
    <td>${esc(c.name)}${c.has_prefill ? "" : ' <span class="pill" title="No Haiku answers found: pass 1 starts blank">no pre-fill</span>'}</td>
    <td>${c.holds}</td>
    <td>${bar(c.pass1)}</td><td><button onclick="go('${esc(c.name)}',1)">${c.pass1 && c.pass1.done ? "Continue" : "Label"}</button></td>
    <td>${c.suggested_pass2 ? "★ " : ""}${bar(c.pass2)}</td><td><button onclick="go('${esc(c.name)}',2)">Label blind</button></td>
  </tr>`).join("")}</table></main>`;
}

function go(name, pass) { location.search = `?capture=${encodeURIComponent(name)}&pass=${pass}`; }

// ------------------------------------------------------------ labelling view
let S = null;   // {name, pass, ids, holds, prefill, boxes, classes, types, defs, mvv, facings, fdefs, mounted, between, volumes, pos, help}

async function label(name, pass) {
  app.innerHTML = '<header><h1>Hold labelling</h1></header><main>Preparing crops (first open of a capture takes a few seconds)…</main>';
  let d;
  try { d = await api(`/api/capture/${encodeURIComponent(name)}?pass=${pass}`); }
  catch (e) { app.innerHTML = `<main>Couldn't open ${esc(name)}: ${esc(e.message)} <a href="/">Back</a></main>`; return; }
  const holds = {}, prefill = {};
  for (const id of d.ids) {
    const h = d.file.holds[String(id)] || {};
    holds[id] = {type: h.type ?? null, type2: h.type2 ?? null, facing: h.facing ?? null, turned: !!h.turned, flag: h.flag ?? null};
    prefill[id] = h.prefill ?? null;
  }
  S = {name, pass, ids: d.ids, holds, prefill, boxes: d.boxes, classes: d.classes, types: d.types,
       defs: d.definitions, mvv: d.macro_vs_volume, facings: d.facings, fdefs: d.facing_definitions,
       mounted: d.as_mounted, between: d.facing_between, volumes: d.facing_volumes, pos: 0, help: false};
  const first = S.ids.findIndex(id => !labelled(id));
  S.pos = first < 0 ? 0 : first;
  render();
}

const labelled = id => (S.holds[id].type !== null && S.holds[id].facing !== null) || S.holds[id].flag !== null;
const complete = h => h.type !== null && h.facing !== null;
// Keys laid out as the directions they mean, S (the centre) = none; insertion
// order is the on-screen 3x3 grid.
const FACING_KEYS = {q: "up-left", w: "up", e: "up-right", a: "left", s: "none", d: "right",
                     z: "down-left", x: "down", c: "down-right"};
const ARROW = {"up-left": "↖", up: "↑", "up-right": "↗", left: "←", none: "•", right: "→",
               "down-left": "↙", down: "↓", "down-right": "↘"};
const keyOfFacing = f => Object.keys(FACING_KEYS).find(k => FACING_KEYS[k] === f).toUpperCase();
const keyOf = i => String((i + 1) % 10);   // types 0..9 -> keys 1..9, 0

function render() {
  const id = S.ids[S.pos], h = S.holds[id], pre = S.prefill[id], box = S.boxes[String(id)];
  const done = S.ids.filter(labelled).length, all = done === S.ids.length;
  const [x0, y0, x1, y1] = box;
  app.innerHTML = `<header>
    <a href="/">← All captures</a>
    <h1>${esc(S.name)}</h1>
    <span class="pill">pass ${S.pass}${S.pass === 2 ? " · blind" : ""}</span>
    <span>hold <b>${S.pos + 1}</b> of ${S.ids.length} · id ${id} · ${esc(S.classes[String(id)] || "")}</span>
    <div class="status">${bar({done, total: S.ids.length, complete: all})}<span id="saved" class="muted"></span></div>
  </header><main>
  ${all ? `<p class="done"><b>This capture is done.</b> <a href="/">Back to the list</a> for the next one. You can still go back and change answers.</p>` : ""}
  <div class="views">
    <div class="view"><img src="/img/${encodeURIComponent(S.name)}/crop_${id}.jpg" alt="hold ${id}"></div>
    <div class="view"><div class="ctx"><img src="/img/${encodeURIComponent(S.name)}/context.jpg" alt="whole wall">
      <div class="box" style="left:${x0*100}%;top:${y0*100}%;width:${Math.max(0.6,(x1-x0)*100)}%;height:${Math.max(0.4,(y1-y0)*100)}%"></div></div></div>
  </div>
  <div class="keys">${S.types.map((t, i) => {
      const cls = [h.type === t ? "t1" : "", h.type2 === t ? "t2" : "", (h.type === null && h.flag === null && pre === t) ? "pre" : ""].join(" ");
      return `<button class="${cls}" onclick="setType('${t}', event.shiftKey)" title="${esc(S.defs[t])}"><kbd>${keyOf(i)}</kbd>${t}</button>`;
    }).join("")}</div>
  <div class="facings"><span class="muted">facing:</span><div class="fgrid">${Object.values(FACING_KEYS).map(f =>
      `<button class="${h.facing === f ? "on" : ""}" onclick="setFacing('${f}')" title="${esc(S.fdefs[f])}"><kbd>${keyOfFacing(f)}</kbd>${ARROW[f]} ${f}</button>`).join("")}</div>
    <button class="${h.turned ? "turned" : ""}" onclick="toggleTurned()" title="The type as mounted isn't what its shape suggests"><kbd>T</kbd>turned${h.turned ? " ✓" : ""}</button>
  </div>
  <div class="flags">
    <button class="${h.flag === "unclear" ? "on" : ""}" onclick="setFlag('unclear')"><kbd>U</kbd>can't tell</button>
    <button class="${h.flag === "not_a_hold" ? "on" : ""}" onclick="setFlag('not_a_hold')"><kbd>N</kbd>not a hold</button>
    <button onclick="move(-1)"><kbd>←</kbd>back</button>
    <button onclick="move(1)"><kbd>→</kbd>next</button>
    <button onclick="nextUnlabelled()"><kbd>Tab</kbd>next unlabelled</button>
    <button onclick="clearHold()"><kbd>Del</kbd>clear</button>
    <button onclick="S.help=!S.help;render()"><kbd>H</kbd>definitions</button>
  </div>
  <p class="muted" style="margin:8px 0 0">
    <b>Number</b> = type as mounted, <b>Q W E / A S D / Z X C</b> = facing, laid out like the directions (<b>S</b> = no single facing; a volume gets none by itself); once a hold has both it moves on. <b>T</b> first = turned.
    <b>Shift+number</b> first = a second type (e.g. a sloping pinch).
    <b>Scroll</b> on a picture to zoom, drag to move, double-click to reset.
    ${S.pass === 1 ? "<b>Enter</b> = Haiku's guess (orange) is right." : "<b>Enter</b> = keep this answer and move on."}
  </p>
  ${S.help ? `<dl class="help">${S.types.map((t, i) => `<dt>${keyOf(i)} · ${t}</dt><dd>${esc(S.defs[t])}</dd>`).join("")}
    <dt>As mounted</dt><dd>${esc(S.mounted)}</dd>
    <dt>Macro or volume?</dt><dd>${esc(S.mvv)}</dd>
    ${S.facings.map(f => `<dt>${keyOfFacing(f)} · facing ${f}</dt><dd>${esc(S.fdefs[f])}</dd>`).join("")}
    <dt>In between</dt><dd>${esc(S.between)}</dd>
    <dt>Volumes</dt><dd>${esc(S.volumes)}</dd>
    <dt>T · turned</dt><dd>The type as mounted isn't the type its shape alone would suggest (e.g. a pinch turned so it climbs like a jug).</dd></dl>` : ""}
  </main>`;
  document.querySelectorAll(".view").forEach(zoomable);
}

// Wheel zooms a picture about the cursor, drag pans, double-click resets.
// The zoom starts fresh on each hold because render() rebuilds the views.
function zoomable(view) {
  const el = view.firstElementChild;   // the crop, or the wall photo with its box
  let z = 1, x = 0, y = 0, drag = null;
  const apply = () => {
    el.style.transform = `translate(${x}px,${y}px) scale(${z})`;
    view.classList.toggle("zoomed", z > 1);
  };
  view.addEventListener("wheel", e => {
    e.preventDefault();
    const nz = Math.min(12, Math.max(1, z * Math.exp(-e.deltaY * 0.0015)));
    // With the origin at the element's top-left, the point under the cursor is
    // (cursor - rect.left) on screen; shift by (1 - nz/z) of that to keep it there.
    const r = el.getBoundingClientRect();
    x += (1 - nz / z) * (e.clientX - r.left);
    y += (1 - nz / z) * (e.clientY - r.top);
    z = nz;
    if (z === 1) x = y = 0;
    apply();
  }, {passive: false});
  view.addEventListener("pointerdown", e => {
    if (z === 1) return;
    drag = {px: e.clientX, py: e.clientY};
    view.setPointerCapture(e.pointerId);
  });
  view.addEventListener("pointermove", e => {
    if (!drag) return;
    x += e.clientX - drag.px; y += e.clientY - drag.py;
    drag = {px: e.clientX, py: e.clientY};
    apply();
  });
  view.addEventListener("pointerup", () => { drag = null; });
  view.addEventListener("dblclick", () => { z = 1; x = y = 0; apply(); });
}

let saveChain = Promise.resolve();
function save() {
  const holds = {};
  // A second type, facing or turned chosen before the main type stays on the
  // page until the type is pressed; the file never holds them without a type.
  for (const id of S.ids) {
    const h = S.holds[id], typed = h.type !== null;
    holds[id] = {type: h.type, type2: typed ? h.type2 : null, facing: typed ? h.facing : null,
                 turned: typed && h.turned, flag: h.flag};
  }
  const body = JSON.stringify({holds});
  saveChain = saveChain.then(async () => {
    const el = () => document.getElementById("saved");
    try {
      await api(`/api/save/${encodeURIComponent(S.name)}?pass=${S.pass}`, {method: "POST", headers: {"Content-Type": "application/json"}, body});
      if (el()) { el().textContent = "saved"; el().className = "muted"; }
    } catch (e) {
      if (el()) { el().textContent = "NOT SAVED: " + e.message; el().className = "err"; }
    }
  });
}

function setType(t, second) {
  const h = S.holds[S.ids[S.pos]];
  if (second) {
    if (h.type === t) return;
    h.type2 = h.type2 === t ? null : t;
    h.flag = null;
    if (h.type === null) h.pendingSecond = true;   // the main type comes next
    save(); render(); return;
  }
  // Changing a volume to another type drops the automatic "none", so the hold
  // waits for a real facing instead of moving on with it.
  if (h.type === "volume" && t !== "volume") h.facing = null;
  h.type = t; h.flag = null;
  if (h.type2 === t) h.type2 = null;
  if (t === "volume") h.facing = "none";
  delete h.pendingSecond;
  save(); complete(h) ? move(1) : render();
}

function setFacing(f) {
  const h = S.holds[S.ids[S.pos]];
  if (h.type === "volume" && f !== "none") return;   // a volume's facing is always none
  h.facing = f; h.flag = null;
  save(); complete(h) ? move(1) : render();
}

function toggleTurned() {
  const h = S.holds[S.ids[S.pos]];
  h.turned = !h.turned; h.flag = null;
  save(); render();
}

function setFlag(f) {
  const h = S.holds[S.ids[S.pos]];
  h.flag = h.flag === f ? null : f; h.type = null; h.type2 = null; h.facing = null; h.turned = false;
  save(); if (h.flag) move(1); else render();
}

function accept() {
  const id = S.ids[S.pos], h = S.holds[id];
  if (h.type === null && h.flag === null) {
    if (!S.prefill[id]) return;              // nothing to accept
    h.type = S.prefill[id];
    if (h.type2 === h.type) h.type2 = null;
    if (h.type === "volume") h.facing = "none";
    save();
  }
  h.flag !== null || complete(h) ? move(1) : render();
}

function clearHold() {
  S.holds[S.ids[S.pos]] = {type: null, type2: null, facing: null, turned: false, flag: null};
  save(); render();
}

function move(step) {
  S.pos = Math.min(S.ids.length - 1, Math.max(0, S.pos + step));
  render();
}

function nextUnlabelled() {
  for (let k = 1; k <= S.ids.length; k++) {
    const p = (S.pos + k) % S.ids.length;
    if (!labelled(S.ids[p])) { S.pos = p; break; }
  }
  render();
}

document.addEventListener("keydown", e => {
  if (!S || e.ctrlKey || e.metaKey || e.altKey) return;
  const m = /^(?:Digit|Numpad)(\d)$/.exec(e.code);
  if (m) {
    e.preventDefault();
    const n = Number(m[1]), i = n === 0 ? 9 : n - 1;
    if (i < S.types.length) setType(S.types[i], e.shiftKey);
    return;
  }
  const k = e.key;
  if (k === "Enter") { e.preventDefault(); accept(); }
  else if (k === "ArrowLeft" || k === "Backspace") { e.preventDefault(); move(-1); }
  else if (k === "ArrowRight" || k === " ") { e.preventDefault(); move(1); }
  else if (k === "Tab") { e.preventDefault(); nextUnlabelled(); }
  else if (k === "Delete") { e.preventDefault(); clearHold(); }
  else if (k === "u" || k === "U") setFlag("unclear");
  else if (k === "n" || k === "N") setFlag("not_a_hold");
  else if (k === "h" || k === "H") { S.help = !S.help; render(); }
  else if (FACING_KEYS[k.toLowerCase()]) setFacing(FACING_KEYS[k.toLowerCase()]);
  else if (k === "t" || k === "T") toggleTurned();
});

if (params.get("capture")) label(params.get("capture"), Number(params.get("pass")) === 2 ? 2 : 1);
else index();
</script></body></html>
"""


if __name__ == "__main__":
    main()
