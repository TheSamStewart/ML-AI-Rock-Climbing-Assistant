# Volume faces: MoGe-2 normals (#38)

Dev-only prototypes. The 2026-12-05 trial results are in `docs/milestones/v0.2/38-volume-scan-trial/handover.md` (entry 2026-12-05). Since the 2026-12-07 redesign, faces come from the climber's taps; slice 9 tests whether MoGe's normal map is needed to grow a tap into a face outline (option b) or the scan's own 3D points are enough (option a). SAM and the ViT-L runs were dropped on 2026-12-07.

`sheets/`: the ViT-S sheets the human reviewed on 2026-12-06. Each row is photo | normal map | k-means faces with angles; `moge_vits_rows.json` holds the per-face numbers. The k-means grouping and MoGe's own angles are not used any more.

## Rerun (from `backend/`, Git Bash)
The trial-1 scans (`field_captures_scans/`) are gitignored, so this runs only on the human's PC or laptop.

1. MoGe needs its own venv, so the backend's dependencies stay untouched:
   ```
   uv venv --python 3.13 <env>
   uv pip install --python <env> torch torchvision --index-url https://download.pytorch.org/whl/cpu
   uv pip install --python <env> numpy scipy opencv-python-headless pillow huggingface-hub "utils3d_moge @ git+https://github.com/EasternJournalist/utils3d-moge.git@62f09d58509485564e24d5d9f6aac9ee9ebc0c37"
   uv pip install --python <env> --no-deps "moge @ git+https://github.com/microsoft/MoGe.git"
   curl -L -C - -o <dir>/moge2_vits.pt https://huggingface.co/Ruicheng/moge-2-vits-normal/resolve/main/model.pt
   ```
   The Hugging Face downloader stalled twice; `curl -C -` resumes.
2. `uv run python experiments/volume_faces/export.py <crops>`
3. `FULL=1 <env>/Scripts/python experiments/volume_faces/moge_run.py <crops> <dir>/moge2_vits.pt <normals>`
4. `FULL=1 uv run python experiments/volume_faces/normals_eval.py <crops> <normals> <out>`
