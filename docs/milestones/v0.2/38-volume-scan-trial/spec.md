# Volume scan (test feature, #38, branch `feat/38-volume-scan-trial`)

## Goal
Show the angle of every visible face of a climbing volume, in degrees, in the app. The user takes the normal photo, taps a volume, then holds a button while taking one slow step sideways; the app takes a burst of photos during the step. From the photo plus the burst, the server measures each face's angle and the volume's depth, and the app draws each face's outline with its angle on the photo.

This is a **test feature for gym trials** (human, 2026-11-25). It is not part of the normal flow and does not reach the coaching AI yet. It implements "idea 2" from `docs/features_deprecated/wall_size_hold_distance_handover.md` slice 11: many views from one short sweep, instead of three separate photos (too much to ask) or ARKit/ARCore (not possible in Expo Go). The degree readout is wanted for display even where coaching doesn't need it; see the standing instruction never to remove the angle display.

**After gym trial 1 (2026-11-27): no-go.** At most 2 burst photos lined up in any scan, and 5 of 7 scans failed. Of the 4 faces found, 3 had the wrong sign (one only just: +7° actual, −5° app), and 1 face was missed. The human's decision is to keep working on this feature in this issue until a later trial says go; #50 (face angles in the coaching prompt) stays blocked until then. Users won't step predictably, so the scan must get depth from **any** sideways movement: a big arc, a turn of the phone, a change of height. Trial 1's results are in `backend/field_captures_volumes/scan_trial_2026-11-27/README.md`.

**Redesign (human, 2026-12-07): the climber taps each face.** Automatic face finding stopped after three weeks (best: about 2/12 right). The climber now taps once per face after the scan; each tap grows into the face's outline, and the burst scan measures its angle. Faces are reported in **bands**, not exact degrees: steep slab (< −45°), slab (−45..−15°), vertical (−15..+15°), overhang (+15..+45°), roof (> +45°). The aim is what coaching needs: can you stand on the face, only smear, or is it an underside. No Claude API call for faces (human: keep API use to what's necessary). Slices 9–11 below; see "Redesign: tap each face" in Decisions.

## Inputs
- `photo`: the full-resolution photo already taken (the anchor), and the phone's `gravity` reading at its shutter.
- `frames`: 3–12 photos from the burst, the same camera and picture size as the photo, taken while the phone moves and keeps the volume roughly in frame. The movement can be any amount and shape (decision 2026-11-27). Trial 1 recorded steps of 10–40 cm, walking arcs that ended 45°+ to the side, the phone turned to keep the volume centred, and the phone lowered after the photo.
- `volume_polygon`: the tapped VOLUME detection's outline (normalised x, y on the photo).
- `bolt_spacing_cm`: the user's setting (the depth is in cm).

## Outputs
`POST /dev/volume-scan` returns `200`:
```
{
  scan_id: str,                       // folder name under backend/field_captures_scans/
  faces: [{
    steepness_deg: float,             // degrees from vertical, + overhang / - slab (angle.py's convention)
    facing: "out" | "left" | "right" | "undefined",
    facing_deg: float | null,         // turn about gravity from the wall's own facing, + = climber's right
    outline: [{x, y}],                // normalised, on the photo
    n_points: int,                    // 3D points supporting the face
    method: "base_edge" | "surface",  // slice 7: how the face was found
    base?: [{x, y}, {x, y}]           // base_edge faces only: the outline edge it rises from (normalised)
  }],
  depth_cm: float | null,             // furthest point off the wall; null when the photo's bolt-grid
                                      // fit is uneven (axes > 8% apart), since the angles hold but cm don't
  wall_angle_deg: float,              // the wall beside the volume, from the bolt grid + gravity
  frames_used: int, frames_sent: int,
  points: int,                        // 3D points the sweep found on the volume
  wall_features: int,                 // slice 5: the photo's features on the plain wall around the volume
  focal_px: int,                      // slice 6: the photo's focal length used, px
  focal_check_px: int | null,         // slice 6: the bolt grid's cross-check of it (see Contracts)
  photo_axis_ratio: float,            // the photo's bolt-grid fit: axis length ratio (1.0 = even)
  wall_plane_moved_deg: float | null, // slice 7d: how far the joint fit tilted the wall plane from the
                                      // bolt grid's; null when there was no joint fit
  wall_plane_disagrees: bool | null,  // slice 7d: wall_plane_moved_deg > WALL_PLANE_DISAGREE_DEG (8°):
                                      // the bolt grid and the burst photos disagree about the wall;
                                      // null when there was no joint fit (unchecked, not agreed)
  seconds: float
}
```
`422` with a plain message when the scan can't run: no bolt grid at the volume, fewer than 2 frames posed, unreadable images, or a bad polygon. Every request (inputs and result) is saved under `backend/field_captures_scans/<scan_id>/`, with a `volume.json` truth template to fill by hand.

App: in PhotoPreview, once a VOLUME is among the selected detections, a "Scan volume faces (test)" button opens the scan camera. After the scan, each face's outline is drawn on the photo in its own colour, labelled with the angle (e.g. "+23°") and which way it faces, with the depth below. Errors are shown as text.

### Contracts (for the Tester)
- `volume_scan.scan_volume(photo, frames, volume_polygon, detections, gravity_reading=None, focal_35mm=None, bolt_spacing_cm=25.0) -> dict`. `photo` and `frames` are upright PIL images. It returns the response fields above except `scan_id`, plus `frame_diagnostics`. It raises `volume_scan.ScanError` (a `ValueError`) with a user-readable message when the scan can't run. Fewer than `volume_scan.MIN_FRAMES` (2) frames always raises; more than `MAX_FRAMES` (12) are thinned evenly.
  - *Added in slice 4:*
    - Each `frame_diagnostics` entry has `frame` (index in the frames as scanned), `wall_matches`, `sharpness` (a float, higher = sharper), `used` (bool) and, when `used` is false, a `reason` string. `wall_inliers` and `baseline_cm` are there when a wall homography was found.
    - `ScanError` has a `diagnostics` attribute: that same list when the scan failed while lining frames up, else `None`.
    - The same inputs give the same result on every call: no run-to-run randomness.
  - *Changed in slice 5 (chained line-up):*
    - `wall_matches` is the number of direct matches between the photo's wall features and that burst photo.
    - `wall_inliers` is the support of the frame's final, refined homography. It can now be **larger** than `wall_matches`, because it also counts matches made after warping the frame into the photo's view, and matches with posed neighbouring burst photos.
    - New fields on lined-up frames:
      - `photo_inliers` (the inliers that come straight from the photo)
      - `wall_ncc` (agreement of the wall, −1..1)
      - `wall_ncc_peak` (how much `wall_ncc` beats the same pose nudged a few px)
      - `linked_from` (None for a frame lined up directly with the photo, else the index of the burst photo it was chained from)
      - `turn_deg` (how far the camera turned from the photo's, degrees, ≥ 0)
    - Every entry also has `source_frame`, its index in the burst as sent (they differ from `frame` only when more than `MAX_FRAMES` were thinned).
    - `reason` can also be "bad pose" (a non-finite pose) or "pose check: …".
    - A frame counts as lined up ("used", spec AC 6) only after the pose check:
      - `wall_inliers` ≥ `MIN_WALL_INLIERS`
      - `photo_inliers` ≥ `MIN_PHOTO_INLIERS`
      - `wall_ncc` ≥ `MIN_WALL_NCC`
      - `wall_ncc_peak` ≥ `MIN_NCC_PEAK`
      - a finite baseline within `MIN_BASELINE_CM`..`MAX_BASELINE_CM` (now 500)
    - The result also has `wall_features`: how many of the photo's features are on the plain wall around the volume, i.e. what the line-up had to work with.
- Synthetic sweeps (slice 5): `synth.sweep_case(scene, n_frames, span_cm, path="step"|"arc"|"height", arc_deg=45, drop_cm=40)`.
  - `arc` walks round the volume at the photo's distance, ending `arc_deg` to the right, the phone turned to keep the volume centred.
  - `height` is the sideways step while lowering the phone by `drop_cm`.
  - The case also returns `frame_baseline_cm` and `frame_turn_deg`, the true camera move of each burst photo from the photo's camera. AC 6's synthetic check compares them with `baseline_cm` and `turn_deg`.
- `POST /dev/volume-scan` on a `ScanError` that carries diagnostics saves them as `frame_diagnostics` in `scan.json` (slice 4). The response is unchanged.
- `accuracy_checks/eval_volume_scan.py` (dev-only replay, slice 4):
  - `pair_faces(truth_faces, app_faces, aspect)` pairs measured faces (with `polygon`, normalised `[x, y]` lists) with app faces (with `outline`) by position. `aspect` is the photo's height / width.
    - It returns one row per measured face, with `app` None when no app face lies mostly on it.
    - *Slice 5:* "mostly" means more than 50% of the app face's outline lies inside the measured face's polygon.
    - *Slice 7:* an app face with a `base` (a base-edge face) is paired instead by a probe point `BASE_PROBE_PX` (10) raster px inside the middle of its base edge, towards its outline's centre: it pairs with the measured face whose polygon holds that point. Its `share` is therefore exactly 1.0 or 0.0. Faces without `base` use the outline share above.
    - Pairs are one-to-one, taken in order of that share, highest first.
    - Rows of paired faces carry `share`.
  - On a failed scan, `scan.json`'s `frame_diagnostics` is at the top level. On a successful one it is in `result.frame_diagnostics`.
  - `lineup_needed(n)` = ceil(0.75 n).
- `POST /dev/volume-scan` (multipart):
  - **Fields:** `photo` (file), `frames` (one or more files), `volume_polygon` (a JSON list of `{x, y}`), optional `gravity` (as for `/detect`) and optional `bolt_spacing_cm` (10–50, default 20).
  - **Saving:** each request is saved in a new folder under `main.SCANS_DIR`, with `photo.jpg`, `frame_NN.jpg`, `scan.json` (inputs, plus `result` or `error`) and a `volume.json` template.
  - **Errors:** a bad polygon, a bad spacing, more than 20 frames, an unreadable image, a `ScanError` or any other failure gives a `422` `{detail, scan_id}`, never a 500.
  - YOLO runs on the photo (`detection.run_detection`); its failure doesn't stop the scan.
- Synthetic test cases: `backend/experiments/two_photo/synth.py`, `sweep_case(scene, n_frames, span_cm)`, with scenes from `synth.scenes()`. It returns `photo`, `frames`, `gravity`, `volume_polygon`, `detections`, `truth_faces` (`angle_deg`, `facing`, visible from the photo) and `depth_cm`. Rendering takes about 15 s per image, so tests using it are `slow`.
- *Changed in slices 6–7, and slice 7b (review fixes):*
  - **Focal length** (slice 6): `volume_scan._focal_px(size, focal_35mm) -> float`, `size` = (width, height) px.
    - With an EXIF `focal_35mm`, it equals `angle.focal_px(size, focal_35mm)`.
    - With none (`None` or 0), it is 26 mm spread over a full 4:3 sensor's long side: `26 / (0.8 × 43.27) × max(width, height)`. That is 2884 px for 1776×3840 (either way round), and the same as `angle.focal_px(size, None)` for a 4:3 photo.
    - The result's `focal_px` is the photo's value, rounded.
  - **`focal_check_px`** (slice 6): from each used burst photo turned at least `FOCAL_CHECK_MIN_TURN_DEG` (15°), the focal length at which the bolt grid's two axes come out equal; the result is their median, rounded. `null` when fewer than 2 photos give one.
  - **Faces** (slice 7): `method` "base_edge" for a face found as the plane through an outline edge that lies on the wall, else "surface" (the dense plane fit). Every base_edge face has `base`, two normalised points that lie on the volume's outline. A surface face has no `base`. No surface face has a normal within `DUPLICATE_FACE_DEG` (8°) of another face's (slice 7d: base_edge faces against each other are left to 7c item 2). At most `MAX_FACES` (10) faces **in total** (slice 7b: base_edge faces count too).
  - **`frame_diagnostics`** (slice 7b):
    - `linked_from` is a `frame` index (not `source_frame`).
    - An unused frame's entry describes **one** attempt to line it up, never fields from two. That is the attempt whose pose served as a chain link, if any (then `served_as_link: true`, and its `linked_from` says where that link came from), else the attempt that got furthest through the pose check (wall inliers → photo inliers → wall NCC).
    - *Slice 7d:* `served_as_link: true` exactly when the frame is unused and another entry's `linked_from` is this frame's `frame`.
    - *Slice 7c-1:* `relined: true` on a frame that was lined up again without the matches an untrusted frame had lent it (one the guard rejected, or one dropped when lined up again). Its entry describes that new attempt (used, or unused with that attempt's `reason`), except `linked_from` and `served_as_link`, which describe the original line-up (human, 2026-11-30). A frame still borrowing from an untrusted frame after `RELINE_ROUNDS` is unused with reason "pose check: lined up through a frame that was rejected" (`TAINTED_REASON`).
    - *Changed in slice 7c-1b* (human, 2026-12-01):
      - **Untrusted frames:**
        - frames the guard rejected
        - frames dropped when lined up again
        - a lined-up frame whose 8-DoF pose isn't finite (reason "bad pose")
        - a frame more than `MAX_BASELINE_CM` from the photo ("baseline too long", `BASELINE_LONG_REASON`)
        - frames given `TAINTED_REASON`
      - **Lining up again spreads down the chain:**
        - A frame is lined up again if it borrowed from an untrusted frame, or from a frame that is itself being lined up again, whether that lender ends up kept or dropped.
        - Lenders go first, so a frame lined up again can lend to its own borrowers.
        - A frame lined up again borrows only from frames that are trusted, have a pose, and aren't still waiting to be lined up again.
      - **Its entry:** a `relined: true` entry is used, or unused with the `reason` of the new attempt or of a later check (the guard, the baseline, `TAINTED_REASON`).
      - **After `RELINE_ROUNDS`:**
        - Frames still borrowing from an untrusted frame get `TAINTED_REASON`, and so do their own borrowers.
        - The joint fit is rerun without them, repeated until no new frame is tainted, so they don't shape the final wall plane or poses.
        - In those reruns, the frames rejected so far also stay out with their reasons, and aren't offered back. Otherwise a lender could be taken back while its borrowers stay tainted through it, with a reason that's no longer true (7c-1b review).
      - **The guard** (`_joint_pose(Kp, R, t, Kfs, f8, corrs, held=None)`):
        - Gross frames are dropped before frames that only lost inliers. Gross means a misfit, or a shared-plane pose more than `MAX_BASELINE_CM` from the photo (reason `BASELINE_LONG_REASON`).
        - Within the gross frames, the one furthest past its limit goes first: the larger of turn difference / `JOINT_MAX_TURN_DIFF_DEG` and centre difference / its limit, or baseline / `MAX_BASELINE_CM`.
        - Within the few-inlier frames, the one that lost the largest fraction of its correspondences goes first.
        - `held` {k: reason} holds rejections carried in from an earlier fit. Those frames start outside the fit.
        - A pose that isn't finite counts as a misfit (`PLANE_MISFIT_REASON`), not as too long.
        - `_joint_pose` also returns `baseline_cm` {k: shared-plane baseline} for frames it rejected as too long. A guard-rejected frame's entry shows that baseline, so "baseline too long" never shows a `baseline_cm` under `MAX_BASELINE_CM`; other rejected frames show their 8-DoF baseline as before.
      - **Offer-back:**
        - Every frame the guard dropped (this call's, last dropped first), then every held frame, is offered back. A held frame with fewer than `MIN_WALL_INLIERS` correspondences can't be fitted, so it isn't offered back and keeps its held reason. It's kept if the refit with it passes the guard for every frame.
        - A frame offered back and not taken gets the reason its own offer-back check gave it. If it passed but another frame then failed, the reason is "pose check: taking it back made another frame fail the shared wall plane" (`OFFER_BACK_REASON`).
      - **No fit:**
        - When the guard still fails with `MIN_FRAMES` left, or the fit isn't finite, there's no joint fit. Frames dropped by this call's guard passes for too few inliers (`FEW_PLANE_INLIERS_REASON`) are then *not* rejected: a gross frame may have cost them their inliers, and the fit that judged them was abandoned. Frames dropped as gross (`PLANE_MISFIT_REASON`, `BASELINE_LONG_REASON`) stay rejected with that reason (human, 2026-12-01, after the 7c-1b review: a gross frame's own 8-DoF pose is the kind that slides into a wrong pose, so it mustn't shape the sweep). This replaces the 7d rule "a frame the guard rejected stays rejected when no fit comes out" for the few-inlier drops only.
        - Still rejected: frames with too few line-up inliers to fit (`FEW_PLANE_INLIERS_REASON`, decided before any fit) and held frames, with the reason they were held with.
        - Every other frame keeps its own 8-DoF pose. One whose 8-DoF baseline is over `MAX_BASELINE_CM` is "baseline too long", and untrusted. `scan_volume` applies this, not `_joint_pose`.
    - *Changed in slice 7c-2* (2026-12-01): in the height sweep, a height counts for a pixel only where at least half of the frames that see the pixel at any height see it. Frames count where the warped window is inside the frame and has texture (`MIN_STD`). Where fewer do, the frames that would contradict the height are out of view, and the best of a few single-frame scores can win by chance. Before this, 86–89 cm points on the 30 cm synthetic wedge (arc path), each seen by 2 of 6 frames, took over its left face's tilt. Faces, outlines and the response shape are otherwise unchanged.
      - *Fixed after the 7c-2 review* (human, 2026-12-04): "the frames that see the pixel at any height" counts distinct frames. The first version counted the most frames at any one height, which lets the bad case back in when frames see a pixel over height bands that don't overlap.
      - **Limits of the sweep rule:**
        - It only has an effect where at least 3 frames see the pixel. With 2 (`MIN_FRAMES`), or where only one frame reaches a pixel near the crop's edge, a height seen by one frame still counts, as before.
        - Excluding heights also changes the uniqueness test (`MIN_GAP`), so a pixel that used to be ambiguous can now pass. The point set changes, not just the heights.
      - **Flat region (item 7):** when fewer than `MIN_RAISED_FRAC` (10%) of the volume's confident points are at least `MIN_RAISED_CM` off the wall, the volume is flat. The scan then returns a normal result with `faces: []` and `depth_cm: null`, not a 422. On synthetic flat walls 0.4–1.8% of points are raised; on trial 1's volumes, 59–94%. It's judged on the whole volume rather than per face, because a real face can have very few support points (trial 1's pyramid right face: 8).
        - **Low volumes:** a synthetic wedge squashed to 5 cm still has 78% of its points raised (8 cm: 89%; 15 cm: 98%), and its faces are found.
        - **Not yet checked on a real flat patch** (chalk, holds and seams could raise more noise than synthetic walls). Capture one at trial 2.
        - **The app's message is unchanged** (human, 2026-12-04): a flat result shows the usual "No faces measured" text. The scan only runs on a detected VOLUME, so a flat result means a misdetection, which is a detection problem (#37), not the scan's.
    - `wall_matches` is not per attempt: always the frame's direct matches with the photo.
  - **Line-up failure message** (slice 7b): doesn't tell the user to step sideways slowly (decision "depth from any sideways movement"). It asks them to keep the volume and the wall around it in frame while they move.
  - **Robustness** (slice 7b): a near-singular homography for one burst photo never stops the scan; a result that can't be sent as JSON (e.g. a NaN) gives the endpoint's `422`, never a 500, and the scan is still saved.
  - **Replay** (slice 7b): `run_one(folder, truth, args, out_dir)` never raises. A scan whose `scan.json`, photo or frames can't be read, or whose truth polygon is malformed, gives an entry with `error` set, and the other scans still run.

### Slice 9: faces from taps (removed 2026-12-07)
Built and tested, then removed: it failed AC 9 on the local photos (see the handover, 2026-12-07 slice 9 entry). The contract was: `scan_volume(..., taps)` with one tap per face; each tap picked one of the automatic faces' planes; outlines from the planes; `band()`; `tap_results` per tap. Recover it from git history if wanted.

### Slice 12: face planes from outlines (contract for the Tester)
`wall_analysis/face_planes.py`, plain NumPy, no new dependency.

`solve_faces(cameras, outlines) -> dict`
- **`cameras`**: a list of dicts `{"K": 3×3, "R": 3×3, "t": (3,)}`, one per image. A point `X` in the **wall frame** (cm; the wall is the plane z = 0, x and y lie in it) appears at pixel `K (R X + t)` (homogeneous; pixel x right, y down). `cameras[0]` is the photo, the rest are burst photos. Every camera is on the same side of the wall as the volume, which may be either side (z > 0 or z < 0).
- **`outlines`**: `{face_name: [entry per camera]}`, each list as long as `cameras`. An entry is `None` (not outlined in that image) or `{"corners": (N, 2) px, "guessed": (N,) bool}`: the face's true corners in order round it (either direction), drawn through any holds; `guessed` marks a corner hidden or out of the picture; a guessed corner still carries its best-guess pixel position, which may lie outside the image. The order and the starting corner may differ between images: corners are not matched by index.
- **Raises `ValueError`** if `outlines` and `cameras` differ in length for a face, a face has no photo outline with at least 3 corners, the photo outline has no area (collinear or repeated corners), or no photo edge reaches the wall in front of the photo's camera (an edge reaches it when both its corners' rays do). A burst entry with fewer than 3 corners is ignored (not counted in `views`).
- **Returns** `{face_name: result}`, each result:
  - `normal`: unit 3-vector in the wall frame, pointing out of the volume (towards the photo's camera), or `None` when the face can't be measured (seen in the photo only);
  - `corners_cm`: (N, 3), the photo's corners on the solved plane (wall frame), or `None` with `normal`;
  - `method`: `"hinge"` (the face turns about one of its edges lying on the wall; that edge's corners have z = 0) or `"free"` (any plane), or `None`;
  - `hinge_edge`: the photo-corner indices `[i, j]` of the edge on the wall, or `None`;
  - `residual_px`: RMS distance, burst photos only, between each outline and the solved face projected into that image;
  - `views`: how many burst photos had an outline of this face;
  - `uncertainty_deg` (`None` with `normal`): about two standard errors of the normal's direction, from the fit's curvature and the outline noise (burst outlines and the photo's corners), capped at 90°. Calibrated 2026-12-08: the true error is within it on 94.8% of synthetic hinge faces and 85% of free faces (612 faces, 3 seeds; free faces from the curvature of the mean squared residual, which stays defined on a perfect fit);
  - `low_confidence`: bool, and `reason`: a short string when it's true (else `None`).
- **Low confidence** when any of: seen in the photo only; a guessed corner in the photo or a burst outline that is used; the face seen almost edge-on from the photo (more than 75° between its normal and the view ray); `uncertainty_deg` over 10°; `residual_px` over 6 px; a free plane sitting at the edge of the valid planes (a corner just behind the wall or a camera).
  - *Changed 2026-12-08 after the slice 12 review (agent's call):* the uncertainty flag 5° → 10° (the go threshold; at 5° a fifth of synthetic faces were flagged with a median error of 1.2°; at 10°, 6% are, and every unflagged face is within 5.7°); the residual flag 4 → 6 px (3 px corner noise alone gives up to ~5 px on faces seen at a grazing angle); the uncertainty definition (it was "fits within 1 px more", which didn't follow the noise).
- **Hinge or free:** the hinge on the best-fitting edge is chosen unless a free plane fits clearly better (more than 1.5 px RMS); an edge counts as on the wall only through this fit, not from the volume outline.
- Deterministic: the same inputs give the same result.
- The angle the climber sees comes later (slice 14) from `volume.describe_face(R0 @ normal, R0 @ wall_normal, gravity)`; tests compare normals.

**Synthetic tests** (no rendering, a few ms each): faces and the wall from `experiments/two_photo/synth.py`'s `_setup` (`fakewall.solid`, `wall_frame`, `fakewall.wall_point(..., 0)` for a point on the wall), cameras from `burst_positions` and `look_at`, K with focal 2884 px on 1776×3840 images; each face's 3D corners projected into every camera that sees its front, with Gaussian pixel noise. Faces visible from the photo.

## Acceptance criteria
1. On synthetic sweeps (`backend/experiments/two_photo/synth.py`), faces visible from the photo are found and measured within 3° (median) and 6° (each), and the depth is within 5 cm. *Slice 7b (human, 2026-11-27):* this holds on the `arc` and `height` paths as well as the straight `step`.
2. The endpoint saves every scan's inputs and result, and returns the documented shape or a 422 with a message. It never crashes into a 500 on bad input.
3. The app shows each face's outline and angle on the photo, and the button only appears with a volume selected. `npx tsc --noEmit` is clean, and lint has no new problems.
4. The normal flow (`/detect`, `/analysis`, PhotoPreview selection and submission) is unchanged.
5. ~~Real-world accuracy is not an acceptance criterion.~~ Superseded after trial 1 by criteria 6–7, which are measured on the saved trial-1 scans. Real-world "go" is still decided by a gym trial (slice 8).

Added after trial 1, measured by replaying the saved trial-1 scans on a PC (`accuracy_checks/eval_volume_scan.py`, slice 4), from slice 4 onwards:

6. **Line-up.**
   - **Real scans:** in each of the 7 trial-1 scans, at least 75% of the burst photos line up: 6 of 7, 6 of 8, 7 of 9 (agreed 2026-11-27 as "6 of 8"). The volume is in view in all 7.
   - **What "line up" means:** `frame_diagnostics[].used` is true, *and* the pose passes a check. With that pose, the plain wall around the volume, warped from the photo into the burst photo, must agree with it.
   - **Synthetic sweeps** with known poses, for the movements trial 1 recorded:
     - an arc with the phone turned to keep the volume centred, ending 45° to the side
     - a change of height
     - a straight step

     Every burst photo lines up, within 2 cm and 1° of its true pose (thresholds proposed by the agent, 2026-11-27). *Slice 7d (human, 2026-11-28):* the baseline tolerance is 2 cm or 2% of the true baseline, whichever is larger; a photo rejected with a `reason` is acceptable, as long as the sweep lines up at least `lineup_needed(n)` of its photos. In practice the check compares `baseline_cm` and `turn_deg` with the case's `frame_baseline_cm` and `frame_turn_deg`.
7. **Face signs on trial 1:** each measured face whose actual angle is at least 10° from vertical is found and gets the right sign (up-facing −, down-facing +). There are 4 such faces: image 1 left (−48°) and bottom (+30°), image 2 top (−40°) and bottom (+53°). A missed face counts as wrong. Faces within 10° of vertical don't count for the sign, but their error is still reported. The replay reports this at every slice from 4 on; it must hold by the end of slice 7. *Note (slice 7b):* the 4/4 is in-sample. The base-edge thresholds were tuned on these same faces, and the trial scans are gitignored, so CI can't guard it. Trial 2's faces are the real test.
   - **Go thresholds for trial 2** (agreed by the human, 2026-12-04): the sign is right on ≥ 90% of faces and the median error is ≤ 10°.
8. Criteria 1–4 still hold.

~~Added in slice 9: two tap criteria, taps on synthetic sweeps and taps on the local photos (numbered "AC 8" and "AC 9" in slice 9's notes, clashing with criterion 8 above).~~ Removed with the slice 9 code, 2026-12-07. Final results: synthetic 29/30 tests; local photos failed (sign 7/13, band 3/14). Number 9 is left unused.

Added 2026-12-08 with the face-model plan (`face-model-and-angles-plan.md`):

10. **Slice 12, synthetic:** on every `synth.scenes()` volume with the camera within 2 m, a burst moving at least 20 cm sideways (step, arc and height paths), faces whose shortest side is at least 20 cm, and 3 px of corner noise (σ): the median error between solved and true normals is ≤ 5° and every face is within 10°. Faces seen almost edge-on from the photo (over 75°) are held to the 10° bar separately and must come back `low_confidence` (agent, 2026-12-08, from the Tester's question). A face seen in the photo only, a face with a guessed corner, and a face almost edge-on to the photo come back `low_confidence`. The error with 0.5° and 1° of random rotation error per burst photo is reported, not pass/fail.
11. **Slice 13, the gate:** with the human's hand-marked outlines and the scans' own poses, the 4 trial-1 faces at least 10° from vertical (104222 left −48°, bottom +30°; 110448 top −40°, bottom +53°) all get the right sign and the median error over the 5 measured faces is ≤ 10°. The rotation error between burst photos is measured and reported.

## Reference data
- Synthetic: `backend/experiments/two_photo/synth.py` (scenes with exact face angles).
- Real: `backend/field_captures_volumes/` (5 volumes; photos A/B/edge, not sweeps), and the gym scans as they arrive in `backend/field_captures_scans/`.
- **Trial 1 (2026-11-27):** 7 scans in `backend/field_captures_scans/2026-11-27_*`. These are gitignored (80 MB) and exist only on the human's PC and laptop. Results, measured angles and the scan-to-photo mapping are in `backend/field_captures_volumes/scan_trial_2026-11-27/README.md`. The machine-readable truth for the replay is `truth.json` beside it (slice 4). Angles were measured with the iPhone level from vertical, in the app's sign convention (confirmed by the human 2026-11-27). Phone: iPhone 14, main camera, 26 mm equivalent. Its photos reach the server as 3840×1776 landscape with EXIF rotation, so 1776×3840 upright, with no focal length in the EXIF. All 7 were sent with bolt spacing 20 cm; the gym's is 25 cm, so depths are 20% short.

## Slices
| Slice | Scope | Done when |
|---|---|---|
| 1 | Backend `volume_scan.py` + `POST /dev/volume-scan` + saved scans; synthetic sweep helper; tests | AC 1, 2, 4 (backend) |
| 2 | App: burst camera, scan button, face overlay | AC 3, 4 (app) |
| 3 | Gym trial 1 and write-up | Results table logged (2026-11-27: no-go) |
| 4 | **Replay tool** `accuracy_checks/eval_volume_scan.py`: re-run the saved trial scans on a PC and print, for each burst photo, matches, inliers, sharpness and why it was rejected (failed scans too), plus each face's error against `truth.json`. Test the sign on a synthetic overhanging wall | Baseline numbers for all 7 scans recorded (AC 6, AC 7); sign bug confirmed or ruled out |
| 5 | **Chained line-up:** line each burst photo up with its neighbour, link the steps back to the photo, then re-match against the photo guided by that estimate; a pose check; drop photos that don't pass. Synthetic arc / height / step sweeps with known poses | AC 6 (real and synthetic); AC 1 still holds |
| 6 | **Focal length:** the real focal length of the app's 1776×3840 (upright) photos (from the bolt grid, or a one-off calibration), used when EXIF has none | Replay face errors go down, or the 26 mm guess is shown to be fine |
| 7 | **Face splitting** by 2D edges and shading, if outlines are still wrong after 5–6 | Replay outlines follow the real faces; AC 7 met (if slice 7 isn't needed, AC 7 is checked at the end of slice 6) |
| 7b | **Review fixes** from the slices 3–7 review (list below): the 4 decisions, spec contract updates, code fixes, the Tester's unit tests | Every item in the review-fix list is fixed or has a recorded decision; replay numbers unchanged or explained; AC 1 and AC 7 still hold |
| 7d | **Chained pose accuracy:** a burst photo lined up through a neighbour can pass the pose check while 3–16 cm and 1.5–5° off its true pose (the Tester's planar arc sweeps, slice 7b: `test_planar_sweep_used_frames_within_ac6_pose_tolerance[arc_thinned, arc_dropping, arc_mixed]`). Find why (chain drift, the check too weak for chained frames) and fix it, or reject such frames | Those 3 tests pass (AC 6: every used frame within max(2 cm, 2%) and 1°, as changed in 7d); AC 6 on the trial replays doesn't drop below 6/7; AC 1 and AC 7 still hold |
| 7c-1 | **Line-up follow-ups** (7c items 8–11, from the 7d review): 8. a frame that borrowed matches from a frame the guard later rejects is re-lined up without them, or rejected; 9. the guard rejects the worst frame, refits and repeats; 10. `_outside_sign` from the simplified polygon's winding; 11. Tester: the misfit test asserts `PLANE_MISFIT_REASON` only, a few-inliers test that reaches the after-fit check, a `_narrow` unit test, the face cap keeps the best-supported faces in outline order | Items 8–11 done, with tests; replay AC 6 ≥ 6/7, AC 7 4/4; AC 1 unchanged (the wedge/arc case still goes to 7c-2) |
| 7c-1b | **Line-up leftovers** (human, 2026-12-01): transitive re-line (a frame that borrowed from any frame lined up again is lined up again too, in line-up order); the second 7c-1 reviewer's (a)–(f); anything new from the 7c-1 human-requested review | Each item fixed with a test, (e) timed and recorded; replay AC 6 ≥ 6/7, AC 7 4/4, any change explained; AC 1 unchanged |
| 7c-2 | **Face outlines** (7c items ~~1, 2, 3~~, 6, 7): ~~1. outline each base-edge face by its 3D ridge lines; 2. drop dense-fit faces overlapping another face; 3. the visibility test back, with a tolerance~~ (moved to 7c-2b, human 2026-12-01: see the 7c-2 "Outcome" decision); 6. the wedge on the arc path (4.3° for 21.5°, `test_ac1_paths_faces_found_and_measured[s_wedge_over35-arc]`); 7. a flat region gives no faces | ~~The human's overlay notes addressed on the replays~~ (moved to 7c-2b); the wedge/arc test passes; a flat region gives no faces; AC 1 and AC 7 still hold |
| 7c-2b | **Ridge outlines** (human, 2026-12-01; 7c items 1, 2, 3 moved from 7c-2): find the volume's ridges as straight lines in the photo (from outline corners or meeting another ridge), lift them to 3D with the burst, and make each face the polygon between its base edge and its ridges, its plane through those lines. No climber tapping (human, 2026-12-01) | **Stopped 2026-12-07** (redesign: taps). Trials only, see the handover |
| 7c-3 | ~~**Harder faces** (7c items 4, 5): 4. faces that don't meet the wall, from their bounding ridges; 5. outlines filled across holds~~ | **Dropped 2026-12-07**: taps cover these faces |
| 7e | **Speed** (human, 2026-12-01): line up the burst photos in parallel, compute their features in parallel, an analytic Jacobian for the joint fit, and time the remaining stages one by one | **Deferred 2026-12-07** until slice 10 settles which stages stay. Results identical before and after; the wedge (110448) from ~20 s to ~8–10 s on the PC |
| 8 | ~~Gym trial 2~~ | Replaced by slice 11 (2026-12-07) |
| 9 | **Tap test on the PC** (redesign, 2026-12-07): simulate one tap at the centre of each measured face on the local photos; grow each tap into the face's outline, (a) from the scan's own 3D points (no new dependency, preferred) or (b) from MoGe-2 ViT-S normals (only if (a) fails); angle from the burst scan where a scan exists; review sheets for the human | **Failed 2026-12-07, code removed** (sign 7/13, band 3/14; better poses from COLMAP don't help). Was: the human judges ≥ 90% of outlines right; sign ≥ 90%; band ≥ 70% |
| 9b | **Claude judges standable faces** (human, 2026-12-07, after slice 9 failed): a test script on the PC only, `backend/experiments/volume_faces/standable_test.py`. Each volume crop with the human's numbered markers, the wall angle and the foot depths go to Claude; per marker it answers stand / smear / no, the angle band, a rough width in cm, a confidence and a one-line reason. Opus 5.5 and Sonnet 5.5, three runs each. Answer key: `field_captures_volumes/standable.json` (22 faces, the human's) and the level readings (bands) | Stand vs not-stand right on ≥ 85% of faces, and never "stand" on a face that points down (angle > 0); the three-way score, the band score and run-to-run agreement reported, not pass/fail. If it passes: the same without markers (Claude finds the faces), judged by the human. **Failed in substance 2026-12-07** (Opus 86% vs an 82% always-"not stand" baseline; 3/12 "stand" found); closed 2026-12-08 |
| 10 | ~~**Tapping in the app**~~ | **Replaced 2026-12-08** by the face-model plan (slices 12–16) |
| 11 | **Gym visit: test volumes** (human; stream C of the face-model plan, any time, with today's scan button): 15–25 volumes never used for training, mixed shapes, slab and overhang; per volume the normal photo, then the burst standing close and stepping sideways a little between photos (the research numbers: within 2 m, 20–40 cm); a level reading on every face and on the wall beside it (+ overhang / − slab); bolt spacing set to 25 cm; later stand / smear / no per face in `check_markers.py`. Also the 5 unmeasured trial-1 volumes if still up | The saved scans and readings are in `field_captures_scans/` and a truth file; used by slices 14–16 |
| 12 | **Face angles from outlines, synthetic** (plan B1): `wall_analysis/face_planes.py` (contract: "Slice 12: face planes from outlines", above): each face's plane from its corner outline in the photo and the burst photos, with the poses the scan already finds; a hinge solve for faces meeting the wall, a free plane otherwise; confidence. Tested on synthetic geometry (no rendering) by the Tester | AC 10 |
| 13 | **The gate: hand-marked faces on the trial scans** (plan B2): the human marks each measured face's corners in the photo and 3–4 burst photos of 104222 and 110448 (`experiments/volume_faces/mark_corners.py`, ~15–30 min); the agent runs slice 12's code on them with the scan's real poses, and measures the rotation error between burst photos | AC 11. **If it fails, stop and rethink before the bulk of the labelling.** *Result 2026-12-09: failed on paper (signs 3/4, median 2.5°); 110448 right, 104222 wrong. Next: the controlled gym test (Decisions, "After the slice 13 gate")* |
| 13b | **Controlled gym test** (human, 2026-12-09): 2–3 volumes scanned stepping straight sideways 20–40 cm, same height, phone not turned; level readings on every face and the wall beside each; the human marks corners (`mark_corners.py`), the agent runs `check_gate.py` | AC 11's bars on the new volumes: every face ≥ 10° from vertical gets the right sign, median error ≤ 10°. Pass: labelling and slice 14 go on. Fail: stop the face plan, move to #41 |
| 14 | **Outlines into the scan** (plan B3): `scan_volume` takes face outlines per photo in place of the automatic sweep faces, and returns each face's angle, band and confidence; the wall angle stays. *Core built early, 2026-12-08, as slice 13's runner (human: start it): `scan_volume(..., face_outlines)`, `experiments/volume_faces/check_gate.py`; the endpoint and app wiring stay for slice 14* | Slice 13's numbers reproduced through `scan_volume`; AC 1–4 still hold or are replaced in the spec |
| 15 | **With the face model** (plan B4, after #37's FACE model): the backend runs the model on the photo and each burst photo (volume crop, full resolution), matches faces across photos, and feeds slice 14; the extra time per scan measured and flagged if large (estimate +3–8 s) | Slice 13's faces right with model outlines; time reported |
| 16 | **App and the whole thing at the gym** (plan D, Expo Go): faces drawn with band, angle and confidence ("unmeasured" when low); a plain-words scan instruction; **the wall-angle readout stays**. Judged on slice 11's volumes | Go / no-go for #50: sign right on ≥ 90% of faces, median error ≤ 10°, band right on ≥ 70% |

### Slice 7b: review fixes (reviewer, slices 3–7, 2026-11-27)
**For the human to decide at `/start-slice 7b`:**
1. **AC 6 is 6/7, not "each".** The pyramid (104222) lines up 5 of 8 photos and needs 6. Either accept 6/7 and amend AC 6, or mark slice 5 "met except 104222".
2. **Slice 7's done-when isn't met.** It says "outlines follow the real faces", but 5 of 7 overlays are wrong, and what was built is faces from base edges, not splitting by 2D edges and shading. Either mark slice 7 Partial (AC 7 met, outlines moved to 7c) or reword its row.
3. **Two wall-angle readouts.** `/dev/volume-scan` uses a 2884 px focal length and `/detect` uses 2542 px (wedge: 29.0° vs 26.9°). Record this in Decisions and hand it to #36. The readout itself stays.
4. **cm thresholds in the backend**, against the bolt-spacings convention: `MIN_BASE_EDGE_CM`, `MIN_RAISED_CM`, `MIN_INSET_CM`, `BASE_EDGE_MAX_H_CM`, `MAX_BASELINE_CM` (plus slice 1's `bolt_spacing_cm`, `depth_cm`). Either record the exception (spec Decisions now, `decisions.md` at issue close) or convert the thresholds to grid units.

**Docs (spec):**

5. Add a "Changed in slices 6–7" block to Outputs and Contracts:
   - `focal_px`, `focal_check_px`, and each face's `method` and `base`
   - the fields `main.py` already returns: `points`, `wall_features`, `photo_axis_ratio`
   - `linked_from` is a `frame` index, not a `source_frame` index
   - the base-probe pairing rule: `share` is 1.0 or 0.0, which replaces "more than 50% of the outline"

   Also mark the old **Faces** decision (dense plane sweep) as revised by "Faces from base edges".
6. ~~`milestone.md`: change "code slices of its own (4–7)" to 4–7b.~~ Done when 7b was split (now says 4–7c).

**Code:**

7. **Diagnostics mix attempts** (`volume_scan.py` `settle`, and the early return for too few wall inliers). Clear the per-attempt keys before each `update`, or keep the best attempt. When `linked_from` names a frame that wasn't used, record where that frame's own link came from.
8. **Replay crash safety** (`eval_volume_scan.py` `run_one`): put the whole per-scan body inside the `try`. That covers reading `scan.json`, the photo and the frames, plus `pair_faces` and `overlay`.
9. Count base-edge faces toward `MAX_FACES`, not just the dense-fit faces.
10. Reword the "step sideways slowly" error message to match the "depth from any sideways movement" decision.
11. Outward edge direction: test against the mask (a point just outside the edge) instead of the vertex centroid, so concave outlines work.
12. When a base-edge face is found, mark its whole region taken, not just its `support` points, or check duplicates by position. This overlaps 7c item 2; if it needs the outline rework, move it to 7c.
13. Guard `np.linalg.inv(Hs[j])` against a near-singular H.
14. `main.py`: serialise the success response inside the `try`, so a NaN in the result can't cause a 500. This was already there before slices 3–7.

**Tests (Tester, from the updated contract in item 5):**

15. Fast unit tests for:
    - `_focal_px`: 2884 px for 1776×3840 with no EXIF; unchanged for 4:3; the EXIF path still uses `angle.focal_px`
    - `focal_check_px`
    - base-edge faces: the shape of `method` and `base`, the 8° duplicate check, the face cap
    - the `_base_probe` branch of `pair_faces`

    Decide whether AC 1 also covers arc and height sweeps (Tester's question 4). Record in AC 7 that its 4/4 is in-sample (thresholds tuned on those faces) until trial 2.

**Field captures (human, before committing `scan_trial_2026-11-27/`):**

16. Check the images for bystanders and the screenshots' status bars. Decide whether to keep the profanity in the verbatim notes, since the repo is public. Rename `image_1/actual vs yield.txt` to remove the spaces.

Slices 5–7 may be re-ordered once slice 4's numbers are in. Fallbacks if they don't get there: ~~the user taps the volume's corners or picks a shape (pyramid, wedge)~~ (ruled out by the human, 2026-12-01: no climber tapping; **reversed 2026-12-07**: one tap per face, slices 9–10); video instead of a burst; native AR (a development build instead of Expo Go; deferred 2026-12-07, see Decisions).

## Decisions
- **Face model and face angles (human, 2026-12-08): go on `face-model-and-angles-plan.md`**, after slices 9 and 9b failed.
  - **cm in `face_planes`:** its wall frame and `BEHIND_WALL_CM` are in cm, under the same accepted exception as `volume_scan` (volume sizes are physical). Goes into `decisions.md` with it when #38 is done.
  - **Order:** slice 12 (angle code, synthetic) then slice 13, the gate, on hand-marked outlines. If slice 13 fails, stop before the bulk of the labelling. The human labels (#37), marks corners (slice 13) and collects test volumes (slice 11) meanwhile.
  - **Faces outlined through holds** (amodal): click each face's true corners. In Roboflow, no per-corner tag (Roboflow polygons can't carry one; agent's call): a face whose corner has to be guessed is labelled the same way. `mark_corners.py` keeps a guessed flag for slice 13.
  - **Face labels live in #37:** one labelling pass, #37 grows to three classes (HOLD, VOLUME, FACE) and adds FACE pass checks; if faces fall behind, #37 retrains HOLD/VOLUME first and FACE in a second run. The labelling rules go into #37's spec when work moves to that branch.
  - **About 3 h of extra labelling** accepted, in rounds: about 100 volume images first, then model drafts the human corrects.
  - **The scan instruction** stays plain words, no measurements (human: some people won't understand them). Wording settled in slice 16; the agent's draft: "Stand close to the volume, about two big steps away. Move the phone a little to the side between photos, keeping the volume in view."
  - **Downward faces pressed with a foot are "no", not "smear"** (human). `standable.json` and any future answer key follow this; the 9b prompt counted them as smear.
  - **Slice 10 (tapping) replaced, slice 11 redefined** as the test-volume visit, slices 12–16 added.
  - **After the slice 13 gate (human, 2026-12-09): a controlled gym test before deciding** (option B).
    - **Why:** the gate failed on paper (signs 3/4, median 2.5°). 110448, the scan with a measured wall, came out right (top 2.5° off, bottom 1.8°). 104222 came out flat, with no measured wall and an arc-and-lower camera path.
    - **The test:** 2–3 volumes; burst photos stepping straight sideways 20–40 cm at the same height, phone not turned; level readings on every face and on the wall beside each volume.
    - **Then:** if it passes, the labelling (#37) and slice 14 go on. If it fails, the face plan stops and work moves to #41.
  - **Every flat part gets its own outline** (human, 2026-12-09). 110448's marked "bottom" was 3 faces, split by the lines B1–B5 and B2–B4; the +53° reading is the middle one. This applies to the marks, to #37's FACE labels and to the level readings.
  - **Side views in the FACE training set** (human, 2026-12-09): about a quarter of the FACE images are side views (burst frames or photos a step or two to the side), never of the test volumes. Rule in the plan's A1. A model that reads face angles straight from the picture was considered and not taken: it would need thousands of levelled faces, and it can't say when it's wrong.
  - **Option A (refining each burst photo's whole pose against the marks) is kept in `check_gate.py`** so the result can be rerun (agent, 2026-12-09). It didn't fix 104222 (median 6.0°, signs 3/4). It goes in the end-of-issue clean-up unless the gym test needs it.
- **Slice 9 approach (human, 2026-12-07): option (a), planes from the scan's own 3D points.** Each tap picks a face. A face meeting the wall gets its plane through that base edge, tilted to the scan points near the tap (the base-edge fit); otherwise a free plane fit to the points near the tap. Outlines come from the planes: on a convex volume each pixel belongs to the face its ray meets last (concave volumes fall back to the nearest tap). Few points → low confidence, not a confident number. Code goes in `volume_scan.py` as an optional `taps` input, fed by the replay from a `taps.json`; with no taps the automatic path is unchanged. Rejected for now: (b) MoGe outlines (+5 s, torch dependency), (c) both (only if (a) fails on specific faces).
  - **Taps on V01–V05** (human): the agent places one dot per named face on photo B; the human confirms on a sheet.
  - **V01–V05 as a mini-burst** (human): photo B is the photo, A and edge the frames. Where they don't line up, those faces count for outlines only.
- **Slice 9b: Claude judges standable faces** (human, 2026-12-07):
  - Lifts "no Claude API call for faces" for this test only (human chose option A after slice 9 failed). A pass would still need the human's go before any API call reaches the product.
  - **What it answers:** whether a face is usable with a foot, not its angle. *Stand*: you can stand on it. *Smear*: you can use it with a foot (pressing or friction) but not stand on it; this includes pressing against faces that point down. *No*: not usable with a foot in normal use. Whether a nearby hold makes a face usable is left to the coaching AI.
  - **Foot depths** (agent's research, 2026-12-07; no published minimum found): smear about 2 cm and a forefoot wide (8–10 cm); stand on the front of the foot about 7 cm (ball-to-toe length from heel-to-ball 16.5–18.2 cm, PubMed 19767544, and foot length ~24–26 cm); solid two-foot stand about 15 cm deep, 20 cm wide. Volume faces are mostly far deeper, so the angle decides most answers.
  - **Answer key:** the human's answers in `standable.json`, made with `experiments/volume_faces/check_markers.py` on the trial-1 photos and V01–V05 photo B. In it every "stand" face is −40° or flatter; "smear" spans −42..+48° and "no" −42..+30°, so smear vs no isn't decided by angle alone. V05's left marker was removed (overlapped another); V04 relabelled by the human (its upper-left face dropped, a bottom-right face added with no level reading).
  - **Why not train a model first:** a classifier or a YOLO face model needs a few hundred labelled faces per class (about 100–200 volumes); there are 22. If 9b fails, slice 11's gym visit collects that data with the same checker.
- **Redesign: tap each face** (human, 2026-12-07, after research the human asked for):
  - **Why:** automatic face finding stalled. Ridge lines, the region fit, SAM and MoGe-2 k-means got at most about 2/12 right. The research found no published method that finds the faces of a small faceted object reliably from a phone; single-photo normal models squash steep faces towards vertical; image models score about 40–55% on orientation benchmarks.
  - **What:** one tap per face (reverses 2026-12-01's "no climber tapping"); faces in bands, not exact degrees; no Claude API call for faces. Slices 9–11.
  - **What the coaching AI gets** (human's priorities): 1. each face and its band; 2. the holds on the volume, which face each is on and which way it pulls; 3. the volume's size and position. It reaches the AI as text (milestone decision 2026-12-07); #41 builds that format, #50 fills in the faces.
  - **Kept:** the burst line-up, poses and plane sweep; the replay tool and measured faces; `backend/experiments/volume_faces/` (MoGe ViT-S, option (b) of slice 9). **Removed 2026-12-07:** SAM face masks and the ViT-L sheets. Not used any more: MoGe's own angles and the k-means grouping. `volume_scan.py`'s automatic faces stay until slice 10 replaces them, so the scan keeps working.
  - **Native AR deferred:** an ARKit dev build is feasible (EAS cloud builds without a Mac; $99/yr Apple account; a custom Swift module) and gives exact poses, focal length and true cm. But it fixes the line-up (6/7 already), not face finding. `captureHighResolutionFrame` needs iOS 16; ARKit's plane detection finds only truly vertical walls; a depth model would likely flatten volumes as MoGe did.
- **A burst of photos, not video** (2026-11-25): the burst frames share the photo's lens and picture size, so their focal length is known. A video's focal length, stabilisation warping, codec and rotation would all be new unknowns. Expo Go only (no native AR).
- **Pose of each frame**: the wall homography between the photo and the frame (RANSAC on SIFT matches over plain wall on the volume's panel), decomposed with the photo's bolt-grid wall plane. On synthetic walls this was exact where PnP failed (slice 11, 2026-11-25).
- **Faces**: a multi-view plane sweep of heights off the wall, then sequential RANSAC planes, each kept only as one compact patch (`COMPACT_FRAC` 0.6). Accurate on synthetic walls (median 0.1°); on three real photos about 50%, which is what this trial re-tests with many frames. *Revised in slice 7:* see "Faces from base edges". The sweep and the plane fit stay, but only for faces that don't meet the wall.
- **SIFT, not ASIFT**: a small sideways step doesn't need affine-invariant matching, and ASIFT takes about 1 minute per photo. *Revisited 2026-11-27:* trial 1's views reached 45°+ to the side. Matching neighbouring burst photos (chaining, slice 5) is tried first, since neighbours stay similar whatever the total movement. ASIFT stays a fallback for the last link back to the photo.
- Dev-only endpoint, no auth (like the rest of the API today). On the Fable-review list to gate or remove before release.
- **Trial 1 is a no-go; keep working in #38** (human, 2026-11-27). #50 stays blocked.
- **Depth from any sideways movement** (human, 2026-11-27): users won't step predictably, so the fix goes in the line-up code, not in stricter instructions. Target: AC 6.
- **Trial scans stay out of git** (human, 2026-11-27).
- **Chained line-up with a peak-NCC pose check** (slice 5, 2026-11-27): neighbours chain the oblique frames, and a frame is trusted only if it beats its own nudged copies on the wall.
- **Focal fallback from the long side** (slice 6): with no EXIF, 26 mm on a full 4:3 sensor's long side. It lives inside `volume_scan` only; `/detect` is unchanged.
- **Faces from base edges** (slice 7): real faces are textureless, so a face meeting the wall is the supporting plane through its base edge, tilted to its ridges. The dense plane fit stays for faces off the wall.
- **Slice 7b review decisions** (human, 2026-11-27):
  - **AC 6 stays as written.** Slice 5 is "met except 104222" (the pyramid lines up 5 of 8, needs 6: two blurred photos, the last two too oblique). Trial 2 decides go / no-go.
  - **Slice 7 is Partial.** AC 7 is met; the outlines move to 7c.
  - **cm thresholds in `volume_scan` are an accepted exception** to "the backend works in bolt spacings". Volume sizes are physical and don't scale with a gym's bolt spacing, so grid-unit thresholds would be 25% off between 20 cm and 25 cm gyms. A wrong spacing setting is #36's problem (whether the setting is saved). Goes into `decisions.md` when #38 is done.
  - **Two wall-angle readouts, for now.** The scan's "wall X°" uses its own focal fallback (2884 px), while `/detect`'s readout still uses `angle.focal_px` (2542 px on app photos): up to about 2° apart on the same photo (wedge: 29.0° vs 26.9°). Both readouts stay. #38 can't change `/detect` (AC 4); #36 moves `/detect` to the same fallback, checked with `eval_angle` before and after.
  - **All 16 review fixes are done in 7b** (none deferred to 7c), except review fix 12, tried and reverted:
    - Taking a base-edge face's points on its plane away from the dense fit (or its whole region) also dropped the synthetic wedge's accurate −55.6° dense-fit face. That broke AC 1, which passed before.
    - A base-edge face still takes only its support. The overlapping dense-fit faces are left to 7c item 2, which compares outlines, not points.
  - **`linked_from` is a `frame` index** (the position in the frames the scan kept), not `source_frame`.
  - **Field captures:** rename `image_1/actual vs yield.txt` to remove the spaces, and tone down the verbatim notes, in a new commit (the old versions stay in git history).
- **Slice 7d decisions** (the human left the approach and the AC 6 reading to the agent, 2026-11-28):
  - **The cause:** the three failing arc sweeps each fail on their most oblique, chained frame (35–36°). Its neighbour is within 0.5 cm and 0.2°, so it isn't drift along the chain. Turn and baseline trade off (e.g. 31.1° and 170.8 cm for 36.0° and 154.7 cm): the frame's few wall matches sit in a small patch, where an 8-DoF homography can slide into a nearby wrong pose that still warps the wall well, so the NCC check passes. Decomposing it (`cv2.decomposeHomographyMat`) never enforces the known wall plane.
  - **Pose on the known wall plane (option A): tried and reverted** (2026-11-28). The final pose was a 6-DoF fit (`cv2.solvePnPRefineLM`, started from the decomposed pose) of the wall inliers placed on the photo's wall plane, inliers re-selected under it, and the frame's homography the one that pose induces.
    - Synthetic: arc_thinned and arc_dropping passed (arc_thinned's frame 154.7 cm / 35.99° for 154.7 / 36.0). arc_mixed's blurred 36° frame stayed 4.5 cm / 1.4° off (81 inliers, 16 from the photo).
    - **Real replays got worse:** AC 6 4/7 (was 6/7), AC 7 3/4, median face error 27.2° (was 10.5°). Keeping the 8-DoF line-up and taking only the reported pose from the 6-DoF fit kept AC 6 at 6/7 but still gave AC 7 3/4 and 27.8°.
    - **Why (measured):** on real frames the plane-constrained fit explains only about 85% of the 8-DoF homography's inliers at 3 px (median), and the two poses differ by a median 3 cm / 0.7°, up to 20 cm / 5°. Replaying with other focal lengths (2542, 3227, 3570 px) made the agreement worse; 2884 px is the best of them. So the focal length isn't the cause. The photo's wall plane (from the bolt-grid homography) or rolling shutter while the phone moves are the likely ones, and a free homography absorbs both.
  - **Conditioning check (option B): not added.** The fit's own pose uncertainty separates arc_mixed's bad frame (3.8 cm, 1.2°) from the good synthetic frames (≤ 0.6 cm, 0.18°). But the 8-DoF poses that were 16 cm off had small uncertainty, so it can't stand alone. On the real scans it would also reject 113654's first three frames (1.6–2.4 cm).
  - **Shared wall plane + rigid poses (human chose this, 2026-11-28; **kept**, human 2026-11-28: AC 7 at 3/4 is accepted for now, and the face stage is re-tuned on the corrected geometry in 7c):** `_joint_pose` fits one wall plane (starting at the bolt grid's, prior `JOINT_PRIOR_DEG` 2°) and a rigid pose per lined-up frame together to the line-up's wall inliers (Gauss-Newton, Huber, inliers re-selected at `WALL_RANSAC_PX`). The line-up itself (8-DoF homographies, NCC check, chaining) is unchanged. The photo's R, t move onto the fitted plane, so the scan's own "wall X°" readout can shift (wedge 29.0° → 28.5°; the readout stays). New result field `wall_plane_moved_deg`. A gross-error guard rejects a frame whose rigid pose is more than 10° or max(25 cm, 25%) from its own homography's, or with fewer than `MIN_WALL_INLIERS` inliers on the shared plane (reasons "pose check: …shared wall plane").
    - **Finding:** the poses the sweep used before 7d don't line up the wall on real scans: a median 9–59 px (full resolution) off on the pyramid and wedge frames, against 1–2 px for the shared-plane poses and 1–1.7 px for the frames' own homographies. On the synthetic walls both line up, which is why AC 1 never showed it. So the base-edge face thresholds (slice 7) were tuned in-sample on misregistered geometry.
    - **Results:** fast tests all pass except `test_planar_sweep_used_frames_within_ac6_pose_tolerance[arc_mixed]` (the blurred 36° frame: 157.5 cm / 35.1° for 154.7 / 36.0, so 0.8 cm over the 2 cm tolerance); the slow AC 1 tests pass except the known wedge/arc case (7c item 6, unchanged at 4.3° for 21.5°). Replay: AC 6 6/7 (6/7, 8/8, 5/8, 8/9, 8/9, 9/9, 7/9); **AC 7 3/4** (the pyramid's left face is no longer found); median face error 26.1°, max 28.3°. The plane moved 0.9–5.1° on six scans and 18.8° on 113654.
  - **AC 6 baseline tolerance** (human, 2026-11-28): max(2 cm, 2% of the true baseline), so it scales with how far the user moves. The turn tolerance stays 1°. arc_mixed's blurred 36° frame (2.8 cm on 154.7 cm, 0.9°) is within it. Rejecting poorly constrained frames instead was declined: it would drop 2–3 frames of 113654.
  - **AC 6 on synthetic sweeps:** a burst photo that's rejected with a `reason` is acceptable; a used one must be within the AC 6 tolerance (max(2 cm, 2%) and 1°). Each sweep must still line up at least `lineup_needed(n)` (75%) of its photos, as the real scans must.
  - **The slice 7b reviewer's concerns** (2026-11-28), handled in 7d:
    - Fixed: `served_as_link` is set only on an unused frame that another frame's recorded attempt names in `linked_from`, decided after `scan_volume` marks frames used, so a posed frame rejected for its baseline counts too. In the replay, a malformed truth polygon counts that scan's measured faces as missed in AC 7, `lineup_ok` is computed one way, and `run_one` doesn't raise on a `null` truth entry.
    - Docs: the two-readouts hand-off to #36 goes into `milestone.md`'s cross-issue decisions. The Contracts' "no two faces within 8°" applies to surface faces against every face; base-edge faces against each other are left to 7c item 2.
    - Tests (Tester): the face cap (more than `MAX_FACES` candidates) and `_outside_sign` on a concave outline.
    - Left as notes: which attempt an unused frame reports is coarse (diagnostics only); a near-singular predicted homography can still give infinities (caught as a 422); NaN tokens in a saved `scan.json`; the app's types and the "step sideways" wording (with the next app change).
  - **The 7b + 7d reviewer's concerns** (2026-11-30; the reviewer found 7d's code in the tree with no handover entry). Fixed:
    - `_joint_pose`'s Huber weights were applied twice (J'W²J); now IRLS with sqrt(W) on J and e, matching the cost that accepts a step. Replay: AC 7 back to **4/4**, median face error **16.0°** (26.1° before the fix), max 29.8°; AC 6 unchanged at 6/7 with the same per-scan counts. The fit succeeds on all 7 scans; the plane moves 0.9–5.0° on six and 18.9° on 113654.
    - A frame the guard rejected stays rejected when no fit comes out (*replaced in 7c-1b, fix (b): frames dropped by an abandoned fit aren't rejected; see Contracts*). `_joint_pose` always returns `rejected`; `poses` is None when there's nothing left to fit, the guard still fails after `JOINT_PASSES`, or the fit isn't finite, and then the frames *not* rejected keep their 8-DoF poses (before, every frame fell back, rejected ones included). No trial scan reaches this path.
    - The reason for too few inliers on the shared plane is now "pose check: too few inliers on the shared wall plane" (`FEW_PLANE_INLIERS_REASON`), not "too few wall inliers": the entry still shows the line-up's own `wall_inliers` / `wall_ncc`, which passed.
    - `main.py` `_save_scan`: a result `float()` can't convert is written with `repr`, and `TypeError` / `ValueError` are caught, so the not-valid-JSON 422 still saves the scan instead of a 500.
  - **Why `arc_wide_gap` and `arc_photo_position` fail** (found 2026-11-30): `_refine` keeps a neighbour's matches only where they land inside the photo and on its wall mask. The 36° frame shares only a ~33 px-wide strip with the photo (69 inliers, photo x 1552–1585, median 1.1 px from the true homography), so its pose can slide along the strip; more iterations take it from 163.2 cm / 33.4° to 157.3 cm / 35.2° (truth 154.7 / 36.0, tolerance 3.09 cm) and no further. The 42° frame shares nothing with the photo, so it can't line up at all.
    - **Decision (human, 2026-11-30): use matches beyond the photo.** Keep a neighbour's matches that land outside the photo's edges (still in photo coordinates, on the wall plane), with RANSAC to drop holds and volumes there. Chosen over rejecting narrow-overlap frames and over deferring.
    - **How it was built (2026-11-30):** in `_refine`, a neighbour's matches that land up to `BEYOND_PHOTO_FRAC` (1.0) of the photo's size past its edges are collected, but used only when the frame's inliers inside the photo lie in a strip (`_narrow`: std across the strip under `NARROW_OVERLAP_FRAC`, 5% of the photo's shorter side). Then they're guided: the ones within `BEYOND_GUIDE_PX` (8), then the RANSAC tolerance, of the inside fit join a least-squares refit, and the frame's H, inlier counts and `_corr` come from that refit.
    - **Tried first and dropped:** using them for every frame, with plain RANSAC or guided, at margins 0.1–1.0. 103720 (whole-wall distance, at a panel join, 7–25 photo matches a frame) fell to 5/7 (AC 6 5/7): borderline frames lost 1–2 photo inliers under the wider fit (9 → 7 for minimum 8; lens distortion grows towards the edges, and the next panel lies beyond them), and AC 7 fell to 3/4. Feeding them only to the joint fit left the frame's H wrong, and the guard then rejected the corrected pose (turn 36° against the H's 25.7°).
    - **Results:** `arc_wide_gap` passes (the 36° frame 154.6 cm / 36.0° for 154.7 / 36.0). Replay unchanged: AC 6 6/7, AC 7 4/4, median 16.0°, max 29.8°. `arc_photo_position` still lines up 3 of 5 for `lineup_needed(5)` = 4: its 0° frame has no baseline and its 42° frame shares no wall with the photo, so the line-up rejects it ("too few wall inliers"; with the dropped all-frames version it was "too few matches with the photo", `MIN_PHOTO_INLIERS`). Its used frames are within 0.2 cm. Lining up 4 would mean lining up a frame through neighbours alone, with no check against the photo; not done. **Decision (human, 2026-11-30):** `arc_photo_position` is in `PLANAR_SWEEPS_PER_FRAME_ONLY`: checked for the per-used-frame AC 6 tolerance only, not `lineup_needed(n)`. It was built to catch a wrongly accepted pose (the 36° frame once used at 378 cm / 12.4°), which it still does; it lines up 3 of 5 by design.
  - **The guard compares poses, not sizes** (Tester, 2026-11-30): it measured |turn − turn₈| and |baseline − baseline₈|, so a pose rolled 20° off its homography's passed (turn 26.8° against 18°: 8.8° apart). Now it's the rotation between the two poses (over `JOINT_MAX_TURN_DIFF_DEG`, 10°) and the distance between their camera centres (over max(25 cm, 25% of the 8-DoF baseline)), as the guard's wording always said. Reason strings are constants: `FEW_PLANE_INLIERS_REASON`, `PLANE_MISFIT_REASON` ("pose check: the pose doesn't fit the shared wall plane"). Replay unchanged (no real frame newly rejected).
  - **Wall plane disagreement (human, 2026-11-30): flag it, don't cap it.** On 113654 the bolt grid gives −16.6° and the joint fit −0.4° (moved 18.9°); the bolt grid's own focal check there is 6143 px for 2884, so the grid is the likelier one to be wrong, and a cap would bring back −16.6°. New result field `wall_plane_disagrees` (moved more than `WALL_PLANE_DISAGREE_DEG`, 8°), saved in `scan.json` and printed by the replay. The result and the degree readout don't change. The 8° threshold is checked at trial 2, where the wall beside every scanned volume is measured (113654 can't be re-measured).
    - **No joint fit → `null`** (human, 2026-11-30, from the 7d reviewer's concern 3): the burst photos never checked the wall, so it's unconfirmed, not "agreed". The replay prints "(unchecked: no joint fit)".
    - **At the end of the volume feature (when volume scans reach climbers),** the app reads `wall_plane_disagrees` (`true` or `null`) and asks for a rescan (e.g. "Couldn't confirm the wall angle, try again from a little further back"), still showing the degree readout. Not part of #38's slices; carried in the handover.
- **Slice 7c split** (human, 2026-11-30): 7c's 11 items are split into 7c-1 (line-up follow-ups, items 8–11), 7c-2 (face outlines, items 1, 2, 3, 6, 7) and 7c-3 (harder faces, items 4, 5), each leaving the scan working end to end. ~~Open for 7c-2: how "overlays fixed" is judged (the human looking at the 7 overlays, or overlap with `truth.json`'s outlines on the 2 measured scans), and whether face thresholds are re-tuned on the 4 measured faces or after trial 2.~~ Answered 2026-12-01, see "Answers to the 7c-1 open questions" below.
  - **7c-1, how it's built** (2026-11-30):
    - Item 8: `_refine` records which neighbours lent each frame inlier matches (`_lenders`). After the joint fit, a frame not rejected whose lenders include a rejected frame is lined up again (`_try_frame` from its own H, without the rejected frames' homographies), its 8-DoF pose recomputed (or the frame dropped, with the new attempt's reason), and the joint fit rerun without the frames already rejected, whose rejections carry over (the Tester saw the first version refit them); up to `RELINE_ROUNDS` (2). On trial 1 this fires only on the wedge (110448): frame 7 is rejected, frame 8 relines and stays used, frame 5 relines and fails the wall check (NCC peak 0.02; it had passed with frame 7's matches), so 8/9 → 7/9 (needs 7).
    - Item 9: the guard drops one frame per pass, the one furthest past its limit (turn and centre differences over their limits; for a frame with too few shared-plane inliers, the fraction of its correspondences lost. *Corrected in 7c-1b:* this used to say "`MIN_WALL_INLIERS` over its shared-plane inliers", which the code never did), then refits; `JOINT_PASSES` is gone (at most as many passes as frames).
    - Item 10: `_outside_sign(winding, p, q)`: the outward side of an outline edge from the simplified outline's shoelace sign, not a probe of the mask, so a simplified edge that leaves the mask on a curved outline still gets its side. The centroid is the fallback only for a zero-area outline.
    - **The 7c-1 reviewer's concerns** (2026-11-30; fixed with the human's OK):
      - Taint is cumulative: frames the guard rejects *and* frames dropped when lined up again are untrusted, and so is anyone who borrowed from them. A frame is lined up again only with lenders that are trusted, have a pose, and aren't waiting to be lined up again; once lined up again it lends. Still tainted after `RELINE_ROUNDS` → unused, `TAINTED_REASON`.
      - The guard ranks misfits before frames that only lost inliers (a gross frame can cost a good one its inliers, not the other way round). Within a kind: the furthest past its limit (misfits), or the largest fraction of its correspondences lost (few inliers).
      - Frames the guard dropped are offered back, last dropped first, and kept if the refit with them passes the guard.
      - Dropping stops at `MIN_FRAMES` (2): if the guard still fails then, there's no joint fit and the frames left keep their own 8-DoF poses (as with `JOINT_PASSES` before).
      - The replay prints "(relined)".
      - Left as noted: lenders count only the fine `_refine` pass, not the coarse one or the chain seed; `approxPolyDP` can return a self-intersecting outline on thin masks, where one winding doesn't fit every edge.
    - Replay after items 8–10 and the review fixes: AC 6 6/7 (6/7, 8/8, 5/8, 7/9, 8/9, 9/9, 7/9), AC 7 4/4, median 16.0°, max 29.8°. Time per scan unchanged (within 0.1 s) except the wedge, 15.3 → 17.2 s (its re-line).
  - **Answers to the 7c-1 open questions** (human, 2026-12-01):
    - **Transitive taint: yes.** When a frame is lined up again, every frame that borrowed from it is lined up again too, down the chain, whether the lender ends up kept or dropped. It runs in line-up order, so one round covers every depth.
    - **The second 7c-1 reviewer's leftovers: fix all six** ((a)–(f) in the 7c-1 handover entry):
      - (a) frames given `TAINTED_REASON` don't shape the final joint fit
      - (b) at the `MIN_FRAMES` stop, frames dropped by the abandoned fit aren't left rejected by it
      - (c) rejections carried into the rerun are offered back
      - (d) an offered-back frame that isn't taken gets a reason that says so
      - (e) the worst-case time is measured
      - (f) spec item 9 and the `check()` docstring say few-inlier frames rank by the fraction of correspondences lost
    - **How 7c-2's "overlays fixed" is judged: the human looks** at the replay overlays (all 7 scans). The agent may report overlap and coverage numbers, but they don't decide pass or fail.
    - **Face threshold re-tuning:** none during 7c-2. Revisit at the end of 7c-2, with its replay numbers in hand.
    - **The line-up fixes get their own slice, 7c-1b, before 7c-2**, so a change in the replay numbers points to one stage.
  - **The 7c-1 review the human asked for** (reviewer, 2026-12-01, commit 98d4cf3): three new concerns, all into 7c-1b:
    1. A posed frame whose 8-DoF pose isn't finite never reaches `f8`, so it never enters `bad`. Its borrowers aren't lined up again, though the re-line won't borrow from it either. The same applies to a frame dropped for "baseline too long", which is decided after the re-line loop. **Decided (the human left it to the agent, 2026-12-01): yes, both count as untrusted.** Over `MAX_BASELINE_CM` (5 m) in a gym almost always means a wrong pose, so what the frame lent is suspect. The check moves before the re-line loop. It costs about 1 s per extra re-line, and only when a frame is that far out.
    2. The `TAINTED_REASON` path (the re-line loop's `for … else`) is never run by a test, and its text isn't checked against the spec.
    3. Doc drift:
       - The spec's `relined` contract says "used, or unused with that attempt's `reason`", but a later check's reason can follow: the guard, the baseline, or `TAINTED_REASON`.
       - The `_joint_pose` docstring says dropped frames "that pass the final fit" are taken back. In the code, a frame comes back only when a refit including it passes for every frame.
  - **7c-1b, how it's built** (agent, 2026-12-01; the contract is in Contracts, "Changed in slice 7c-1b"):
    - "Baseline too long" goes into the guard's check, on the shared-plane pose, as a gross error. Otherwise an offered-back frame would be taken back without anyone checking its baseline, and it would shape the plane. "Baseline too short" stays where it was (after the fit): such a pose is fine, it just gives no depth.
    - Lining up again is ordered lenders first, with no change to `_line_up`'s return. There's no cycle to get stuck on: `spread` pulls in every frame that borrows, at any depth, from one waiting to be lined up again, so no trusted frame does. A frame lined up again borrows only from trusted frames or ones already lined up again that round.
    - Each round, the joint fit runs on every posed frame except those dropped when lined up again, with the earlier rejections passed as `held` and offered back.
  - **7c-2 approach: A, one shape from the faces** (human, 2026-12-01; "if it doesn't work, come back"). The base-edge planes bound a convex solid. Along each photo pixel's ray inside the volume's outline, the plane the ray enters first owns the pixel, so faces meet at their 3D ridges (item 1). A face that owns no pixels is hidden and dropped, with a tolerance of about 15° past edge-on so the pyramid's steep bottom stays (item 3). Each face's tilt is re-estimated from its new region, 1–2 rounds. Dense-fit faces whose outline mostly overlaps a base-edge face are dropped (item 2), and a flat region gives no faces (item 7). The wedge/arc case (item 6) is diagnosed first, then fixed. Assumes roughly convex volumes, as all of trial 1's are. Rejected: B (split by 2D edges and shading: holds, texture and lighting give false edges) and C (clip today's nearest-edge regions: doesn't fix 103832 or 113654). If A fails, the agent stops and reports back before trying anything else.
    - **How it's built** (human's go-ahead at `/start-slice 7c-2`, 2026-12-01):
      1. The wedge/arc case is diagnosed first.
      2. Pixels are assigned to faces by first entry along their rays, vectorised, at `SWEEP_SCALE`.
      3. Each face's tilt is re-estimated from its new region, 1–2 rounds, with the same base-edge method and thresholds.
      4. A face with no pixels is dropped, with about 15° of tolerance past edge-on.
      5. Dense-fit faces are dropped by outline overlap.
      6. A flat region gives no faces.
    - **Judged by:** the human looking at the 7 replay overlays, before and after. The agent reports two numbers that don't decide pass or fail: the largest overlap between two outlines, and how much of the volume the faces cover.
    - **Tests (Tester):** ~~on the synthetic scenes, each outline overlaps its true face by IoU ≥ 0.7; no two outlines overlap by more than 10%; together they cover at least 80% of the volume. Also: a hidden face is dropped and the steep bottom face is kept;~~ a flat region gives no faces; ~~a duplicate dense-fit face is dropped;~~ the face output's shape is unchanged. (The struck tests were removed with the outline code; the outline tests are 7c-2b's, see "Outcome".)
    - If AC 7 drops below 4/4, the agent stops and reports. It doesn't re-tune.
    - **Item 6 found and fixed** (2026-12-01): the sweep scored a height from the mean NCC over the frames that see it. A height seen by only 2 of 6 frames could win on chance (86–89 cm points on the 30 cm wedge, arc path), and those points took over the left face's 95th-percentile tilt. Now a height counts only where at least half the frames that see the pixel at any height see it. Results:
      - wedge/arc left face 21.0° for 21.5° (was 4.3°)
      - the slow synthetic tests all pass
      - trial 1: median face error 16.0° → 13.8°, max 29.8° → 27.5°; AC 7 4/4, AC 6 unchanged
    - **Approach A as planned didn't hold on real scans** (2026-12-01):
      - **Synthetic:** IoU 0.76–0.99 to the true faces, overlap ≤ 5%, coverage ≥ 97%.
      - **Trial 1:** AC 7 fell to 2/4. One plane, extended across the whole volume and a little too deep, owned nearly everything, and the real faces it covered were dropped as hidden (113654: 5 faces → 1).
    - **Then option 1, falling back to option 2** (human, 2026-12-01):
      - **Option 1:** each plane competes only near its own points (its points' hull plus a reach), and the deepest plane wins there. A pixel no face reaches goes to the nearest face.
      - **Option 2, the fallback** if AC 7 isn't 4/4: never drop a face for owning little; such a face keeps its old point-hull outline.
    - **How it came out** (2026-12-01):
      - **Option 1:** AC 7 3/4. Dense fits spread over the whole volume still swallowed faces, because their "own points" cover everything.
      - **Option 2, with duplicates judged by ownership** (a face that owns almost nothing is a duplicate when the face that took its area is turned within 20° of it):
        - Synthetic: IoU 0.87–0.99, overlap ≤ 5%, coverage ≥ 99%.
        - Trial 1: AC 7 4/4. Overlap fell on every scan and coverage rose on most.
      - **The human's verdict on the 7 overlays: not good enough.** The pentagon scans' boundaries are jagged, the pyramid is messy, and 113654 still has a covering face. The planes are still about 14° off on real faces (median), so where they meet isn't where the ridges are.
    - **Outcome** (human, 2026-12-01):
      - **Kept:** the item 6 fix in the sweep (Contracts, "Changed in slice 7c-2"), with its tests.
      - **Removed:** the plane-ownership outline code. The next method doesn't reuse it.
      - **7c-2 closes** with items 6 and 7. (Item 7 was first marked "tested" by mistake: the Tester's flat-wall scans still gave 2–4 faces of 2–10 points each. It's fixed by the flat-region rule in Contracts.) Items 1–3 (outlines, duplicates, visibility) move to **7c-2b, ridge outlines**.
  - **7c-2b approach: outlines from the ridges** (human, 2026-12-01):
    - **Why ridges:** real faces are textureless, and the ridges are the one part that's visible in the photo and matches across the burst.
    - **Find them:** straight lines in the full-resolution photo, inside the outline. A line counts only if it runs from an outline corner or meets another ridge.
    - **Lift them:** each ridge's height comes from the burst photos.
    - **The faces:** each face is the polygon between its base edge and its ridges, and its plane runs through those lines. The goal is outlines on the visible ridges and better angles.
    - **Risks:** holds, chalk and panel seams also make straight lines, and a ridge behind a hold can be missed.
    - **No climber tapping** (human, 2026-12-01): the scan must find faces without the climber marking the volume. Tapping the peak, the corners or a shape is ruled out as a fallback. If the ridge method can't cope, the agent stops and reports back with other options.
    - **Rejected for now:** a pretrained segmentation model (a large new dependency and a running cost), and pausing outlines until after trial 2.
    - **How it's built: option A** (human, 2026-12-04, at `/start-slice 7c-2b`):
      1. **2D ridges:** OpenCV's line-segment detector on the full-resolution photo inside the outline, pulled in a few pixels. Collinear pieces are joined across short gaps (a hold). A line is kept only if it starts at a simplified outline corner or meets a kept line, repeated until nothing new joins.
      2. **Stop 1, a hard gate:** the kept ridges are drawn on all 7 trial-1 scans for the human. Steps 3–4 aren't built until the human says they're on the real ridges. If they're mostly wrong, the agent stops and reports options.
      3. **Lift:** ridges meet at nodes. A node at an outline corner is on the wall (h = 0). Each other node's height is searched over 0–`H_MAX_CM`, scored by how well its ridges, projected into every lined-up burst photo, land on edges there (gradient across the line, and its direction). Nodes are refined in turn. A ridge whose best height isn't clearly better than the rest is marked unreliable.
      4. **Faces:** the kept ridges cut the outline into pieces. Each piece with a base edge and a reliable ridge is a face whose plane is fitted through its base edge and lifted ridges, with the piece as its outline and `method: "ridge"` (the app ignores `method`). A piece with no reliable ridge keeps today's base-edge face. Surface faces come only from pieces with no ridge face.
      - **Rejected:** B, heights from the dense sweep along each ridge (the same data behind today's ~13° error); C, ridges where today's planes meet, snapped to 2D lines (the outlines improve but the angles don't).
      - **Faces bounded only by ridges** (a box's front, the pentagon's centre) stay in 7c-3 (human, 2026-12-04).
      - **Step 1 changed: ridges from a region fit, not line detection** (human, 2026-12-04, at stop 1).
        - **Why:** four line-detection prototypes failed on the trial scans. They missed bends, gave duplicates, lines too long or too short, and nothing on the pentagons; making them more sensitive made false lines snowball.
        - **How:** the outline's convex hull (hold notches filled) gives the corners. Inner points form a chain (pyramid, wedge, bent ridge) or a ring (a centre face). Each corner joins one inner point, in order round the outline, and that defines the faces. The points are placed so each face's brightness fits a smooth plane best. Extra points must clearly earn their place, and a fit that barely beats one flat face is marked uncertain, keeping today's faces.
        - **Evidence:** 104222's apex and three ridges were confirmed by the human.
      - **Region-fit baseline on the local set** (judged by the human, 2026-12-04; 12 photos, 11 volumes):
        - **Right (2):** 103832 and 104222.
        - **Almost (4):** 103720 (the hexagonal ridge's left apex is missed); 110448 (the left apex isn't linked to its wall corner); 113654 (2 front apexes missed); V02_B (the wrong volume was picked, and its left side was missed).
        - **Wrong (6):** 111637 and 111917 (the pentagons; 111917 should have six apexes); V01_B (middle apex); V03_A (bolt holes taken as apexes, and its photo A has hand-drawn lines); V04_A (fitted the volume stacked on top); V05_A (one apex found, plus duplicate lines).
        - **Notes:** the prototype is `region_fit.py` (scratch, not in the repo). The "almost" failures are mostly the search (a second apex or link missed); the wrong ones are shapes outside the model, stacked volumes and low contrast.
      - **Accuracy target for step 1** (human, 2026-12-04): right ridges on at least 90% of volumes. It's checked first on the 10–11 local volumes (the trial scans and V01–V05); if accurate there, on a Roboflow export of #37's VOLUME labels (about 50 volumes, tuned on about 15 and judged once on the rest). The human judges each volume's ridges right or wrong.
      - **Trial pretrained models before labelling** (human, 2026-12-05, after stop 1):
        - **Why:** the learned-faces proposal (a face model from the 800-image set, pre-labelled with SAM) costs about 1.5–2 h of the human's correcting, and two pretrained routes may make it unnecessary.
        - **(a) SAM on its own:** zero-shot face masks inside the volume outline. Weights through Ultralytics (no new package); approved.
        - **(b) A surface-normal model** (DSINE, Metric3D or Depth Anything): faces from clustering the normals inside the outline, and their angles against `truth.json`. Approved as a dependency; the agent picks one by licence, size and speed and reports it.
        - **Judged** on the 12 local photos on review sheets, by the human, against the 90% target. Angles only on trial 1's 4 measured faces, so a hint, not proof, until the gym visit to measure more volumes (the human can't go yet).
        - **Then:** either one ≥ 90%: build on it. Neither: the learned-faces plan (its questions on hold until then).
        - **Results** (2026-12-05, awaiting the human's judgement of the sheets; prototypes and sheets in `backend/experiments/volume_faces/`):
          - **(a) SAM 2.1-B: fails.** It sees each volume as one object; face masks are speckled. At most 1–2 of 12 plausible, with or without a brightness stretch.
          - **(b) MoGe-2** (Microsoft, MIT code and weights; ViT-L 1.3 GB, ViT-S 140 MB), run on the whole photo with the known focal length (crops, a narrow field of view, were worse):
            - **2D faces: promising.** The normal maps separate the faces clearly on most volumes, ViT-S about as well as ViT-L; the crude k-means grouping, not the model, merges faces (103720, V01).
            - **Angles straight from the normals: not good enough.** Steep faces are squashed towards vertical (−80 → −25 to −32, −40 → −20 to −26), and the wall beside the volume is off by up to 34°. ViT-L: median error 10.3°, max 48°. ViT-S: median 9.5°, max 55°; 22 faces measured, 11 matched.
            - **Speed on the PC's CPU:** ViT-S 5.2 s per photo, ViT-L 13.5 s.
          - **V02:** `detection_ids.B` (11) outlines the plywood volume as well as the yellow one; which outline is V02 needs checking.
      - **Done when:**
        - The human's overlay notes are addressed on all 7 replays.
        - AC 1 and AC 7 hold, and AC 6 is unchanged.
        - Trial-1 face error is reported against 7c-2's (median 12.6°, max 27.3°), with the counts of ridge-built and fallback faces, overlap, coverage and the extra time per scan.
