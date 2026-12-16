"""DEV ONLY - a local page for reviewing the merged hold dataset (#43, slice 4b).

Grid view: one source and type at a time, 50 crops per screen. Click a crop
whose type is wrong; hover one and press D (direction wrong) or O (outline
needs re-annotating); Enter accepts the screen. Holds the classifier
(training.dino.PRELABELS) disagrees with come first.

Fix view: one flagged hold at a time, for the correction passes: wrong types,
wrong directions, CVAT pinches with no axis, and outline flags (to undo one
set by mistake).

Reviewed: all of CVAT, plus 250 from each public source, picked by a hash of
each hold's id so the sample stays put when other holds come and go (its
type-flag rate estimates how often that source's labels are wrong). The field
captures are the test set and are labelled with accuracy_checks.label_hold_types.

Writes datasets/review/review.json (tracked), which training.hold_dataset
applies. --export collects the open flags under datasets/flagged/<flag>/:
the crops plus list.json (source, photo, box, label), e.g. the photos to fix
in CVAT for outlines.

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 4b".
Usage (from backend/, after training.hold_dataset and training.dino):
  uv run python -m training.review_grid            # opens the browser
  uv run python -m training.review_grid --export
"""

import argparse
import copy
import hashlib
import json
import shutil
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import ImageDraw

from accuracy_checks.label_hold_types import write_atomic
from training.dino import COARSE, NO_FACING, PRELABELS, load_records
from training.hold_dataset import BACKEND, DATASETS, FLAGS, REVIEW, _open, fit_square, open_flags, square_crop_box
from wall_analysis.hold_type_defs import HOLD_TYPES, PINCH_AXES

FIX_LISTS = ("type", "direction", "pinch_axis", "outline")
PUBLIC = ("maine", "patrick", "capstone", "clinbing")
SAMPLE = 250
SCREEN = 50
TILE = 192
#"fit": tiles at one scale per box (hold_dataset.fit_square); older tiles were made another way.
TILES = DATASETS / "merged" / "tiles_fit"
FLAGGED = DATASETS / "flagged"

_lock = threading.Lock()


def empty_review() -> dict:
    return {"seen": [], "flags": {}, "corrections": {}}


def load_review(path: Path = REVIEW) -> dict:
    return {**empty_review(), **json.loads(path.read_text(encoding="utf-8"))} if path.exists() else empty_review()


def review_set(records: list[dict], n: int = SAMPLE, seed: int = 0) -> list[dict]:
    """Every CVAT hold, plus n from each public source: the n with the lowest
    hash of (seed, id). A hold's hash doesn't depend on any other hold, so
    adding or dropping one record changes at most one place in the sample,
    and one source never moves another's."""
    out = [r for r in records if r["source"] == "cvat"]
    rank = lambda r: hashlib.sha1(f"{seed}:{r['id']}".encode()).hexdigest()
    for source in PUBLIC:
        out += sorted((r for r in records if r["source"] == source), key=rank)[:n]
    return out


def current(r: dict, review: dict) -> tuple[str, str | None]:
    """(type, coarse facing) with the human's corrections on top."""
    c = review["corrections"].get(r["id"], {})
    return c.get("type", r["type"]), c.get("facing", r["facing_coarse"])


def facing_ok(hold_type: str, facing: str | None) -> bool:
    """The facing rules on the coarse scale (None = unknown is always allowed)."""
    if facing is None:
        return True
    if hold_type == "pinch":
        return facing in PINCH_AXES
    if hold_type in ("macro", "volume"):
        return facing == "none"
    return facing in COARSE


def screen(holds: list[dict], prelabels: dict, review: dict, source: str, hold_type: str,
           size: int = SCREEN) -> list[dict]:
    """The next unseen holds of one source labelled hold_type: the classifier's
    disagreements first, most confident first, then the rest by photo."""
    seen = set(review["seen"])

    def order(r):
        p = prelabels.get(r["id"])
        disagrees = p is not None and p["type"] != hold_type
        return (not disagrees, -p["type_p"] if disagrees else 0.0, r["image"], r["id"])

    pool = [r for r in holds if r["source"] == source and r["id"] not in seen and current(r, review)[0] == hold_type]
    return sorted(pool, key=order)[:size]


def submit_screen(review: dict, ids: list[str], flags: dict, allowed: set[str]) -> None:
    """Marks a screen's holds seen and sets their flags (none if not in `flags`)."""
    if not isinstance(ids, list) or not set(ids) <= allowed:
        raise ValueError("ids must be holds under review")
    if not isinstance(flags, dict) or not set(flags) <= set(ids):
        raise ValueError("flags must be for the screen's holds")
    for v in flags.values():
        if not isinstance(v, list) or not set(v) <= set(FLAGS):
            raise ValueError(f"a hold's flags must be a list from {FLAGS}")
    seen = set(review["seen"])
    review["seen"] += [i for i in dict.fromkeys(ids) if i not in seen]
    for i in ids:
        if flags.get(i):
            review["flags"][i] = sorted(set(flags[i]), key=FLAGS.index)
        else:
            review["flags"].pop(i, None)


def correct(review: dict, r: dict, hold_type: str | None = None, facing: str | None = None) -> None:
    """Stores the human's correction of one hold. "not_a_hold" replaces it. A
    new type takes "none" if it's a macro or volume. It loses a facing its
    rules don't allow, and a macro's or volume's "none" (set by the type, not
    read from the hold); either becomes unknown. A hold leaving macro / volume
    for a type whose facing is trained gets a direction flag, so the
    direction pass asks for it. Facing "unknown" stores unknown with
    "facing_unknown": the human looked and can't tell, which closes the
    direction flag and takes a pinch off the axis list."""
    c = dict(review["corrections"].get(r["id"], {}))
    if hold_type == "not_a_hold":
        review["corrections"][r["id"]] = {"type": "not_a_hold"}
        return
    if hold_type is not None and hold_type not in HOLD_TYPES:
        raise ValueError(f"type must be one of {HOLD_TYPES} or not_a_hold")
    if hold_type is None and facing is None:
        raise ValueError("give a type or a facing")
    old_type, old_facing = current(r, review)
    t = hold_type or old_type
    if hold_type is not None:
        c["type"] = hold_type
    if facing == "unknown":
        c.update(facing=None, facing_unknown=True)
    elif facing is not None:
        if not facing_ok(t, facing):
            raise ValueError(f"facing {facing!r} isn't allowed for a {t}")
        c["facing"] = facing
        c.pop("facing_unknown", None)
    elif t in ("macro", "volume"):
        c["facing"] = "none"
        c.pop("facing_unknown", None)
    elif old_type in ("macro", "volume") or not facing_ok(t, old_facing):
        c["facing"] = None
        c.pop("facing_unknown", None)
        flags = review["flags"].get(r["id"], [])
        if old_type in ("macro", "volume") and t not in NO_FACING and "direction" not in flags:
            review["flags"][r["id"]] = sorted([*flags, "direction"], key=FLAGS.index)
    review["corrections"][r["id"]] = c


def unflag(review: dict, rid: str, flag: str) -> None:
    """Removes one flag from a hold (a mistaken one, or one the human has dealt with)."""
    if flag not in FLAGS:
        raise ValueError(f"flag must be one of {FLAGS}")
    left = [f for f in review["flags"].get(rid, []) if f != flag]
    if left:
        review["flags"][rid] = left
    else:
        review["flags"].pop(rid, None)


def fix_list(holds: list[dict], review: dict, name: str) -> list[dict]:
    """The holds for one correction pass, by photo: open type, direction or
    outline flags, or CVAT pinches with no axis yet (and not marked "can't tell")."""
    if name == "pinch_axis":
        pick = [r for r in holds if r["source"] == "cvat" and current(r, review)[0] == "pinch"
                and current(r, review)[1] not in PINCH_AXES
                and not review["corrections"].get(r["id"], {}).get("facing_unknown")]
    elif name in ("type", "direction", "outline"):
        pick = [r for r in holds if name in open_flags(review, r["id"])]
    else:
        raise ValueError(f"list must be one of {FIX_LISTS}")
    return sorted(pick, key=lambda r: (r["image"], r["id"]))


def tile_name(rid: str) -> str:
    return hashlib.sha1(rid.encode()).hexdigest()[:16] + ".jpg"


def make_tiles(holds: list[dict], folder: Path = TILES) -> None:
    """A TILE px square crop per hold with its box drawn, made once and kept
    (each photo opened once). The box shows which hold is meant, and its outline."""
    folder.mkdir(parents=True, exist_ok=True)
    by_image: dict[str, list[dict]] = {}
    for r in holds:
        if not (folder / tile_name(r["id"])).exists():
            by_image.setdefault(r["image"], []).append(r)
    for n, (image, recs) in enumerate(by_image.items()):
        with _open(BACKEND / image) as im:
            im = im.convert("RGB")
            for r in recs:
                x0, y0, x1, y1 = square_crop_box(r["box"], *im.size)
                crop = im.crop((x0, y0, x1, y1))
                b = r["box"]
                ImageDraw.Draw(crop).rectangle((b[0] - x0, b[1] - y0, b[2] - x0, b[3] - y0), outline=(255, 0, 255),
                                               width=max(2, round(max(crop.size) / 90)))
                fit_square(crop, b, TILE).save(folder / tile_name(r["id"]), quality=88)
        if n % 100 == 0:
            print(f"  tiles: {n} of {len(by_image)} photos", flush=True)


def export(holds: list[dict], review: dict, out: Path = FLAGGED, tiles: Path = TILES) -> dict[str, int]:
    """datasets/flagged/<flag>/: each open flag's crops plus list.json, rebuilt
    from scratch each time. Returns the count per flag."""
    counts = {}
    for flag in FLAGS:
        folder = out / flag
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        items = [r for r in holds if flag in open_flags(review, r["id"])]
        make_tiles(items, tiles)
        rows = []
        for r in items:
            shutil.copyfile(tiles / tile_name(r["id"]), folder / tile_name(r["id"]))
            t, f = current(r, review)
            rows.append({"file": tile_name(r["id"]), "id": r["id"], "source": r["source"], "image": r["image"],
                         "box": r["box"], "type": t, "facing_coarse": f})
        photos: dict[str, int] = {}
        for r in items:
            photos[r["image"]] = photos.get(r["image"], 0) + 1
        (folder / "list.json").write_text(json.dumps({"flag": flag, "photos": photos, "holds": rows}, indent=1),
                                          encoding="utf-8")
        counts[flag] = len(items)
    return counts


def load_prelabels(path: Path = PRELABELS) -> dict[str, dict]:
    if not path.exists():
        return {}
    return {p["id"]: p for p in map(json.loads, path.read_text(encoding="utf-8").splitlines())}


def summary(holds: list[dict], review: dict) -> dict:
    """Per source: progress, flag counts, and the type-flag rate: type flags
    over holds seen, less flags the fix view later found were mis-clicks (the
    original type confirmed). Flags not yet fixed still count, so it's an
    upper bound until the type pass is done."""
    seen = set(review["seen"])
    sources = []
    for source in ("cvat", *PUBLIC):
        mine = [r for r in holds if r["source"] == source]
        n_seen = sum(r["id"] in seen for r in mine)
        flags = {f: sum(f in review["flags"].get(r["id"], []) for r in mine) for f in FLAGS}
        #Against the label from before the review: a rebuilt holds.jsonl
        #already carries the corrections in "type".
        wrong = sum("type" in review["flags"].get(r["id"], [])
                    and review["corrections"].get(r["id"], {}).get("type") != r.get("type_original", r["type"])
                    for r in mine)
        types = {}
        for r in mine:
            t = current(r, review)[0]
            if t in HOLD_TYPES:
                row = types.setdefault(t, {"type": t, "total": 0, "unseen": 0})
                row["total"] += 1
                row["unseen"] += r["id"] not in seen
        sources.append({"source": source, "total": len(mine), "seen": n_seen, "flags": flags,
                        "type_flag_rate": wrong / n_seen if n_seen else None,
                        "types": [types[t] for t in HOLD_TYPES if t in types]})
    return {"sources": sources, "fix": {name: len(fix_list(holds, review, name)) for name in FIX_LISTS}}


# ----------------------------------------------------------------------- server

def _mtime(path: Path) -> int | None:
    return path.stat().st_mtime_ns if path.exists() else None


def make_handler(holds: list[dict], prelabels: dict, review_path: Path = REVIEW, tiles: Path = TILES):
    by_id = {r["id"]: r for r in holds}
    #The file as this page last read or wrote it: anything else changing it
    #(a second review page) is refused rather than overwritten. Taken before
    #the read, so a write in between shows as a change, not a lost one.
    saved = {"mtime": _mtime(review_path)}
    review = load_review(review_path)

    def view(r: dict) -> dict:
        t, f = current(r, review)
        p = prelabels.get(r["id"], {})
        return {"id": r["id"], "tile": tile_name(r["id"]), "source": r["source"], "image": r["image"],
                "type": t, "facing": f, "v1": p.get("type"), "v1_p": p.get("type_p"),
                "flags": open_flags(review, r["id"])}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=3600" if ctype == "image/jpeg" else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/":
                    self._send(HTTPStatus.OK, PAGE.encode(), "text/html; charset=utf-8")
                elif url.path == "/api/summary":
                    with _lock:
                        self._json(HTTPStatus.OK, {**summary(holds, review), "types": list(HOLD_TYPES)})
                elif url.path == "/api/screen":
                    with _lock:
                        rows = screen(holds, prelabels, review, q.get("source", ""), q.get("type", ""))
                        self._json(HTTPStatus.OK, {"holds": [view(r) for r in rows]})
                elif url.path == "/api/fix":
                    with _lock:
                        self._json(HTTPStatus.OK, {"holds": [view(r) for r in fix_list(holds, review, q.get("list", ""))]})
                elif url.path.startswith("/tile/") and (tiles / url.path[6:]).name == url.path[6:] \
                        and (tiles / url.path[6:]).exists():
                    self._send(HTTPStatus.OK, (tiles / url.path[6:]).read_bytes(), "image/jpeg")
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except ValueError as e:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})

        def do_POST(self):
            #Read the body first, even for a request that's refused, so the
            #client isn't reset mid-send (seen on Windows).
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            path = urlparse(self.path).path
            try:
                body = json.loads(raw or b"{}")
                with _lock:
                    #Changes go to a copy, which replaces the review only once
                    #it's on disk: a failed save leaves the page and file agreeing.
                    new = copy.deepcopy(review)
                    r = None
                    if path == "/api/screen":
                        submit_screen(new, body.get("ids"), body.get("flags", {}), set(by_id))
                    elif path in ("/api/correct", "/api/unflag"):
                        r = by_id.get(body.get("id"))
                        if r is None:
                            raise ValueError("unknown hold")
                        if path == "/api/correct":
                            correct(new, r, body.get("type"), body.get("facing"))
                        else:
                            unflag(new, r["id"], body.get("flag"))
                    else:
                        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                        return
                    if _mtime(review_path) != saved["mtime"]:
                        self._json(HTTPStatus.CONFLICT, {"error": f"{review_path.name} was changed by something else "
                                   "(another review page?). Nothing was saved: close the other one, then restart this."})
                        return
                    #Only the save's own errors: a client gone after a good
                    #save (also an OSError) mustn't be told the save failed.
                    try:
                        review_path.parent.mkdir(parents=True, exist_ok=True)
                        write_atomic(review_path, new)
                    except OSError as e:
                        self._json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                   {"error": f"Couldn't save {review_path.name} ({e}). Nothing was changed: "
                                             "close it if it's open elsewhere, then try again."})
                        return
                    saved["mtime"] = _mtime(review_path)
                    review.clear()
                    review.update(new)
                    out = {"ok": True} if r is None else view(r)
                self._json(HTTPStatus.OK, out)
            except (ValueError, AttributeError, TypeError) as e:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--export", action="store_true", help="write datasets/flagged/<flag>/ and exit")
    args = parser.parse_args()

    holds = review_set(load_records())
    review = load_review()
    if args.export:
        counts = export(holds, review)
        print(f"open flags {counts} -> {FLAGGED.relative_to(BACKEND).as_posix()}/<flag>/")
        return
    prelabels = load_prelabels()
    print(f"{len(holds)} holds under review; {sum(r['id'] in prelabels for r in holds)} have a classifier guess")
    make_tiles(holds)
    #Tiles of holds no longer under review (outline moved, record dropped).
    keep = {tile_name(r["id"]) for r in holds}
    for p in TILES.glob("*.jpg"):
        if p.name not in keep:
            p.unlink()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(holds, prelabels))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Reviewing at {url}  (Ctrl+C to stop; every screen is saved as you go)")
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
<title>Hold review</title>
<style>
:root { --bg:#16181c; --panel:#20232a; --line:#333842; --text:#e8e8ea; --muted:#9aa0aa;
        --bad:#e04848; --dir:#e0a040; --out:#40a0e0; --ok:#4caf7a; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.4 system-ui, sans-serif; }
a { color:#8ab4ff; cursor:pointer; }
header { display:flex; align-items:center; gap:14px; padding:10px 16px; border-bottom:1px solid var(--line); flex-wrap:wrap; }
header h1 { font-size:17px; margin:0; font-weight:600; }
main { padding:12px 16px; }
.muted { color:var(--muted); }
table { border-collapse:collapse; margin-bottom:18px; }
td, th { padding:4px 10px; border-bottom:1px solid var(--line); text-align:left; }
.grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(150px, 1fr)); gap:8px; }
.tile { position:relative; border:3px solid transparent; border-radius:6px; background:var(--panel); cursor:pointer; }
.tile img { width:100%; display:block; border-radius:3px; }
.tile .cap { font-size:12px; padding:2px 4px; display:flex; justify-content:space-between; }
.tile.type { border-color:var(--bad); }
.tile.hover { outline:2px solid #fff; }
.badges { position:absolute; top:4px; left:4px; display:flex; gap:3px; }
.badge { font-size:11px; padding:0 5px; border-radius:4px; color:#000; font-weight:600; }
.b-type { background:var(--bad); } .b-direction { background:var(--dir); } .b-outline { background:var(--out); }
.fix { display:flex; gap:24px; align-items:flex-start; }
.fix img { width:384px; border-radius:6px; }
kbd { background:var(--panel); border:1px solid var(--line); border-radius:4px; padding:0 5px; font-size:13px; }
.keys td { border:none; padding:2px 8px; }
</style></head><body>
<header><h1>Hold review</h1><span id="where" class="muted"></span><a onclick="index()">index</a></header>
<main id="main"></main>
<script>
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const api = async (path, body) => {
  let r;
  try {
    r = await fetch(path, body ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {});
  } catch (err) {
    alert("The review server didn't answer, so this wasn't saved. Is it still running?");
    throw err;
  }
  const d = await r.json();
  if (!r.ok) { alert(d.error); throw new Error(d.error); }
  return d;
};
let V = null;   // the current view: {mode, ...}
let TYPES = [];
const FACING_KEYS = {q:"up", w:"up", e:"up", a:"side", d:"side", s:"none", z:"down", x:"down", c:"down",
                     v:"vertical", h:"horizontal"};
const LIST_NAMES = {type:"Wrong type", direction:"Wrong direction", pinch_axis:"CVAT pinch axis",
                    outline:"Outline flags (undo a mistaken one)"};
const badges = f => `<div class="badges">${f.map(x => `<span class="badge b-${x}">${x}</span>`).join("")}</div>`;

async function index() {
  V = null; $("#where").textContent = "";
  const d = await api("/api/summary"); TYPES = d.types;
  const pct = x => x === null ? "" : `${(100 * x).toFixed(0)}% wrong type`;
  $("#main").innerHTML = `
  <p class="muted">Grid: click a crop whose type is wrong; hover and press <kbd>D</kbd> (direction wrong) or <kbd>O</kbd> (outline needs fixing); <kbd>Enter</kbd> accepts the screen.</p>
  <h3>Correction passes</h3><table>${Object.entries(d.fix).map(([k, n]) =>
    `<tr><td>${LIST_NAMES[k]}</td><td>${n} to do</td>
     <td>${n ? `<a onclick="fix('${k}')">start</a>` : ""}</td></tr>`).join("")}</table>
  ${d.sources.map(s => `<h3>${s.source}${s.source === "cvat" ? "" : " (random sample)"}
    <span class="muted">${s.seen} of ${s.total} seen · flags: ${Object.entries(s.flags).map(([f, n]) => `${f} ${n}`).join(", ")} ${pct(s.type_flag_rate)}</span></h3>
    <table>${s.types.map(t => `<tr><td>${t.type}</td><td>${t.unseen} of ${t.total} to see</td>
      <td>${t.unseen ? `<a onclick="grid('${s.source}','${t.type}')">review</a>` : "done"}</td></tr>`).join("")}</table>`).join("")}`;
}

async function grid(source, type) {
  const d = await api(`/api/screen?source=${source}&type=${type}`);
  if (!d.holds.length) return index();
  V = {mode:"grid", source, type, holds:d.holds, flags:Object.fromEntries(d.holds.map(h => [h.id, [...h.flags]])), hover:null};
  $("#where").textContent = `${source} · labelled ${type} · ${d.holds.length} on this screen`;
  renderGrid();
}

function renderGrid() {
  $("#main").innerHTML = `<div class="grid">${V.holds.map((h, i) => {
    const f = V.flags[h.id];
    const v1 = h.v1 && h.v1 !== h.type ? `model: ${h.v1} ${h.v1_p.toFixed(2)}` : "";
    return `<div class="tile ${f.includes("type") ? "type" : ""} ${V.hover === i ? "hover" : ""}" data-i="${i}">
      ${badges(f)}<img src="/tile/${h.tile}" alt=""><div class="cap"><span>${esc(h.type)}${h.facing ? " · " + esc(h.facing) : ""}</span>
      <span class="muted">${esc(v1)}</span></div></div>`;
  }).join("")}</div><p class="muted"><kbd>Enter</kbd> accept this screen · <kbd>Esc</kbd> index</p>`;
  document.querySelectorAll(".tile").forEach(t => {
    const i = Number(t.dataset.i);
    t.onclick = () => toggle(i, "type");
    t.onmouseenter = () => { V.hover = i; t.classList.add("hover"); };
    t.onmouseleave = () => { if (V.hover === i) V.hover = null; t.classList.remove("hover"); };
  });
}

function toggle(i, flag) {
  const f = V.flags[V.holds[i].id], k = f.indexOf(flag);
  k >= 0 ? f.splice(k, 1) : f.push(flag);
  renderGrid();
}

async function submitGrid() {
  await api("/api/screen", {ids:V.holds.map(h => h.id), flags:V.flags});
  grid(V.source, V.type);
}

async function fix(list) {
  const d = await api(`/api/fix?list=${list}`);
  if (!d.holds.length) return index();
  V = {mode:"fix", list, holds:d.holds, pos:0};
  renderFix();
}

function renderFix() {
  const h = V.holds[V.pos];
  $("#where").textContent = `${LIST_NAMES[V.list]} · ${V.pos + 1} of ${V.holds.length}`;
  const keys = V.list === "outline"
    ? `<tr><td><kbd>O</kbd> the outline is fine: remove the flag · <kbd>→</kbd> keep it flagged · <kbd>←</kbd> back · <kbd>Esc</kbd> index</td></tr>`
    : `<tr><td>${TYPES.map((t, i) => `<kbd>${i + 1}</kbd> ${t}`).join(" ")} <kbd>N</kbd> not a hold</td></tr>
     <tr><td><kbd>W</kbd> up <kbd>A</kbd>/<kbd>D</kbd> side <kbd>X</kbd> down <kbd>S</kbd> none <kbd>U</kbd> can't tell · pinch: <kbd>V</kbd> vertical <kbd>H</kbd> horizontal</td></tr>
     <tr><td><kbd>Enter</kbd> the label is right · <kbd>→</kbd> skip · <kbd>←</kbd> back · <kbd>Esc</kbd> index</td></tr>`;
  $("#main").innerHTML = `<div class="fix"><div style="position:relative">${badges(h.flags)}<img src="/tile/${h.tile}" alt=""></div><div>
    <p><b>${esc(h.type)}</b>${h.facing ? " · " + esc(h.facing) : " · facing unknown"}
       ${h.v1 ? `<span class="muted"> · model: ${esc(h.v1)} ${h.v1_p.toFixed(2)}</span>` : ""}</p>
    <p class="muted">${esc(h.source)} · ${esc(h.image)}</p>
    <table class="keys">${keys}</table></div></div>`;
}

async function correctHold(body, path = "/api/correct") {
  const h = V.holds[V.pos];
  V.holds[V.pos] = await api(path, {id:h.id, ...body});
  move(1);
}

function move(step) {
  V.pos += step;
  //The end of the list goes back to the index (which counts what's left),
  //so holds skipped on purpose aren't shown again straight away.
  if (V.pos >= V.holds.length) return index();
  V.pos = Math.max(0, V.pos);
  renderFix();
}

document.addEventListener("keydown", e => {
  if (!V || e.ctrlKey || e.metaKey || e.altKey) return;
  const k = e.key.toLowerCase();
  if (k === "escape") return index();
  if (V.mode === "grid") {
    if (k === "enter") { e.preventDefault(); submitGrid(); }
    else if (V.hover !== null && k === "d") toggle(V.hover, "direction");
    else if (V.hover !== null && k === "o") toggle(V.hover, "outline");
    return;
  }
  const h = V.holds[V.pos];
  if (V.list === "outline") {
    if (k === "o") correctHold({flag:"outline"}, "/api/unflag");
    else if (k === "arrowright" || k === " ") { e.preventDefault(); move(1); }
    else if (k === "arrowleft") { e.preventDefault(); move(-1); }
    return;
  }
  const m = /^(?:Digit|Numpad)(\d)$/.exec(e.code);
  if (k === "u") correctHold({facing:"unknown"});
  else if (m && Number(m[1]) >= 1 && Number(m[1]) <= TYPES.length) correctHold({type:TYPES[Number(m[1]) - 1]});
  else if (k === "n") correctHold({type:"not_a_hold"});
  else if (FACING_KEYS[k]) correctHold({facing:FACING_KEYS[k]});
  else if (k === "enter") {
    e.preventDefault();
    if (V.list === "type") correctHold({type:h.type});
    else if (h.facing) correctHold({facing:h.facing});
  }
  else if (k === "arrowright" || k === " ") { e.preventDefault(); move(1); }
  else if (k === "arrowleft") { e.preventDefault(); move(-1); }
});

index();
</script></body></html>
"""


if __name__ == "__main__":
    main()
