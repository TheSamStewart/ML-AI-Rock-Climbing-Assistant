# Plan: a face model and face angles from the burst (#38, with #37)

Status: **agreed 2026-12-08** (spec decision "Face model and face angles"; slices 11–16). Answers: through holds; labels in #37; ~3 h accepted; the scan instruction in plain words, no measurements; downward faces pressed with a foot are "no". Changed on agreement: no per-corner `corner_hidden` tag in Roboflow (it can't carry one); slice 13 (B2) keeps a guessed flag.

## Why this plan
- Slice 9 (taps) failed: right face, wrong angle. The burst's 3D points on plain faces are the weak part, not the camera poses (COLMAP test).
- Slice 9b (Claude judges faces) failed: Opus found 3/12 "stand" answers.
- What hasn't been tried: a face's **edges and corners** are high-contrast and do match between photos. If a model outlines each face in every burst photo, the face's plane follows from geometry, without texture.

## Research summary (2026-12-07, two research agents; sources at the end)

**Model**
- **Retrain the current YOLO26m-seg with a third class, FACE.** One model, one dataset, one CPU pass.
- **Set `overlap_mask=False` when training.** With the default (`True`), Ultralytics merges all masks into one index image, smallest on top (verified in `data/utils.py`). Faces would take almost all of their volume's pixels, and the VOLUME target would shrink to the seams. This already cuts every hold out of its volume's mask today. `False` uses more GPU memory; we already train at batch 1.
- **Outline faces through the holds (amodal):** draw each face as the polygon of its true corners, as if no holds were on it.
  - Faces are flat polygons, so the hidden part follows from the visible edges.
  - The geometry needs the corners, and only the amodal shape gives them.
  - It's quicker to label (3–6 clicks per face) and more consistent than tracing around holds.
  - Mark a face whose corner is hidden under a hold with a `corner_hidden` tag, so that corner can count for less.
- **Don't trust the mask edge for geometry.** YOLO's masks are coarse (about 4 px at its working size). Refine: fit straight lines to each face mask's edges on the full-resolution crop, intersect them for the corners, and skip edge stretches touching a HOLD mask.
- **Data:** about 350 volumes × 2–3 visible faces ≈ 800–1,000 FACE outlines. That should be enough for a useful first model; Ultralytics' production guide is 10,000 per class, so expect rough edges (hence the refinement above). Label faces on **every** image with a volume: partly labelled images teach the model that unlabelled faces are background.
- **The 640×640 legacy images** are fine for teaching what a face is, but too small to measure corners. Geometry always uses the full-resolution photos.

**Rejected model options**

| Option | Why not |
|---|---|
| A whole new model (Mask2Former, OneFormer) | Same labels; slower on CPU (seconds per image), heavier on Colab. Somewhat sharper masks, not worth it |
| A separate face model on each volume crop | A second dataset export and an extra pass per volume; the line-fit refinement gives most of its benefit |
| A corner (keypoint) model, YOLO-pose | Fixed number of corners per face, and corners on symmetric faces get swapped. Kept as a later option: the amodal polygons double as its labels |
| SAM 2 / SAM 3 without training | Merges same-colour faces split only by shading. Useful as a labelling aid only |
| Line / junction models (HAWP, L-CNN, DeepLSD) | A separate pipeline, and hold edges add clutter. Possible later step to snap corners |
| Plane models (PlaneRCNN, PlaneRecTR) | Trained on rooms. PlaneRCNN is non-commercial |

No prior work segments volume faces; roof-plane segmentation from aerial photos is the closest, and it follows the same pattern: segment each plane, then extract its corners.

**Angles**
- **A face whose base edge touches the wall** (pyramids, wedges, side faces of prisms and boxes) **is a hinge.**
  - The base edge lies on the wall, which the bolt grid already fixes, so its position in 3D comes from the photo alone.
  - Only one unknown is left: how far the face swings about that edge.
  - Solve it by warping each burst photo's face outline into the photo for each candidate angle, and keeping the angle where the outlines agree best. That is a 1-D search, and it uses the face's whole outline, not just 3 corners.
  - This is plane-sweep stereo restricted to one face and one unknown (Sinha et al. 2009; PlaneMVS).
- **A face with no wall edge** (the front of a box or hex prism): the same fit with all 3 plane unknowns, started from its triangulated corners.
- **Expected accuracy** (simulation, median error; f = 2884 px, 6 photos, corners off by 2–5 px):

  | Distance | Step | Face | Hinge method |
  |---|---|---|---|
  | 1 m | 10 cm | 10 cm | 2–4° |
  | 2 m | 20 cm | 30 cm | 2–4° |
  | 2 m | 10 cm | 10 cm | 10–16° ✗ |
  | 3 m | 20 cm | 60 cm | 2.5–4° |
  | 3 m | 10 cm | 30 cm | 8.5–14° ✗ |

  Rule of thumb: error grows with distance squared and falls with the step and the face size. So: **within 2 m, a step of at least 20 cm, faces of at least about 20 cm.**
- **The simulation is optimistic:** it assumes random corner errors (real masks are biased and broken by holds), no hidden corners, and an exact wall plane.
- **The big unknown is camera rotation error.** If the burst poses are off by about 1° at random, the method fails beyond 1 m. The COLMAP test suggests they're better than that, but **the real rotation error hasn't been measured.** Stage B2 measures it first.
- **One photo alone can't give the angle.** Every hinge angle draws the same outline. A known shape (for example "regular pyramid") makes it solvable, but a 3 cm off-centre apex gives about 6° error. Low-confidence fallback only.
- **Native AR (development build) doesn't help:** we already have poses, and ARKit/ARCore only detect horizontal and vertical planes. LiDAR (Pro iPhones only) could add an independent check later. **Stay in Expo Go.**
- **Confidence per face:** how sharply the outline agreement peaks, and how much the angle varies between photos. A face seen almost edge-on in every photo, or whose top is seen in only one photo, is marked unmeasured.

## The plan: four streams in parallel

```
A. Labels and training (human + agent, #37)  ──────────────┐
B. Angle code (agent, #38): synthetic → hand-marked real ──┼──► D. App test at the gym (Expo Go)
C. Test data (human): gym volumes with level readings ─────┘
```

### A. Face labels and retraining (lives in #37)
1. **Labelling rules** (agent writes them into #37's spec):
   - One FACE polygon per visible face, corners on the true corners, through holds.
   - **Every flat part is its own face** (human, 2026-12-09). Where the surface bends, that's a new face, even if it looks like one side of the volume. In slice 13, 110448's "bottom" marked as one face was really 3 and gave a 17° error; split, the middle one was 1.8° off.
   - ~~`corner_hidden` tag where a corner is guessed.~~ No per-corner tag (spec decision: Roboflow polygons can't carry one); guess the corner and label the face the same way.
   - Every face on every image with a volume.
   - Don't label a face you can't see.
   - **Side views too** (human, 2026-12-09): the burst photos see volumes from 10–45° to the side, and the model has to outline faces there as well as in the straight-on photo. About a quarter of the FACE images are side views (about 25 of round 1's 100; agent's proportion): burst frames, or photos taken a step or two to the side. **Never from the test volumes:** not 104222 or 110448 (slice 15 judges the model on them), not the 13b volumes, not slice 11's.
2. **Label while correcting** (human): add FACE polygons during the HOLD/VOLUME correction pass in Roboflow you already have to do, so each image is opened once. Click the corners; Smart Select (SAM) is slower for this because of the notches around holds.
3. **Labelling in rounds:**
   - Label about 100 volume images first.
   - The agent trains a quick face model, or uses the round-1 Colab run, to draft the rest.
   - The human corrects the drafts.
   - Estimate: about 1,000 faces × about 10 s each ≈ 3 h, on top of #37's corrections.
4. **Training** (agent writes the notebook, human runs it on Colab):
   - Start from the current `best.pt`, with 3 classes and `overlap_mask=False`; imgsz 1024, batch 1, as now.
   - The held-out test set is as in #37, and none of the gym-test volumes (stream C) are trained on.
5. **Pass criteria:** #37's checks for HOLD/VOLUME must be no worse, since `overlap_mask=False` changes their training too. Plus, for FACE on the test set:
   - face recall;
   - mask IoU;
   - corner error in px after the line-fit refinement, at full resolution.
6. **Fallback:** if face labelling falls behind, retrain HOLD/VOLUME first (#37 as planned) and add FACE in a second run.

### B. Angle code (lives in #38; the agent builds it while A runs)
- **B1 Synthetic.**
  - `synth.py` already renders bursts and knows every face's corners, so it can produce each photo's face polygons, with noise added to stand in for model error.
  - Build `faces_from_masks` (hinge solve, free-plane solve, face matching across photos, confidence), as plain functions in `wall_analysis/`.
  - **Done when:** on synthetic sweeps within 2 m, with a ≥ 20 cm step, ≥ 20 cm faces and 3 px noise, median ≤ 5° and every face within 10°; hidden-corner and edge-on cases are marked low-confidence.
  - The Tester writes the tests from the spec.
- **B2 Real, hand-marked ("a perfect model").**
  - The human marks each face's corners in 3–4 burst photos of the two measured trial scans (104222 and 110448: 5 faces with level readings), with a checker like `check_markers.py`, about 15–30 min.
  - The code runs on those outlines with the scan's real poses.
  - **This answers the big unknown before any model exists:** do real poses and real outlines give angles within the targets? It also measures the real camera rotation error.
  - **Done when:** sign right on all 4 faces ≥ 10° off vertical and median ≤ 10°. **If it fails here, stop and rethink before more labelling.**
- **B3 Into the scan.**
  - `scan_volume` takes face outlines per photo, replacing the automatic sweep faces, and returns each face's angle, band and confidence.
  - The old automatic face code is removed at the issue's end (see handover "Final clean-up").
  - The endpoint keeps returning the wall angle.
- **B4 With the model.**
  - The backend runs the trained model on the photo and each burst photo (volume crop, full resolution) and feeds B3.
  - **Speed:** one extra YOLO pass per burst photo. YOLO is about a quarter of today's `/detect` wait, so expect **about +0.5–1 s per burst photo, roughly +3–8 s per scan (unmeasured).** It runs in parallel with the existing line-up work; it gets measured in B4 and flagged if it's large.
- **Speed check across B:** the hinge search is 1-D on a few outlines and should take well under a second (to be measured).

### C. Test data (human, alongside A and B)
- **Volumes:** 15–25 volumes, never used for training. More than one gym if possible, mixed shapes, slab and overhang walls.
- **For each volume:**
  - the normal photo, then the burst, stepping **20–40 cm sideways within 2 m**;
  - a level reading on every face and on the wall beside it (+ overhang / − slab);
  - stand / smear / no per face, later in `check_markers.py`.
- **Settings:** bolt spacing set to 25 cm in the app (trial 1 was sent at 20 cm by mistake).
- **Also:** extra photos of volumes from other gyms for training (stream A), kept separate from the test volumes.
- **Before going:** settle the smear-vs-no question from 9b, so the answers are consistent.

### D. The whole thing at the gym (Expo Go)
- **App:**
  - after the scan, faces drawn in colour with their band and angle, plus a confidence ("unmeasured" when low);
  - the scan screen tells the user to stand within 2 m and step 20–40 cm sideways;
  - **the wall-angle readout stays.**
- **Go / no-go** on stream C's volumes, with the thresholds already agreed: sign right on ≥ 90% of faces, median error ≤ 10°, band right on ≥ 70%.
- **A development build only if Expo Go blocks something.** Nothing found so far does.

## Order and what waits on what
1. Now: B1 (agent), A1–A2 labelling round 1 (human), C planning.
2. **B2 is the gate.** If hand-marked faces don't give good angles on real scans, stop and rethink before the bulk of the labelling.
3. Then A3–A5 (labelling rounds, training) alongside B3.
4. B4 once a model exists. Then the gym session (C and D together where possible).

## Decisions needed from the human
1. **Go on this plan, and on its ordering with B2 as the gate.**
2. **Faces drawn through holds (amodal)**, as recommended, or around them.
3. **Face labels inside #37** (one labelling pass; #37's scope widens to 3 classes, and its pass criteria add FACE), or a new issue.
4. **The roughly 3 h of extra labelling**, and the order: round 1 of about 100 images first.
5. **The scan instruction "within 2 m, step 20–40 cm"**, which changes what the climber is asked to do.
6. **The smear-vs-no question from 9b:** are downward faces you'd press a foot against "smear" or "no"?

## Sources
- Ultralytics mask merging: https://raw.githubusercontent.com/ultralytics/ultralytics/main/ultralytics/data/utils.py ; settings: https://docs.ultralytics.com/usage/cfg/ ; data guidance: https://docs.ultralytics.com/yolov5/tutorials/tips_for_best_training_results/ ; keypoints: https://docs.ultralytics.com/datasets/pose
- Amodal segmentation: https://arxiv.org/pdf/1604.08202 ; survey https://arxiv.org/pdf/2207.02062
- Roof planes: https://arxiv.org/pdf/2605.26370 ; https://elib.dlr.de/204005/1/1-s2.0-S0924271624001758-main.pdf
- Roboflow Smart Select (SAM 3): https://docs.roboflow.com/changelog/explore-by-month/november-2025/use-sam-3-in-smart-select
- Licences: PlaneRCNN https://github.com/NVlabs/planercnn (CC BY-NC-SA) ; PlaneRecTR https://github.com/SJingjia/PlaneRecTR ; SAM 2 https://github.com/facebookresearch/sam2 ; HAWP https://github.com/cherubicXN/hawp ; DeepLSD https://github.com/cvg/DeepLSD
- Piecewise-planar stereo: https://snsinha.github.io/proj/PlanarStereo/index.html ; PlaneMVS https://arxiv.org/abs/2203.12082 ; lines in SfM https://core.ac.uk/download/49303349.pdf
- AR: ARKit plane detection https://developer.apple.com/tutorials/data/documentation/arkit/arworldtrackingconfiguration/planedetection-swift.struct.md ; ARCore https://developers.google.com/ar/develop/fundamentals ; LiDAR accuracy https://pmc.ncbi.nlm.nih.gov/articles/PMC10939328
