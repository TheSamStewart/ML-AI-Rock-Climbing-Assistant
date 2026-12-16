# Hold classification: handover (#43)

Slice status and the slice log for this issue. The contract is in `spec.md`; the milestone's order and status are in `../milestone.md`.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Plan 3 end to end: Haiku classifies every hold in the background; types reach the prompt | ✅ Done 2026-11-29 with follow-ups (every hold typed; burst p90 7.6 s, 100% coverage; final review's concerns open, see newest entry) |
| 2 | The eval set (human labels) and `eval_hold_type.py`; Plan 3 baseline | ✅ Done 2026-12-10 (11 walls, 332 typed holds; pass 2 dropped. Type: Sonnet crops 36.7%, Haiku crops 33.1%, Haiku sheets 33.1%. Facing exact: 47.4% / 37.1% / 38.6%; see newest entry) |
| 3 | Labelling plan: type definitions (jib, macro), as-mounted and facing rules, crop format, automatic vs human labels, sources and licences | ✅ Done 2026-12-10 (full suite passes; reviewer concerns and 3 questions open, see newest entry) |
| 4a | Definitions (pinch axis, no `other`, macro none), merged dataset, DINOv2 v1 trained on CVAT, pre-labels | ✅ Done 2026-12-11 (27,063 holds; field type 52.1% vs Haiku 33.1%; facing below the "always up" baseline; reviewer concerns open, see newest entry) |
| 4b | Reviewer fixes, grid review page (flag) and fix view, export of flagged holds | ✅ Done 2026-12-11 (v1 retrained: field type 50.3%, CVAT 48.9%). Follow-up 2026-12-16: all 12 reviewer concerns fixed, then the second review's 10; v1b retrain pending on the dev PC (see newest entry) |
| 4c | The human's review pass, then v2 trained on the corrected data, public sources added one at a time | ☐ To do |
| 5 | Train the classifier (type and facing): DINOv2 + heads vs YOLO-cls, scored leave-one-wall-out | ☐ To do |
| 6 | Local classifier in the backend, behind the same interface as Haiku | ☐ To do |
| 7 | App: show each hold's type | ☐ To do |
| 8 | Coaching check (AC 7) and docs | ☐ To do |

**Needs from the human:**
- **Next (2026-12-16):** `/checkpoint`. Then, on the dev PC, run the rebuild, re-embed and v1b retrain (newest entry, "Run order"), then the review pass.
- **Before 4c:** the review pass with `training.review_grid` (CVAT grid, 130 CVAT pinch axes, wrong-type fixes, 250-hold sample per public source); see the 4b entry.
- **Final pass, before the last eval:** label 174346 and 174447, the 24 holds on 173154 with no facing, and 174142 #46.
- ~~Slice 3's questions~~ answered 2026-12-11; ~~relabel 16 holds~~ done 2026-12-11.
0. ~~**Label the holds** (slice 2): from `backend/`, run `uv run python -m accuracy_checks.label_hold_types`. Do pass 1 (pre-filled) on all 15 captures. A few days later, do pass 2 (blind) on the ★ captures: 173154, 174106 and 174447. **(2026-12-01) Pause labelling until the labeller has the `facing` buttons and "turned" tick box** (spec → Decisions → "Type as mounted, then facing"). Then label type *as mounted*, plus facing, and re-check the 3 captures already done.~~ Done 2026-12-10; pass 2 dropped (spec Decisions → "Slice 2 labelling"). 174346 and 174447 were left unlabelled.
1. Approve the spec, and confirm the "proposed" decisions in spec Decisions. (Still open.)
2. ~~Before slice 2: label on sheets~~. Replaced by the labelling page (0).
3. Slice 4: export the CVAT labels (annotations only is fine) into `backend/datasets/cvat/`. For public data, a free Roboflow account (an API key in `backend/.env`) and a Kaggle login are needed to download; licences are checked by the agent.
4. ~~Approve `torch.hub` (or `timm`) for DINOv2.~~ Already approved 2026-11-28 (spec Decisions → "Confirmed by the human").

## Rules for agents
1. At the start of a session, read Status and the newest log entry.
2. At the end of each slice (`/handover`), update Status and add an entry at the **top** of the Slice log using the template below.
3. Don't rewrite past entries. If one was wrong, correct it in the new entry.
4. Be specific: file paths, function names, exact test output. Write what the next session needs, not a diary.

<details>
<summary>Entry template</summary>

```markdown
### YYYY-MM-DD · Slice <n>: <title>

**Status:** Complete / Partial / Blocked

**What changed**
- `path/to/file`: what and why

**Results**
- Tests: `<command>` → `<X passed, Y failed>`
- Against the done-when: met / not met, with numbers

**Decisions** (recorded in spec: yes/no)

**Questions for the human**

**Known issues / context for the next session**

**Human:** Reviewed: <yes/no> · Notes:
```
</details>

## Slice log (newest first)

### 2026-12-16 · Slice 4b follow-up: all 12 reviewer concerns fixed, then the review's 10 more

**Status:** Complete in code; the data steps (rebuild, re-embed, retrain as v1b) must run on the dev PC with the dataset photos. This machine has none (`datasets/cvat/images/`, Roboflow images and `datasets/merged/` are absent). The second review's 10 concerns are fixed too (human: "fix all"; round 2 below). Round 2 hasn't been reviewed again.

**What changed** (since `94ab011`; contract: spec "Contracts: slice 4b, reviewer fixes"; Decision "Slice 4b reviewer fixes")
- `backend/training/hold_dataset.py`:
  - `FLAGS` (moved here) and `CROP_PAD`;
  - `fit_square`, which scales by the full square's side, so clipped crops (all clinbing holds) aren't enlarged (concern 3); `square_crop` uses it;
  - `FACINGS` and `check_review`, which `build()` calls: bad review entries raise, orphans are printed (concern 7);
  - `_cvat_detections`: `detections.json` carries `"_model"` (the `best.pt` hash). A different `best.pt` means re-detecting; missing photos are detected or raise `FileNotFoundError` (concern 4);
  - `build()` skips a source with no photos (concern 9).
- `backend/training/dino.py`:
  - std floor `1e-6` (concern 8);
  - `EMBEDDINGS` is now `embeddings_dinov2_vits14_fit224_pad0.15.npz`, and `embed` prunes the cache (concern 11);
  - `VERSION = "v1b"`: `prelabels_v1b.jsonl`, `hold_head_v1b.pt` (concern 12).
- `backend/training/review_grid.py`:
  - `review_set` picks by sha1 of seed and id (concern 1);
  - `correct`: macro/volume → other type gives an unknown facing (concern 2); `facing="unknown"` closes the direction flag;
  - `unflag`, and the `"outline"` fix list with `O` to undo (concern 6);
  - the end of a fix list goes to the index (concern 6);
  - `type_flag_rate` leaves out confirmed mis-clicks (concern 10);
  - tiles are made with `fit_square` in `tiles_fit/`; `main` prunes old tiles (concerns 3, 11);
  - the server applies changes to a copy, then swaps: 409 if the file changed on disk, 500 on a write error, 400 on a `TypeError`; `POST /api/unflag`; the page alerts on no answer (concern 5).
- `backend/datasets/cvat/detections.json`: `"_model": "84c7c2da06a56981"` added (the local `best.pt`, which made it in 4b).
- Tests (Tester): the three hold-type test files updated for `FIX_LISTS` gaining `"outline"`, plus new tests for every contract item. Not tested (need data or a browser): the `_cvat_detections` branches, `build()`'s empty-source skip, embed and tile pruning, the page.
- Spec: contract "slice 4b, reviewer fixes"; Decision "Slice 4b reviewer fixes".

**Round 2** (the second review's concerns, all fixed; contract: spec "slice 4b, reviewer fixes round 2"):
1. `apply_review` keeps `type_original`, and keeps `not_a_hold` records as type `not_a_hold`; `dino.main` trains only on `HOLD_TYPES`. `summary`'s rate compares against `type_original`, so it survives a rebuild.
2. `correct`: `U` stores `"facing_unknown": true`, which `open_flags` treats as closing the direction flag and which takes a pinch off `pinch_axis`. Macro/volume → a type not in `NO_FACING` adds a direction flag.
3. `fit_square`: a side within 1 px (inclusive) of the full square fills `size`, so there's no FILL strip. The Tester caught the exactly-1-px case.
4. `hold_dataset.MODEL_PATH` (the same env rule as `detection.py`), with no ultralytics import unless detecting; it prints why it detects.
5. `train_linear`'s floor is `1e-6 · max(1, |mean|)`.
6. Server: only the save's `OSError` gives 500; the mtime is taken before the read.
7. The page says "model:". `embed` deletes other `embeddings_dinov2_vits14_*.npz`.
8. `COARSE` moved to `hold_dataset`; `FACINGS` → `CORRECTION_FACINGS = (*COARSE, *PINCH_AXES)`.
9. `.gitignore`: `backend/field_captures_scans.zip`.
10. Tester: round-2 tests, plus the gaps (the `_cvat_detections` branches with a fake `best.pt`, embed pruning, `MODEL_PATH`). Still untested: re-detection itself, tile pruning, `build()`, the page.

**Results**
- `uv run python -m pytest tests/test_hold_dataset.py tests/test_dino.py tests/test_review_grid.py -q` → 608 passed, 6 skipped (data not on this machine).
- Full suite: `uv run python -m pytest` → 1999 passed, 7 skipped, 2 xfailed (11m05s).
- No scale, angle, bolt, detection or app changes, so no accuracy or app checks were needed.
- Model scores: not re-measured (needs the dataset). The crop change will move v1b's numbers a little from 4b's (field 50.3%, CVAT 48.9%).

**Decisions** (recorded in spec: yes): "Slice 4b reviewer fixes".

**Questions for the human**: none open.

**Known issues / context for the next session**
- **The second review's concerns**, kept for the record (all fixed in round 2 above):
  1. **Medium.** `type_flag_rate` falls towards 0% after the next rebuild. `holds.jsonl` already has corrections applied, so a corrected hold's `type` equals its correction and reads as a mis-click; `not_a_hold` records disappear. Fix: keep the original label on the record (e.g. `type_original` from `apply_review`) and compare with that.
  2. **Low-medium.** A hold corrected from macro/volume gets an unknown facing that no list collects (e.g. 20 macros corrected to jug lose their facing silently). And `U` on a pinch stores `None`, but the `pinch_axis` list keeps any pinch without an axis, so it never empties. Fix: add a direction flag when a type change makes the facing unknown; leave a pinch out of the list once it has a facing correction.
  3. **Low.** About 16% of crops get a 1 px `FILL` strip: `square_crop_box` rounds to whole pixels but `fit_square` scales by the unrounded side. Fix: an unclipped crop resizes straight to `size × size`.
  4. **Low.** `_cvat_detections` re-detects silently when `best.pt` changes, imports ultralytics on every build, and follows the `MODEL_PATH` env variable. Fix: print why, and keep a local path constant.
  5. **Low.** The std floor is absolute (a constant 123.456 column has float32 std 2.3e-5). Fix: `std <= 1e-6 · max(1, |mean|)` (a contract change).
  6. **Low.** The success reply sits inside the `OSError` catch, so a client disconnecting after a save gets a false "Couldn't save" 500 (no data lost). The mtime is recorded after `load_review`, not before.
  7. **Low.** The page still labels pre-labels "v1:". Old files are never deleted (below).
  8. **Nit.** `hold_dataset.FACINGS` shares its name with `hold_type_defs.FACINGS` (different contents) and repeats `COARSE` + `PINCH_AXES` by hand.
  9. **Process.** `backend/field_captures_scans.zip` (83 MB, #38's scans) is untracked and not ignored; the repo is public. Keep it out of `/checkpoint`, or add an ignore rule (human's call).
  10. **Test gaps** (Tester, all doable without photos): `embed` pruning with a temp npz; tile pruning; `build()` calling `check_review` and skipping an empty source; the three `_cvat_detections` branches with a fake `run_detection`.
- **Run order on the dev PC**, from `backend/`:
  1. `uv run python -m training.hold_dataset`
  2. `uv run python -m training.dino` (re-embeds everything, about 25 minutes, because the cache name changed; then writes `prelabels_v1b.jsonl`). Until then the grid has no pre-labels and loses "disagreements first".
  3. `uv run python -m training.review_grid`.
  4. Once, delete `datasets/merged/tiles/` (`embed` now removes the old `embeddings_dinov2_vits14_sq224.npz` itself). Keep `prelabels_v1.jsonl` and `models/hold_head_v1.pt` only if 4b's v1 is wanted for comparison.
  - If that PC's `best.pt` differs from this one's (hash `84c7c2da06a56981`), step 1 re-detects all 48 CVAT photos (a few minutes) and rewrites `detections.json`.
- Held-doc notes for slice 8 (add to 4b's): `decisions.md` should cover `fit_square`'s one scale per box, the hash-picked sample, and `detections.json`'s `_model`.

**Human:** Reviewed: <yes/no> · Notes:

### 2026-12-11 · Slice 4b: reviewer fixes and the grid review page

**Status:** Complete, with reviewer concerns open (below). Full suite passes. Next: the human approves fixes, then `/checkpoint`, then the review pass (CVAT grid, pinch axes, public samples), then slice 4c (v2).

**What changed** (since `91cc25b`)
- `backend/training/hold_dataset.py`:
  - content ids (`box_key`; field keeps `#<detection id>`), and one hold per box per photo;
  - `square_crop`, which pads to square instead of stretching;
  - CVAT `detector_class` from the detector: `match_detector_classes`, with `_cvat_detections` caching `best.pt`'s boxes in `datasets/cvat/detections.json`;
  - `duplicate_groups` drops whole Roboflow groups;
  - an `occluded` field;
  - `open_flags` and `apply_review`, which apply `datasets/review/review.json`;
  - `_thumbnail` calls `draft` before the EXIF transpose, and clinbing sizes are read through `_open`.
- `backend/training/dino.py`:
  - the embedding cache is keyed by `box_key` in `embeddings_dinov2_vits14_sq224.npz`;
  - `train_linear` is seeded, with std 1 for constant features;
  - `NO_FACING` and `facing_mask`: the facing head trains only on scored types;
  - `apply_rules` is now public;
  - `run` gives `facing_p` `None` where a rule set the facing;
  - new `out_of_fold`;
  - `main` leaves out holds with an open type or outline flag;
  - Haiku is scored only on captures with saved answers, labelled "slice 2 prompt".
- `backend/training/review_grid.py` (new): the grid view (click = wrong type, D = direction, O = outline, Enter = screen done), the fix view (wrong type, wrong direction, CVAT pinch axis), and `--export` to `datasets/flagged/<flag>/`. It covers all CVAT plus a random 250 per public source.
- `backend/datasets/cvat/detections.json` (new, generated by the detector).
- `.gitignore`: `backend/datasets/flagged/`.
- 4 `field_captures/*/hold_types.json`: the 5 stale `"prefill": "other"` set to `null` (fix 4). The other 9 label files only show as modified because of line endings: no content change.
- Local only (gitignored): `backend/models/best.pt`, copied from the main checkout.
- Tests (Tester):
  - `tests/test_hold_dataset.py` updated: 193 tests; it also restores a `("clinbing", "Rail")` case that a comment had swallowed;
  - `tests/test_dino.py` new: 42;
  - `tests/test_review_grid.py` new: 132.
- Spec: Decision "Slice 4b/4c plan", and "Contracts (for the Tester): slice 4b".

**Results**
- **Full suite:** 1758 passed, 1 skipped, 2 xfailed (6m31s). The YOLO tests now run because `best.pt` is present. Tester: 800 passed on the hold-type files.
- **Dataset:** 27,063 holds; CVAT 3,686 (1 duplicate box dropped); 156 CVAT holds occluded.
- **Detector on CVAT:** VOLUME on 159 of the 174 human volumes, and on 12 non-volumes (8 of them macros).
- **v1 retrained** with the fixes, compared with 4a:

  | Score | 4a | 4b |
  |---|---|---|
  | CVAT type, 5 folds by photo | 49.2% | 48.9% of 3,686 |
  | CVAT coarse facing | 55.1% | 56.0% of 2,517 |
  | Field captures type | 52.1% | 50.3% of 332 |
  | Field captures coarse facing | 50.5% | 51.0% of 204 |
  | Haiku (11 captures, all with saved answers) | 33.1% type / 62.3% facing | unchanged |

  The small drop is expected: CVAT's volume feature no longer copies the label. Field volume recall is 61.8%, with 13 volumes predicted as macro.
- **Facing training examples:** up 1,695, side 744, down 78, none 0 (fix 2 removed macros and volumes, so no `none` remains).
- **Review page smoke test:** 4,686 holds under review; the summary and screens are served; tiles are built in `datasets/merged/tiles/`. No `review.json` yet.
- No scale, angle, bolt, detection or app changes, so no accuracy checks were needed. The detector is only read.

**Decisions** (recorded in spec: yes): "Slice 4b/4c plan" (4b fixes and tools, then the human's pass, then 4c v2; real CVAT detector classes; CVAT `Side` left/right waits for slice 5).

**Questions for the human**
- **OK to fix reviewer concerns 1, 2, 3, 5, 6, 7, 8, 9, 10 and 12 before the review pass?** 1, 2, 5 and 6 affect the pass directly; 3 means re-embedding (about 25 minutes).

**Known issues / context for the next session**
- **Reviewer concerns** (not fixed; need the human's OK):
  1. **High.** The public sample picks by position, so one record dropped from a source (e.g. a `not_a_hold` correction, then a rebuild) reshuffles about 90% of its 250. That source's progress, error rate and flags then drop out of view. Fix: pick by a hash of each id.
  2. **Medium.** Correcting a CVAT macro or volume to another type keeps the forced facing `none`. These would be the only `none` examples the facing head trains on. Fix: the facing becomes unknown.
  3. **Medium.** `square_crop` scales a crop clipped on both axes to fill the tile, so every clinbing hold (box = whole image) appears about 1.3× larger with no margin, unlike other sources. Fix: paste at its offset in the full square, then resize. The review tiles do the same.
  4. **Medium-low.** `detections.json` isn't tied to the `best.pt` that made it (#37 will retrain the detector), and a new CVAT photo raises `KeyError`. Fix: store the model's hash, and detect missing photos.
  5. **Medium-low.** The review page changes memory before the file write; a write error on Windows (file open elsewhere) sends no response, and the page shows no alert. Malformed ids raise `TypeError`, not 400. Two servers overwrite each other.
  6. **Low-medium.** The fix view can't close a direction flag as "unknown"; skipping past the end reloads the same list for ever; a mistaken outline flag can't be undone.
  7. **Low.** `review.json` isn't checked when the dataset is built (a typo'd type fails later in training), and orphaned corrections (an outline moved in CVAT) are dropped silently.
  8. **Low.** The std floor only catches an exact 0; a float32 constant can have std ~5e-8. Fix: use a tolerance.
  9. **Low.** A source with no photos crashes `np.stack` (the old guard was lost).
  10. **Low.** A source's type-flag rate counts mis-clicks later confirmed right, so it's an upper bound; 4c's keep-or-drop uses it.
  11. **Low.** The embedding cache name doesn't carry the pad; the cache and the tiles are never pruned.
  12. **Nit.** The retrained model still writes `prelabels_v1.jsonl` and `hold_head_v1.pt`, overwriting 4a's. Rename before 4c's v2.
- **Field captures with the same box twice** (Tester): `172513 #40/#41` and `174142 #57/#59`, where the detector gave the same box as HOLD and VOLUME, both labelled volume. Both stay in the test set, since field ids are by detection id. To decide before the final eval.
- **The human's pass** (between 4b and 4c), from `backend/`: `uv run python -m training.review_grid`, at http://127.0.0.1:8770/:
  - CVAT grid, about 74 screens;
  - the "CVAT pinch axis" list, 130 holds (V / H);
  - the "Wrong type" list;
  - the 250-hold sample of each public source;
  - then `uv run python -m training.review_grid --export` for the outline list to fix in CVAT.
- **4c:** rebuild the dataset (`training.hold_dataset`), train v2 on corrected CVAT, then add each public source one at a time, keeping it only if both the field-capture and CVAT scores rise.
- Held-doc notes for slice 8 (add to 4a's): `testing.md` should list `test_dino.py` and `test_review_grid.py`. `decisions.md` should cover content ids, real detector classes on CVAT, and the review page and `review.json`.

**Human:** Reviewed: <yes/no> · Notes:

### 2026-12-11 · Slice 4a: definitions, merged dataset, DINOv2 v1

**Status:** Complete, with reviewer concerns open (below). Next: the human reviews, `/checkpoint`, then `/start-slice 4b` (the fixes the human approves go first).

**What changed** (since `e76572d`)
- `docs/hold_types.md` + `backend/wall_analysis/hold_type_defs.py` (word for word): `other` removed; macro = ambiguous use, facing always none; None row "usable equally from several sides"; clock wording 10 / 2 o'clock; jib without "usually as a foot"; new `PINCH_AXES`, `PINCH_AXIS_DEFINITIONS`, `FACING_PINCHES`, `FACING_MACROS`, `facing_allowed()`.
- `backend/wall_analysis/hold_type.py`: the prompt has the pinch axes and macro rule; `ANSWER_SCHEMA` facing enum = `FACINGS` + `PINCH_AXES`; `parse_answer` applies `facing_allowed`, macro/volume → `none`.
- `backend/accuracy_checks/hold_type_metrics.py`: `RESHOTS` (full folder names, shared by the eval, labeller and dataset); `other_rate` gone; facing scoring leaves out volume, macro and jib; axes score exact only.
- `backend/accuracy_checks/eval_hold_type.py`: uses `metrics.RESHOTS` and prints what it skipped.
- `backend/accuracy_checks/label_hold_types.py`: facing rules by type; V / H for a pinch's axis, `?` for definitions; **pass 2 removed** (`LABEL_FILE`, no `?pass=`); **relabel list** (`field_captures/relabel.json`, `relabel_ids`, `progress(only=)`, `make_handler(root=)`), with saves still sending every hold. `relabel.json` was deleted once the 16 holds were done.
- `backend/field_captures/*/hold_types.json`: a one-off migration (9 macros → `none`, 15 pinch facings and the one `other` cleared, one `type2: other` cleared); then the human relabelled the 16 (13 horizontal, 2 vertical pinches; 174106 #0 is now a horizontal pinch).
- `backend/datasets/cvat/annotations.xml`: the 3 `<owner>` blocks (username, email) stripped.
- New `backend/training/hold_dataset.py`: `map_class`, `coarse_facing`, `cvat_facing`, `relative_sizes`, `square_crop_box`, `roboflow_stem`, `group_folds`; `main` writes `datasets/merged/holds.jsonl` (not tracked). The duplicate check is a 32×32 thumbnail correlation ≥ 0.97 (an 8×8 hash gave 80 false matches between different walls).
- New `backend/training/dino.py`: DINOv2 ViT-S/14 embeddings (cached), linear heads for type and coarse facing, 5 folds by photo on CVAT, field score next to Haiku, `prelabels_v1.jsonl`, weights in `backend/models/hold_head_v1.pt`.
- CVAT `Edge` → rail is `exact` (human): v1 predicted no rails while it was `flagged`.
- Tests (Tester, from the spec): new `test_hold_dataset.py`; updated `test_hold_type.py`, `test_hold_type_metrics.py`, `test_label_hold_types.py` (pass 2 tests removed, 1 relabel test), `test_worker.py`, `test_main_hold_types.py`. No `test_dino.py` (the contract names no testable function).
- `spec.md`: contract "slice 4a"; Decisions "Slice 3 follow-ups", "Slice 4 plan", "CVAT `Edge` is a rail, unchecked"; mapping table (Gaston → side, category 0, Edge exact).

**Results**
- Tests: touched files `-x` → `831 passed, 1 warning`; full suite (`uv run python -m pytest`) → `1509 passed, 28 skipped, 1 xfailed, 0 failed`.
- Scale, angle, bolts and detection unchanged, so no accuracy checks were run; no app files changed.
- Merged dataset: 27,063 typed holds (field 332, cvat 3,687, maine 4,000, patrick 13,866, capstone 364, clinbing 4,423; by type: crimp 7,943, jug 7,798, sloper 5,048, pinch 3,470, pocket 1,247, jib 665, rail 430, macro 234, volume 229). No photo shared between sources. Builds in ~40 s.
- On the 11 field captures (332 holds), final labels:

| | Type (lenient) | Coarse facing (up/side/down/none; no volume, macro, jib, pinch) |
|---|---|---|
| DINOv2 v1 (trained on CVAT only) | **52.1%** (≥ 0.8 conf: 67.9% of 165) | 50.5% of 204 |
| Haiku sheets (saved answers, older prompt) | 33.1% | 62.3% of 204 |
| Always "up" | – | 80.4% |
| DINOv2 v1 on CVAT, 5 folds by photo | 49.2% of 3,687 | 55.1% of 2,518 |

- DINOv2 per class on the field captures: jib 75% found (Haiku 0%), crimp 64% (7%), macro 90% (0%), volume 71% (26%), rail 75% found but 35 predicted for 12 real. Pinch and sloper are weak.
- Haiku `--score-only` on the final labels: type 33.1%, facing exact 34.1% of 220, turned 25.7% of 35 vs 34.0% of 297.
- Done-when: definitions in code and doc ✅; 16 relabels ✅; merged list with counts, no unknown classes, exclusions and the duplicate check ✅; v1 scored on the field captures and CVAT ✅; pre-labels for every hold ✅.

**Decisions** (recorded in spec: yes): "Slice 3 follow-ups", "Slice 4 plan", "CVAT `Edge` is a rail, unchecked", and the slice 4a contract (pass 2 and the relabel list, size in bolt spacings deferred to slice 6, CVAT pinch facing and `Side` left/right to later passes).

**Questions for the human**
- **Do the CVAT photos show the same walls as the 2026-11-18 field captures, or each other?** (Reviewer 3.) Re-shots of one wall only correlate at ~0.5 in the duplicate check, so it can't catch them. If a CVAT photo shows a field-capture wall, the field score is inflated. If CVAT photos share walls, the folds should group by wall.
- **OK to make reviewer fixes 1, 2, 4, 6–9, 11–13 at the start of 4b?**

**Known issues / context for the next session**
- **Reviewer concerns** (not fixed; need the human's OK):
  1. Embedding cache keyed by record id (`image#n`, CVAT/COCO by position): re-exported outlines would silently reuse the wrong embeddings. Key by image + box + crop settings.
  2. The facing head trains on jibs (638 of 641 CVAT jibs are the default `Upward`), macros and volumes (forced `none`): filter training by the scoring rule. Then v1 has no `none` examples at all.
  3. Possible wall overlap between CVAT and the field captures, or within CVAT (question above).
  4. Old Haiku pre-fills of `other` (172513 #32, 174106 #28, 174447 #105 and #113, 174933 #9): Enter would set a type the save refuses, and every later save on that capture fails. Null them.
  5. CVAT `detector_class` comes from the label, so the volume feature gives the answer away on CVAT. Caveat the CVAT volume/macro score, or run the detector on CVAT.
  6. The duplicate check drops single images, not whole Roboflow groups (none matched; latent).
  7. `facing_p` is the head's probability even when the rule forced `none`.
  8. `std + 1e-6` divides a constant feature by 1e-6 at prediction; use std 1 where it's 0.
  9. No `torch.manual_seed`: runs aren't reproducible.
  10. No tests for `dino.py` (the Tester needs named functions in the contract).
  11. Haiku is scored on captures without saved answers as uncovered; its answers come from the older prompt.
  12. Square crops clipped at a photo edge are stretched to 224×224 (10 CVAT holds > 10% off square). Pad instead.
  13. CVAT's `occluded` flag (301 shapes) isn't kept.
  14. Minor: clinbing size read without EXIF rotation; `im.draft` after `exif_transpose` does nothing.
- **Facing v1 is worse than always answering "up".** The class weights push away from the 80% majority. Slice 5 should report per-direction recall against the "always up" baseline, not just exact accuracy.
- **Slice 4b starts from:** `holds.jsonl`, `prelabels_v1.jsonl` (`disagrees` per hold), the reviewer fixes. Build the grid tool (flag only: wrong type, wrong direction, outline; flagged holds collected under `backend/datasets/flagged/<flag>/`), the human's pass (CVAT pinch axes, the CVAT defaults check, Maine edges if wanted, public sets where v1 disagrees plus a sample), then v2 on everything.
- **Final pass, before the last eval:** label 174346 and 174447, the 24 holds on 173154 with no facing (25 before the migration gave its macro `none`), and 174142 #46 (a jug with no facing).
- DINOv2 comes through `torch.hub` (repo code and weights in `~/.cache/torch/hub`); xFormers warnings on CPU are harmless. Embeddings are cached in `datasets/merged/embeddings_dinov2_vits14.npz`.
- Held-doc notes for slice 8: `testing.md` should list `test_hold_dataset.py` and the `training/` scripts; `decisions.md` should cover pass 2 removed, the relabel list, the merged dataset, DINOv2 v1 and its numbers, and stripping CVAT owner data.

**Human:** Reviewed: yes · Notes: (2026-12-11) No CVAT photo shows a field-capture wall, and CVAT photos don't share walls with each other, so photo = wall for the folds. All reviewer fixes approved, for the start of 4b.

### 2026-12-10 · Slice 3: labelling plan, datasets, definitions

**Status:** Complete, with reviewer concerns open (below). Full suite passes. Next: the human answers the questions, then `/checkpoint`, then `/start-slice 4` (fixes the human approves go first).

**What changed** (since `beba107`)
- `docs/hold_types.md` and `backend/wall_analysis/hold_type_defs.py` (word for word, so the Haiku and coaching prompts change too):
  - jib: small, generally no grip surface, pushed against with body position;
  - macro: no single use or grip, ambiguous, also big;
  - crimp / rail: a short edge is a crimp; a long one you can move along is a rail ("Covers edges" removed).
- `backend/accuracy_checks/eval_hold_type.py`:
  - pass 2 removed (`LABEL_FILES` → `LABEL_FILE`, the truth2 branch and its prints);
  - `RESHOTS = ("173256", "173344")` skipped;
  - "N labelled captures" counts only captures with a typed hold.
- `backend/field_captures/2026-11-18_173256_39de9e4b/hold_types.json` deleted (duplicate wall's labels). 173344's untracked file deleted too.
- `spec.md`:
  - contract "slice 3, label mapping": every source class → our type (exact / flagged / dropped), plus the fine and coarse facing scales;
  - Decisions → "Slice 3 labelling plan" (approach A; footholds and Other dropped after a 40-crop sample per source; label sources; human-only test sets; classifier inputs; grip surfaces out of #43);
  - stale pass-2 text struck (contract line 228, Reference data, slice 2 done-when, "Double labelling").
- Earlier today, already committed in `beba107`: `backend/datasets/` (sources and licences in its README), `.gitignore` (labels tracked, images local), the slice order 3–8.

**Results**
- Tests: `uv run python -m pytest` → 1322 passed, 28 skipped, 1 xfailed, 0 failed. Touched files: `test_hold_type.py` passed with `-x`; the five hold-type / worker files → 644 passed.
- No new tests: the existing doc-vs-code definition tests cover the definitions, and no eval tests depend on pass 2.
- The eval re-scores the slice 2 baseline unchanged: 11 labelled captures, 332 holds, 33.1% type, 38.6% facing.
- Haiku sheets with the new definitions (`--out %TEMP%/eval_hold_type_slice3`): type 29.5% (was 33.1%), facing exact 38.2% (38.6%), jib 0/24, macro 0/10, crimp 1/42; turned 17.1% vs other 31.0%; p90 3.7 s, 0.13p per photo. Run-to-run agreement with the baseline run is only 64%, so the drop is mostly noise. Clearer words don't fix Haiku, because it can't see size. This supports the classifier.
- Foothold check (contact sheets of 40 random crops per source, kept in the session scratchpad only): Maine "Foothold" is about half jib-like; capstone "foot" is mostly small crimps and edges; ClinbingHoldType "Foothold" and "Other" are mid-size holds, volumes and macros. So all are dropped.
- Done-when: definitions, doc and prompt match ✅; the mapping is recorded ✅; slice 4's scope is set ✅; labels consistent: the human's existing labels already follow these meanings (not re-checked hold by hold).

**Decisions** (recorded in spec: yes): see "Slice 3 labelling plan" and the "slice 3, label mapping" contract.

**Questions for the human**
- **Jib / pinch / macro facing** (reviewer 1): the Facing table says jibs, most pinches and macros are `none`, but your labels give most of them a direction (jib: 16 of 22 have one, mostly `up`; pinch 13 of 15; macro 8 of 9). Which is right: your labels (then the "None" row changes, and so does the prompt) or the table (then those holds get relabelled)?
- **CVAT defaults** (reviewer 2): CVAT's defaults are `Grip-Type = Jug` and `Orientation = Upward`, and a hold left at the default looks the same as one you set. 638 of 641 jibs and all 174 volumes are `Upward`. Should CVAT `Upward` (and CVAT `Jug`) be `flagged` (a sample checked in slice 4) instead of `exact`?
- **Macro vs Other, and "usually as a foot" in jib** (reviewer 5): macro (ambiguous, no single grip) now overlaps Other (no clear grip type), and jib's "usually as a foot" describes the route's use, which the As-mounted rule says doesn't change the type. Suggested wording: macro = big with several usable grips; other = no usable grip type; jib without "usually as a foot".
- 173154: 25 typed holds still have no facing. Label them for the field-capture test set? (About 5 minutes.)
- 174346 and 174447 (198 holds) are still unlabelled. Optional: more test data.

**Known issues / context for the next session**
- **Reviewer concerns** (not fixed; need the human's OK; 1, 2 and 5 are the questions above):
  3. CVAT `Wrapped (Gaston)` → `none` contradicts the Facing table (a gaston is left/right → coarse `side`). 2 holds. Map it to `side`.
  4. The mapping table misses each Roboflow COCO file's category 0 (`climbing-holds-Eg3x`, `climbing-holds`, Maine's duplicate `Hand-holds`). Add "category 0 → dropped" and "an unlisted name is an error".
  6. `RESHOTS` uses a substring match (`"173256" in f.name`), so it could drop a future capture taken at the same time of day. Use the full folder names, and print what's skipped.
  7. The labeller still lists the re-shots (opening one re-creates its `hold_types.json`) and still offers pass 2; the spec's "slice 2, labelling" contract doesn't say this goes in slice 4. Add that note, and skip the re-shots in the labeller too.
  8. The mapping contract should say the re-shots are excluded (same wall as 173154) and `training_8` = `training_17`, so leave-one-wall-out doesn't leak.
  9. Minor: a capture with only flagged holds isn't counted as labelled; the docstring's "# every capture" is now wrong; spec Decisions lines with the old macro and crimp wording aren't marked superseded.
- **Slice 4 starts from:**
  - the CVAT set (`backend/datasets/cvat/`: 53 images, `annotations.xml` with 3,289 typed holds);
  - the 4 public sets (`roboflow-*`; licences in the README);
  - the field captures.

  Build: the merge script (one record per hold: image, box, source, licence, label, label source), de-duplication (training_8 = training_17), the mapping contract, relative size per photo, and the labelling tool rebuilt to open any source with pass 2 removed. Then a quick first classifier pre-fills the flagged and unsure holds (Edge → rail, CVAT "Side" → left/right) for the human to correct.
- The Kaggle set (CC BY-SA 4.0) isn't downloaded; it needs a browser login. It's optional.
- Haiku's answers are cached in `%TEMP%`: `eval_hold_type` (baseline), `eval_hold_type_slice3`, `eval_hold_type_haiku-crops`, `eval_hold_type_sonnet-crops`.
- Held-doc notes for slice 8: `testing.md` should list the facing / turned scoring; `decisions.md` should cover detector-then-classifier, the dataset sources and licences, and the labelling plan.

**Human:** Reviewed: <yes/no> · Notes:

### 2026-12-10 · Slice 2: labels, baseline, facing and turned scoring

**Status:** Complete. Pass 2 (blind) was dropped by the human. Facing doesn't go to coaching from Haiku; the slice 3 classifier tries facing instead.

**What changed** (since the 2026-11-29 entry; the facing/8-direction work was committed in `f3c17c4`..`14d5d8f`)
- `backend/accuracy_checks/label_hold_types.py`:
  - Facing buttons (Q W E / A S D / Z X C, S = none) and a "turned" tick (T); a volume gets facing none automatically.
  - Zoom: scroll to zoom at the cursor, drag to pan, double-click to reset, on both the crop and the wall photo (`zoomable()`).
  - The wall photo is full resolution (was 1400 px); `ASSETS_VERSION` in the `.built` marker rebuilds older cached assets.
  - Only images are cached by the browser (`Cache-Control: no-store` for the page and JSON), so a restarted tool isn't served stale.
- `backend/accuracy_checks/hold_type_metrics.py`: `orientation_from_labels`, `facings_from_result`, `score_facing` (exact, within 45°, confusion), `format_facing`; `_pct` renamed `pct`.
- `backend/accuracy_checks/eval_hold_type.py`: `report()` prints the facing score and the type accuracy on turned holds vs the rest.
- `backend/wall_analysis/hold_type_defs.py`, `hold_type.py`, `docs/hold_types.md`: 8 facing directions; a volume's facing is always none.
- `backend/field_captures/*/hold_types.json`: pass 1 labels (11 walls done).
- Tests (Tester, from the spec): `test_hold_type_metrics.py` +9 functions (23 cases) for facing and turned scoring; `test_label_hold_types.py` and `test_hold_type.py` updated for 8 directions.
- `spec.md`: contract "slice 2, facing and turned scoring"; slices reordered (3 = classifier, 4 = labelling strategy, then 5–7); Decisions: duplicates labelled once, pass 2 dropped, labelling strategy inputs, facing tried with the classifier.

**Results**
- Tests: `uv run python -m pytest` → 1322 passed, 28 skipped, 1 xfailed, 0 failed. Touched files: 94 passed.
- Labels: 11 walls, 332 typed holds (251 with a facing, volumes left out), 35 ticked turned, 59 "can't tell", 5 "not a hold". 174346 (83 holds) and 174447 (115) not labelled; 173154 is 51/58 typed but only 26 have a facing.
- Baseline on the 11 walls (`eval_hold_type --config <c> --parallel 5 <11 captures>`):

| Config | Type (lenient) | Facing exact / within 45° | Turned / other | Cost per photo | p90 |
|---|---|---|---|---|---|
| Haiku sheets (production) | 33.1% | 38.6% / 63.3% | 25.7% / 34.0% | 0.10p | 6.1 s |
| Haiku crops | 33.1% | 37.1% / 55.8% | 45.7% / 31.6% | 0.16p | 9.2 s |
| Sonnet crops | 36.7% | 47.4% / 67.3% | 8.6% / 40.1% | 3.1p | 11.2 s |

- Done-when: labels exist for 11 walls (target ~10) ✅; baseline numbers for AC 3 and 4 ✅; "2–3 labelled twice" ✗ (dropped); target not agreed. AC 3 (95%) is far off for every config.
- Findings: Sonnet only wins on volumes (84% vs 26–29%), and the detector's VOLUME class already matches the human on 34/34. Every model's crops are scaled to one size with no size in the request, so jib/crimp/jug get confused. Sonnet's ≥0.8-confidence answers were 89% right but only 27 of 332.

**Decisions** (recorded in spec: yes)
- Pass 2 dropped; duplicates (173256, 173344 = 173154) labelled once; labelling strategy slice added, then moved after the classifier; facing tried with the classifier, not sent to coaching from Haiku.

**Questions for the human**
- Reviewer concerns below (duplicates' labels, 173154's missing facings, stale spec text, unreachable pass-2 code).

**Known issues / context for the next session**
- Reviewer concerns (not fixed; need the human's OK):
  1. 173256 has 3 typed holds and 173344 has 2: the eval scores them (337 typed holds, not 332). Reset them, or have the eval skip re-shots.
  2. 173154: 25 typed holds have no facing and weren't checked for turned; 174142 hold 46 has no facing.
  3. The eval's "N labelled captures" counts any label file, including empty ones.
  4. Stale spec text: slice 2's done-when still says "2–3 labelled twice"; the "Double labelling" decision and Reference data still describe pass 2 and 15 captures.
  5. Pass-2 code (eval's truth2 branch, labeller's pass 2 and ★) is now unreachable.
  6. Crops are still browser-cached for an hour at a fixed URL (minor; labelling is finished).
- Held-doc notes (for slice 7): `docs/testing.md` should list `hold_type_metrics` facing scoring and the eval's facing/turned output.
- All captures come from one gym in one 36-minute session (2026-11-18 17:13–17:49), so any accuracy is for that gym only.

**Human:** Reviewed: <yes/no> · Notes:

### 2026-11-29 · Slice 2 (in progress): labelling page, scoring, retry fixes

**Status:** Partial. The tools are built, tested and committed (`f543626`, pushed). The rest of the slice is waiting for the human's labels. No `hold_types.json` exists yet.

**What changed**
- `backend/accuracy_checks/label_hold_types.py` (new, **temporary**: remove it in slice 6 at the latest; see spec Decisions → "Slice 2 labelling"):
  - A local labelling page: a stdlib `ThreadingHTTPServer` on 127.0.0.1:8765 with an inline HTML page, and no new dependencies.
  - Keys: 1–9 and 0 set the type; Shift+number sets the second type first; Enter accepts Haiku's guess; U = can't tell; N = not a hold.
  - Every answer is saved at once, atomically.
  - **Pass 1** writes `field_captures/<capture>/hold_types.json`. Haiku's answers are copied into `prefill`, and `type` stays `null` until the human confirms or picks a type.
  - **Pass 2** is blind and writes `hold_types_2.json`.
  - Crops are cached in `%TEMP%/label_hold_types/`.
- `backend/accuracy_checks/hold_type_metrics.py` (new): `truth_from_labels`, `predictions_from_result`, `score` and `agreement`, plus `format_score`.
  - `score` reports lenient accuracy (the headline: a prediction matching `type` or `type2` counts), strict accuracy, per-class precision/recall/F1, macro-F1, the confusion matrix, coverage, the `other` rate, and confidence bands.
  - `agreement` compares two sets of types.
- `backend/accuracy_checks/eval_hold_type.py`:
  - `--config haiku-sheets | haiku-crops | sonnet-crops`. The crop configs send one 400 px crop per hold, 15 per call. Sonnet 5.5 uses `thinking: {"type": "between_tools"}`, because it rejects `disabled`. Each config saves to its own temp folder.
  - `--score-only` (no API calls) and `--compare DIR` (run-to-run agreement).
  - After every run it prints the score against pass 1, how often the pre-fill was kept, and, where pass 2 exists, the score against pass 2, the human's agreement with themselves, and the anchoring check.
- `backend/wall_analysis/hold_type.py` (the three fixes the human chose for slice 2):
  - No retry for HTTP 400, 401, 403, 404, 413 or 422 (`NO_RETRY_STATUS`).
  - A pause before retrying 429, 529, other 5xx and connection errors: `retry-after`, else `RETRY_PAUSE_S` 0.75 s. It's capped at `RETRY_PAUSE_MAX_S` 2 s, and it always leaves `MIN_CALL_SECONDS` + `PAUSE_MARGIN_S` (0.1 s).
  - One WARNING per failed call: the pass, the first id, the number of holds sent, and the error.
  - Its own `HoldTypeError` when building the sheets uses up the budget (final review concern 3).
  - `HoldTypeError` now carries `retryable` and `pause_s`, and `_run_pass` takes `(sheet, ids, pause)` jobs and returns each job's error.
- **Tests** (Tester, from the spec):
  - `test_hold_type.py`: the 400/401 cases and the retry-timeout test updated for the new contract, plus the new retry, pause, log and budget tests.
  - `test_hold_type_metrics.py` (new).
  - `test_label_hold_types.py` (new). The human had it trimmed from 129 cases to 5 tests (12 cases) that protect the labels.
- `spec.md`: the slice 2 contracts (labelling, scoring), the three new Retry pass bullets and the budget message in the slice 1 contract, and Decisions → "Slice 2 labelling" (the tool, all 15 captures, pass 1 pre-filled and pass 2 blind, the flags, spend approved, the tool is temporary, the tests trimmed). Slice 6 now includes removing the tool.

**Results**
- Tests:
  - start of session, on `19f5db6`: `uv run python -m pytest` → **1125 passed, 1 skipped, 2 xfailed**. This confirms the final-review fixes.
  - after this slice's changes, before the label-test trim: **1360 passed, 1 skipped, 2 xfailed** (10 min 13 s)
  - after the trim: `tests/test_label_hold_types.py` → 12 passed (that file only)
- **Haiku re-run (the pre-fill),** `eval_hold_type --parallel 5`, all 15 captures, current prompt, 17 s budget: 713 holds, **p90 4.50 s** (median 2.55 s), **0.098p** per photo, **100% coverage**, 0 retried or failed sheets.
  - Types: jug 270, sloper 180, rail 103, crimp 47, volume 31, jib 21, pocket 20, pinch 18, macro 12, other 11.
  - This meets AC 1's 5 s p90 and AC 4's 0.3p in a 5-photo burst. The old 7.6 s burst number predated the budget.
- **Crop configs smoke-tested** on 171333 (12 holds):
  - haiku-crops: 2.50 s, 0.044p
  - sonnet-crops: 3.06 s, 0.875p, about **52p for all 713 holds**
  - Sonnet called 4 of the 12 holds volumes; Haiku called 1.
- **Scoring smoke-tested** on fake labels in a scratch copy. The real `field_captures` folders weren't touched.
- Accuracy checks (scale, angle, detection): not run, because nothing they cover changed. App: unchanged.
- Against the slice's done-when: **not met yet**. There are no labels, so there are no baseline numbers and no agreed target.

**Decisions** (recorded in spec: yes, Decisions → "Slice 2 labelling")
- The human chose: option C (a click-to-label page); all 15 captures ("use whatever you can find in the project"); the eval spend (including Sonnet); the tool is temporary; the tests trimmed.
- Agent's recommendation, accepted: pass 2 is blind.
- Agent's choice: the "can't tell" and "not a hold" flags are left out of accuracy and reported separately.
- The 7 volume scans in `field_captures_scans.zip` have no detection lists, so they aren't used.

**Questions for the human**
1. The spec is still marked unapproved, and so are its "proposed" decisions (Needs from the human, 1).

**Known issues / context for the next session**
- **The rest of slice 2, once pass 1 labels exist:**
  1. `uv run python -m accuracy_checks.eval_hold_type --score-only`: scores the saved Haiku answers for free.
  2. `--config haiku-crops --parallel 5` and `--config sonnet-crops --parallel 5` (about 52p).
  3. A second Haiku run into another folder (`--out`), then `--compare` for run-to-run agreement.
  4. Agree the AC 3 target from the numbers.
  5. After pass 2 (a few days later): self-agreement and the anchoring check, which print automatically.
- **Haiku's confidences never reach 0.8, and most are exactly 0.5,** so the confidence bands may not separate right from wrong answers. Check this on the real labels. If confidence doesn't predict errors, the coaching flag `type_low_confidence` (< 0.5) means little.
- The pre-fill comes from `%TEMP%/eval_hold_type/<capture>/result.json` and is copied into each label file when the file is first opened. A haiku-sheets eval run overwrites that folder, but label files already created keep their pre-fill.
- The label-test trim came after the last full-suite run. Run the full suite once at the start of the next session.
- `backend/field_captures_scans.zip` is still untracked. Keep it out of commits.
- **Still to do in this issue's last slice** (docs held until the issue is done): `architecture.md` (`accuracy_checks/hold_type_metrics.py`), `testing.md` (how the hold-type eval and labels work), and removing the labelling tool.

**Human:** Reviewed: no · Notes:

### 2026-11-29 · Slice 1 follow-ups: every hold typed, retry pass, shorter limits

**Status:** Complete. The follow-ups from the entry below are done, with the human's answers:
- No "?" on **every** hold.
- A retry pass. The `/analysis` safety net (c) was **dropped** by the human, so the "(a) + (c)" note below is out of date.
- "unsure" removed from the schema.
- Limits of 10 s per sheet, 6 s for the retry and an 18 s maximum wait.
- 16 calls at once.
- 3e was accepted with no change.
- 3d was done as a global `max_retries=0`, because the retry pass replaces the SDK's retries.

**What changed**
- `backend/wall_analysis/hold_type.py`:
  - **Retry pass:** after the first pass, each sheet with an untyped hold is re-sent once, with only its untyped ids. A retry never overwrites a first-pass type, and a hold still untyped after it is all `None`. The result has `retried_sheets` and `failed_sheets`, and `HoldTypeError` is raised only if every hold is untyped.
  - **Budget:** `classify(..., budget_s=None)` takes an overall budget that includes building the sheets. Each pass gets min(its limit, time left), and the retry is skipped if less than `MIN_CALL_SECONDS` is left.
  - **Answer schema:** `type` enum = `HOLD_TYPES` only. The prompt asks for a best guess with a low confidence.
  - **Limits:** `SHEET_TIMEOUT_S` 10, `REQUEST_TIMEOUT_S` 10, `RETRY_TIMEOUT_S` 6, `MIN_CALL_SECONDS` 3, `MAX_CONCURRENT_CALLS` 16, `AsyncAnthropic(max_retries=0)`.
- `backend/wall_analysis/hold_type_defs.py` + `docs/hold_types.md`:
  - "Other" no longer says "or unclear".
  - The "? (unsure)" row is now "? (failed)".
  - The "unsure" rule is now a "Low confidence" rule.
- `backend/api/main.py`:
  - `HOLD_TYPES_MAX_WAIT_SECONDS` 30 → 18.
  - `HOLD_TYPES_JOB_BUDGET_SECONDS` = 17, passed to `classify`.
  - The wait stops when `_stale_pending`.
  - A client disconnect logs "disconnected".
  - `type_confidence` is attached to picked holds.
  - The job's log line shows retried and failed sheets.
- `backend/coaching/worker.py`: `LOW_TYPE_CONFIDENCE` 0.5 → `type_low_confidence: true` on the hold. The guidance says to treat those types as a guess.
- `backend/accuracy_checks/eval_hold_type.py` (`--parallel` fix):
  - photos are decoded and their sheets built in threads
  - each photo is dropped before the calls
  - `return_exceptions`
  - prints retried sheets; coverage target 100%
- **Tests** (Tester, from the spec): `test_hold_type.py` (classify section rewritten for the retry pass, plus budget tests), `test_main_hold_types.py` (the 18 s wait, stopping on a stale record, `type_confidence`, the "disconnected" log, the job budget, the lifespan test patches `_warm_model`, timing headroom widened), `test_worker.py` (low-confidence flag), `conftest.py` (the sync `messages.create` guard too).
- `spec.md`: Outputs, the contract (Retry pass, Overall budget, limits, the wait), AC 1, 3, 5 and 6, and Decisions "Slice 1 follow-ups". The superseded decisions are struck through.

**Results**
- Tests:
  - `uv run python -m pytest tests/test_hold_type.py tests/test_main_hold_types.py tests/test_worker.py tests/test_main.py -x` → **505 passed**
  - `uv run python -m pytest` → **1119 passed, 1 skipped, 2 xfailed** (16 min 52 s). Nothing changed between this run and the entry.
- Accuracy checks: not run (scale, angle, bolts and detection are unchanged). App: unchanged.
- **Burst re-measure,** `--parallel 5` on 174447, 174346, 173154, 174142 and 173344 (real Haiku, 16 slots; run before the budget and "Other" changes):

  | | 8 slots (before) | 16 slots (now) |
  |---|---|---|
  | p90 / median | 9.6 s / 6.4 s | **7.6 s / 5.3 s** |
  | Coverage | 98.7% | **100%** |
  | Retried / failed sheets | – | 0 / 0 |
  | Cost mean | 0.150p | 0.151p |
- **Against the follow-ups:** met. Every hold is typed in the real run. A burst of five big photos still misses the 5 s p90; a single photo met it in slice 1.

**Decisions** (recorded in spec: yes, Decisions → "Slice 1 follow-ups")
- No "?" on every hold, a retry pass, no "unsure", the shorter limits and the safety net dropped: all the human's.
- AC 3 is counted over all holds (agent's choice, delegated).
- Review: the budget fix (1) and the "Other" change (4) were made. Not chosen for now:
  - a pause before retrying 429/529 errors
  - logging each sheet's failure
  - not retrying refusals

**Questions for the human**
1. **The final review's concerns** (below; none fixed): which should be fixed? Concern 1 is the one that matters most.
2. Should the three declined review items (429 pause, failure logging, no retry of refusals) be done in slice 2, when the eval runs more bursts?

*Final review fixes (human, 2026-11-29: 1, 2, 4, 5 and 6; 3 in slice 2)*
- `hold_type_defs.py` + `docs/hold_types.md`: "Other" = "Anything that isn't one of the types above (e.g. a feature with no clear grip type)." The "not for hard-to-tell holds" rule moved into `hold_type.SYSTEM_PROMPT` only.
- `api/main.py`: `/detect` passes its `started_at` to `run_hold_type_job(..., started_at)`, which passes classify 17 s less the time since then, clamped to 0–17 s. Stale comments fixed.
- `hold_type.py`: the retry budget is worked out once; the order comment mentions the job budget.
- `eval_hold_type.py`: `DEFAULT_BUDGET_S` 17 and `--budget` (0 = none).
- Tests (Tester): 6 tests in `test_main_hold_types.py` (budget from `started_at`, clamping, `/detect` passes the record's `started_at`, the eval default equals the job budget) → the four files **511 passed**.
- **Not yet confirmed by a full-suite run** (2026-11-29): the run after these fixes, which also covers the "Other" prompt change, was stopped when the laptop was turned off. Committed in `19f5db6` before it finished. **First thing next session, before `/start-slice 2`:** from `backend/`, run `uv run python -m pytest tests/test_hold_type.py tests/test_main_hold_types.py tests/test_worker.py tests/test_main.py -x`, then `uv run python -m pytest` (about 17 min). The last full run, before the final-review fixes, was 1119 passed, 1 skipped, 2 xfailed.

**Final review's concerns** (most severe first; nothing blocking. Fixed above, except 3)
1. **The new "Other" text reaches coaching and the labellers.** "Not for a hold that's just hard to tell: give that its most likely type" is an instruction to the classifier. But `HOLD_TYPE_DEFINITIONS` also goes into the coaching payload, where it contradicts "Holds without a type couldn't be classified - don't guess their type". It's also in the labelling table, which pushes labellers to guess. *Fix:* make the definition descriptive only, and keep the rule in `SYSTEM_PROMPT` and the "Low confidence" paragraph.
2. **The 1 s margin doesn't cover the gap between `started_at` and the start of `classify`:** the Redis write, task scheduling, and the first client build after a restart. *Fix:* pass `started_at` to the job and count the budget from it.
3. **The error is misleading when building the sheets uses up the budget:** it says "every hold type sheet failed (N sheets, retried 0)". *Fix:* its own message.
4. **The eval doesn't use the production budget** (`budget_s=None`), so slow-build photos look better than in production. *Fix:* pass `HOLD_TYPES_JOB_BUDGET_SECONDS` or add `--budget`.
5. **Stale comments** in `api/main.py` (lines 90–99, "SHEET + RETRY plus building the sheets") and the order comment in `hold_type.py`.
6. **Nit:** `_budget(RETRY_TIMEOUT_S)` is worked out twice in `classify`.

**Known issues / context for the next session**
- Slice 2 is next. It needs the human's labels on about 10 captures (2–3 of them twice) and should report accuracy by confidence band, the `other` rate, and run-to-run agreement.
- **Do in slice 2** (human, 2026-11-29):
  - **Log each sheet's failure reason:** pass, sheet and error, at warning level.
  - **Pause before retrying 429/529 errors and connection errors:** honour `retry-after`, or about 0.5–1 s, within the retry budget. Don't retry errors that can't succeed (400, 401, 403).
  - **Give the case where building the sheets uses up the budget its own error message** (final review, concern 3).
  - **Refusals stay retried:** they're rare, and the extra cost is about 0.01p.
- `backend/field_captures_scans.zip` is still untracked. Keep it out of `/checkpoint`.
- The burst numbers above predate the budget; re-run the eval once concern 4 is settled.

**Human:** Reviewed: no · Notes:

### 2026-11-28 · Slice 1: Haiku classifies every hold, end to end

**Status:** Complete.
- The human approved fixes for the first review's concerns 1–7, 9 and 10 (listed to the human as 1–9). They're done; see "Review fixes".
- The human then asked for coaching to wait for the types, plus the tidy-ups. Also done; see "Wait and tidy-ups".
- A second review followed. The human approved fixing all of it, and it's done; see "Second review fixes".
- A third review found no blocking bugs; its new concerns are below, and none are fixed yet.

**What changed**
- `backend/wall_analysis/hold_type.py` (new):
  - `HOLD_TYPES` and `HOLD_TYPE_DEFINITIONS` (match `docs/hold_types.md` exactly; tested).
  - `build_sheets`: each HOLD/VOLUME crop from the full-res photo, padded 25%, outline in magenta, id label, 150 px cells, **15 per sheet**.
  - `parse_answer`, and `classify`: one `claude-haiku-5-5` call per sheet in parallel; thinking off, effort low, json_schema output.
  - `HoldTypeError`, `get_async_client`.
- `backend/api/main.py`:
  - `HOLD_TYPES_ENABLED` (env, default on).
  - `/detect` writes `hold_types:{id}` = pending in the same transaction, then starts `run_hold_type_job` with `asyncio.create_task`, holding strong refs in `_hold_type_tasks`.
  - `GET /hold-types/{detection_id}`.
  - `_attach_hold_types` adds `type`/`type2` to the picked holds in `/analysis` when the job is done.
- `backend/coaching/worker.py` `build_route_data`: per-hold `type`/`type2`, and a `hold_types` block (guidance + definitions) only when a hold has a type. Without types, the payload is unchanged.
- `backend/accuracy_checks/eval_hold_type.py` (new): real Haiku run on `field_captures/`; prints time, cost and coverage, and saves sheets and answers to `%TEMP%/eval_hold_type`. Slice 2 adds accuracy.
- `docker-compose.yml`: `ANTHROPIC_API_KEY` is passed to the `api` service.
- Tests (Tester, written from the spec):
  - `tests/test_hold_type.py` and `tests/test_main_hold_types.py` (new); additions to `tests/test_worker.py`.
  - `tests/conftest.py` gets two autouse guards: the flag is off by default, and async `messages.create` is patched to raise, so no test can spend money.
  - `tests/test_main.py`: one mget test loosened.
- `spec.md`: the slice 1 contracts, the slice 1 decisions, and the answers to the Tester's questions (type2 dropped when type is unsure; flag values; no job after a 503; no types on `/analysis` with the flag off).

*Review fixes (same slice, after the human's OK)*
- **Partial failure** (human decision): a failed sheet gives "?" for just its holds; `classify` raises only if every sheet fails, and the result has `failed_sheets`.
- `hold_type.py`:
  - **Time limits:** `max_retries=1`, `REQUEST_TIMEOUT_S` 15, and `SHEET_TIMEOUT_S` 20 per sheet (retries and waiting for a slot included).
  - **Call limit:** `MAX_CONCURRENT_CALLS` 8 per process (one semaphore per event loop).
  - **Token cap:** `max_tokens` = 60 × holds + 200.
  - **Memory:** the photo is freed once the sheets are built (`del image`, and `run_hold_type_job` hands it over without keeping a reference).
  - `MACRO_VS_VOLUME` is taken word for word from the doc; stale comments fixed.
- `api/main.py`:
  - The pending record has `started_at`. GET reports pending older than `HOLD_TYPES_STALE_SECONDS` (60) as `failed`, and a non-object record as `failed` instead of a 500.
  - The job's final write is `xx=True, keepttl=True`.
  - Cancellation is passed on.
- `docker-compose.yml`: `HOLD_TYPES_ENABLED: ${HOLD_TYPES_ENABLED:-1}`, so the off switch works in Docker.
- `docs/hold_types.md`: "Second type" and "? (unsure)" rules added.
- `eval_hold_type.py`: prints failed sheets.
- Tests (Tester):
  - partial failure, the request settings pinned, time and call limits, the photo freed, the stale/corrupt GET cases, the TTL kept, cancellation
  - `/analysis` with a failing `hold_types:` read
  - the `_async_client` reset; `create=True` removed from conftest.
- `spec.md`:
  - the contract updated for all of the above
  - candidate added for slices 3–4: reuse types across photos by appearance (nearest neighbour on DINOv2 embeddings)

*Wait and tidy-ups (human, same slice)*
- `api/main.py`: **`/analysis` waits for pending hold types before starting coaching.**
  - `_read_hold_types` polls every `HOLD_TYPES_POLL_SECONDS` (0.25) until done or failed, a gone key, or `started_at + HOLD_TYPES_MAX_WAIT_SECONDS` (30).
  - The wait happens before the idempotency key is reserved, so duplicates can't start two tasks.
  - It logs the status it ended with and how many picked holds got a type.
- `backend/wall_analysis/hold_type_defs.py` (new): `HOLD_TYPES`, `HOLD_TYPE_DEFINITIONS` and `MACRO_VS_VOLUME`, with no heavy imports. `hold_type` re-exports them, and `coaching/worker.py` imports from here (no more PIL or anthropic import in the worker for a dict).
- `eval_hold_type.py`: `.env` reading handles `export`, quotes and inline comments, and the script stops with a clear error if there's no key.
- Tests (Tester): waits until done / failed / gone / time limit; no wait without `started_at`, with the flag off, or on a Redis error; duplicate requests start one task; the wait happens before the key is reserved; the log line; `hold_type_defs` imports nothing heavy and is re-exported.
- `spec.md`: the wait and `hold_type_defs` written into the contract.

*Second review fixes (human: "fix them all")*
- `hold_type.py`:
  - `MIN_CALL_SECONDS` (5): a sheet that gets its call slot with less than that left isn't sent ("?"), and the request `timeout` is min(`REQUEST_TIMEOUT_S`, time left).
  - Any exception while making or reading a sheet's call fails only that sheet.
- `api/main.py`:
  - **Shutdown:** the lifespan cancels running jobs and waits `HOLD_TYPES_SHUTDOWN_SECONDS` (3). A cancelled job writes failed/"cancelled" (best effort, `HOLD_TYPES_CANCEL_WRITE_SECONDS` 1), then re-raises.
  - `_write_hold_types`; `_stale_pending` (a `started_at` more than 60 s in the future, or not finite, counts as stale).
  - **The wait:** a local monotonic cap; a client disconnect ends it, and `/analysis` then returns 499 with no task and no key. It logs ok / missing / unreadable.
  - Malformed `done` records are skipped (no 500), and GET guards `types`.
- `docker-compose.yml`: `${HOLD_TYPES_ENABLED-1}` (so empty = off; replaces the `:-1` above), with a comment saying to use `docker compose up -d api`.
- `eval_hold_type.py`: uses `hold_type.get_async_client()` (the production retries), plus `--parallel N`.
- Tests (Tester):
  - late sheets not sent; request timeout; any exception fails one sheet
  - the time-limit order
  - cancel writes and lifespan cleanup
  - the local cap; the 499 on disconnect (raw ASGI); malformed `done` records
  - the log outcomes; bad `started_at` in GET
  - `/analysis` right after `/detect` while the real job runs
  - looser timing asserts; docker-compose pinned
- `spec.md`: the contract and "Second review fixes" in Decisions.

**Results**
- Tests:
  - before the review fixes:
    - the four hold-type files → **328 passed**
    - full suite → **942 passed, 1 skipped, 2 xfailed** (7 min 52 s)
  - after the review fixes:
    - the four hold-type files → **373 passed**
    - full suite → **987 passed, 1 skipped, 2 xfailed** (7 min 38 s)
  - after the wait and tidy-ups:
    - the four hold-type files → **391 passed**
    - full suite → **1005 passed, 1 skipped, 2 xfailed** (480 s)
  - **after the second review fixes (final):**
    - `uv run python -m pytest tests/test_hold_type.py tests/test_main_hold_types.py tests/test_main.py tests/test_worker.py` → **433 passed**
    - `uv run python -m pytest` → **1047 passed, 1 skipped, 2 xfailed** (18 min, on a machine busy with the reviewer)
- Accuracy checks: not run (scale, angle, bolts and detection are unchanged). App: unchanged.
- **Real Haiku run, 15 field captures, 713 holds, 15 per sheet:**

  | | Result | Target |
  |---|---|---|
  | Time (median / p90) | 3.21 s / 4.09 s | 5 s (AC 1) ✅ |
  | Cost (mean per photo) | $0.00122 ≈ 0.097p; largest photo, 115 holds: ≈ 0.23p | 0.3p (AC 4) ✅ |
  | Coverage | 98.9% | 95% ✅ |

  Types: jug 281, sloper 175, rail 97, crimp 55, volume 34, pocket 23, pinch 19, jib 12, ? 8, macro 6, other 3.
- **Sheet size vs time** (four slowest photos): 100 per sheet gave p90 8.7 s; 30 gave 6.0 s; 15 gave 3.7 s. The time is set by the longest answer (about 28 output tokens per hold). Cost rises a little because the system prompt repeats per call.
- **After the review fixes** (real Haiku, 3 captures incl. the 115-hold one): p90 3.68 s, 0.154p mean, 98.7% coverage, 0 failed sheets.
- **Burst of uploads** (`--parallel 5`, five of the largest captures at once, 379 holds, 27 sheets, real Haiku): p90 9.6 s, median 6.4 s, 0 failed sheets, 0.150p mean. The 8-call limit queues the sheets, so a burst misses the 5 s target. These times are also inflated by the eval decoding photos on the event loop (third review, item 3).
- **Accuracy: not measured yet** (slice 2).
- **Against the done-when:** met. A real photo gets types for all its holds; types reach the coaching prompt (tested with a fake model; the real-photo run stopped at `classify`). AC 2, 6 and 8 hold.

**Decisions** (recorded in spec: yes)
- A background job in the API, not Celery; no type restriction by class; no spend cap yet.
- 15 per sheet for speed.
- A failed sheet gives "?" for just its holds.
- Coaching waits for the types, up to 30 s from `/detect` (AC 6 amended to allow it).

**Questions for the human**
1. **Labels aren't stable between runs.** On the same photos, volumes went from 54 to 34 and macros from 13 to 6 when the sheet size changed. Slice 2's eval will show how much this costs in accuracy. It's a warning sign for the 95% target.
2. **The third review's concerns** (below): which should be fixed? The same-photo cache (offered, not approved) is still open too.
3. **Call limit:** 8 calls at once keeps a burst of uploads under the API's rate limit, but 5 big photos at once took 9.6 s (p90). Raise it (e.g. to 16), if your API tier's rate limit allows?

**Third review's concerns** (most severe first; the second review's 2–10 are confirmed resolved, and 1 is fixed in this entry)
1. **This handover was out of date:** fixed in this entry. The 83 MB zip must stay out of `/checkpoint`.
2. **The lifespan test loads the real YOLO model in a background thread** (`tests/test_main_hold_types.py`). A different test order could make `test_detection.py`'s "loads once" test fail, and in cloud sessions it logs a warm-up error. *Fix:* patch `api.main._warm_model` in that test.
3. **`--parallel` in the eval decodes photos on the event loop** and keeps them decoded through the calls. Times are inflated, sheets can falsely get "?", and memory is high; one bad capture aborts the batch. *Fix:* use threads, drop the photo early, and `return_exceptions`.
4. **`/analysis` waits on a record GET already calls failed** (a `started_at` more than 60 s in the future). *Fix:* stop waiting when `_stale_pending` is true.
5. **An SDK retry after a 15 s timeout isn't covered by `MIN_CALL_SECONDS`;** it would probably be cut off and might be billed (rare). *Fix:* no retry when too little time is left.
6. **The cancel cleanup only runs on a graceful shutdown;** `docker compose stop` sends SIGKILL after 10 s if an `/analysis` is still waiting. The 60 s stale rule covers it. *Fix:* accept it, or raise `stop_grace_period`.
7. **Log:** a disconnect logs "pending", the same as a wait that ran out. *Fix:* log "disconnected".
8. **The new time-limit tests have about 0.25 s of headroom** and could flake on a busy machine. *Fix:* widen them.

**Second review's concerns** (all fixed above; listed for the record)
1. **Docs out of date** (this entry, and AC 6 vs the wait). Fixed in this entry and spec AC 6. The zip must stay out of `/checkpoint`.
2. **A request the client abandoned mid-wait still starts coaching.** Starlette doesn't cancel the handler on disconnect, and the app uses a new key per press. If the app is killed during "Submitting…" and the user resubmits, they pay for two coaching runs. *Fix:* check `request.is_disconnected()` on each poll.
3. **The wait is bounded only by the stored `started_at` against the wall clock.** A clock step back (sleep / Docker Desktop resync) or a bad `started_at` could hold `/analysis` for up to an hour. *Fix:* also stop at a local `time.monotonic()` deadline; GET treats a future `started_at` as stale.
4. **A sheet that gets its call slot late still sends a request it can't finish** (billed, then cut off at 20 s); a retry after a 15 s timeout rarely fits either. *Fix:* skip the call, or shrink the request timeout, when too little time is left.
5. **An unexpected error while reading a successful response** (not an `HoldTypeError`) fails the whole photo instead of one sheet, and the other sheets run on unattended. *Fix:* catch `Exception` per sheet.
6. **docker-compose off switch:** `${HOLD_TYPES_ENABLED:-1}` turns an empty value **on** (the spec says empty = off), and the comment's "restart the api" doesn't re-read `.env` (it needs `docker compose up -d api`). *Fix:* `${HOLD_TYPES_ENABLED-1}` and the right command.
7. **Cancellation (`--reload` on every save) still writes nothing,** so the app sees "pending" for 60 s and `/analysis` waits up to 30 s. *Fix (needs a spec change):* a best-effort `failed` write on cancel.
8. **`/analysis` could 500 on a malformed `done` record** (`"types": null`); GET was hardened but this path wasn't. The log also calls a Redis error "missing". *Fix:* check `types` is a list.
9. **Test gaps:**
   - `/analysis` posted while the real job is still running
   - the log for a wait that ran out, and for a Redis error
   - no check that `MAX_WAIT > SHEET_TIMEOUT` and `STALE > MAX_WAIT`
   - a few tight timing asserts that may flake on a busy machine
10. **The eval builds its own client (2 retries) instead of the production one (1),** and runs photos one at a time, so it doesn't measure competition for call slots.


**First review's concerns** (most severe first, summarised; 1–7, 9 and 10 fixed above; 8 by the wait; 12 by the tidy-ups)
1. **A dead job leaves "pending" for the whole hour.** An API restart (`--reload` on every save), cancellation, or a Redis blip on the final write means the app can't tell slow from dead. *Fix:* store a start time; GET reports stale pending as `failed`; best-effort `failed` on cancel.
2. **The 30 s timeout is per attempt, and the SDK retries twice** (honouring up to 60 s `retry-after`), so one sheet can take about 3.5 min. *Fix:* `max_retries` 0–1, a 10–15 s timeout, and an overall `asyncio.timeout` per photo.
3. **The full-res photo (37–146 MB decoded) stays in memory until all calls finish.** *Fix:* build the sheets, then drop the image before the network calls.
4. **`gather` doesn't cancel the other sheets when one fails** (they're billed and discarded), and nothing limits concurrent calls across photos. *Fix:* `TaskGroup` plus a semaphore. *Question:* should one failed sheet give "?" for its holds instead of failing the whole photo? That's a spec change.
5. **`HOLD_TYPES_ENABLED` isn't passed through docker-compose,** so the off switch doesn't work in Docker. *Fix:* one line.
6. **`max_tokens` 4096 per sheet:** a runaway answer could cost about 3p per photo. *Fix:* scale with the hold count (about 60 per hold). Also record that "skip tiny/low-confidence detections" is deferred.
7. **The prompt's type2 / unsure rule isn't in `docs/hold_types.md`** (the same-change rule). *Fix:* add a line.
8. **Race:** if `/analysis` runs while the job is still running, coaching has no types but the app shows them later. *Fix:* log what `/analysis` saw; optionally wait 1–2 s.
9. **Small gaps:** GET 500s on non-dict JSON; the final write resets the TTL (use `xx=True, keepttl=True`).
10. **Test gaps:**
    - request kwargs (schema, thinking, max_tokens) aren't pinned
    - no `/analysis` Redis-failure test for `hold_types:`
    - no stale-job tests
    - `_async_client` is left set to a mock across tests
    - `create=True` in conftest could hide a flag rename
11. **Prompt injection: low risk.** The output is enum-limited and no free text is passed on.
12. **Nits:** stale comments (sheet size, "both keys"); the worker imports PIL just for a dict; the eval's `.env` parsing.

**Slice 1 follow-ups (human, 2026-11-28: record now, do in the next session, before slice 2)**
1. **No "?" from late sheets.** The human: "it is not acceptable for a hold to show ?, we need to classify for coaching output."
   - Today a sheet that gets its call slot with under `MIN_CALL_SECONDS` left isn't sent, and its holds get "?" (`hold_type._classify_sheet`).
   - Replace this so the sheet is still classified. Options to propose at the start of the session:
     - (a) re-queue late or failed sheets for a second pass with a fresh time budget
     - (b) give each sheet its own deadline from when it gets its slot, not from when the photo started
     - (c) before coaching, `/analysis` classifies any picked hold that's still "?" in one small call.
   - Likely (a) + (c): every picked hold reaching coaching has a type.
   - **Spec changes needed:** the contract's partial-failure rule ("a failed sheet gives \"?\"") and the `MIN_CALL_SECONDS` rule; AC 1 / AC 3 coverage (the human also said coverage ≥ 95% earlier). Ask the human whether "no ?" applies to every hold or only to the picked holds that go to coaching, and whether the model's own "unsure" answers are covered too.
   - **Human's answers (2026-11-28):**
     - "No ?" applies to **every hold**, not only the picked ones.
     - Approach **(a) + (c)**: re-queue late or failed sheets once with a fresh time budget, and `/analysis` classifies any picked hold still without a type in one small call before coaching.
     - **Remove "?" from the answer schema:** Haiku always gives its best guess plus a confidence. Ids it leaves out go through the re-queue. `docs/hold_types.md`'s "? (unsure)" rule becomes "low confidence" in the same change.
     - The human runs `/checkpoint` on slice 1 first, so the follow-ups are their own diff.
2. **Raise `MAX_CONCURRENT_CALLS` from 8 to 16.** Re-measure with `uv run python -m accuracy_checks.eval_hold_type --parallel 5 174447 174346 173154 174142 173344`, after the eval fix in item 3b below. Baseline at 8: p90 9.6 s. Watch for 429s against the account's rate limit.
3. **Fix all of the third review's concerns** (listed above in this entry), including the optional one:
   - a. The lifespan test loads the real YOLO model: patch `api.main._warm_model` in that test.
   - b. Eval `--parallel`: decode and build sheets in threads, drop the photo before the calls, `return_exceptions` in the batch.
   - c. `/analysis` stops waiting when `_stale_pending(record)` is true.
   - d. **(item 4, included)** No SDK retry when too little time is left for one: e.g. `with_options(max_retries=0)` when under `REQUEST_TIMEOUT_S + MIN_CALL_SECONDS` remains. Revisit together with follow-up 1.
   - e. The cancel cleanup on a hard kill: accept the 60 s stale rule, or raise `stop_grace_period` for the api in docker-compose. Propose one. **Human (2026-11-28): accept the 60 s stale rule; no change.**
   - f. Log "disconnected" instead of "pending" when the client leaves mid-wait.
   - g. Widen the headroom in the tight time-limit tests (Tester).
4. Then re-run the four hold-type test files, the full suite and the reviewer, and update this entry.

**Known issues / context for the next session**
- **Disconnect limit:** `/analysis` only notices a client that has gone if the TCP close reaches uvicorn. A killed app is noticed; a dropped network isn't until TCP times out. The reviewer judged this acceptable.
- **Label stability:** the same holds got different types between runs (volumes 54 → 34, macros 13 → 6 when the sheet size changed). Slice 2 must measure run-to-run agreement as well as accuracy.
- **Contact-sheet detail:** the crops are shrunk to 150 px cells. Slice 2 should compare sheet crops with full-size crops on the labelled holds (a small crimp vs an edge could lose detail).
- `backend/field_captures_scans.zip` (83 MB) is untracked and not gitignored (only the folder `backend/field_captures_scans/` is). Keep it out of every `/checkpoint`, or ask the human to add it to `.gitignore`.
- Slice 2 needs the human's labels: about 10 captures, 2–3 of them twice. The eval script exists; slice 2 adds a labelling helper and the accuracy scoring.
- The sheets in `%TEMP%/eval_hold_type/<capture>/` show what Haiku sees.
- Haiku 5.5 pricing used for cost: $0.10 / $0.50 per million tokens. Pence use 0.79 GBP/USD.

**Human:** Reviewed: no · Notes:

**Docs to update when #43 is done:**
- `architecture.md`: the hold-type stage and the `/hold-types` endpoint.
- `decisions.md`: detect then classify; the VLM vs local choice and the eval numbers; the cost controls.
- `testing.md`: `eval_hold_type.py` and the labelled captures.
