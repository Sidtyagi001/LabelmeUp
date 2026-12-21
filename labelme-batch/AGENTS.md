# AGENTS.md — labelme-batch (labelme 5.4.1 + built-in Batch menu)

**READ `docs/PROGRESS.md` FIRST.** It has the current phase state and the single
`NEXT ACTION` line. Then read `docs/DECISIONS.md` and `docs/FEATURES.md`.

## What this repo is
- Upstream [labelme](https://github.com/wkentaro/labelme) pinned at tag `v5.4.1`
  (branch `batch-features`).
- `reference/NewVersionlabelmesupport_padded.py` is the user's standalone PyQt5
  reference script. It is **read-only reference**: never import it, never run it
  from the app, never modify it. All of its batch features are re-implemented as
  native labelme code in `labelme/batch/`.

## Project rules (non-negotiable)
1. Work in phases (see `docs/PROGRESS.md`). After each phase: run tests, run the
   smoke test, commit `phase N: ...`, update docs. If tests fail, fix first.
   Never skip ahead.
2. Only minimal hooks in `labelme/app.py` (add the "Batch" menu). Do not change
   existing labelme behavior. All new code lives in `labelme/batch/`:
   - `labelme/batch/core.py` — Qt-free logic (pure functions over shape dicts
     and file paths). Must not import Qt/qtpy/PyQt.
   - `labelme/batch/ui.py` — dialogs, actions, menu wiring, crash-safe wrappers.
3. Crash safety:
   - Every Batch action runs inside try/except, shows a `QMessageBox` and logs
     the error; exceptions never propagate out of a Batch action.
   - Before writing any JSON: timestamped backup in
     `<folder>/.labelme_batch_backup/`, atomic write (temp file + `os.replace`),
     and validate the JSON reloads.
   - Every destructive operation offers a dry-run preview with counts and a
     confirm dialog.
   - Skip and report corrupt/missing JSON instead of failing.
   - Use labelme's own `LabelFile` / `Shape` classes and JSON schema
     (`version`, `flags`, `shapes`, `imagePath`, `imageData`, `imageHeight`,
     `imageWidth`, `otherData`); never invent a format.
4. Long operations use a cancellable `QProgressDialog`.
5. Platform: Windows 10, PowerShell (primary). Shell scripts (`run.sh`) are for
   Linux/macOS. Everything lives inside `labelme-batch/`.

## Environment
- OS: Windows 10 (10.0.19044), PowerShell 5.1.
- Python: `.venv` created with `uv` using CPython **3.11.16** (system Python is
  3.15, uv's 3.14, and a broken 3.10 registry entry; 3.11 chosen for wheel
  availability + `distutils` needed by upstream `setup.py`).
- **onnxruntime pinned to 1.19.2**: onnxruntime 1.32.0 crashes with an access
  violation on this machine when imported after PyQt5 (which labelme does in
  `app.py` -> `ai` -> `efficient_sam`). Upstream requires
  `onnxruntime>=1.14.1,!=1.16.0`, so 1.19.2 satisfies it. Do NOT upgrade it.
- Env for headless runs: `$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"`.
- Upstream test data are Unix symlinks. Windows without symlink privilege checks
  them out as text pointers; they were materialized as real copies (recorded in
  `docs/VERIFY.md`). If they ever revert to pointers, copy the targets in
  `examples/` over them again.

## How to run / test (from `labelme-batch/`, PowerShell)
```powershell
# launch GUI
.\run.bat
# or: .\.venv\Scripts\python.exe -m labelme

# version
.\.venv\Scripts\python.exe -m labelme --version

# offscreen MainWindow smoke test
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
.\.venv\Scripts\python.exe tests/smoke_mainwindow.py

# full test suite
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
.\.venv\Scripts\python.exe -m pytest tests -q

# batch core tests only
.\.venv\Scripts\python.exe -m pytest tests/batch -q

# byte-compile check
.\.venv\Scripts\python.exe -m compileall -q labelme
```
If adding packages: `uv pip install --python .venv/Scripts/python.exe <pkg>`.
(Note: uv prints progress to stderr which PowerShell shows as red
`NativeCommandError`; check the real exit code / result, not the colour.)

## Layout of new code
- `labelme/batch/__init__.py` — addon registration entry (`attach_batch_menu(win)`).
- `labelme/batch/core.py` — Qt-free core.
- `labelme/batch/ui.py` — Qt actions/dialogs.
- `tests/batch/` — pytest tests for the core (and Qt tests for UI).
- `tests/smoke_mainwindow.py` — offscreen smoke test (extends in Phase 4 to drive
  every Batch action).
- `docs/` — PROGRESS, DECISIONS, FEATURES, VERIFY, MANUAL_TEST.
- `reference/` — user's original script (read-only).

## Repo hygiene
- Branch `batch-features`, one commit per phase: `phase N: <summary>`.
- Do not commit `.venv/` or `.labelme_batch_backup/` (gitignored).
- Keep docs current at the end of each phase so another agent can resume.
