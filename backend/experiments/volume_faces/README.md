# Volume faces: pretrained-model trials (#38, slice 7c-2b, 2026-12-05)

Dev-only prototypes. Results and decisions: `docs/milestones/v0.2/38-volume-scan-trial/handover.md` (entry 2026-12-05) and the spec's 7c-2b "Trial pretrained models before labelling".

`sheets/`: the review sheets. Each MoGe row is photo | normal map | grouped faces with angles; `*_rows.json` are the per-face numbers.

## Rerun (from `backend/`, Git Bash)
The trial-1 scans (`field_captures_scans/`) are gitignored, so this runs only on the human's PC or laptop.

1. SAM: `PICK=smallest ENH=1 uv run python experiments/volume_faces/sam_faces.py <dir>/sam2.1_b.pt <out>` (Ultralytics downloads the weights).
2. MoGe needs its own venv, so the backend's dependencies stay untouched:
   ```
   uv venv --python 3.13 <env>
   uv pip install --python <env> torch torchvision --index-url https://download.pytorch.org/whl/cpu
   uv pip install --python <env> numpy scipy opencv-python-headless pillow huggingface-hub "utils3d_moge @ git+https://github.com/EasternJournalist/utils3d-moge.git@62f09d58509485564e24d5d9f6aac9ee9ebc0c37"
   uv pip install --python <env> --no-deps "moge @ git+https://github.com/microsoft/MoGe.git"
   curl -L -C - -o <dir>/moge2_vits.pt https://huggingface.co/Ruicheng/moge-2-vits-normal/resolve/main/model.pt
   ```
   The Hugging Face downloader stalled twice; `curl -C -` resumes.
3. `uv run python experiments/volume_faces/export.py <crops>`
4. `FULL=1 <env>/Scripts/python experiments/volume_faces/moge_run.py <crops> <dir>/moge2_vits.pt <normals>`
5. `FULL=1 uv run python experiments/volume_faces/normals_eval.py <crops> <normals> <out>`
