# Design — Parallel Chapter Conversion

## Architecture Overview

1. **Worker Resolution (`resolve_worker_count`):** Computes `effective_workers` from `request.max_workers`, `num_chapters`, and `os.cpu_count()`.
2. **Engine Thread Budgeting (`KokoroONNXEngine`):** Accepts optional `intra_op_threads`. When provided, builds `onnxruntime.SessionOptions()` with `intra_op_num_threads=intra_op_threads` and `inter_op_num_threads=1`, creates `onnxruntime.InferenceSession`, and initializes `Kokoro.from_session(...)`.
3. **Hybrid Execution in `ConversionPipeline.run`:**
   - **Sequential (`effective_workers <= 1` or `len(chapters) <= 1`):** Direct in-process loop.
   - **ThreadPool (`effective_workers > 1` and injected `self._engine`):** `ThreadPoolExecutor(max_workers=effective_workers)` sharing `cancel_event` and a `threading.Lock` protecting `JobState` mutations and `_emit()`.
   - **ProcessPool (`effective_workers > 1` and default `kokoro-onnx`):** Calls `ensure_kokoro_weights()` once in the parent, opens a `multiprocessing.Manager()` for `mp_cancel_event` and `progress_queue`, spawns `ProcessPoolExecutor(max_workers=effective_workers, initializer=_init_kokoro_worker, initargs=(threads_per_worker, models_dir))`, and drains `progress_queue` + forwards `cancel_event` on a lightweight bridge thread.
4. **Atomic Cache Writes (`_write_cached_wav_atomic`):** Writes to `{key}.{os.getpid()}.{threading.get_ident()}.tmp.wav` and promotes via `os.replace()` (with cleanup if destination already exists or write fails).
5. **Parallel Chapter Export:** Runs `export_single_chapter()` in `ThreadPoolExecutor(max_workers=effective_workers)` and sorts results by `chapter.index`.
6. **CLI + Web Exposure:** Adds `--workers` in `cli.py`, `max_workers` + `default_workers`/`cpu_count` in `web/app.py`, and `workersSelect` in `index.html` / `app.js`.
