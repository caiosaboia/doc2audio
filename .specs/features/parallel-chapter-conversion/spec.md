# Feature Specification — Parallel Chapter Conversion

**Feature**: `parallel-chapter-conversion`
**Status**: Approved
**Approved**: 2026-11-30 - user: "pode prosseguir, e também adicione a nova skill ao antigravity 2.0 (a versão desktop)"

## Problem Statement

Multi-chapter books in `doc2audio` synthesize chapters sequentially in a single loop (`ConversionPipeline.run`) and export individual chapter audio files sequentially via FFmpeg. Parallelizing chapter synthesis and chapter export reduces wall-clock conversion time on multi-core CPUs while preserving chapter ordering, cache integrity, and pause/resume semantics.

## User Stories

### US-1 — Faster Multi-Chapter Audiobook Conversion (P1)
As a user converting multi-chapter books, I want chapters synthesized and exported in parallel across CPU cores so total conversion time drops significantly without losing chapter order or cache safety.

### US-2 — Configurable Parallelism in CLI and Web UI (P2)
As a user with varying CPU and RAM budgets, I want sensible automatic worker sizing by default plus an explicit `--workers` CLI flag and Web UI selector so I can tune concurrency when needed.

## Out of Scope

- Splitting a single-chapter document into sub-chapter parallel batches (single-chapter documents execute directly without pool overhead).
- Distributed multi-machine or GPU-cluster synthesis.
- Parallelizing multiple simultaneous Web UI jobs in `_executor` (remains 1 active job at a time to prevent CPU thrashing).

## Assumptions & Open Questions

- Host CPU exposes `os.cpu_count()` (fallback `1` if `None`).
- Windows uses `spawn` for `multiprocessing`, so process workers must be top-level picklable functions and weights must be downloaded before spawning workers.
- `libespeak-ng` inside `kokoro-onnx` is not thread-safe within one process; process isolation is required for concurrent `kokoro-onnx` synthesis.
- Open questions: none (all decisions resolved in `context.md`).

## Implicit-Requirement Dimensions

- **Input validation & bounds:** `max_workers` bounded to `1..16` (or `None` for Auto). Covered by `PAR-01` and `PAR-08`.
- **Concurrency / ordering:** Race-free SHA-256 cache writes and deterministic chapter ordering in output and state. Covered by `PAR-04` and `PAR-05`.
- **Failure / partial-failure states & state-transition integrity:** Pause/cancel halts pending and in-flight workers cleanly into `PAUSED` preserving cached chunks. Covered by `PAR-06`.
- **Idempotency / retry / duplicate handling:** Identical chunk keys across chapters write atomically without corruption or `FileNotFoundError`. Covered by `PAR-04`.
- **Remaining dimensions:** Auth boundaries, data lifecycle, and external-dependency circuit breakers are N/A because `doc2audio` is a local single-user offline application.

## Requirements

### PAR-01 — Worker Auto-Tuning and Bounds (P1)

1. WHEN `request.max_workers` is `None` THEN the system SHALL compute `effective_workers = min(num_chapters, min(4, max(1, (os.cpu_count() or 1) // 4)))`.
2. WHEN `request.max_workers` is an integer between `1` and `16` THEN the system SHALL compute `effective_workers = min(num_chapters, request.max_workers)`.
3. IF `request.max_workers` is less than `1` or greater than `16` THEN the system SHALL reject the request with a validation error.

### PAR-02 — Single-Chapter Direct Execution (P1)

1. WHEN a document produces `1` chapter or `effective_workers == 1` THEN the system SHALL synthesize chunks sequentially in the current process without creating a `ProcessPoolExecutor` or `ThreadPoolExecutor`.

### PAR-03 — Hybrid Parallel Chapter Synthesis (P1)

1. WHEN a document has `2` or more chapters and `effective_workers > 1` and the engine is the default `kokoro-onnx` without an injected instance THEN the system SHALL synthesize chapters concurrently using `ProcessPoolExecutor(max_workers=effective_workers)` with each worker configured to `intra_op_num_threads = max(1, cpu_count // effective_workers)` and `inter_op_num_threads = 1`.
2. WHEN a document has `2` or more chapters and `effective_workers > 1` and a `TTSEngine` instance is injected THEN the system SHALL synthesize chapters concurrently using `ThreadPoolExecutor(max_workers=effective_workers)`.

### PAR-04 — Race-Free SHA-256 Chunk Cache (P1)

1. WHILE multiple workers synthesize chunks concurrently, the system SHALL write each newly synthesized chunk to a unique temporary file containing process and thread identifiers before atomically replacing `{key}.wav` so duplicate chunk keys never fail or corrupt audio files.

### PAR-05 — Deterministic Ordering and Thread-Safe Progress (P1)

1. WHEN chapters finish out of order during parallel synthesis THEN the system SHALL emit `chapter_audios`, `state.chapters`, the packaged audiobook, and `state.chapter_files` strictly sorted by ascending `chapter.index`.
2. WHILE parallel synthesis runs, the system SHALL update `state.completed_chunks`, `state.chapters[pos].completed_chunks`, `state.chapters[pos].audio_ready`, and `state.progress_percent` under synchronization without lost updates.

### PAR-06 — Parallel Pause and Resume (P1)

1. WHEN `cancel_event` is set during parallel synthesis THEN the system SHALL cancel pending chapters, stop in-flight workers after their current chunk, keep all already-cached chunks on disk, and return `state.status == JobStatus.PAUSED` with `state.error is None`.
2. WHEN a paused parallel job is resumed THEN the system SHALL reuse all cached chunks without re-synthesizing them and complete with `JobStatus.COMPLETED`.

### PAR-07 — Parallel Individual Chapter Export (P2)

1. WHERE `request.export_chapter_files` is `True` and `len(chapter_audios) > 1` and `effective_workers > 1`, the system SHALL run `export_single_chapter` concurrently via `ThreadPoolExecutor(max_workers=effective_workers)` and return `state.chapter_files` sorted by ascending `chapter.index`.

### PAR-08 — CLI, API, and Web UI Controls (P2)

1. WHEN the user passes `--workers N` to `doc2audio convert` THEN the system SHALL populate `ConversionRequest.max_workers = N`.
2. WHEN a client submits `max_workers` in `POST /api/jobs` THEN the system SHALL validate `1 <= max_workers <= 16` and store it in `ConversionRequest.max_workers`.
3. WHEN a client calls `GET /api/settings` THEN the system SHALL include `default_workers` and `cpu_count` in the JSON response.
4. WHEN the user selects a parallelism value in the Web UI selector and submits a conversion THEN the frontend SHALL send `max_workers` in the `FormData` payload (or omit it for `auto`).

## Requirement Traceability

| Requirement | User Story | Tasks | Checks |
| ----------- | ---------- | ----- | ------ |
| PAR-01 | US-1, US-2 | T1 | C1 |
| PAR-02 | US-1 | T1, T2 | C2 |
| PAR-03 | US-1 | T1, T2 | C3, C4 |
| PAR-04 | US-1 | T2 | C5 |
| PAR-05 | US-1 | T2 | C4 |
| PAR-06 | US-1 | T2 | C6 |
| PAR-07 | US-1 | T2 | C4 |
| PAR-08 | US-2 | T3 | C7 |

## Differences from the source

None.

## Sources

- `src/doc2audio/pipeline.py`
- `src/doc2audio/engines/kokoro_engine.py`
- `src/doc2audio/models.py`
- `src/doc2audio/cli.py`
- `src/doc2audio/web/app.py`
- `src/doc2audio/web/static/index.html`
- `src/doc2audio/web/static/app.js`
