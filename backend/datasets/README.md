# Hold datasets

Local copies of every climbing-hold dataset found on the dev machine (2026-12-10). Only this README is tracked in git (see `.gitignore`); the copies came from zips in `C:\Users\samst\Downloads\`, which are still there.

Roboflow image names `<stem>_jpg.rf.<hash>.jpg` are Roboflow re-encodes. The stems `climbing-detection-bj3mn-gwhka_*` and `climbing-route-detection-slise-z8djc_*` show that those images were cloned from two public Roboflow Universe projects. No licence for those upstream projects was found locally.

## cvat/
- Source: `Downloads\Climbing Hold Annotation.zip`, a CVAT project backup dated 2026-03-04 (`task_0/data`, `task_1/data`). Annotations: `Downloads\project_372104_annotations_2026_04_11_18_01_49_cvat for images 1.1.zip`, which is the newest CVAT export found.
- `images/` holds 53 originals at full CVAT upload resolution (600x442 up to 5269x3513), not augmented:
  - `training_1`…`training_46`. `training_36` is `.jpeg`; 38 and 43 are `*_converted.jpg`.
  - `negative_1`…`negative_7` (task "7Negatives").
  - `training_8` is byte-identical to `training_17`.
- `annotations.xml` (CVAT for images 1.1, updated 2026-04-11) covers 48 images: training_1–46 except 4, 8, 13, 18 and 29, plus all 7 negatives. Its polygons:
  - Hold 3289, Unknown 348, start_tag 329, Macro 224, Volume 174, Downclimb 80.
  - The Hold `Grip-Type` attribute gives Jug 1147, Crimp 970, Jib 641, Sloper 210, Pinch 130, Edge 119, Pocket 72.
  - Holds also carry an `Orientation` attribute.
- Not copied:
  - `HoldBackup.zip` and `HoldBackup (1).zip` (2026-03-31). They hold the same 48 images, but every Grip-Type is the default Jug.
  - The YOLO 1.1 and Ultralytics exports of project 372104. Their label files are empty.
- Licence: none (own photos/annotations).

## roboflow_2000_corrections/
- Source: `Downloads\2000_corrections.v1i.yolov8.zip`. Roboflow `sams-workspace-jh6zp/2000_corrections-hubd1` v1, exported 2026-11-19.
- 1949 images (train 1785 / valid 140 / test 24), 640x640. YOLOv8 polygon labels. Classes: Hold, Marker, Volume.
- Not augmented (README: "No image augmentation techniques were applied"). All images come from the two Universe projects above.
- Licence: data.yaml says `Private`. `README.roboflow.txt` was copied.
- Not copied: the four `2000_corrections*-Reassigned for Labeling*.coco.zip` exports (May–June 2026). They are older COCO subsets of 50–99 images from this project.

## roboflow_seg_2/
- Source: `Downloads\seg_2.v1i.yolov11.zip`. Roboflow Universe `afghansamuel2-gmail-com/seg_2-c1tbz` v1, exported 2026-09-29.
- 244 images (train 171 / valid 49 / test 24), stretched to 432x432. YOLOv11 polygon labels. Classes: HOLD, VOLUME. These are the same classes as the detector checkpoint.
- Not augmented. Contents: 200 Universe images, 41 CVAT `training_*` images (the 41 annotated ones) and 3 negatives, all re-encoded and resized.
- Licence: CC BY 4.0 (`README.dataset.txt`, `README.roboflow.txt`).

## roboflow_my_first_project_v1/
- Source: `Downloads\My First Project.v1-44augmented23_04.yolo26.zip`. Roboflow Universe `sams-workspace-23ppo/my-first-project-pwb2d` v1, exported 2026-04-23.
- 440 images (train only), 640x640, made from the CVAT `training_*`/`negative_*` images. YOLO26 polygon labels. Classes: Downclimb, Hold, Macro, Unknown, Volume, start_tag.
- Augmented 10x: flips, crop, brightness/exposure, noise, adaptive equalisation.
- Licence: CC BY 4.0 (`README.dataset.txt`).

## roboflow_my_first_project_v2/
- Source: `Downloads\My First Project.v2-augmented23_04.yolo26.zip`. Same project, v2, exported 2026-04-23.
- 323 images (train 310 / valid 9 / test 4), 640x640. Same classes and format as v1.
- Augmented 10x (train split). The source images are CVAT images.
- Licence: CC BY 4.0 (`README.dataset.txt`).

## roboflow_2000_corrections_corrected/
- Source: `Downloads\2000_corrections_corrected.v1i.yolo26.zip`. Roboflow `sams-workspace-23ppo/2000_corrections_corrected` v1, exported 2026-05-05.
- 491 images (train 470 / valid 11 / test 10), 640x640. YOLO26 polygon labels. Classes: Hold, Marker, Volume.
- Augmented 10x: horizontal flip, brightness/exposure, noise, histogram equalisation. The source images are Universe images.
- Licence: data.yaml says `Private`.

## roboflow_100_trainig_2/
- Source: `Downloads\100_trainig_2.v1i.yolov8.zip`. Roboflow `sams-workspace-jh6zp/100_trainig_2` v1, exported 2026-11-19.
- 720 images (train 690 / valid 20 / test 10), 640x640. YOLOv8 polygon labels. Classes: Hold, Marker, Volume.
- Augmented 10x: flips, 90° rotations, crop, rotation, shear, brightness/exposure, noise. The source images are Universe images.
- Not copied: `100_trainig_2.v1i.yolov11.zip` and `100_train_v5_colab.zip`. Their image CRCs are identical to this export.
- Licence: data.yaml says `Private`.

## roboflow_50_training_1/
- Source: `Downloads\50_training_1.v1i.yolov11 (1).zip`. Roboflow `sams-workspace-jh6zp/50_training_1` v1, exported 2026-06-04.
- 365 images (train 350 / valid 10 / test 5), 432x432. YOLOv11 polygon labels. Classes: Hold, Marker, Volume.
- Augmented 10x: flips, rotations, crop, shear, brightness. The source images come from `climbing-detection-bj3mn` only.
- Not copied: `50_training_1.v1i.yolov11.zip`. It has the same images and no data.yaml.
- Licence: data.yaml says `Private`.

## climbing_labels_backup/
- Source: `Downloads\climbing_labels_backup (4).zip` (2026-06-09), the newest of five backups.
- `labels/` holds 2049 YOLO polygon label files and no images.
  - 1949 stems match `roboflow_2000_corrections` images. Spot-checked content differs from that export's labels.
  - The other 100 (52 `climbing-detection-bj3mn`, 48 `climbing-route-detection-slise`) have no matching images on disk.
- Licence: none found.

## Public Roboflow Universe downloads (2026-12-10, via the API; licences read from the API)

| Folder | Source | Version | Licence | Format | Classes | Augmented |
|---|---|---|---|---|---|---|
| `roboflow-rock-climbing` | university-of-maine/rock-climbing | 8 | MIT | COCO boxes | Jug, Foothold, Crimp, Sloper, Pinch, Edges, Hand-holds, Pocket | No (auto-orient only, full resolution) |
| `roboflow-hold-classification` | capstone-kz2o9/hold-classification | 1 | CC BY 4.0 | COCO boxes | crimp, pinch, jug, pocket, foot, sloper | No (resized) |
| `roboflow-climbingholddetection-5pem8` | patrick-4jkja/climbingholddetection-5pem8 | 1 | CC BY 4.0 | COCO boxes | Crimp, Jug, Sloper, Pinch, Pocket | Train split yes (rotate, shear); valid/test no |
| `roboflow-clinbingholdtype` | personal-9wu84/clinbingholdtype | 1 | CC BY 4.0 | folder per class (crops) | Crimp, Foothold, Jug, Sloper, Pinch, Pocket, Other | Train split yes (rotate, flip); valid/test no |

CC BY 4.0 needs attribution to each dataset's author. Rotated or flipped copies make facing labels wrong: use only valid/test images for facing from the two augmented sets. Each folder has a `source.json` with the URL and version.
