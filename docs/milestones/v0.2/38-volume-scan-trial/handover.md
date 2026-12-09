# Volume scan: handover (#38)

Slice status and the slice log for this issue. The contract is in `spec.md`; the milestone's order and status are in `../milestone.md`.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Backend, endpoint, saved scans | ✅ Done 2026-11-25 |
| 2 | App: burst camera, scan button, face overlay | ✅ Done 2026-11-25 |
| 3 | Gym trial 1 and write-up | ✅ Done 2026-11-27 (trial: no-go) |
| 4 | Replay tool: baseline on the saved scans, sign check | ✅ Done 2026-11-27 (baseline: AC 6 0/7, AC 7 2/4; no sign bug) |
| 5 | Chained line-up, pose check | ✅ Done 2026-11-27, met except 104222 (AC 6: 6/7 real; the pyramid lines up 5/8, needs 6; 3/3 synthetic paths) |
| 6 | Focal length of the app's photos | ✅ Done 2026-11-27 (2884 px; bolt-grid check median 2891) |
| 7 | Faces from base edges (supporting planes) | ◐ Partial 2026-11-27 (AC 7: 4/4 signs, in-sample; outlines don't follow the real faces yet → 7c) |
| 7b | Review fixes from the slices 3–7 review (spec "Slice 7b: review fixes": 4 decisions, docs, code, tests) | ✅ Done 2026-11-28 (all 16 handled, item 12 reverted); reviewed with 7d on 2026-11-30 |
| 7d | Chained pose accuracy (from the 7b tests; next, before 7c) | ✅ Done 2026-11-30 (shared wall plane + rigid poses; the 3 arc tests pass; replay AC 6 6/7, AC 7 4/4, median 16.0°; `arc_photo_position` per-frame only) |
| 7c-1 | Line-up follow-ups (7c items 8–11, from the 7d review) | ✅ Done 2026-11-30 (re-line without untrusted lenders; worst-first guard with offer-back; outward side from winding; Tester gaps; replay unchanged) |
| 7c-1b | Line-up leftovers: transitive re-line, the second 7c-1 reviewer's (a)–(f), anything new from the 7c-1 review (human, 2026-12-01) | ✅ Done 2026-12-01 (all items fixed with tests; no fit keeps gross drops out (option A); replay unchanged) |
| 7c-2 | Face outlines, approach A (7c items 6, 7; items 1–3 moved to 7c-2b after approach A's outlines were judged not good enough, human 2026-12-01) | ✅ Done 2026-12-04 (item 6: sweep counts a height only where half the frames that see the pixel see it; item 7: flat region gives no faces; the wedge/arc test passes; replay AC 6 6/7, AC 7 4/4, median 12.6°, max 27.3°) |
| 7c-2b | Ridge outlines: ridges in the photo, lifted to 3D; faces between base edges and ridges | ⏹ Stopped 2026-12-07 (redesign: taps). Trials: MoGe-2 sheets about 2/12 right, 3 nearly |
| 7c-3 | Harder faces (faces off the wall, faces under holds) | ⏹ Dropped 2026-12-07 (taps cover them) |
| 7e | Speed: parallel line-up and features, analytic Jacobian, per-stage timing; results unchanged | ⏸ Deferred 2026-12-07 until slice 10 settles which stages stay |
| 8 | Gym trial 2 | ⏹ Replaced by slice 11 |
| 9 | Tap test on the PC: one simulated tap per measured face, grown into its outline ((a) scan's 3D points, or (b) MoGe normals), angle from the burst; bands | ⏹ Failed 2026-12-07 (real photos: signs 7/13, bands 3/14; synthetic 29/30). COLMAP test: better poses don't help. **Code and tests removed** (human, 2026-12-07); `taps.json` kept for 9b. See the 2026-12-07 slice 9 entry |
| 9b | Claude judges standable faces: per marked face, stand / smear / no, band and width; the coaching AI decides if they're usable | ⏹ Failed in substance 2026-12-07, closed 2026-12-08 (Opus 86% vs an 82% always-"not stand" baseline; 3/12 "stand" found). Not reviewed (dev-only script) |
| 10 | Tapping in the app | ⏹ Replaced 2026-12-08 by the face-model plan (slices 12–16) |
| 11 | Gym visit: 15–25 test volumes, never trained on; photo + burst standing close, small sideways steps; level readings on each face and the wall beside it | ⏳ The human, any time (today's scan button works) |
| 12 | Face angles from outlines, synthetic: `wall_analysis/face_planes.py` (hinge / free plane, confidence) | ✅ Done 2026-12-08 (AC 10: median 0.70°, max 6.05°; 1° rotation error per burst photo breaks it, slice 13 measures the real error). All 13 review concerns fixed the same day (human's OK) |
| 13 | The gate: hand-marked corners on 104222 and 110448 (`experiments/volume_faces/mark_corners.py`), solved with the scan's poses (`experiments/volume_faces/check_gate.py`) | ✗ Failed on paper 2026-12-09 (signs 3/4, median 2.5°): 110448 right (2.5°, 1.8°), 104222 wrong (comes out flat). Option A (pose refinement) doesn't fix it. Human: controlled gym test (13b) before deciding |
| 13b | Controlled gym test: 2–3 volumes, straight sideways steps, level readings on faces and wall | ⏳ The human, at the gym; then the agent points the tools at the new scans |
| 14 | Outlines into `scan_volume` | ◐ Core built early 2026-12-08 for slice 13 (`scan_volume(..., face_outlines)`); the endpoint and app wiring after 13 passes |
| 15 | With #37's face model | ☐ After #37's FACE model |
| 16 | App and the whole thing at the gym (Expo Go) | ☐ Last |

**Needs from the human (2026-12-09):**
1. **The controlled gym test (13b; blocks everything else on faces).** 2–3 volumes, ideally one with a slab face and one with an overhanging face, and 104222's pyramid if it's still up. Bolt spacing 25 cm. Per volume:
   - the normal photo;
   - the burst, stepping straight sideways 20–40 cm between photos, at the same height, without turning the phone, the volume in view;
   - a level reading on every flat part (each gets its own reading and name) and on the wall beside the volume;
   - a sketch or photo note of which reading belongs to which face.
   Then send the readings; the agent sets up the marking, and the human marks corners.
2. **Hold #37's FACE labelling** until 13b passes.
3. **Smear or no** for the 6 downward faces in `backend/experiments/volume_faces/sheets/smear_faces.jpg` (non-blocking).
4. **`/checkpoint`:** uncommitted work spans slices 12 and 13.

<details><summary>Superseded 2026-12-09: the 2026-12-08 needs</summary>

1. Slice 13 marks (done 2026-12-09). 2. #37 labelling with FACE, round 1 (now held until 13b). 3. Slice 11 test volumes. 4. Smear or no. 5. `/checkpoint` for slice 12.
</details>

<details><summary>Superseded 2026-12-08: the 2026-12-07 needs and the saved plan summary</summary>

**Needs from the human (2026-12-07, after 9b):** (1) are downward faces you'd press a foot against "smear" or "no"? (your two rounds differed); (2) the next step: stop face judging and move to #41, or something else. See the 9b entry.

**Saved summary (agent, 2026-12-07) of `face-model-and-angles-plan.md`** (proposed, not agreed; the decisions at the end are open):

> The plan is written: [face-model-and-angles-plan.md](face-model-and-angles-plan.md). Two research agents checked the model and angle options for it, with sources listed in the file. I haven't changed the spec or handover; they wait for your go.
>
> **Your questions:**
> - **Retrain the current model, or build a new one? Retrain the current one, adding a third class, FACE.**
>   - None of the other models we looked at was better on training time, accuracy or speed. The sharper-mask models run seconds per image on the server, and one of the face-specific models can't be used commercially.
>   - One training setting has to change. By default, YOLO would let the faces swallow their volume's outline when training, and it already cuts every hold out of its volume this way. Turning that off fixes both.
> - **Outline around holds or not? Through them.** Draw each face as if the holds weren't there, by clicking its true corners.
>   - Faces are flat shapes, so the hidden part follows from the visible edges.
>   - The angle maths needs the corners.
>   - It's quicker to label: 3–6 clicks per face.
>   - Where a corner is hidden under a hold, you tag it and it counts for less.
>
> **How the angle would work:** most volume faces meet the wall along their bottom edge, which works like a hinge. The bolt grid already fixes where that edge is, so only one unknown is left: how far the face swings out. The burst photos pin that down.
>
> The research simulation puts the error at about 2–4° when you're within 2 m, step at least 20 cm and the face is at least 20 cm. Small faces, a short step or standing far back go over 10°. So the scan instruction becomes "within 2 m, step 20–40 cm sideways". A development build adds nothing here: we already have the camera positions, and phone AR only detects flat horizontal and vertical surfaces. Expo Go is fine.
>
> **The four parts, run in parallel:**
> - **A.** You label faces in Roboflow during the #37 correction pass you already have to do. That's about 3 extra hours, done in rounds so the model drafts most of it.
> - **B.** I build the angle code: first on synthetic walls, then on your trial scans.
> - **C.** You collect 15–25 test volumes with level readings, kept out of the training data.
> - **D.** We test the whole thing at the gym in Expo Go.
>
> **One check before most of the labelling:** you hand-mark face corners in a few burst photos of the two measured trial scans (15–30 minutes). If even perfect outlines don't give good angles there, we stop before you spend hours labelling. This also measures the one big unknown: how much the camera rotation is off between burst photos. If it's off by about 1° at random, the method fails beyond 1 m.
>
> **Speed:** running the model on every burst photo adds an estimated 3–8 s per scan. That's unmeasured; I'll measure it and flag it if it's large.
>
> **Decisions I need from you** (also at the end of the plan):
> 1. Go on the plan, with the hand-marked check as the gate before the bulk of the labelling?
> 2. Faces outlined through holds?
> 3. Face labels as part of #37, or a new issue?
> 4. Are you OK with the extra ~3 h of labelling, starting with about 100 images?
> 5. Can the scan instruction change to "within 2 m, step 20–40 cm sideways"?
> 6. Downward faces you'd press a foot against: smear or no?

</details>

**Earlier (2026-12-07, before slice 9):** nothing before slice 9; then judge its sheets. The 2026-12-06 questions are answered by the redesign (bands; tapping; go). Later: the slice 11 gym visit (bolt spacing 25 cm), and, if slice 9 picks option (b), whether MoGe becomes a backend dependency.

The 2026-11-30 open questions (transitive taint, the reviewer's (a)–(f), how 7c-2 is judged, when to re-tune) were answered 2026-12-01; see the spec's Decisions, "Answers to the 7c-1 open questions".

**Trial 1 findings** (from the saved scans, 2026-11-27; details in `backend/field_captures_volumes/scan_trial_2026-11-27/README.md`):
- **Line-up:** only the 2 successful scans have `frame_diagnostics`. In both, only burst photos 0–1 matched the photo; photos 2+ got 10–64 wall matches and were rejected. The 5 failed scans store only the error, because the `ScanError` fires before the diagnostics are returned, so each posed at most 1 photo. The human walked an arc, turned the phone to keep the volume centred, and lowered it after the photo; by photo 5 or so the wall is seen from 45°+ to the side. Some photos are blurred (104222's photos 2 and 5: Laplacian variance 28 at half resolution, vs 92–122 for its rejected photos 3, 6 and 7). But blur doesn't explain the rejections: sharp photos were rejected too. Every photo is matched only against the anchor photo, never against its neighbour.
- **Focal length:** `focal_35mm` is null in every scan. The app's photos are 3840×1776 (cropped to the screen's shape) with no focal-length EXIF, so `angle.focal_px` falls back to 26 mm on that crop's diagonal: 2542 px. If 3840 px is the full sensor width (iPhone 14 main, 26 mm), the real value is 2884 px, 13% more. The camera's own 4032×3024 photos give 3028 px, which is 2884 px scaled to 3840 wide. Unverified: a stabilisation crop would make it larger still. This also affects `/detect`'s wall angle.
- **Wedge (image 2):** both faces came out facing almost straight sideways ("right", `facing_deg` 72° and 95°), with the wrong signs. The second face had only 108 points. Could be a bad pose from 2 photos, the focal guess, or a sign bug on overhanging walls; slice 4 tells which.
- All scans were sent with bolt spacing 20 cm; the gym's is 25 cm. The same mistake happened on 2026-11-18 (`backend/field_captures/2026-11-18_*/NOTE_bolt_spacing.md`), when the app was set to 25. So the setting was changed back or the stored value was lost.

**For other issues:**
- #37: the human wants a rule on "volume vs macro (big hold)" for labelling. Image 4's pink volumes weren't detected. One try on image 3's small blue pentagon also didn't detect it as a volume.
- #36: the bolt spacing setting was back at 20 cm in trial 1 (see above). Worth checking in #36's Settings check that it persists.
- #55 (new, 2026-11-27): the whole-wall switch can be flipped while a submit is in flight, which does nothing. An agent is fixing it on `fix/55-whole-wall-switch` (the human allowed it this once).

**Checklist for trial 2:** bolt spacing set to 25 cm; measure each face from vertical with + / − as in trial 1; note which app face number each measurement belongs to. **Also measure the wall itself beside every scanned volume** (level on the flat wall next to it, + overhang / − slab; it goes in `wall_angle_beside_deg`). Why (2026-11-30): on trial 1's 113654 the bolt grid said −16.6° and the burst photos said −0.4°, with no wall reading to tell which was right, and that volume can't be re-measured. Prefer at least one volume low on the wall, near the floor, as 113654 was.

**App change at the end of the volume feature** (human, 2026-11-30): when volume scans reach climbers, the app reads the result's `wall_plane_disagrees` and asks for a rescan when it's `true` or `null` (unchecked), keeping the degree readout. See the spec's slice 7d decisions.

**Speed (human, 2026-12-01: yes, slice 7e after 7c-2, before trial 2):**
- **Where the time goes:** a scan takes 10–20 s on the PC (the wedge, 110448, 19–20 s alone). For the wedge, about 10 s is lining up the photos (~0.75 s per `_try_frame`, 14 calls), ~2 s the joint fits (one fit ≈ 0.29 s for 7 frames), and ~8 s the rest (bolts, SIFT, the face sweep), not yet broken down.
- **The proposal:** a speed slice after 7c-2, before trial 2, with no change to any result (the replay must match exactly):
  - line up the photos in parallel
  - compute the burst photos' features in parallel
  - an analytic Jacobian for the joint fit
  - time the rest stage by stage
- **Estimate:** 20 s → ~8–10 s for the wedge, depending on the server's cores.

**Final clean-up at the end of #38** (human, 2026-12-07): before closing the issue, remove everything the finished feature no longer uses. Run the full suite, tsc and lint after.
- **The burst scan, if 9b / #41 don't use it** (human, 2026-12-07: keep until 9b's result, then clean up). All committed, so recoverable from git:
  - backend: `wall_analysis/volume_scan.py`, `tests/test_volume_scan.py`, `accuracy_checks/eval_volume_scan.py`, `experiments/two_photo/`, `experiments/volume_faces/` (MoGe scripts and sheets), the `/dev/volume-scan` endpoint in `api/main.py`;
  - app: the "Scan volume faces (test)" button and face overlay in `components/PhotoPreview.tsx`, `components/VolumeScanCamera.tsx`, `hooks/useVolumeScan.tsx`, `api/volumeScan.tsx`.
- Keep the measured data: `field_captures_volumes/` (`truth.json`, V01–V05, `taps.json` if 9b used it) and the gitignored trial scans.
- Also: stale constants, spec contract entries for removed code, and `backend/field_captures_scans.zip` (the human's; ask first).

**At the end of #38** (human, 2026-12-01): fetch origin and resolve any conflicts with `main` before the PR. The agent fetches and reports the conflicts; merging needs the human's go-ahead (`docs/Agents.MD`: source control is the human's).

**Docs to update when #38 is done:** `decisions.md` (trial-1 no-go and why; the line-up method; how the focal length is handled), `testing.md` (the replay tool and the trial scans as reference data), `architecture.md` if `volume_scan.py`'s pipeline changes.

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

### 2026-12-09 · Slice 13: The gate on hand-marked corners

**Status:** Failed on paper: signs 3/4 (need all), median 2.5° (need ≤ 10°).
- **110448** (wall measured +30°, scan +28.6°): both faces right.
- **104222** (no wall reading; arc-and-lower camera path): the faces come out flat against the wall.
- **Human, 2026-12-09:** a controlled gym test (13b) decides before any FACE labelling.

**What changed**
- `backend/field_captures_volumes/face_corners.json` (new, the human's marks: 104222 photo + frames 3–5; 110448 photo + frames 2, 4, 6, 8):
  - 110448's marked "bottom" was 3 faces (human). A script split it along B1–B5 and B2–B4.
  - `bottom` is now the middle face, where the +53° reading was taken; `bottom_left` and `bottom_right` have no reading.
  - The split is recorded in `_note_110448`.
- `backend/field_captures_volumes/scan_trial_2026-11-27/truth.json`: 110448's `bottom` polygon narrowed to the middle face (was the whole underside, x 0.42–0.775), with a `note`. `bottom_left` and `bottom_right` added with `angle_deg: null` (human's OK, reviewer item 6). `mark_corners.py` now shows them.
- `backend/experiments/volume_faces/check_gate.py`, after the reviewer's items 1–5 and 8:
  - **Scoring:** the gate is scored over every face with a reading. A measured face that's unmarked or unsolved counts as wrong. Faces without a reading are shown, not scored.
  - **Rotation error:** marked burst photos only, as the total turn from the line-up's pose.
  - **Option A** (each marked burst photo's whole pose refined against the marks, alternating with re-solving the faces):
    - Levenberg–Marquardt (`_pose_fix`) keeps a step only if the cost drops.
    - The marks are weighted by about 2 numbers per corner, not 80 samples per face.
    - The wall anchor is a 9×9 grid over the footprint plus one footprint round it, kept to points inside each burst photo.
    - A photo whose wall moves more than `--wall-sigma` (3 px) is flagged.
    - Labelled in-sample, not the gate.
  - Gravity falls back as `scan_volume` does; wall points whose rays miss the wall are dropped.
- `backend/experiments/volume_faces/sheets/gate_110448_marks.jpg` (new): the marks drawn on 110448's photo.
- `spec.md`:
  - the AC list fixed (the go-threshold bullet back under AC 7; the slice-9 note below AC 8);
  - the slice 13 result and a new slice 13b row;
  - decisions: "After the slice 13 gate", "Every flat part gets its own outline", "Side views in the FACE training set", option A kept.
- `face-model-and-angles-plan.md` A1: two new rules, every flat part its own face and about a quarter side views (never of test volumes); the `corner_hidden` tag struck (it contradicted the spec decision).
- `../milestone.md`:
  - the "Volumes redesign" parked plan marked partly superseded (taps dropped);
  - the #38 row, the volumes order and "Needs from you" updated for 13b.

**Results**
- **AC 11:** `uv run python experiments/volume_faces/check_gate.py`

  | Face | Level | Solved | Error | Residual | Confidence |
  |---|---|---|---|---|---|
  | 104222 left | −48° | +2.8° | 50.8°, **sign wrong** | 36.1 px | low (±23°) |
  | 104222 right | +7° | +8.0° | 1.0° | 40.0 px | low |
  | 104222 bottom | +30° | +10.4° | 19.6° | 28.5 px | low |
  | 110448 top | −40° | −37.5° | 2.5° | 5.3 px | low (±10.4°, just over the 10° flag) |
  | 110448 bottom (middle) | +53° | +54.8° | 1.8° | 5.5 px | confident (±3.9°) |
  | 110448 bottom_left | — | +60.9° | — | 7.4 px | low (±17°) |
  | 110448 bottom_right | — | +38.7° | — | 3.6 px | confident (±3.0°) |

  Before the split, 110448's whole-underside "bottom" gave +35.6°, 17.4° off, and the median was 17.4°.
- **Rotation error between burst photos** (total turn to fit the marks):
  - 104222: frames 3–5 at 1.84°, 1.85°, 2.03°;
  - 110448: frames 2, 4, 6, 8 at 0.90°, 0.29°, 0.47°, 0.84°.

  Slice 12's synthetic test broke at about 1°. With the rotations fixed (in-sample): median 6.3°, signs 3/4.
- **Option A** (in-sample):
  - 104222: the poses barely move (0.2–0.3°, 1–2 cm), yet the wall still moves 3.0–5.9 px, over the anchor. The faces stay flat at 26–37 px.
  - 110448: under 0.1° and 0.5 cm, wall under 1 px.
  - Overall: median 2.9°, signs 3/4.
  - So no pose that keeps the wall where the line-up checked it explains 104222's marks.
  - The first version of option A (before the review) let the wall drift 23–45 px and was wrongly reported to the human as "no rescue with the wall held".
- **104222 diagnostics** (scratch, not kept):
  - With the scan's wall (+5.7°), left at −48° puts the pyramid's apex 18 cm out and bottom at +30° puts it 8 cm out. They agree only with a wall of about −10° (apex 12.6 cm).
  - The burst photos keep the wall at +5.7° even with the joint fit's wall prior loosened to 30°.
  - Cause unknown: the line-up poses (frames 3–5 sit 1.1–1.9 m from the photo, after an arc and a lowered phone), or the readings. There's no wall reading to tell.
- **Replay** (`uv run python -m accuracy_checks.eval_volume_scan`), before and after the truth.json change:
  - AC 6 6/7 and AC 7 4/4 in both;
  - face error median 12.6° → 6.8° (max 27.3° in both): the automatic sweep's 110448 bottom now pairs with the middle face (+58.7°, 5.7° off).
- **Tests:**
  - `uv run python -m pytest tests/test_eval_volume_scan.py -q` → 154 passed;
  - full suite, `uv run python -m pytest` → 1257 passed, 4 skipped, 2 xfailed (25 min 35 s). It started before the truth.json change; the file that reads truth.json was rerun after it (above).
  - No production code changed this slice, so the scale, angle and bolts accuracy checks weren't run. The app is unchanged.
- **Speed:** a scan with outlines takes 9–10 s (104222) and 18–22 s (110448) on the PC. Option A adds about 20 s (experiment only).

**Decisions** (recorded in spec: yes)
- Human:
  - the controlled gym test (13b) before deciding;
  - every flat part gets its own outline (marks, labels and readings);
  - side views in the FACE training set;
  - the reviewer's items 1–6 and 8 fixed.
- Agent's: option A kept in `check_gate.py` so it can be rerun; it goes in the end-of-issue clean-up unless 13b needs it.

**Questions for the human:** none open. Item 1 of "Needs from the human" is the gym test.

**Known issues / context for the next session**
- **Before the human marks the 13b scans,** point the tools at them:
  - `mark_corners.py` has `IMAGES` and `TRUTH` hard-coded to trial 1, and `check_gate.py` uses `eval_volume_scan.TRUTH`;
  - write a truth file for the new scans from the human's notes;
  - pick the burst frames to mark from the replay's line-up (spread over the step).
- **Reviewer item 9, for slice 14:** `face_planes.solve_faces`' `ValueError` escapes `scan_volume`. A photo face marked with 1–2 corners would be a 500 behind the endpoint (AC 2). Turn it into a `ScanError` when slice 14 wires the endpoint.
- **A correct face can be flagged:** 110448's top is 2.5° off but its uncertainty is 10.4°, just over the 10° flag, so the app would show it as "unmeasured". Watch how often this happens in 13b.
- **Scratch** (`C:\Users\samst\AppData\Local\Temp\claude\s\589726193819\scratchpad\`): `gate_diag.py`, `truth_start.py`, `wall_tilt.py`, `loose_wall.py`, `split_bottom.py`, and the replays `replay_before` and `replay_after`.

**Human:** Reviewed: no · Notes:

### 2026-12-08 · Slice 12 review fixes, and slice 13's runner (slice 14's core, built early)

**Status:** Complete. All 13 concerns from the slice 12 review are fixed (the human's OK, 2026-12-08). The slice 13 runner is ready and waits on the human's marks. Uncommitted, together with slice 12.

**What changed**
- `backend/wall_analysis/face_planes.py`:
  - **Item 1, the pole:** the free plane's normal now moves within its own tangent plane. The free-plane uncertainty comes from the Hessian of the mean squared residual: the Jacobian of the distances vanished on a perfect fit, which reported 90° on a clean box front.
  - **Items 2–3, the thresholds:** `_budget` now also counts the photo's corner noise. The flag is at 10° (was 5°) and the residual flag at 6 px.
  - **Item 6:** `uncertainty_deg` is capped at 90°.
  - **Item 7:** the guessed flag comes only from used outlines.
  - **Item 8:** the hinge search runs over [−90°, 90°) and wraps round, with the crossing interpolated (no 1° floor).
  - **Item 9:** a free plane whose probes leave the valid planes is low confidence.
  - **Item 10:** the fallback is gone. New `ValueError`s: a photo outline with no area, and no photo edge reaching the wall.
- `backend/tests/test_face_planes.py` (Tester, from the spec):
  - **Item 5:** tests for side = −1, both thresholds triggering, a clean box front staying confident, burst entries with fewer than 3 corners, a guessed corner in a burst photo, degenerate photo outlines, and the uncertainty within 0–90°.
  - **Item 12:** the AC 10 grid is marked `slow`.
- `backend/experiments/volume_faces/mark_corners.py`:
  - **Item 4:** a grey margin round each photo takes corners beyond its edge.
  - **Item 13:** resumes at the first unmarked face; `c` clears a face.
- `backend/wall_analysis/volume_scan.py`:
  - `scan_volume(..., face_outlines=None)`. With outlines, `_outline_faces` solves the faces with `face_planes` on the scan's poses, in place of the sweep.
  - Each face returns its name, outline, steepness, facing, band (`BANDS`), method, views, uncertainty, residual and confidence. The result also gives `depth_cm` and `cameras`.
  - Gravity and the wall are now computed before the sweep. The automatic path is unchanged.
- `backend/experiments/volume_faces/check_gate.py` (new), the slice 13 runner:
  - runs both trial scans with `face_corners.json`;
  - prints each face against its level reading and AC 11's pass or fail;
  - measures each burst photo's rotation error (the rotation that best lines the solved faces up with the marks), and shows the angles after 2 rounds of refining those rotations.
- `backend/experiments/volume_faces/sheets/smear_faces.jpg` (new): the 6 downward faces for the human's smear / no answer.
- `spec.md`:
  - the contract: thresholds, the uncertainty definition and its calibration, ValueErrors, either side of the wall, `uncertainty_deg` None with `normal`;
  - the cm exception extended to `face_planes`;
  - slice 14's note. `../milestone.md` wording ("scan 15–25 test volumes").

**Results**
- `uv run python -m pytest tests/test_face_planes.py -q -m "not slow"` → 40 passed, 9 deselected. The Tester's slow run gave 9 passed. AC 10 is unchanged: median 0.70°, max 6.05°.
- `uv run python -m pytest tests/test_volume_scan.py -q -m "not slow"` → 250 passed, 1 skipped; after `cameras` was added, `tests/test_volume_scan.py tests/test_face_planes.py -m "not slow"` → 290 passed, 1 skipped.
- **Uncertainty calibration** (612 synthetic faces, 3 seeds, 3 px noise):
  - the true error is within `uncertainty_deg` on 94.8% of hinge faces and 85% of free faces;
  - flag at 10°: 34 faces (6%), and every unflagged face is within 5.7°;
  - flag at 5°: 130 faces (21%), with a median error of 1.2°.
- **Runner smoke test** with stand-in marks (truth.json's rough outlines laid flat on the wall): every face comes out at exactly the wall angle (+5.7°, +28.6°), with 0 px residual and 0.00° rotation fix. The path runs end to end.
- **Speed:** with outlines, a scan takes 7.8 s (104222) and 18.2 s (110448), against about 17 s with the sweep.

**Decisions** (recorded in spec: yes; all agent's calls)
- Uncertainty flag at 10°, the go threshold.
- Slice 14's `scan_volume` change was built now as slice 13's runner, not as a one-off hook.
- The rotation error is measured with the solved faces held fixed. That is also the first step of a rotation refinement, if slice 13 needs one.

**Questions for the human**
1. The stand / smear / no answers for the 6 downward faces in `backend/experiments/volume_faces/sheets/smear_faces.jpg` (sent 2026-12-08): V03 left (+19°) and V05 bottom (+29°), which are "smear" in `standable.json` and "no" under the new rule, and the near-vertical "smear" faces (+1° to +10°). Don't change `standable.json` until the human answers.

**Known issues / context for the next session**
- **Next:** when `face_corners.json` has the human's marks, run `cd backend && uv run python experiments/volume_faces/check_gate.py`. That is AC 11.
- **Free-face uncertainty** covers 85%, not 95%. Free faces are the rarer kind (box fronts), and the 10° flag still keeps every unflagged face within 5.7°.
- **The rotation fix** can absorb a real error in a face's plane, as well as pose error. Read its size as an estimate of the rotation error, not as proof.
- Uncommitted work now spans slice 12 and this entry: `/checkpoint`.

**Human:** Reviewed: no · Notes:

### 2026-12-08 · Slice 12: Face angles from outlines, synthetic (plus the face-model plan agreed)

**Status:** Complete against AC 10. 13 reviewer concerns open, waiting on the human's OK to fix. Uncommitted.

**What changed**
- `backend/wall_analysis/face_planes.py` (new): `solve_faces(cameras, outlines)`. Each face's plane comes from its corner outline in the photo and the burst photos, given the scan's poses; wall frame in cm, wall z = 0.
  - The photo's corners fix the shape on their rays. A plane hypothesis is projected into each burst photo and compared outline to outline (boundary distances both ways), so corners need no identities.
  - **Hinge:** one unknown, the turn about each photo edge laid on the wall: a 1° grid over −90..90°, then a 0.05° fine grid.
  - **Free plane:** Levenberg–Marquardt from the best hinge, chosen only when it fits more than 1.5 px RMS better.
  - **Confidence:** low when seen in the photo only, a guessed corner, edge-on (> 75°), `uncertainty_deg` > 5° (a 2-sigma noise budget), or `residual_px` > 6 px.
- `backend/tests/test_face_planes.py` (new, Tester, from the spec only): 31 tests. AC 10 on every `synth.scenes()` volume, analytic projection, no rendering; low-confidence cases, hinge and free choice, ValueErrors, determinism. The rotation-error report is marked slow.
- `backend/experiments/volume_faces/mark_corners.py` (new): the human marks face corners for slice 13 (104222: photo, frames 3–5; 110448: photo, frames 2, 4, 6, 8, the frames the replay lined up on 2026-12-08). Writes `field_captures_volumes/face_corners.json`.
- `spec.md`:
  - the decision "Face model and face angles";
  - slices 10 (replaced), 11 (redefined: test volumes), 12–16;
  - the "Slice 12: face planes from outlines" contract;
  - AC 10 and AC 11;
  - after the Tester's questions: guessed corners keep a best-guess pixel (may be off-image) and count in any image; edge-on faces are held to the 10° bar separately.
- `face-model-and-angles-plan.md` status set to agreed; `../milestone.md` #38 row, order and needs.

**Results**
- Tests:
  - `uv run python -m pytest tests/test_face_planes.py -x -q` → 31 passed (118 s).
  - Full suite `uv run python -m pytest` → 1239 passed, 4 skipped, 2 xfailed (22 min 54 s).
- Accuracy checks not run: scale, angle, bolts and detection unchanged.
- **AC 10: met.** Median normal error 0.70° over 186 faces; worst face not edge-on 6.05° (bar 10°). Edge-on faces are all under 3° and flagged. The photo-only, guessed and edge-on cases are flagged. Other noise seeds: worst 6.1–7.6°.
- **Rotation error per burst photo** (reported, not pass/fail):

  | Rotation | Median | Max | Faces over 10° |
  |---|---|---|---|
  | 0° | 0.65° | 7.5° | 0/186 |
  | 0.5° | 1.9° | 27.6° | 4/186 |
  | 1° | 3.0° | 108° | 27/186 |

  At 1°, 214/216 faces also go over the 6 px residual flag.
- **Speed:** about 0.13 s per face, about 0.2–0.7 s per volume. The hinge polish was changed from golden-section to one fine-grid call, which halved the time with identical results.

**Decisions** (recorded in spec: yes, except the two marked)
- Agent's calls:
  - outlines are compared as shapes, not by corner index;
  - the hinge edge comes from the fit, not from the volume outline;
  - residual flag at 6 px, not the contract's 4: 3 px corner noise alone gives up to ~5 px on grazing faces. **Not yet in the spec** (reviewer item 2);
  - `uncertainty_deg` uses a 2-sigma noise budget, not "1 px more": 1 px flagged faces that were within 2°. **Not yet in the spec** (reviewer item 3).

**Questions for the human**
1. **OK to fix the reviewer's concerns before slice 13?** The agent's plan:
   - **Before your marking matters:**
     - item 4: `mark_corners.py` can't place a corner outside the picture. Until fixed, press `s` for a face cut off by the photo edge.
     - item 1: free faces parallel to the wall report a huge uncertainty and get flagged. Fix: no pole in the parametrisation, cap at 90°.
   - **Contract and maths:**
     - items 2–3: put the 6 px and the 2-sigma definition in the spec, and calibrate the uncertainty so the error is within it on about 95% of synthetic faces (today 85%);
     - item 6: clamp the uncertainty so it can't be `inf` (JSON 500 later);
     - item 7: the guessed flag only from used entries;
     - item 8: wrap the hinge run at ±90°;
     - item 9: flag a face whose views change validity in the Jacobian.
   - **Tests and tidy-up:**
     - item 5: the Tester adds tests for side = −1, the thresholds, entries under 3 corners, guessed in a burst photo only, collinear corners;
     - item 10: drop the near-unreachable fallback;
     - item 12: mark the AC 10 grid `slow`;
     - item 13: milestone wording, extend the cm exception to `face_planes`, and resume in `mark_corners.py`.
2. Non-blocking: in `standable.json`, V03 left (+19°) and V05 bottom (+29°) are "smear". The new rule makes them "no". Do the near-vertical "smear" faces (+1° to +10°) stay?

**Known issues / context for the next session**
- **The risk for slice 13:** about 1° of random rotation error between burst photos breaks the method (above). Slice 13 measures the real error. If it is near 1°, the next step is refining each burst photo's rotation using the face outlines themselves (a small bundle adjustment), before giving up.
- `uncertainty_deg` underestimates: the error exceeds it on 15% of hinge faces and 8/23 free faces. 120/193 hinge faces sit at the 1° grid floor.
- **Slice 13 needs** the poses out of `scan_volume` (today it returns only diagnostics). The plan is to do it through slice 14's `scan_volume(..., face_outlines)` rather than a one-off hook. Agent's call; stated here.
- **Scratch:** `C:\Users\samst\AppData\Local\Temp\claude\s\364708470160\scratchpad\fp\sanity.py` (quick geometry check), `replay.json` (the 2026-12-08 replay).

**Human:** Reviewed: no · Notes:

### 2026-12-07 · Slice 9b (in progress): Claude judges standable faces

**Status:** Run once. Opus passes the pass mark as written, but only just above a model that always says "not stand", so it fails in substance. Uncommitted; not reviewed; no `/handover` yet.

**What changed**
- `backend/experiments/volume_faces/check_markers.py` (new): the human places or fixes each face's marker and answers stand / smear / no. `x` removes a marker; naming volumes shows only those.
- `backend/field_captures_volumes/standable.json` (new): the human's answers, 22 faces, and `min_foot_depth_cm` 7. V04 "bottom right" was skipped; the agent set it to "no" from the human's description (mostly unusable).
- `backend/field_captures_volumes/taps.json`: markers moved or confirmed by the human (`checked`). V05 "left" removed (it overlapped "middle front"). V04 relabelled by the human: upper right, front (hexagon), top, bottom right (not measured); upper left dropped.
- `backend/experiments/volume_faces/standable_test.py` (new): the test. Marked crops go to Opus 5.5 and Sonnet 5.5, three runs each, effort high, structured output. Server-side fallback is off, so each answer comes from the named model.
- `backend/experiments/volume_faces/standable_results_2026-12-07.json`: the raw answers.
- `spec.md`: slice 9b row and the "Slice 9b" decision; slice 10 on hold.

**Results** (22 faces × 3 runs; 20 faces have level readings, 16 of them ≥ 10° from vertical)

| | Opus 5.5 | Sonnet 5.5 |
|---|---|---|
| Stand vs not (pass ≥ 85%) | 86% (57/66) | 79% (52/66) |
| Always "not stand" baseline | 82% (18/22) | 82% |
| Finds the human's "stand" faces | 3/12 answers | 1/12 |
| "Stand" on a downward face (pass 0) | 0 | 0 |
| "Stand" on any non-stand face | 0/54 | 3/54 |
| Stand / smear / no | 45% | 45% |
| Band, majority of 3 | 13/20 | 9/20 |
| Sign, majority of 3 | 12/16 | 9/16 |
| All 3 runs agree | 20/22 | 20/22 |
| Cost | about $0.59 | about $0.16 |

- **Too cautious:** both models call most standable faces "smear". Opus found only 104222's left face, every time.
- **Smear vs no is unscorable for now:** the prompt counts pressing against a downward face as smear (the human's first answer). In the redo the human called those faces "no". 8 of Opus's 12 disagreements are a downward face (7) or V04 bottom right that the model called smear.
- **Bands and signs beat the burst scan, but not by enough:** Opus signs 12/16 (75%) vs slice 9's 7/13; bands 13/20 vs 3/14. The targets are sign ≥ 90% and band ≥ 70%.
- **Marker placement:** V04's "front (hexagon)" marker sits on the pink hold that covers most of that face. The models said so.
- **In-sample caution:** any prompt change tuned on these 22 faces would be judged on the same faces.

**Human:** Reviewed: no · Notes:

### 2026-12-07 · Slice 9 (in progress): tap test fails on real photos; COLMAP test; standable-faces plan

**Status:** Partial. The tap path is built and passes on synthetic walls, but fails AC 9 on the local photos. An offline test shows better camera poses (what native AR would give) don't fix it. Parked on the human's choice: pause face angles and move to #41, or first try slice 9b (Claude judges standable faces). Uncommitted; not reviewed; no `/handover` run yet.

**Removed afterwards (human, 2026-12-07: "remove any tests and anything we aren't using"):** `volume_scan.py` is back to its committed version, and `tests/test_volume_taps.py` and `accuracy_checks/eval_volume_taps.py` are deleted. The spec's slice 9 contract and AC 8–9 are marked removed. Kept: `field_captures_volumes/taps.json`, which slice 9b's numbered markers use; its `_help` now says so. It was never committed, so it isn't in git; the list below is the record of what was built.

**What changed (built, then removed)**
- `backend/wall_analysis/volume_scan.py`:
  - `scan_volume(..., taps=None)`.
  - `band()` and `_tap_faces`, `_tap_labels`, `_seed_plane`.
  - Constants `TAP_*` and the reasons.
  - The automatic faces keep their plane (`_c`, `_n`, `_support`, popped before return) so taps can pick them.
  - With `taps=None` the automatic path is unchanged. `_base_edge_faces` is byte-for-byte as committed.
  - `_fit_plane` gained `min_points` (default unchanged).
- `backend/accuracy_checks/eval_volume_taps.py` (new, dev-only): the tap replay and scoring, with review sheets. The measured outlines are drawn in thin white on the trial-1 sheets.
- `backend/field_captures_volumes/taps.json` (new): one tap per measured face.
  - Trial 1: the most-inside point of each truth polygon.
  - V01–V05: placed by the agent on photo B, **not yet confirmed**.
- `backend/tests/test_volume_taps.py` (new, Tester): 30 tests from the slice 9 contract and AC 8.
- `spec.md`:
  - the slice 9 approach decision (option (a)), the taps contract, AC 8 and AC 9;
  - the V01–V05 mini-burst and tap-placement decisions.

**How the tap path ended up (three tries, 2026-12-07)**
1. **Each tap fitted its own plane from the points near it** (base edge or free plane, chosen by residual). Faces were merged early.
   - Real photos: signs 8/13, bands 4/14.
   - The synthetic box's +20° face came out −26° (the Tester's 2 failures).
2. **The same, then a refit on each face's whole outline**, with the base edge chosen from the outline. Edges were picked wrongly on the wedge; signs 5/13.
3. **Each tap picks the base edge or free plane that fits most points near it.** Signs 7/13. A small patch fits a plane through almost any edge, so the count can't choose.
4. **Final: each tap picks one of the automatic faces' planes** (fitted over the whole volume): the one fitting the most points near the tap, if at least `TAP_PICK_FRAC` (30%) of them. Otherwise it falls back to its own small fit, marked low confidence. Outlines come from the chosen planes: each pixel shows the face whose plane its ray enters last (convex volume), with the nearest tap as fallback.

**Results (final version)**
- **Synthetic (`tests/test_volume_taps.py`): 29/30 pass.** Every face is found with the right angle and band.
  - Fails: `test_outlines_inside_the_volume_and_not_overlapping[s_box_over20]`. Two outlines overlap by 5.2%; the limit is 2%.
- **Real photos (`eval_volume_taps`): fails AC 9.**
  - Sign right 7/13 faces with |measured| ≥ 10°; band right 3/14; median error 33.6°, max 115°.
  - Not scanned, 8 faces:
    - V02 and V03: photos A, B and edge don't line up; 0.5–1 m apart is too far.
    - V05: no bolt holes found.
  - Trial 1 per face, measured → app:
    - 104222: left −48 → −55, right +7 → +24, bottom +30 → −66.
    - 110448: top −40 → +40, bottom +53 → +51.
  - The automatic faces under the taps are closer on trial 1: −55 / −6 / +57 and −37 / +59. But those thresholds were tuned on these same 5 faces.
  - V01 and V04 are mostly wrong.
- **Human, 2026-12-07, on the 104222 sheet:** the red (left) face is too small, and yellow (bottom) takes over where red should be. The outlines come from the planes, so a wrong plane puts the ridge in the wrong place. Outlines are only as good as the angles.

**COLMAP test (human asked: can native AR be tested without a dev build?)**
- **What:** COLMAP (pycolmap 4.2.1, in a scratch venv, not a project dependency) worked out every camera pose on the 2 measured trial scans. The lens was fixed at 2884 px.
  - 104222: 9/9 images; 110448: 10/10. Reprojection about 1.15 px.
  - The poses were swapped into the sweep by a dev script; the bolt grid still set the wall and the scale.
- **Our poses already match COLMAP's for the frames we use.** Distance from the photo, cm:
  - 104222: ours 12, 13, 116, 171, 211; COLMAP 11, 14, 66, 117, 176, 218, 277, 290.
  - 110448: ours 40, 53, 70, 117, 162, 230, 293; COLMAP 39, 48, 65, 112, 162, 191, 237, 267, 299.
  - The wall planes differ by 4–7°, but COLMAP's wall fit is weak (54/205 and 75/429 inliers).
- **Faces with COLMAP's poses: no better.** 104222: right +71, bottom −72, left not found. 110448: top +37, bottom +53. The automatic faces come out about the same as with our poses.
- **Conclusion:** the camera poses aren't the weak part, so native AR (which improves only poses) wouldn't fix the faces. The weak part is the sweep's 3D points: matching plain volume surfaces between photos. The only thing that would replace them is a real depth sensor (LiDAR, Pro iPhones only; untested; its 256×192 depth may be too coarse for volumes).
- **Scripts:** scratch only, in `C:\Users\samst\AppData\Local\Temp\claude\a1007c097154ef0c\1f74882a-0111-4da1-8dc6-f3f2ce88b3c5\scratchpad\colmap\` (`sfm.py`, `inject.py`). Copy them into `backend/experiments/` if they're wanted again.

**What we can give the coaching AI reliably today** (agreed in discussion, 2026-12-07)
- The volume exists, and its outline (YOLO; some volumes missed or part-outlined, see #37).
- Its width and height in cm; its position on the wall (height, distance to other holds); the wall angle there.
- Which holds sit on it, and where on it in 2D ("upper left", "near the top point").
- Its outline shape (2D) and colour.
- **Not reliable:** which faces you can stand on, face angles, depth.
- Until those are measured, the text says "face angles unknown, don't assume any part is standable".

**Proposed slice 9b: Claude judges standable faces (human, 2026-12-07)**
- **The human's simplification:** the agent only finds the **standable** faces. That can be any side face or the front face. Standable means:
  - the face points up enough: too steep or incut and the foot slips;
  - it's big enough for a foot.
- The coaching LLM then decides from the rest of the data whether it's usable. So the output is text per volume (for example "top face standable, about 40 cm wide"), with no outlines and no exact angles.
- **Maths note:** "steep enough" is against gravity, not the wall. The face's tilt off the wall plus the wall angle gives it, so the wall angle goes in the prompt.
- **Version A, judgement only:** the volume crop with numbered markers on each measured face, the wall angle and the volume's size in cm. Per marker: standable yes/no, rough width in cm, confidence, a one-line reason.
- **Version B, find and judge, as the product would:** the crop with no markers. The model lists the standable faces in words, with widths; the human judges the answers.
- **Models:** Opus 5.5 and Sonnet 5.5, three runs each. Read the `claude-api` skill first (model ids, structured outputs, images).
- **Proposed pass mark:** ≥ 85% of faces right, and no "standable" on a face that points down.
- **Cost and scope:** about £1–3, one session. A dev-only script in `backend/experiments/volume_faces/`; nothing in the app or server.
- **Honest expectation:** published orientation benchmarks put image models at about 40–55%. The yes/no question, the strong shading and the given wall angle should help. 22 faces is small, so a pass would justify a bigger test, not shipping.
- **Privacy:** only volume crops of these gym photos go to the API. The sheets show no people.

**Needs from the human (for 9b)**
1. `ANTHROPIC_API_KEY` in the repo-root `.env` (not set on this PC; don't paste it into chat).
2. **The right answers:** for each measured face (trial-1 104222 and 110448, V01–V05), is it standable: yes, no, or smear only?
3. **Fix two of the agent's markers** on `C:\Users\samst\AppData\Local\Temp\claude\a1007c097154ef0c\1f74882a-0111-4da1-8dc6-f3f2ce88b3c5\scratchpad\taps\confirm_taps.jpg` (scratch, regenerate with `taps/confirm.py` if cleared):
   - V04 marker 3 ("top") is on the wall above the volume, outside the detection outline.
   - V05 marker 4 ("right") is on the volume's edge.

   Check the rest.
4. **The minimum size for a foot** (for example 8 cm deep), for the prompt.
5. **Decide:** run 9b first, or pause face angles and move to #41.

**Known issues / context for the next session**
- `volume_scan.py` is identical to the last commit, so its tests are unchanged (the full suite passed, 303 passed, 4 skipped, on a run that included the earlier tap code).
- **Scratch only:** the COLMAP venv and the run outputs (`taps/run1..4.json`, the sheets) are in the scratchpad.

**Human:** Reviewed: no · Notes:

### 2026-12-07 · Redesign: tap each face (no slice; plan and clean-up)

**Status:** Plan changed; clean-up done. Uncommitted.

**Why** (human, 2026-12-07): the feature was taking too long. The human's priorities for what the coaching AI gets: 1. each face and roughly its angle (stand vs smear vs underside); 2. the holds on the volume, which face, and which way they pull; 3. the volume's size and position.

**Decisions** (human, 2026-12-07; recorded in spec: yes, "Redesign: tap each face")
- One tap per face; faces in bands, not degrees; no Claude API call for faces.
- 7c-2b stopped, 7c-3 dropped, 7e deferred, slice 8 replaced. New slices: 9 tap test on the PC, 10 tapping in the app, 11 gym visit.
- The wall reaches the coaching AI as text (milestone decision). GitHub #41 was widened to build that format (edited on GitHub 2026-12-07); the basic volume facts (size, position, which holds are on it) move from #49 into #41.
- Native AR (ARKit dev build) considered and deferred; reasons in the spec decision.

**Research** (research agent, 2026-12-07):
- Multi-view 3D models replace poses only: VGGT https://arxiv.org/abs/2503.11651 (commercial checkpoint https://huggingface.co/facebook/VGGT-1B-Commercial), MASt3R non-commercial https://github.com/naver/mast3r, MapAnything https://arxiv.org/abs/2509.13414.
- Single-image planes and normals are trained on rooms; no evidence any avoids squashing steep faces: PlaneRecTR https://arxiv.org/abs/2307.13756, GeoBench https://arxiv.org/abs/2406.12671.
- ARKit without LiDAR has no scene mesh: https://developer.apple.com/documentation/arkit/visualizing-and-interacting-with-a-reconstructed-scene.
- Image models on orientation: DORI best 54% https://arxiv.org/abs/2505.21649; SpatiaLab ~40% vs humans ~65% https://arxiv.org/abs/2602.03916.
- Hold orientation: no automatic method published; Beta-Zero hand-encoded pull directions https://evmojo37.substack.com/p/beta-zero-alpha-can-ai-set-climbs.

**What changed**
- `spec.md`: Goal (redesign paragraph), Slices (7c-2b, 7c-3, 7e, 8 closed; 9–11 added), the fallbacks line, the new Decision.
- `../milestone.md`: #38, #41, #49 rows, order, needs, decisions.
- Removed from `backend/experiments/volume_faces/`: `sam_faces.py`, `sheets/sam_sheet_1..2.jpg`, `sheets/moge_vitl_*` (4 files). Its README updated. ViT-S sheets and scripts kept for slice 9 option (b).
- Not removed: `volume_scan.py`'s automatic faces and the app's scan button, which keep the feature working until slice 10.

**Human:** Reviewed: no · Notes:

### 2026-12-06 · Slice 7c-2b (in progress): human review of the MoGe-2 sheets; questions parked

**Status:** Blocked on the human's decisions below (asked 2026-12-06, parked by the human to ask again in a future session). Nothing built; only this entry and Status changed.

**Context:** the session scratchpad from 2026-12-05 was cleared, so the MoGe venv and weights are gone. Rebuild from `backend/experiments/volume_faces/README.md` (about 10 min for ViT-S). The sheets in `backend/experiments/volume_faces/sheets/` are intact.

**Human's verdicts on the ViT-S sheets** (`moge_vits_sheet_1..3.jpg`, right column = grouped faces), 2026-12-06:
- **103720:** mostly right, but the bottom is found as one face; it has 3 (left, middle, right).
- **103832:** two angles found on one face (very different); bottom face outlined correctly; the ridge comes out as its own face.
- **104222:** correct (angles unsure).
- **110448:** all faces found except the lower left one; that area is grouped with the yellow face.
- **111637:** closest yet. Front face joined to yellow, but it is a different angle; left middle face under the hold missed; the bottom part goes red, which is wrong.
- **111917** (same photo as 111637): not accurate, only 3 faces.
- **113654:** blue and pink get the same angle but are clearly different faces; yellow right; green nearly (angles unsure).
- **V01_B:** looks perfect (angles unsure).
- **V02_B:** yellow and red right, but the volume on top confuses it; the volume is much larger than found. **Q3 answered: the big plywood volume was measured**, and the detection outline catches only part of it (a #37 detection problem, not faces).
- **V03_B:** one face found; wrong, and its angle is the wall's.
- **V04_B:** same-angle areas split into different faces; red, yellow, orange and purple right; blue overlaps orange.
- **V05_B:** the yellow face's bottom part gets a separate angle that overlaps red; the red/green side makes no sense.

**Agent's reading:** about 2 right (104222, V01), 3 nearly (110448, 111637, 103720), 5 lost to the k-means grouping (113654, V04, V05, 103832, and 111917, which differs from 111637 on the same photo, so the model isn't the cause), 1 to volume detection (V02), and 1–2 the normal map itself barely separates (V03, 103720's bottom).

**Questions for the human (parked; ask at the start of the next #38 session)**
1. **Accuracy target first:** does coaching need exact face angles in degrees, or the right **category** per face (slab / vertical / overhang / steep, about 15° bands, sign always right)? If categories are enough, ridges and outlines matter much less, and today's lift accuracy (median 12.6°, max 27.3°) is close already. If exact degrees are needed, the agent recommends pausing #38 and closing it as a trial.
2. **Go or stop on face finding?** Options discussed:
   - (a) One session: replace k-means with region growing on the MoGe normals (dev-only, no new dependency); the human re-judges the 12. Bar proposed: ≥ 9/12 right or nearly right to continue.
   - (b) The learned-faces test: improved MoGe grouping makes pre-labels; the human corrects about 100 volumes from the 800-image retrain set (~45–60 min); the agent trains a first face model and tests on ~30 held-out + the 12. Bar proposed: ≥ 80% to continue towards 90%. Agent's honest guess: 75–90% reachable. Needs the retrain set exported from Roboflow (YOLO segmentation) into Downloads, or its project name.
   - (c) Stop now: close #38 as a trial with a write-up; the app keeps the wall angle plus "volume here".
3. **Reconsider climber tapping?** One tap per face would remove the hardest part (finding faces). Ruled out 2026-12-01; raised again by the agent as an alternative, not decided.

**Known issues / context for the next session**
- Neither route proves the angles: even perfect faces leave the lift stage at median 12.6°, max 27.3° on ~20 mostly in-sample faces. That needs the gym measuring visit (20–30 volumes with level readings) whatever is decided.
- The 2026-12-05 question 2 (MoGe as a backend dependency) is superseded by question 2 above; any option keeps MoGe dev-only for now.

**Human:** Reviewed: no · Notes:

### 2026-12-05 · Slice 7c-2b (in progress): pretrained-model trials for the 2D faces

**Status:** Partial. Trials done; waiting on the human's judgement of the MoGe-2 sheets and 3 questions. The prototypes and sheets are in the repo (`backend/experiments/volume_faces/`, dev-only); the scan pipeline is unchanged.

**Why the trials** (human, 2026-12-05): before spending ~1.5–2 h labelling for a learned face model (the 2026-12-04 proposal), test whether pretrained models already find the faces. The plan, approvals and results are in the spec, 7c-2b, "Trial pretrained models before labelling". The human can't visit the gym yet; a measuring-only visit (photos plus level readings on 20–30 volumes) is wanted later, because angle truth is thin.

**What changed**
- `spec.md`, 7c-2b decisions: the trial plan, approvals (SAM weights; a surface-normal model as a dependency), results.
- **`backend/experiments/volume_faces/`** (copied from the session scratchpad, 2026-12-05; how to rerun: its `README.md`):
  - `cases.py`: the 12 local photos with truth. Trial 1's 7 scans use `truth.json` polygons. V01–V05 use photo B, with the measured volume picked by `volume.json`'s `detection_ids`; that fixes the wrong-volume picks of stop 1 (V04's and V05's photo A never detected it).
  - `sam_faces.py`: SAM point-grid face masks.
  - `export.py` → `moge_run.py` → `normals_eval.py`: export the photos, compute MoGe normals, then group faces, measure angles and draw sheets.
  - `sheets/`: the review sheets, shrunk to 2400 px wide (2.2 MB): `moge_vits_sheet_1..3.jpg`, `moge_vitl_sheet_1..3.jpg`, `sam_sheet_1..2.jpg`, plus `moge_*_rows.json` (per-face numbers). They show only volumes and walls; the agent checked every sheet for people.
- **Scratch only, not in the repo** (`C:\Users\samst\AppData\Local\Temp\claude\s\733343628813\scratchpad\`, which a reboot or cleanup can clear):
  - `moge_env/`: a separate venv for MoGe (torch CPU, MoGe installed with `--no-deps` plus `utils3d_moge`). The backend's dependencies are untouched.
  - `weights/`: `sam2.1_b.pt`, `moge2_vitl.pt` and `moge2_vits.pt`, the last two checksum-verified. The Hugging Face download stalled twice at the same byte, so the weights came by `curl -C -` from `https://huggingface.co/Ruicheng/moge-2-vit{l,s}-normal/resolve/main/model.pt`.
  - Full-size sheets and per-volume tiles: `eval_vits_full/`, `eval_vitl_full/`, `sam_b_smallest_1/`.

**Results**
- **(a) SAM 2.1-B on its own: fails.** It sees each volume as one object; face masks are speckled where the shading changes. At most 1–2 of 12 plausible (103832, maybe 103720), with or without stretching the volume's brightness. Sheets: `backend/experiments/volume_faces/sheets/sam_sheet_1..2.jpg`.
- **(b) MoGe-2** (Microsoft, MIT code and weights): normals per pixel, given the known focal length (2884 px).
  - **Run on the whole photo.** Crops, a narrow field of view, were worse: median 12.9°, signs 7/17.
  - **2D faces: promising.** The normal maps (the middle column of each sheet) separate the faces clearly on most volumes: 104222's 3 faces, 103832, the wedge 110448 (ViT-S also splits off its end face), V03, V04, V05. ViT-S is about as clean as ViT-L. The crude k-means grouping (`normals_eval.segment`), not the model, merges faces on 103720 and V01's underside.
  - **Angles straight from the normals: not usable.** Steep faces are squashed towards vertical: V04 top −80 → −25 to −32; 110448 top −40 → −20 to −26, bottom +53 → +40; 104222 bottom +30 → +19. The wall beside the volume is off by up to 34° (V02) and reads +14 to +18 on 110448, where the truth is +30.

    | | Median \|err\| | Max | Sign right (\|truth\| ≥ 10°, missed = wrong) | Seconds per photo (PC CPU) |
    |---|---|---|---|---|
    | ViT-L | 10.3° | 48° | 8/17 | 13.5 |
    | ViT-S | 9.5° | 55° | 9/17 | 5.2 |

    22 faces measured, about 11 matched (the merges cause the misses).
  - Sheets: `backend/experiments/volume_faces/sheets/moge_vits_sheet_1..3.jpg` (small), `moge_vitl_sheet_1..3.jpg` (large). Each row: photo | normal map | grouped faces with angles. Per-face numbers: `moge_*_rows.json` beside them.
- **More truth than thought:** V01–V05's `volume.json` hold about 16 measured faces besides trial 1's 4. The angle checks above use 22.

**Decisions** (recorded in spec: yes, the trial plan and results)
- Agent's pick for (b): MoGe-2, by licence (MIT), sizes, and taking the known focal length.

**Questions for the human** (asked 2026-12-05)
1. **The faces in the middle column:** separated correctly on most volumes? If yes, the agent improves the grouping step (region growing on the normal map instead of k-means) and scores it against the 90% target on all 12.
2. **The proposed approach:** MoGe-2 small finds the faces in the photo; each face's angle is measured from the burst photos and the bolt grid (the plan's "lift" stage); MoGe's own angles are not used. The cost is about +5 s per scan on a CPU server (far less with a GPU) and a new backend dependency: MoGe's code plus `utils3d_moge`, without its gradio and training extras. OK?
3. **V02:** `detection_ids.B` = 11 outlines the plywood volume as well as the yellow one. Which volume was measured (V02 is recorded as yellow, curved)?

**Known issues / context for the next session**
- The scripts are in `backend/experiments/volume_faces/`, but the MoGe venv and the weights are scratch only. If the scratchpad is cleared, rebuild them from that folder's `README.md` (about 10 minutes for ViT-S).
- MoGe on CPU prints harmless autocast warnings; `use_fp16=False` is set.
- `normals_eval.py` rotates crop normals into the photo's frame; for whole-photo runs (`FULL=1`) no rotation is needed.
- The learned-faces questions of 2026-12-04 stay on hold unless the MoGe route fails.

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 7c-2b (in progress): stop 1, finding ridges in 2D

**Status:** Blocked on the human's 4 questions below. Nothing is built in the repo yet: only `spec.md` changed (the 7c-2b decisions). Uncommitted.

**What changed**
- `spec.md`, 7c-2b decisions:
  - "How it's built: option A"
  - "Step 1 changed: ridges from a region fit"
  - the region-fit baseline
  - the accuracy target (≥ 90% of volumes)
- **Prototypes, scratch only, not in the repo:** these files live in the session scratchpad (`C:\Users\samst\AppData\Local\Temp\claude\s\718553591330\scratchpad\`), which a reboot or cleanup can clear. The review sheets are `stop1_region\_sheet_1.jpg` and `_sheet_2.jpg`.
  - `ridges_proto.py`: LSD line detection.
  - `ridges_proto2.py`: line search from corners plus a Radon of step signs.
  - `ridges_proto3.py`: chained rays.
  - `apex_fit.py`: a pyramid's apex from shading.
  - `region_fit.py`: corners plus inner points (chain or ring), faces by even shading per face.

**Results**
- **Line detection (four versions):** it doesn't hold up on real volumes. It missed bends, gave duplicates and lines too long or short, and found nothing on the pentagons. More sensitivity made false lines snowball. The human's notes per scan are in the stop-1 discussion; the main ones: ridges can bend (103720, 103832); outlines should include holds (110448, 113654); derive the lines from the corners.
- **Region fit**, judged by the human on 12 local photos (11 volumes):
  - **Right (2):** 103832 and 104222.
  - **Almost (4):** 103720, 110448, 113654, V02_B.
  - **Wrong (6):** 111637, 111917, V01_B, V03_A, V04_A, V05_A.
  - Per-volume notes are in the spec, "Region-fit baseline on the local set".
- **Datasets found locally:** `C:\Users\samst\Downloads\2000_corrections_corrected.v1i.yolo26.zip` has classes Hold, Marker and Volume: 491 images, 402 of them with volumes, 2,161 volume outlines, including Roboflow-augmented copies. The 800-image volume retrain set isn't on this PC.

**Decisions** (recorded in spec: yes)
- Step 1 switched from line detection to a region fit (human, 2026-12-04).
- **Target:** right ridges on at least 90% of volumes, checked on the local volumes, then on a Roboflow export with a held-out set (human, 2026-12-04).

**Questions for the human** (asked 2026-12-04, not answered yet)

**Proposal:** learned faces. A YOLO-seg face model, trained as for #37 with no new package and no running cost, from the human's 800-image volume retrain set, labelled semi-automatically:
1. SAM proposes faces inside each volume outline, the region fit fills in pyramids and wedges, and both are exported for Roboflow.
2. The human corrects rather than draws (an estimated 20–40 s per volume, against about 2 min drawing from scratch).
3. After about 150–200 corrected volumes, a first face model pre-labels the rest.
4. About 50 held-out volumes, judged right or wrong by the human, give the 90% figure.

The questions:
1. **Where is the 800-image volume retrain set?** Export it from Roboflow (YOLO segmentation) into Downloads, or give the project name.
2. **A separate face model on volume crops, or a "face" class added to the detector being retrained?**
   - Agent's recommendation: separate. Faces get more pixels in a crop, the volume retrain isn't put at risk, and the same images and labelling session feed both.
   - Cost: about 0.1 s more per scanned volume.
3. **OK to download SAM's weights** (about 40–150 MB) through Ultralytics? Dev-only, for pre-labelling on the PC, never shipped. No new package.
4. **What 7c-2b builds while you label:** the agent proposes to pause the 2D step (the region fit stays a prototype) and build the stages needed whatever finds the 2D faces:
   - lifting faces to 3D with the burst;
   - face outlines and angles from them.

   They'd be built against the synthetic scenes and the shapes the region fit gets right, and the face model plugs in when trained.

**Known issues / context for the next session**
- `region_fit.py`'s "almost" failures are mostly the search: a second apex or link is missed. Its wrong ones are shapes outside the model (pentagons with 6 apexes, a volume stacked on another, a dark box) and bolt holes taken as apexes.
- V01's and V03's photo A, and V02's, have hand-drawn lines: use photo B. For V01–V05 the target volume isn't recorded; the prototype takes the confident VOLUME nearest the photo's centre, which picked the wrong volume on V02.
- If the pre-labelling goes ahead, the prototypes should move from the scratchpad into the repo (e.g. `backend/experiments/`), since the scratchpad can be cleared.
- The `#62` cloud agent wasn't started (remote launch unavailable from this session). Its brief is in the scratchpad, `issue62_cloud_prompt.md`.

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 7c-2: Face outlines (items 6 and 7; outlines moved to 7c-2b)

**Status:** Complete for items 6 and 7. Approach A's outlines (items 1–3) were built, judged not good enough by the human on the 7 overlays, removed, and moved to 7c-2b (spec Decisions, "Outcome").

**What changed**
- `backend/wall_analysis/volume_scan.py`:
  - `_sweep` (item 6): a height counts for a pixel only where at least half of the distinct frames that see the pixel at any height see it (`n_seen`, per frame `seen |= ok`). This fixed the 86–89 cm points that took over the wedge's left face on the arc path.
    - **Review fix** (human's OK, 2026-12-04): the first version compared against `count.max(0)` (the most frames at any one height), which lets the bad case back in when frames see a pixel over height bands that don't overlap.
  - `scan_volume` (item 7): new `MIN_RAISED_FRAC` (0.1). A volume with fewer than 10% of its points at least `MIN_RAISED_CM` off the wall is flat: no base-edge faces and no dense-fit faces, `depth_cm` null, the normal 200 result.
  - Approach A's plane-ownership outline code: removed (the reviewer found nothing left of it).
- `backend/tests/test_volume_scan.py` (Tester), "slice 7c-2" section:
  - `test_7c2_sweep_height_counts_only_where_half_the_frames_see_it` (4, 3, 2 of 6 frames)
  - `test_7c2_sweep_half_counts_distinct_frames_not_most_at_one_height` (added after the review: frames see the pixel over non-overlapping height bands; 3 of 6 counts, 2 of 6 doesn't)
  - `test_7c2_flat_region_gives_no_faces` (5 flat scans)
  - `test_7c2_low_volume_is_not_flat[5cm, 8cm]` (slow)
  - **Existing tests changed:** `_concave_scan`, `test_face_cap_counts_base_edge_faces` and `test_face_cap_keeps_the_best_supported_faces_in_outline_order` set `MIN_RAISED_FRAC` to 0, because their drawn walls are flat and the rule would empty them. The module docstring's 7c-1b wording was corrected. The session that made these edits left no entry, so whether the Tester or the Developer made them isn't recorded.
- Docs:
  - `spec.md`:
    - the "Changed in slice 7c-2" contract, with the review fix and the flat-result message decision
    - approach A's tests struck through
    - the 7c-2b row's baseline
    - the agreed go thresholds in AC 7
    - 7e moved to last
  - `milestone.md`: #38's "Needs from you".

**Results**
- Tests:
  - `uv run python -m pytest tests/test_volume_scan.py -x -m "not slow"` → 248 passed, 1 skipped (before the review fix)
  - `-k 7c2 -m "not slow"` → 10 passed (after it)
  - Full suite `uv run python -m pytest` → **1208 passed, 0 failed, 4 skipped, 2 xfailed** (21 min). `test_ac1_paths_faces_found_and_measured[s_wedge_over35-arc]`, failing since 7c-1, now passes. The skips are the same four as before.
- Replay (`accuracy_checks.eval_volume_scan`):
  - AC 6 **6/7** (6/7, 8/8, 5/8, 7/9, 8/9, 9/9, 7/9), unchanged
  - AC 7 **4/4**
  - Face error: median **12.6°**, max **27.3°** (7c-1b: 16.0° / 29.8°; before the review fix: 13.8° / 27.5°)
  - The review fix moved the pyramid's faces by 0.2–1.4°. The unmeasured pentagon scan 111637 now has 9 dense-fit faces instead of 8, two of them changed.
- Not run: `eval_field`, `eval_scale`, `eval_angle` (no scale, angle, bolt or detection change). No app files changed.
- Done-when:
  - The wedge/arc test passes: **met**
  - A flat region gives no faces: **met**
  - AC 1 and AC 7 hold: **met**

**Decisions** (recorded in spec: yes)
- Approach A's outlines removed; items 1–3 go to 7c-2b, ridge outlines (human, 2026-12-01).
- The sweep counts distinct frames (review fix, human 2026-12-04).
- A flat result keeps the app's usual "No faces measured" message (human, 2026-12-04). The scan only runs on a detected VOLUME, so a flat result means a misdetection (#37).
- Go thresholds for trial 2 agreed: the sign is right on ≥ 90% of faces, and the median error is ≤ 10° (human, 2026-12-04).
- 7e (speed) is the last code slice, after 7c-3 (human, 2026-12-04).

**Reviewer's concerns** (2026-12-04)
1. The sweep counted the most frames at any one height, not distinct frames: **fixed**, with a test.
2. A flat result shows the "try a wider step" message: **kept** (decision above).
3. The handover was out of date: **fixed** by this entry.
4. Who edited the older tests is unrecorded (see What changed). Those tests now run with the flat rule off, on noise faces.
5. The spec listed approach A's tests: **struck through**.

**Questions for the human**
- None.

**Known issues / context for the next session**
- The concave-outline and face-cap tests run with the flat rule off. A raised synthetic concave volume would let them run with it on.
- `MIN_RAISED_FRAC` is only checked on synthetic flat walls. A real flat patch is to be captured at trial 2.
- Next: `/start-slice 7c-2b` (approved 2026-12-04). The plan proposed on 2026-12-04:
  1. Find ridge candidates with OpenCV's line detector, kept only from an outline corner or meeting another line.
  2. Lift each ridge with the far end's height searched against edges in the burst; a corner ridge starts on the wall.
  3. Make faces from base edges plus ridges, falling back to today's base-edge face where there's no ridge.
  4. Show the human the 2D ridges on the 7 scans before building steps 2–3.

**Human:** Reviewed: no · Notes:

### 2026-12-01 · Slice 7c-1b: Line-up leftovers

**Status:** Complete. The reviewer's concerns were fixed after its review (the human chose option A for concern 1). Those fixes weren't re-reviewed; the Tester's second round covers them.

**What changed**
- `backend/wall_analysis/volume_scan.py`:
  - **`_joint_pose(…, held=None)`:**
    - `held` frames start outside the fit and are offered back after this call's drops (fix c). One with fewer than `MIN_WALL_INLIERS` correspondences isn't offered back.
    - A frame offered back and not taken gets its own check's reason, or `OFFER_BACK_REASON` when another frame failed (fix d).
    - The guard's `check` treats a shared-plane baseline over `MAX_BASELINE_CM` as gross (`BASELINE_LONG_REASON`). A non-finite pose counts as a misfit.
    - `no_fit()` un-rejects only this call's few-inlier drops; gross drops and held frames stay rejected (fix b, option A).
    - New return key `baseline_cm`: the shared-plane baseline of frames rejected as too long.
  - **`scan_volume`'s re-line block:**
    - `joint_fit`, `untrusted` and `spread`.
    - **Transitive re-line:** every frame borrowing, at any depth, from an untrusted frame or from one being lined up again is lined up again, lenders first.
    - **Untrusted** now also covers a non-finite 8-DoF pose ("bad pose") and "baseline too long", including on the 8-DoF pose when there's no fit (the 7c-1 review's item 1).
    - **After `RELINE_ROUNDS`:** tainted frames, plus every frame rejected so far, go into `excluded`. The fit is rerun without them until nothing new is tainted, with nothing offered back (fix a, and the 7c-1b review's concern 2).
    - The after-fit "baseline too long" branch and a "bad pose" branch, both unreachable, are removed.
    - A guard-rejected entry shows the shared-plane baseline when it's too long.
  - **New constants:** `OFFER_BACK_REASON`, `BASELINE_LONG_REASON`.
- `backend/tests/test_volume_scan.py` (Tester), the "slice 7c-1b" section, 31 tests:
  - **Second-hand borrowing:** lender kept and lender dropped, with lenders-first order.
  - **Taint:** the `TAINTED_REASON` path at `RELINE_ROUNDS` 0 and 1 (first time it's run in a test), and taint reruns that don't offer back.
  - **No fit:** only few-inlier drops come back.
  - **Held frames and offer-back reasons.**
  - **Baseline too long:** in the guard and with no fit, including a lending case.
  - **Non-finite pose.**
  - **Constants** checked against the spec text.
  - **Updated:** `test_guard_stops_at_min_frames_…` (new case `few_dropped_comes_back`) and `test_guard_rejection_carries_over_to_the_rerun` (it's now offered back and kept).
- **Docs:**
  - `spec.md`: slice rows 7c-1b and 7e; Decisions ("Answers to the 7c-1 open questions", "The 7c-1 review the human asked for", "7c-1b, how it's built", "7c-2 approach: A"); the "Changed in slice 7c-1b" contract; fix (f) in item 9; the 7d no-fit rule marked as replaced.
  - `handover.md`: Status, "At the end of #38", Speed.
  - `milestone.md`: the #43 orientation flag (also posted on issue #43).

**Results**
- **Full suite:** `uv run python -m pytest` → **1195 passed, 1 failed, 4 skipped, 2 xfailed** (19 min 30 s).
  - The failure is `test_ac1_paths_faces_found_and_measured[s_wedge_over35-arc]`, 7c-2 item 6, unchanged.
  - The skips: `test_bad_spacing_422[]` (empty spacing, spec silent) and three depth-null skips; all from before this slice.
- **Fast, `tests/test_volume_scan.py`:** 240 passed, 1 skipped.
- **Replay:** unchanged.
  - AC 6 **6/7** (6/7, 8/8, 5/8, 7/9, 8/9, 9/9, 7/9).
  - AC 7 **4/4**.
  - Median **16.0°**, max 29.8°.
  - The wedge as before: frame 7 rejected, and not taken back when offered; 5 relines and fails; 8 relines and is used.
- **(e) Time:**
  - **Wedge, measured back to back:** 18.8 s on 7c-1's code, 20.0 s on 7c-1b's (a rerun of 7c-1b's gave 19.2 s; ~0.8 s is run-to-run noise). The measured extra is one fit, offering frame 7 back (~0.4 s).
  - **Unit costs:** one joint fit ≈ 0.29 s (7 frames, 1288 correspondences); one `_try_frame` ≈ 0.75 s.
  - **Worst case, by count:** a `_joint_pose` call does at most ~2n fits (n − 2 drops, then n − 3 dropped plus held offered back). There are 1 + `RELINE_ROUNDS` calls, plus one per taint pass, each taking at least one frame out. Lining up again is at most n `_try_frame` per round.
  - **For n = 12:** about 3 calls × 24 fits × ~0.5 s ≈ 36 s of fits, plus ≤ 2 × 12 × 0.75 s ≈ 18 s of re-line. Each extra taint pass adds up to ~12 s. Only a scan where almost every frame fails would get near this. No trial scan does: the slowest is the wedge, with 2 `_joint_pose` calls (1.2 s + 0.7 s).
- **Not run:** `eval_field`, `eval_scale`, `eval_angle` (no scale, angle, bolt or detection change). No app files changed.
- **Done-when:**
  - Each item fixed with a test: **met**, except ranking within few-inlier frames (no test, see Known issues).
  - (e) timed: **met**.
  - Replay AC 6 ≥ 6/7 and AC 7 4/4: **met**, unchanged.
  - AC 1 unchanged: **met**.

**Decisions** (recorded in spec: yes)
- The answers to the 7c-1 open questions:
  - transitive re-line, yes
  - fix all of (a)–(f)
  - 7c-2's overlays judged by the human looking at them
  - no re-tuning during 7c-2; revisit at its end
  - (human, 2026-12-01)
- 7c-1b as its own slice before 7c-2. 7c-2 uses approach A. 7e (speed) comes after 7c-2 (human, 2026-12-01).
- "Baseline too long" (8-DoF or shared-plane) and a non-finite 8-DoF pose are untrusted (left to the agent, 2026-12-01).
- **Option A** (human, 2026-12-01, the 7c-1b review's concern 1): with no fit, only few-inlier drops come back. Gross drops stay rejected, because their own 8-DoF pose is the kind that slides into a wrong pose.
- **Taint reruns don't offer back** the frames rejected so far (agent, from the review's concern 2).

**Questions for the human**
- None new. The AC 7 go thresholds are still open.

**Known issues / context for the next session**
- **Untested:**
  - ranking within the few-inlier frames (the Tester couldn't build a case without the fit);
  - no fit after offer-back (a non-finite final fit);
  - a non-finite shared-plane pose counting as a misfit.

  All three need internal steps of the fit to reach.
- **Leftovers from the 7c-1b review, left as notes:**
  - `_joint_pose` drops `held` entries for frames not in `f8` without a trace. `scan_volume` never passes one.
  - `held_tainted` is a unit-test-only case.
- **CLAUDE.md conflict:** the human's new rule says to log decisions in DECISIONS.md, while the product rules hold `docs/decisions.md` until #38 is done. Decisions stay in the spec until then.
- **At the end of #38:** fetch origin and resolve conflicts (see above).
- **Next:** `/start-slice 7c-2`, approach A.

**Human:** Reviewed: no · Notes:

### 2026-11-30 · Slice 7c-1: Line-up follow-ups

**Status:** Complete. Two review rounds; the first round's fixes are in (human's OK). The second round's leftovers are questions below.

**What changed**
- `backend/wall_analysis/volume_scan.py`:
  - **Item 8 (re-line):**
    - `_refine` returns `_lenders`: the neighbours whose matches ended among the inliers. `_try_frame` and `_line_up` carry them; `_line_up` now returns 4 values.
    - In `scan_volume`, after the joint fit, a frame that borrowed from an untrusted frame is lined up again. Untrusted means guard-rejected, or dropped when lined up again (cumulative `bad`).
    - The new line-up borrows only from `Hs_ok`: trusted frames with a pose that aren't waiting to be lined up again. A frame lines up again from its own H.
    - Its pose is recomputed, or the frame is dropped. The joint fit is then rerun without the already-rejected frames, whose rejections carry over.
    - This runs up to `RELINE_ROUNDS` (2); anything still tainted after that gets `TAINTED_REASON`. Entries get `relined: true`.
  - **Item 9 (guard):** `_joint_pose` is split into `fit(ks)` and `check(ks, q, sel)`.
    - One frame is dropped per pass. Misfits rank before few-inlier frames: a misfit by how far it's past its limit, a few-inlier frame by the fraction of its correspondences lost.
    - Dropped frames are offered back, last dropped first.
    - Dropping stops at `MIN_FRAMES`, leaving no fit. `JOINT_PASSES` is gone.
  - **Item 10:** `_outside_sign(winding, p, q)` takes each edge's outward side from the simplified outline's shoelace sign. `OUTSIDE_PROBE_PX` is the offset length.
  - New constants: `RELINE_ROUNDS`, `TAINTED_REASON`.
- `backend/accuracy_checks/eval_volume_scan.py`: prints "(relined)".
- `backend/tests/test_volume_scan.py` (Tester), the "slice 7c-1" section:
  - **Item 11:** the misfit reason exact; a few-inliers test after the fit; `_narrow` (11 cases); the face cap keeping the best-supported faces in outline order; `_outside_sign` on convex, concave and star outlines in both windings.
  - **Re-line:** chain end and wide gap; two tainted frames side by side; a frame dropped on re-line tainting its borrowers; a failed re-lined link keeping `served_as_link` and `linked_from`; rejections carrying over to the rerun.
  - **Guard:** drops the gross frame first and keeps the one it dragged; misfit before few-inliers; offer-back; the `MIN_FRAMES` stop. 7 of these fail on 894a48e's guard.
  - `_assert_one_attempt` accepts `relined`.
- **Docs:**
  - `spec.md`: 7c split into 7c-1/2/3 in Slices and Decisions; the 7c-1 bullets; the `relined` / `TAINTED_REASON` contract.
  - `handover.md`: Status rows.

**Results**
- **Full suite:** `uv run python -m pytest` → **1170 passed, 1 failed, 4 skipped, 2 xfailed** (15 min 16 s). The failure is `test_ac1_paths_faces_found_and_measured[s_wedge_over35-arc]`, 7c-2 item 6, unchanged.
- **Fast, the two volume files:** 369 passed, 1 skipped.
- **Replay:**
  - AC 6 **6/7** (6/7, 8/8, 5/8, 7/9, 8/9, 9/9, 7/9).
  - AC 7 **4/4**.
  - Median **16.0°**, max 29.8°.
  - **Wedge 8/9 → 7/9.** Frame 7 is rejected. Frame 8 lines up again and stays used. Frame 5 lines up again and fails the wall check (NCC peak 0.02); it had passed only with frame 7's matches.
  - **Time:** unchanged within 0.1 s, except the wedge, 15.3 → 17.2 s.
- **Synthetic faces** (the AC 1 scenes, step/arc/height):
  - Every face found.
  - Median error 0.2–1.2°, max ≤ 2.2°, except the wedge/arc at 17.2°.
  - Depth: box 20/20 cm, pyramid 26–27/30 cm, wedge null (uneven bolt-grid fit).
- **Not run:** `eval_field`, `eval_scale`, `eval_angle` (no scale, angle, bolt or detection change). No app files changed.
- **Done-when:**
  - Items 8–11 with tests: **met**.
  - Replay AC 6 ≥ 6/7: **met**.
  - AC 7 4/4: **met**.
  - AC 1 unchanged: **met**, with the wedge/arc case still going to 7c-2.

**Decisions** (recorded in spec: yes)
- The 7c split (human, 2026-11-30).
- Fix the first review's concerns 1–3, 6 and 14 (human, 2026-11-30).
- A re-lined entry's `linked_from` and `served_as_link` describe the original line-up; the rest describes the new attempt (human, 2026-11-30).

**Questions for the human**
1. **Transitive taint** (Tester and reviewer). Should a frame that borrowed from a *borrower* of a rejected frame also be lined up again? The reviewer says yes: a lent match carries its lender's error. Lining up again in line-up order would handle every depth in one round (the reviewer's concern 3), at about 1 s per extra frame. On trial 1 it changes nothing: nothing on the wedge borrowed from 5 or 8 (lenders: 5←3, 4, 6, 7; 8←6, 7).
2. **The second reviewer's leftovers.** Fix in 7c-2, or leave as notes?
   - Frames given `TAINTED_REASON` after the last round still shaped the final joint fit.
   - When the guard stops at `MIN_FRAMES`, frames dropped earlier stay rejected, judged by a fit that was then abandoned.
   - Rejections carried into the rerun aren't offered back.
   - An offered-back frame that isn't taken keeps its drop-pass reason.
   - The worst-case cost hasn't been timed: about 2n fits per joint fit, n frames.
   - Doc drift: spec item 9 still says few-inlier frames rank by "`MIN_WALL_INLIERS` over inliers" (they rank by the fraction lost); the `check()` docstring says the same.

**Known issues / context for the next session**
- A frame that's both a misfit and short of inliers now reports `PLANE_MISFIT_REASON`; it used to be the few-inliers reason.
- Lenders count only the fine `_refine` pass, not the coarse pass or the chain seed. Accepted as noted.
- A self-intersecting simplified outline can give one edge the wrong winding. Rare.
- 7c-2 needs two answers before it starts (spec, "Slice 7c split"): how "overlays fixed" is judged, and whether to re-tune now or after trial 2.

**Human:** Reviewed: no · Notes:

### 2026-11-30 · Slice 7d: Chained pose accuracy

**Status:** Complete. `arc_photo_position` was decided after the entry was first written: per-frame only (human, 2026-11-30; see Decisions). The code was mostly written on 2026-11-28 with no entry; this entry covers it and the 2026-11-30 review fixes. 7b and 7d are one uncommitted diff.

**What changed**
- `backend/wall_analysis/volume_scan.py`:
  - **`_joint_pose`** (2026-11-28): one wall plane and a rigid pose per lined-up frame, fitted together (Gauss-Newton, Huber, prior `JOINT_PRIOR_DEG`), with a gross-error guard. Supporting changes: `_rot`, the `JOINT_*` constants, `_line_up` returning `corrs`, and the result field `wall_plane_moved_deg`. The photo's R, t move onto the fitted plane.
  - **2026-11-30 fixes** (first review):
    - IRLS with sqrt(W); the weights were applied twice before.
    - It always returns `{"rejected", "poses"}`, with `poses` None when there's no fit. `scan_volume` keeps the guard's rejections either way.
    - The guard compares the rotation between the rigid and 8-DoF poses, and the distance between their camera centres; it used to compare the sizes of the turns and baselines.
    - The reasons are now constants: `FEW_PLANE_INLIERS_REASON`, `PLANE_MISFIT_REASON`.
  - **`_refine`:** a neighbour's matches up to `BEYOND_PHOTO_FRAC` past the photo's edges, used only when `_narrow` says the frame's inliers inside the photo lie in a strip (`NARROW_OVERLAP_FRAC` 5%). They're guided by `BEYOND_GUIDE_PX` and then the RANSAC tolerance, followed by a least-squares refit.
  - **`WALL_PLANE_DISAGREE_DEG`** (8°) and the result field `wall_plane_disagrees`.
  - **Diagnostics:** the `served_as_link` rule is applied after frames are marked used.
- `backend/api/main.py` `_save_scan`: falls back to `repr` and catches `TypeError` / `ValueError`, so a result `float()` can't convert still gives a saved 422, not a 500.
- `backend/accuracy_checks/eval_volume_scan.py`:
  - 2026-11-28: `_lineup_ok`, `_unpaired`, and handling of a null truth entry.
  - 2026-11-30: carries and prints `wall_plane_moved_deg` / `wall_plane_disagrees`, with a WARNING line.
- **Tests (Tester):**
  - `tests/test_volume_scan.py`, 2026-11-28: `_ac6_baseline_tol_cm`; the `arc_photo_position` and `arc_wide_gap` sweeps; `served_as_link`; the concave outline; the face cap.
  - `tests/test_volume_scan.py`, 2026-11-30: the wall-plane fields; the exact shared-plane reasons; rejections kept with no fit; the 422 on values that can't be converted; a 20° / 40° roll injection for the guard.
  - `tests/test_eval_volume_scan.py`: the 7d section.
- **Docs:**
  - `spec.md`: the 7d decisions; Outputs gets the two fields; the 7d done-when.
  - `milestone.md`: two cross-issue decisions (the two readouts until #36; the cm-threshold exception).
  - `40-fable-review/spec.md`: the README item.
  - `handover.md`: the trial-2 checklist (measure the wall beside every volume) and the end-of-feature app change.

**Results**
- **Full suite:** `uv run python -m pytest` → **1112 passed, 2 failed, 4 skipped, 2 xfailed** (15 min 13 s):
  - `test_planar_sweep_used_frames_within_ac6_pose_tolerance[arc_photo_position]`: 3 of 5 lined up, `lineup_needed(5)` = 4.
    - The 0° frame has no baseline.
    - The 42° frame shares no wall with the photo ("too few wall inliers").
    - The used frames are within 0.2 cm.
    - Human to decide.
  - `test_ac1_paths_faces_found_and_measured[s_wedge_over35-arc]`: goes to 7c item 6, unchanged.
- **Fast, the two volume files:** 311 passed, 1 failed (`arc_photo_position`), 1 skipped.
- **After the `arc_photo_position` decision** (Tester: `PLANAR_SWEEPS_PER_FRAME_ONLY = {"arc_photo_position"}`): `test_planar_sweep_used_frames_within_ac6_pose_tolerance` → 6 passed. The full suite wasn't rerun, so the expected result is 1 failure (the wedge/arc, 7c item 6).
- **After `wall_plane_disagrees` became nullable** (Tester: `_assert_wall_plane_fields`, the no-fit and endpoint cases, and new replay tests `test_run_one_carries_the_wall_plane_fields` and `test_report_prints_unchecked_and_warning`): the two volume files, fast tests → **316 passed, 1 skipped**.
- **Replay** (`accuracy_checks.eval_volume_scan`):
  - AC 6 **6/7** (6/7, 8/8, 5/8, 8/9, 8/9, 9/9, 7/9).
  - AC 7 **4/4**.
  - Median face error **16.0°**, max 29.8°. Before 7d it was 10.5° / 32.5°; with 7d's weight bug, 26.1°.
  - The plane moves 0.9–5.0° on six scans and 18.9° on 113654, which is flagged.
  - Seconds per scan weren't compared before and after.
- **Not run:** `eval_field`, `eval_scale`, `eval_angle` (no scale, angle, bolt or detection change). No app files changed.
- **Done-when:**
  - The 3 arc tests pass: **met**.
  - AC 6 on the replay stays at 6/7 or better: **met** (6/7).
  - AC 7 holds: **met** (4/4).
  - AC 1: **met except the known wedge/arc case** (7c item 6).

**Decisions** (recorded in spec: yes)
- Shared wall plane + rigid poses, kept (human, 2026-11-28).
- AC 6 baseline tolerance is max(2 cm, 2%) (human, 2026-11-28).
- Matches beyond the photo (human, 2026-11-30): only for narrow-overlap frames. Using them for every frame dropped 103720 to 5/7.
- Flag the wall plane disagreement, don't cap it (human, 2026-11-30). The app's rescan prompt comes at the end of the volume feature.
- `arc_photo_position` is per-frame only (human, 2026-11-30). It catches a wrongly accepted pose; its 75% line-up count can't be met by design.

- `wall_plane_disagrees` is `null` with no joint fit (human, 2026-11-30, reviewer concern 3).
- The reviewer's concerns, split (human, 2026-11-30):
  - **Into 7c** (items 8–11): borrowed matches from a rejected frame; the guard rejects the worst first; `_outside_sign` from the polygon's winding; the weak tests, a `_narrow` unit test, and the face cap's choice rule.
  - **Wait:** the beyond-photo matches' leverage on the plane (no real scan uses that path yet; trial 2 shows whether it matters); `linked_from` loops (diagnostics only); a non-dict `truth.json` entry stopping `report()` (dev tooling).

**Questions for the human**
- None open from 7d.

**Known issues / context for the next session**
- **Reviewer, 2026-11-30: nothing high.** Medium:
  1. Matches beyond the photo enter `_joint_pose` with leverage on the shared plane. They're extrapolated through a neighbour's 8-DoF H.
  2. A guard rejection doesn't reach frames that borrowed matches from the rejected frame.
  3. `wall_plane_disagrees` is false with no fit (question above).
- **Reviewer, low:**
  - `_narrow` measures how the inliers are spread, not the overlap; it returns True below 3 points.
  - The guided refit runs even when nothing beyond is selected, and doesn't re-check narrowness.
  - Some tests are weaker than their names: the misfit test accepts either reason; the few-inliers test only reaches the pre-filter; there's no `_narrow` unit test.
  - `linked_from` loops (still open).
  - A non-dict truth entry still stops `report()`.
  - The guard drops every bad frame in one pass, not the worst first.
  - The beyond region adds runtime.
  - `_outside_sign`'s 6 px probe and the face cap's choice rule are still open from 7b.
- No real trial frame seems to take the narrow path: the replay is identical with it on or off. So the beyond-photo code is only exercised by the synthetic arcs.
- The 7d face numbers are worse than before 7d (16.0° against 10.5°): the slice 7 thresholds were tuned on misregistered geometry (spec). 7c re-tunes them.
- `/checkpoint` must stage the untracked `image_1/image_1.txt` and the deleted `actual vs yield.txt`.

**Human:** Reviewed: no · Notes:

### 2026-11-28 · Slice 7b: Review fixes from the slices 3–7 review

**Status:** Complete, but **not yet reviewed**: the reviewer subagent was stopped before it reported. Run it first next session.

**What changed**
- `backend/wall_analysis/volume_scan.py`:
  - **Fix 7, `_line_up` diagnostics:** each frame keeps one attempt record. For a used frame it's the attempt that lined it up. For an unused frame it's the attempt whose pose became its chain link, else the one that got furthest through the pose check (`_STAGE`, then the most `wall_inliers`).
    - `served_as_link: true` marks an unused frame that another frame was chained from.
    - `wall_matches` is per frame.
    - `linked_from` is now on unused frames too.
  - **Fix 13, `_refine`:** a neighbour's singular H is skipped (`LinAlgError`), and non-finite back-projected points are ignored.
  - **Fix 11, `_base_edge_faces`:** the outward direction comes from the mask (new `_outside_sign`, `OUTSIDE_PROBE_PX` 6), falling back to the centroid. It changes nothing on the trial scans; it matters for concave outlines.
  - **Fix 9:** base-edge faces count toward `MAX_FACES` (the best supported are kept, in outline order).
  - **Fix 10:** the line-up failure message now reads "…in frame while you move the phone."
  - **Fix 12, tried and reverted:**
    - Taking a face's on-plane points away from the dense fit dropped the synthetic wedge's accurate −55.6° face, and AC 1 failed.
    - Only the support is taken, as before. The overlapping faces are left to 7c item 2.
- `backend/api/main.py`, fix 14: the success body is checked with `json.dumps(..., allow_nan=False)`. A NaN or infinity gives a saved 422, not a 500.
- `backend/accuracy_checks/eval_volume_scan.py`, fix 8:
  - `run_one` wraps `_run_one` and never raises. A bad scan becomes an `error` entry.
  - Overlay errors are caught.
  - The report marks "(chain link)".
- `backend/field_captures_volumes/scan_trial_2026-11-27/`, fix 16: `image_1/actual vs yield.txt` is now `image_1/image_1.txt`, and two notes are toned down.
- **Docs:**
  - `spec.md`:
    - The 7b decisions.
    - Outputs: `method`, `base`, `points`, `wall_features`, `focal_px`, `focal_check_px`, `photo_axis_ratio`.
    - Contracts block "Changed in slices 6–7, and slice 7b", and the slice-7 pairing rule.
    - AC 1: the arc and height paths. AC 7: the in-sample note.
    - The Faces decision marked revised.
    - New slice 7d; 7c gains items 6–7.
  - `milestone.md`: 4–7d.
  - Also on this branch: `docs/milestones/v0.2/40-fable-review/spec.md` gets the README update item (the human, for #40).
- **Tests (Tester):** in `tests/test_volume_scan.py` and `tests/test_eval_volume_scan.py`:
  - `_focal_px`, `focal_check_px` and the face shape and cap
  - pairing by the base probe
  - the diagnostics rules (also asserted on every old test)
  - the message wording, the degenerate and singular frames, and the NaN 422s
  - `run_one` crash cases
  - AC 1 on the arc and height paths
  - planar arc sweeps with known poses

  18 of the new fast tests fail on the code before 7b.

**Results**
- **Full suite:** `uv run python -m pytest` → **1065 passed, 4 failed, 4 skipped, 2 xfailed**. All 4 failures were there before 7b (they fail on its code too, or worse) and are now in slices:
  - `test_planar_sweep_used_frames_within_ac6_pose_tolerance[arc_thinned, arc_dropping, arc_mixed]`: chained frames pass the pose check while 3–16 cm and 1.5–5° off. Goes to **7d**.
  - `test_ac1_paths_faces_found_and_measured[s_wedge_over35-arc]`: the left face reads 4.3° for 21.5° (max error 17.2°). Goes to **7c** item 6.
- **Fast, the two files** (from the Tester, before the item 12 revert): 264 passed, 3 failed, 1 skipped. Those 3 were item 12's regressions, and they pass after the revert.
- **Replay** (`accuracy_checks.eval_volume_scan`): same as before 7b in faces, depths and summary. AC 6 6/7 (6/7, 8/8, 5/8, 9/9, 8/9, 9/9, 7/9); AC 7 4/4; median error 10.5°, max 32.5°. Only the diagnostics columns differ, as fix 7 intends.
- **`eval_field`:** unchanged. Angles: median 1.2°, p90 3.5°, max 5.2°. Distances: 9/9 within margin. Scale, angle, bolt and detection code weren't touched, so `eval_scale` and `eval_angle` weren't run.
- **Done-when:**
  - Every review item is fixed or has a recorded decision: met (item 12 reverted, with the decision recorded).
  - The replay numbers are unchanged: met.
  - AC 1 still holds: met on the step path. The newly added arc clause is not met on the wedge, and that goes to 7c.
  - AC 7 still holds: met.

**Decisions** (recorded in spec: yes)
- AC 6 stays as written, and slice 5 is "met except 104222".
- Slice 7 is Partial.
- The two wall-angle readouts stay for now; #36 aligns `/detect`.
- The cm thresholds are an accepted exception.
- `linked_from` is a `frame` index.
- AC 1 also covers the arc and height paths.
- All 16 review items go in 7b. Item 12 was tried and reverted.
- The two pre-existing failures go to 7d (before 7c) and 7c (human, 2026-11-28).

**Questions for the human**
- The go thresholds for trial 2 (AC 7) are still open.

**Known issues / context for the next session**
- **Start here:** run the reviewer on 7b, then `/checkpoint`, then `/start-slice 7d`.
- The Tester couldn't build a sweep that made the old code mix two attempts, or one where an unused frame serves as a chain link. So the rules are asserted wherever they apply, but the old bug was never caught. `test_singular_homography_does_not_stop_the_scan` passes on the old code too.
- Flat walls give 2–6 base-edge "faces" (7c item 7).
- The app's `VolumeScanCamera.tsx:83` still says "take one slow step sideways". Reword it with the app's next change, since users move any way they like (the decision "depth from any sideways movement").
- For `decisions.md` when #38 is done: the cm-threshold exception, and the two readouts until #36.

**Human:** Reviewed: no · Notes:

### 2026-11-27 · Slices 5–7: Chained line-up, focal length, faces from base edges

**Status:** Complete. The human asked for slices 4–7 to run without stopping. The reviewer pass for slices 5–7 **was not run** (to save usage); run it before `/checkpoint`.

**What changed** (all in `backend/wall_analysis/volume_scan.py` unless noted)

*Slice 5: line-up*
- `_line_up`, `_try_frame`, `_refine`, `_gated`, `_rectify`, `_wall_ncc` and `_wall_mask` replace the photo-only `_frame_pose` (whose decomposition is now `_pose_from_h`).
  - Burst photos are anchored to the photo directly, or chained from a neighbour up to 2 away.
  - Each is refined against the photo after being warped into its view (position-gated matches, 80 px then 20 px), jointly with posed neighbours.
- **Pose check:**
  - ≥ 30 inliers, ≥ 8 of them straight from the photo
  - wall NCC ≥ 0.08
  - NCC **peak** ≥ 0.06 over the pose nudged 12 px. A level alone couldn't separate correct oblique poses (0.11–0.24) from wrong frontal ones (up to 0.23).
  - A frame that fails only the NCC check still links a chain.
- `MAX_BASELINE_CM` 300 → 500 (users walked about 3 m).
- Diagnostics: `source_frame`, `photo_inliers`, `wall_ncc`, `wall_ncc_peak`, `linked_from`, `turn_deg`, "bad pose" reason; `wall_inliers` is now kept on rejected anchors. The result has `wall_features`.
- A blur gate was tried and removed (sharp and blurred frames overlap).
- `experiments/two_photo/synth.py`: `burst_positions` with `path` step / arc / height; `frame_baseline_cm` / `frame_turn_deg` returned; render noise seeded with crc32, not `hash()`.

*Slice 6: focal length*
- `_focal_px`: with no EXIF, 26 mm over a full 4:3 sensor's **long side**, giving 2884 px for the app's 1776×3840 photos (was 2542). This is the same as before for 4:3 photos. `angle.focal_px` is untouched, so `/detect` doesn't change (AC 4).
- `_focal_check`: the bolt grid seen at an angle gives a cross-check, returned as `focal_check_px`, plus `focal_px`.

*Slice 7: faces*
- `_base_edge_faces`: for each edge of the simplified outline (it must be on the wall: the band's 25th-percentile height ≤ 8 cm), the face is the supporting plane through that edge.
  - It uses only the raised points nearest that edge in the photo.
  - Tilt: the 95th percentile, then the median of the points within 4°.
- Faces carry `method` ("base_edge" / "surface") and, for base-edge faces, `base` (the edge's two points).
- The dense plane fit still runs on the points left over (it's needed for faces that don't meet the wall, like a box's front), and skips duplicates within 8°.
- There's no "turned away from the camera" test: a matched face is seen.

*Also changed*
- Reviewer slice-4 fixes:
  - inliers kept on rejected frames
  - one-to-one pairing at > 50% share
  - crash-safe replay, with per-scan isolation and null angles
  - model-stamped detection cache, written only under `SCANS_DIR`
  - `needed` counted after thinning
  - non-finite baseline handled
  - hull-area polygon check
  - doc fixes
- `accuracy_checks/eval_volume_scan.py`:
  - base-edge faces pair by a point 10 raster px inside their base edge;
  - measured faces are shrunk 1 px so a shared border isn't counted twice (the Tester's 50/50 case);
  - prints photo inliers, NCC/peak, turn, chain source, focal and its check.
- `truth.json`: the wedge's polygons were redrawn. The first drawing was 0.012 too high and lay mostly over the wall. The pyramid's were checked against the photo and are correct.
- Tests (Tester): the slice-5 contract, synthetic step / arc / height sweeps (AC 6), and stricter pairing tests.

**Results**
- Tests: `uv run python -m pytest` → **921 passed, 2 skipped, 2 xfailed**. Slow synthetic: 23 passed, 1 skipped; AC 1 still met.
- **AC 6:**
  - Real scans: **6/7** (6/7, 8/8, **5/8**, 9/9, 8/9, 9/9, 7/9). The pyramid misses one: 2 blurred frames, and the last 2 too oblique.
  - Synthetic: every frame on all 3 paths, worst errors 0.11 cm / 0.05° (arc to 45°, 191 cm).
- **AC 7: 4/4 signs right.**

  | Face | Actual | Now | Error |
  |---|---|---|---|
  | Pyramid, left | −48° | −37.5° | 10.5° |
  | Pyramid, right | +7° | 0.0° | 7.0° |
  | Pyramid, bottom | +30° | +62.5° | 32.5° |
  | Wedge, top | −40° | −38.4° | 1.6° |
  | Wedge, bottom | +53° | +76.8° | 23.8° |

  Median 10.5°. **Down-facing faces read too steep** (+20–30°).
- Wall angle on the wedge: 29.0° (measured 30°; was 26.9° with the old focal).
- Focal cross-check across scans: 3061, 2593, 3107, 2717, 2891, 2890, 6143. Median 2891 vs 2884 used.
- Accuracy checks: not needed (`angle`, `scale`, `bolts` and `detection` were unchanged). `eval_field` was run before the focal work for reference: angles median 1.2°, p90 3.5°; distances 9/9.

**Decisions** (recorded in spec: yes)
- Chained line-up with a peak-NCC pose check.
- The focal fallback uses the long side, inside `volume_scan` only.
- Faces from base edges. Dense planes can't work on smooth plastic: only ridges match.

**Questions for the human**
1. The go thresholds for trial 2 (AC 7). On trial 1's 5 faces: sign 4/4, median error 10.5°, worst 32.5°.
2. Do the replay overlays (`<temp>/eval_volume_scan/*.jpg`) and `truth.json`'s face outlines look right to you? The pairing depends on them.
3. Is there a 3rd image-3 scan on the laptop?
4. The Tester's spec questions: is `linked_from` a `frame` or `source_frame` index (they're the same unless more than 12 were sent)? Should AC 1 also be tested on arc / height sweeps?

**Known issues / context for the next session**
- Down-facing faces are too steep: the 95th percentile on underside points picks up stray high matches. Try a lower percentile, or a ridge line fit, once trial 2 adds more measured faces.
- The base-edge thresholds were tuned on only 5 measured faces. Trial 2 is the real test.
- The app doesn't show `method` / `base` yet; it ignores the extra keys.
- Before trial 2: set bolt spacing to 25 cm in the app.
- For #36: `/detect`'s `angle.focal_px` has the same 13% focal error on app photos. Its wall angle tested fine (median 1.2°), but it is worth a look.
- **The reviewer hasn't seen slices 5–7.**
- **Human check of the replay overlays (2026-11-27):** the two measured scans' overlays (104222 pyramid, 110448 wedge) are correct. The other 5 (103720, 103832, 111637, 111917, 113654) are **inaccurate**. Those have no measured faces, so their app faces are unscored and AC 7 doesn't see them. Scoring on 2 volumes overstates the method. For trial 2, measure these volumes too (they're still on the wall), so `truth.json` covers all 7.
  - **The human's notes per overlay, with the likely cause in the code:**

    | Scan | What the human saw | Likely cause |
    |---|---|---|
    | 103720 | Pink and blue correct. Yellow overlaps other faces and is in the wrong place. | Yellow is probably a `surface` (dense-fit) face fitted to leftover points. The duplicate check compares normals, not position. |
    | 103832 | Blue semi-accurate but too large; pink too small; much of the volume covered by neither. | Outlines are the hull of each edge's "nearest edge" region. That isn't the real face boundary when the apex is off-centre, and edges that fail the on-wall check leave their part of the volume uncovered. |
    | 111637 | The right number of faces, except the central face is missing. Red almost correct; blue and green blocked by holds. | The central face doesn't meet the wall, so only the dense fit can find it, and that fails on smooth plastic. Hold masks cut points out of the faces. |
    | 111917 | A much worse version of 111637: faces missed, lots of overlapping faces. | Same as 111637, plus overlapping `surface` faces. |
    | 113654 | The right faces, but in the wrong places and sizes. Some faces visible in the burst but not in the photo probably throw it off. | Points from faces hidden in the photo (seen only by the burst photos), and slice 7 dropped the "turned away from the camera" test. |
  - **Next code steps** (a slice 7b, before or alongside trial 2):
    1. Outline each base-edge face by the **ridge lines** (3D ridge points projected into the photo), not by nearest-edge regions.
    2. Drop `surface` faces whose outline mostly overlaps an existing face.
    3. Bring back the visibility test with a tolerance (e.g. allow 15° past edge-on), so hidden faces are dropped without losing the pyramid's bottom.
    4. Faces that don't meet the wall (front faces, like the pentagon's centre): the plane through the 3D ridge lines that bound them.
    5. Hold-covered faces: fill the outline across the hold mask.

**Human:** Reviewed: no · Notes:

### 2026-11-27 · Slice 4: Replay tool, baseline, sign check

**Status:** Complete

**What changed**
- `backend/accuracy_checks/eval_volume_scan.py` (new, dev-only): replays saved scans through `scan_volume`.
  - Prints a per-photo table (matches, inliers, baseline, sharpness, used, reason), the AC 6 line-up verdict, and each measured face paired with an app face (`pair_faces`: by position, using `truth.json`'s face polygons), with error, sign and outline IoU. It ends with an AC 6 / AC 7 summary.
  - Options: `--as-sent` (the app's 20 cm spacing), `--focal-35mm`, `--json`, `--out` (overlays; default `<temp>/eval_volume_scan`).
  - YOLO detections are cached in `<scan>/replay_detections.json`, inside the gitignored scans folder.
- `backend/field_captures_volumes/scan_trial_2026-11-27/truth.json` (new): the measured faces, with approximate face outlines drawn from the photos. The pyramid's apex is at the bolt; the wedge's ridge was read from a brightened crop. Bolt spacing is 25.
- `backend/wall_analysis/volume_scan.py`:
  - `ScanError(message, diagnostics=None)`. The line-up failure now carries the per-photo list.
  - Diagnostics gain `sharpness` and a `reason` (too few wall matches / inliers, baseline too short / long).
  - `_match` uses brute force instead of FLANN (see Decisions). Only the photo's wall features are matched.
  - `_polygon_mask` rejects outlines under `MIN_POLYGON_AREA_PX` (100 px²). The Tester found a collinear polygon gave a 200 with no faces.
- `backend/api/main.py`: a line-up failure's diagnostics are saved in `scan.json` as `frame_diagnostics`.
- Tests (Tester subagent): a "slice 4" section in `backend/tests/test_volume_scan.py`, and the new `backend/tests/test_eval_volume_scan.py` (65 tests for `pair_faces`, `lineup_needed` and `truth.json`).
- `spec.md`: the slice-4 contracts.

**Results**
- Tests: `uv run python -m pytest` → 888 passed, 1 skipped, 2 xfailed. The new files alone: 122 passed, 1 skipped (fast); 14 passed, 1 skipped (slow).
- **Trial-1 faces were noise.** With the old FLANN matcher, the same scan gave different results depending on the C library's `rand()` state. Seeding it 0–5 gave the pyramid's right face as −6.7°, +7.0°, +6.4°, +5.0°, +5.5° (actual +7°). The wedge lined up 1 or 2 photos depending on the seed. The two photos that lined up in each successful scan were about 1 cm apart, so only one real extra viewpoint.
- **Sign check:** the synthetic overhanging scenes (`s_wedge_over35`, `s_box_over20`) pass AC 1 (all faces within 6°, so the signs are right). On real data, with deterministic matching, the "flips" don't hold up: the wedge's +67° face lies mostly on the bottom face (+53°), so the screenshot's top/bottom reading was a guess. **No sign bug found;** the line-up is the cause.
- Baseline (deterministic, 25 cm, `uv run python -m accuracy_checks.eval_volume_scan`):
  - **AC 6: 0/7 scans** (0/7, 1/8, 2/8, 1/9, 1/9, 1/9, 0/9).
  - **AC 7: 2/4 signs right.** Pyramid: left −48° → −39.6°; bottom +30° → +7.2°; right not found. Wedge: scan failed.
  - `--as-sent` (20 cm) gives the same line-up.
- Accuracy checks: not needed. Scale, angle, bolts and detection weren't changed, and `/detect` doesn't use `volume_scan`.

**Decisions** (recorded in spec: yes, the contracts)
- **Brute-force matching, not FLANN:** deterministic, so the replay can compare slices. It's fast enough because only the photo's wall features (a few thousand) are matched: 3–5 s per scan.

**Research for slices 5–7** (prototypes in the session scratchpad, not repo code):
- **Line-up (slice 5).** Prototype:
  1. Link each burst photo to a posed neighbour (homography on all features, up to 3 planes tried).
  2. Warp it into the photo's view.
  3. Re-match the photo's wall features with a position gate (80 px, then 20 px), jointly with the neighbour's wall features mapped into photo coordinates.
  4. Weak direct matches (≥ 12 inliers) are accepted as anchors only if the rectified re-match confirms them.

  Line-up per scan: 7/7, 8/8, **5/8**, 9/9, 9/9, 9/9, 7/9. That's 6 of 7 scans passing AC 6, with walks up to about 3 m.
- **Focal length (slice 6).** From the bolt grid seen at an angle in the lined-up photos, the focal length comes out at about 2700–2900 px. The 26 mm fallback gives 2542 px; 26 mm on a full-width 4:3 sensor gives 2884 px. With 2884 px, the wedge gave +52.5° (actual +53°) and the wall 29.0° (actual 30°, was 26.9°).
- **Faces (slice 7).** The sweep's depth maps show the faces have **no matchable texture** (smooth plastic): only edges and ridges match. Dense plane fitting can't work on real volumes; the synthetic scenes passed because their faces are speckled. Prototype instead: for each edge of the base outline (on the wall, so known in 3D), the face is the *supporting plane* through that edge. Its tilt is the 95th percentile of the angle up to the confident raised 3D points (the ridges). **All 4 counted faces get the right sign** (errors 5.7°, 6.3°, 29.7°, 10.2°, 19.0°).

**Questions for the human**
- None new. The go thresholds (AC 7) are still open.

**Known issues / context for the next session**
- `synth.py` seeds its render noise with Python's `hash()`, which changes per process. That makes `test_synthetic_depth[s_wedge_over35]` skip sometimes (depth null). Fix in slice 5, when `synth.py` gets arc / height sweeps.
- The 3rd image-3 scan is still unaccounted for.

**Human:** Reviewed: no (working through slices 4–7 on the human's go-ahead) · Notes:

### 2026-11-27 · Slice 3: Gym trial 1 and write-up

**Status:** Complete. Trial 1 is a no-go (the human's decision); #38 carries on with slices 4–8.

**What changed**
- `backend/field_captures_volumes/scan_trial_2026-11-27/`:
  - New. The human's screenshots (PNG converted to JPG), two camera photos with GPS EXIF removed, and the gym notes, verbatim.
  - `README.md`: the per-face results table, the scan-to-photo mapping, and app face numbers.
  - Moved here from the untracked `backend/volume_scan_test/`, which was then deleted.
- `backend/field_captures_scans/2026-11-27_*` (7 scans): copied from the laptop by the human. Gitignored, and kept out of git by the human's decision.
- `spec.md`:
  - Goal: the no-go note.
  - Inputs: any movement.
  - AC 5 superseded; new AC 6 (line-up, real and synthetic) and AC 7 (face signs on trial 1).
  - Trial-1 reference data.
  - Slices 3–8.
  - Decisions dated 2026-11-27; the SIFT-not-ASIFT decision revisited.
- `handover.md`: Status for slices 3–8, trial-1 findings, notes for #36, #37 and #55, a checklist for trial 2, and the docs to update at the end.
- `milestone.md`: #38 ▶; "Needs from you" item 3; #55 row; the "why this order" line for #37/#38.
- GitHub: issue #55 opened (the whole-wall switch). At the human's one-off request, the worktree `.claude/worktrees/fix-55-whole-wall-switch` was made on the new branch `fix/55-whole-wall-switch` (from `origin/main`, upstream unset), and an agent is fixing #55 there.

**Results**
- Tests: `uv run python -m pytest` → 799 passed, 1 skipped, 2 xfailed (5 min 38 s). No code changed.
- Against the done-when: the results table is logged. Trial 1: 4 of 5 measured faces found; 3 of those 4 had the wrong sign; at most 2 burst photos lined up per scan; 5 of 7 scans failed at line-up.

**Reviewer** (14 concerns; fixed with the human's standing go-ahead for this issue):
1. GPS EXIF in the two camera photos, in a public repo → removed in place (byte-level, no re-encode; focal EXIF kept).
2. Image 1's right face: the note's order was reversed silently → footnote added; the human confirmed +7°; the sign mismatch is now counted in the spec.
3. Image 5 was detected (the scan has its outline) → the #37 note is limited to image 4 and one image-3 try.
4. AC 6 wasn't measurable → it's now 75% of each scan's photos, a pose check, and synthetic arc / height / step sweeps with known poses.
5. AC 7 conflicted with AC 5 and had no dead-band → AC 5 superseded; 10° dead-band; missed faces count as wrong; checked at every slice.
6. Truth wasn't machine-readable → `truth.json` is part of slice 4; the README now has app face numbers.
7. The line-up and blur claims went beyond the data → reworded (only 2 scans have diagnostics; blur doesn't explain the rejections).
8. The third image-3 try isn't saved → footnote; question for the human below.
9. Stale spec text (Inputs, SIFT decision) → updated.
10. 12% → 13%.
11. Image 0 (103720) description → corrected (panel join, whole-wall distance).
12. The bolt spacing was wrong again → notes for #36 and the trial-2 checklist.
13. Milestone wording → #55 row and the "why this order" line updated.
14. The measurement convention → recorded as confirmed by the human.

**Decisions** (recorded in spec: yes): trial-1 no-go, keep working in #38; depth from any movement; scans stay out of git.

**Questions for the human**
- The "go" thresholds for face angles (AC 7 question).
- Image 3: is a third scan folder on the laptop? If not, a save failed silently (an AC 2 bug).

**Known issues / context for the next session**
- Slice 4 starts from `volume_scan.scan_volume`. Matching is photo-to-frame only (`volume_scan.py` lines 277–295). The `ScanError` at line 296 drops `diagnostics`.

**Human:** Reviewed: no (working through slices 4–7 on the human's go-ahead) · Notes:

### 2026-11-25 · Slices 1–2 (before this doc existed)

The slices 1–2 entry is in `docs/features_deprecated/wall_size_hold_distance_handover.md` under "Volume scan test feature: slices 1–2". Read it before the trial write-up.
