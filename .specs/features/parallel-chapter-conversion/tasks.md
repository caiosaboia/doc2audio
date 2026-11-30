# Tasks — Parallel Chapter Conversion

**Feature**: `parallel-chapter-conversion`
**Approved**: 2026-11-30 - user: "pode prosseguir, e também adicione a nova skill ao antigravity 2.0 (a versão desktop)"
**Build**: `uv run pytest -v`
**Run unit**: `uv run pytest -v`

## Execution Plan

```
Phase 1: Core Parallelism
  T1 -> T2

Phase 2: CLI and Web UI
  T2 -> T3
```

## Test Coverage Matrix

> Generated from codebase and spec. Guidelines found: none - strong defaults applied.

| Code Layer | Required Test Type | Coverage Expectation | Location Pattern | Run Command |
| ---------- | ------------------ | -------------------- | ---------------- | ----------- |
| Models / Engine | unit | Bounds validation and ONNX `SessionOptions` thread configuration | `tests/test_pipeline.py` | `uv run pytest -v` |
| Pipeline Concurrency | integration | Parallel execution proof (`Barrier`), atomic cache race test, ordering, pause/resume | `tests/test_pipeline.py` | `uv run pytest -v` |
| CLI / Web API | integration | `max_workers` form param, `/api/settings` fields, CLI option wiring | `tests/test_pipeline.py` | `uv run pytest -v` |

## Gate Check Commands

> Generated from codebase.

| Gate Level | When to Use | Command |
| ---------- | ----------- | ------- |
| Quick | After unit/integration tasks | `uv run pytest -v` |
| Full | After API/CLI/pipeline tasks | `uv run pytest -v` |
| Build | Final verification | `uv run pytest -v` |

## Task Breakdown

### Phase 1: Core Parallelism

### T1: Add `max_workers` to `ConversionRequest` and `intra_op_threads` support to `KokoroONNXEngine`
**Status**: `[x]`
**Depends on**: none
**Files**: `src/doc2audio/models.py`, `src/doc2audio/engines/kokoro_engine.py`, `src/doc2audio/engines/__init__.py`, `tests/test_pipeline.py`
**Tests**: `test_resolve_worker_count_auto_and_explicit`, `test_kokoro_engine_custom_intra_op_threads`
**Gate**: `uv run pytest -v`

### T2: Implement hybrid parallel chapter synthesis, atomic SHA-256 cache writes, and parallel FFmpeg export
**Status**: `[x]`
**Depends on**: T1
**Files**: `src/doc2audio/pipeline.py`, `tests/test_pipeline.py`
**Tests**: `test_parallel_chapters_thread_mode_preserves_order_and_concurrent_execution`, `test_parallel_cache_write_is_race_free`, `test_parallel_pause_and_resume_reuses_cache`
**Gate**: `uv run pytest -v`

### Phase 2: CLI and Web UI

### T3: Expose `--workers` in CLI, `max_workers` and `default_workers` in FastAPI, and parallelism selector in Web UI
**Status**: `[x]`
**Depends on**: T2
**Files**: `src/doc2audio/cli.py`, `src/doc2audio/web/app.py`, `src/doc2audio/web/static/index.html`, `src/doc2audio/web/static/app.js`, `tests/test_pipeline.py`
**Tests**: `test_cli_and_web_api_accept_max_workers`
**Gate**: `uv run pytest -v`

## Checks

**C1** — Auto-tuning and explicit `max_workers` bounds compute exact worker counts and reject out-of-range values (PAR-01, AC 1)
Proof: run unit | tests/test_pipeline.py::test_resolve_worker_count_auto_and_explicit PASSED

**C2** — Single-chapter documents execute directly without pool overhead (PAR-02, AC 1)
Proof: run unit | tests/test_pipeline.py::test_resolve_worker_count_auto_and_explicit PASSED

**C3** — `KokoroONNXEngine` configures ONNX Runtime `intra_op_num_threads` and `inter_op_num_threads = 1` when `intra_op_threads` is set (PAR-03, AC 1)
Proof: run unit | tests/test_pipeline.py::test_kokoro_engine_custom_intra_op_threads PASSED

**C4** — Multi-chapter synthesis runs concurrently, preserves ascending `chapter.index` order in outputs, and exports individual chapters in parallel (PAR-03, AC 2)
Proof: run unit | tests/test_pipeline.py::test_parallel_chapters_thread_mode_preserves_order_and_concurrent_execution PASSED

**C5** — Concurrent identical chunk keys write atomically to SHA-256 cache without corruption or collisions (PAR-04, AC 1)
Proof: run unit | tests/test_pipeline.py::test_parallel_cache_write_is_race_free PASSED

**C6** — Pausing a parallel multi-chapter job stops cleanly in `PAUSED`, preserves cached chunks, and resumes without re-synthesizing cached chunks (PAR-06, AC 1)
Proof: run unit | tests/test_pipeline.py::test_parallel_pause_and_resume_reuses_cache PASSED

**C7** — CLI `--workers`, `POST /api/jobs` `max_workers`, `GET /api/settings` `default_workers`/`cpu_count`, and Web UI selector wire parallelism end-to-end (PAR-08, AC 1)
Proof: run unit | tests/test_pipeline.py::test_cli_and_web_api_accept_max_workers PASSED

## Handoff

**Dispatched:** none
