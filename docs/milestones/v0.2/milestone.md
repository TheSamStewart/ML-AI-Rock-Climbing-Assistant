# Milestone V0.2: coaching enrichment

GitHub: [milestone V0.2](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/milestone/2) · Started 2026-11-26

Status of each issue, the order of work, and what needs the human. Each issue's own docs are in its folder here (`<n>-<slug>/spec.md`, `handover.md`). A finished issue's folder moves to `completed/<n>-<slug>/`. This file changes when an issue starts, finishes or gets blocked, not after every slice.

## Goal

By the end of this milestone, the coaching AI gets richer climbing data and the user gets clearer, more visual output.

**Already in the prompt (baseline, from the wall size / hold distance feature):**
- the route: the picked holds in order and roughly where each one is
- distances between holds in cm, and the wall's height
- the wall's steepness at each hold, and where it changes during a move
- each move as how far up and how far across it goes
- the climber's height and arm span (if entered), their level and any injuries
- how accurate each measurement is
- how to coach: friendly, plain language, one move per step with a reason, never invent holds

**New in this milestone:** one issue per criterion, listed in the table below.

## Issues

| # | Issue | Branch | Depends on | Status |
|---|---|---|---|---|
| **Phase 0: finish what's in flight** |||||
| [#35](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/35) | Backend folder layout | `refactor/35-backend-folders` | | ✅ Done (docs in `completed/35-backend-folders/`) |
| [#36](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/36) | Wall measurement close-out (old slice 16) | `feat/36-wall-measurement-closeout` | | ⏳ Waiting on you |
| [#37](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/37) | Volume retrain | `feat/37-volume-retrain` | | ⏳ Waiting on you |
| [#38](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/38) | Volume scan gym trial | `feat/38-volume-scan-trial` | | ▶ In progress (2026-12-09: slice 12 done (face angles from outlines); the slice 13 gate failed on paper, right on 110448 and wrong on 104222; a controlled gym test (13b) decides whether the face plan goes on) |
| [#39](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/39) | Wall measurement docs write-up (old slice 17) | `docs/39-wall-measurement-docs` | #36 | ☐ To do |
| [#40](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/40) | Fable review (old slice 18) | `chore/40-fable-review` | #39 | ☐ To do |
| **Phase 1: measure first** |||||
| [#41](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/41) | Coaching eval and the wall described as text | `feat/41-coaching-eval` | | ☐ To do (widened 2026-12-07) |
| [#42](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/42) | Feedback button per step | `feat/42-step-feedback` | | ☐ To do |
| **Phase 2: hold data** |||||
| [#43](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/43) | Hold classification | `feat/43-hold-type` | #41 | ☐ To do · 🚩 **orientation decides the label**: read "Orientation decides the label" in Parked plans first |
| [#44](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/44) | Hold orientation | `feat/44-hold-orientation` | #43 | ☐ To do |
| [#45](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/45) | Positive / incut | `feat/45-hold-incut` | #43 | ☐ To do |
| [#46](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/46) | Hold size and shape | `feat/46-hold-size-shape` | #43 | ☐ To do |
| [#47](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/47) | Foothold identification | `feat/47-footholds` | #43 | ☐ To do |
| [#48](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/48) | Reachability check | `feat/48-reachability-check` | | ☐ To do |
| **Phase 3: volumes** |||||
| [#49](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/49) | Holds on volumes (old slices 14, 15 part 1) | `feat/49-holds-on-volumes` | #37, #41 | ⏸ Blocked · the basic part (which holds are on a volume, its size and position) moved into #41 on 2026-12-07; #49 keeps which face each hold is on and the volume's depth |
| [#50](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/50) | Volume face angles | `feat/50-volume-face-angles` | #38 | ⏸ Blocked |
| **Phase 4: derived data and output** |||||
| [#51](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/51) | Problem type | `feat/51-problem-type` | #43, #49 | ☐ To do |
| [#52](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/52) | Crux and rest | `feat/52-crux-and-rest` | #41, #43 | ☐ To do |
| [#53](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/53) | Visual step-through | `feat/53-visual-step-through` | | ☐ To do |
| **Bugs** |||||
| [#55](https://github.com/TheSamStewart/ML-AI-Rock-Climbing-Assistant/issues/55) | Whole-wall switch: only allow flips that will be applied | `fix/55-whole-wall-switch` | | ▶ In progress (agent, PR pending) |

Status key: ▶ In progress · ☐ To do · ⏳ Waiting on you · ⏸ Blocked · ✅ Done

```mermaid
flowchart LR
  i35["#35 folders"] --> i36["#36 close-out"] --> i39["#39 docs"] --> i40["#40 Fable"]
  i41["#41 eval"] --> i43["#43 hold type"]
  i43 --> i44["#44 orientation"] & i45["#45 incut"] & i46["#46 size"] & i47["#47 footholds"]
  i37["#37 retrain"] --> i49["#49 holds on volumes"]
  i41 --> i49
  i38["#38 scan trial"] --> i50["#50 face angles"]
  i43 & i49 --> i51["#51 problem type"]
  i41 & i43 --> i52["#52 crux and rest"]
```

**Why this order:**
- **The eval (#41) comes before any prompt enrichment.** Each enrichment's done-when includes "the eval score doesn't drop", so the eval has to exist first.
- **Hold type (#43) builds the classifier.** #44–#47 probably extend the same call instead of adding new ones.
- **#37 needs your data, and #38 your gym trials,** so they run alongside the other code work.
- **Volumes (agreed 2026-12-08, replacing the 2026-12-07 tap order):** #38 slice 12 (face angles from outlines, synthetic) → #38 slice 13 (the gate: hand-marked corners; failed on paper 2026-12-09) → #38 slice 13b (controlled gym test; stop if it fails) → FACE labels and retrain inside #37 alongside #38 slice 14 → #38 slice 15 (the face model in the scan) → #38 slices 11 + 16 (test volumes, gym test in Expo Go) → #50. #41 can run alongside. See #38's `face-model-and-angles-plan.md`.
- **The Fable review (#40) includes the coaching prompt.** If you'd rather its prompt changes were scored, move it after #41.
- #42 (feedback) and #53 (visual) don't depend on anything, so start them whenever suits.

## Needs from you
1. **#36:** check the bolt-pattern Settings screen on a phone, and take slab photos. Record the wall angle, a few tape distances and the phone tilt for each.
2. **#37:** correct both label sets in Roboflow (steps 3 and 6), then train on Colab (step 9).
3. **#38:** the controlled gym test (slice 13b: 2–3 volumes, straight sideways steps, level readings on every face and the wall; checklist in #38's handover). Only if it passes: add FACE labels during #37's correction pass (rules in #38's `face-model-and-angles-plan.md`, A1); then the slice 11 gym visit (scan 15–25 test volumes, level readings on each face and the wall beside it). Go thresholds: sign right on ≥ 90% of faces, median error ≤ 10° (2026-12-04), band right on ≥ 70% (2026-12-07).
4. **#41:** about 10 field captures with beta you wrote or approved (prefer some with volumes), gathered while #38 runs, and sign-off on the rubric.
5. **#43 (when it starts):** 🚩 hold definitions that include orientation (an edge facing down is an undercling, facing sideways a sidepull), written before you label the eval set. See "Orientation decides the label" under Parked plans.

## Decisions (across issues)
- 2026-11-26: workflow is milestone → one GitHub issue per criterion → one branch per issue (`<type>/<n>-<slug>`) → slices. See `docs/docs.md`.
- 2026-11-26: `architecture.md`, `testing.md`, `decisions.md` and `measurements.md` are held until the current **issue** is complete (was: feature), then updated in its last slice.
- 2026-11-28 (#38 → #36): **two wall-angle readouts until #36.** `/dev/volume-scan` uses its own no-EXIF focal fallback (26 mm on a 4:3 sensor's long side: 2884 px on the app's photos); `/detect` still uses `angle.focal_px` (2542 px), up to about 2° apart on the same photo. #38 can't change `/detect`; #36 moves `/detect` to the same fallback, checked with `eval_angle` before and after.
- 2026-11-28 (#38): **cm thresholds in `volume_scan` are an accepted exception** to "the backend works in bolt spacings": volume sizes are physical and don't scale with a gym's bolt spacing. Goes into `decisions.md` when #38 is done.
- 2026-12-07 (#38, #41, #49, #50): **the wall reaches the coaching AI as text** (human): measurements and relationships in words, in cm, in climbing terms, with how sure each value is; not raw normalised coordinates, and not a photo for the AI to judge shapes from. Unmeasured things are left out or marked unknown. #41 builds it and scores it against the current prompt.
- 2026-12-07 (#38): **volumes redesigned** (human): see "Volumes redesign" below.

## Parked plans (read before starting the matching issue)

### Volumes redesign (#38, #41, #49, #50): agreed 2026-12-07

> **Partly superseded 2026-12-08.** The "How" below (the climber taps each face) failed in #38's slice 9 (real photos: sign 7/13, band 3/14) and was dropped. Faces now come from a FACE class in #37's model, and their angles from the burst photos; see #38's `face-model-and-angles-plan.md` and the "Volumes" order under Issues. In "Who does what", #38's slices are now 12–16. The priorities and the #41 / #49 / #50 roles still stand, with "tap" read as "the model's face outline".

**What the coaching AI gets, in priority order (human):**
1. Each face and its band: steep slab (< −45°), slab (−45..−15°), vertical (−15..+15°), overhang (+15..+45°), roof (> +45°). Enough to know stand vs smear vs underside; exact degrees aren't needed.
2. The holds on the volume, which face each is on and where, and which way each pulls.
3. The volume's size and position on the wall.

**How:** the climber taps once per face after the burst scan; each tap grows into the face's outline, and the scan measures its angle. No Claude API call for faces (human: keep API use to what's necessary). Automatic face finding stopped after three weeks; research found no method that does it reliably from a phone (sources in #38's handover, 2026-12-07). Native AR (ARKit dev build) is deferred: it fixes camera poses, which aren't the blocker.

**Who does what:** #38 slices 9–11 (tap test, tapping in the app, gym visit); #41 the text format with what's already measured (volume size, position, holds on it); #49 which face each hold is on (its centre inside the face's outline) and the volume's depth; #50 face bands into the text. Hold pull direction: decided at #44, preferably inside the existing coaching call or by a tap rather than an extra Claude call.

### Hold type (#43, and probably #44–#47): discussed 2026-11-24

**Why not retrain YOLO:** you tried hold types as YOLO classes originally, and the model got easily confused (it has to find holds *and* sort them at once). YOLO already finds the holds, so naming them is a separate, easier job for a vision model.

**Option A (recommended first):** give the existing coaching call the photo with the picked holds numbered on it (like `field_captures/*/overlay_1.jpg`), plus close-up crops of each picked hold from the full-resolution photo. The prompt asks the coaching model to work out each hold's type.
- No new pipeline step, and under 1p per analysis for the extra image.
- Best context: whether a hold is a foothold or a handhold depends on the route and the climber, not the hold alone, and the coaching model already has the route, distances and angles.
- Downside: the types live only inside the coaching answer, so the app can't show them and we can't measure them.

**Option B (if types are wanted in the app or measured):** a separate classifier call before coaching.
- Use Claude Haiku 5.5 ($0.10 / $0.50 per million tokens; about 0.1p per photo). Sonnet 5.5 would be about 2p.
- One request per photo, with the numbered image plus crops.
- Structured outputs (`output_config.format`, JSON schema) with the type as a fixed list: crimp, jug, sloper, pinch, pocket, edge, volume, other; plus a size.
- The result goes into the worker payload like the other fields.

**Orientation decides the label** (human, 2026-12-01; important for #43–#47):
- What a hold *is* depends on which way it faces on the wall, not just its shape. The same plastic can be a different hold once it's turned. For example, an edge facing down is an undercling, and one facing sideways is a sidepull.
- So a hold's type can't be decided without its orientation. #43 (type) and #44 (orientation) should come out of the same call, and the hold definitions should say, for each type, which orientations it covers.
- **How to apply:** write the hold definitions (the label list and what each means) with orientation in them before labelling the eval set. Have the classifier see the hold on the wall, in a crop that keeps the wall's up direction (no rotation), with the wall angle given. Re-check the order #43 → #44 at `/start-issue` for #43: they may be one issue.

**Needed either way:**
- **Keep the photo.** The server drops it after `/detect` (only detections and scale are cached in Redis). Either cache it, or a downscaled copy plus crops, for the same 1 hour, or have the app send it again.
- **Send crops of the picked holds.** In a full-wall image shrunk to about 1,500 px, a small crimp is only 20–30 px.
- **Run an eval before trusting it.** You label the hold types on about 10 field captures. Compare Haiku and Sonnet on them, and option A's answers too. Only pick Haiku if it holds up.
- **Read the `claude-api` skill before writing the calls,** for current model ids, structured outputs and image inputs.

Since #43 now needs measured accuracy and the eval, **option B fits the new criteria better**. Decide at `/start-slice` on that issue.
