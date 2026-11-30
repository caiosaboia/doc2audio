# parallel-chapter-conversion verification

**Verdict**: PASS
**Proofs**: `proofs.md` at `6e4d103`
**Verifier**: independent sub-agent (author != verifier)

## Checks

| Check | Test | Holds |
| --- | --- | --- |
| C1 | `tests/test_pipeline.py` `test_resolve_worker_count_auto_and_explicit` | yes |
| C2 | `tests/test_pipeline.py` `test_resolve_worker_count_auto_and_explicit` | yes |
| C3 | `tests/test_pipeline.py` `test_kokoro_engine_custom_intra_op_threads` | yes |
| C4 | `tests/test_pipeline.py` `test_parallel_chapters_thread_mode_preserves_order_and_concurrent_execution` | yes |
| C5 | `tests/test_pipeline.py` `test_parallel_cache_write_is_race_free` | yes |
| C6 | `tests/test_pipeline.py` `test_parallel_pause_and_resume_reuses_cache` | yes |
| C7 | `tests/test_pipeline.py` `test_cli_and_web_api_accept_max_workers` | yes |

## Findings

| Finding | Evidence | Fix | Closed |
| --- | --- | --- | --- |
| Default `kokoro-onnx` `ProcessPoolExecutor` path and `intra_op_num_threads = max(1, cpu_count // effective_workers)` wiring (`PAR-03` AC 1) had zero test coverage | `tests/test_pipeline.py:291-329` only tested `KokoroONNXEngine(intra_op_threads=4).load()` directly | Added pipeline test for default `kokoro-onnx` (`_injected_engine=False`) with 3 chapters verifying `ProcessPoolExecutor(max_workers=3)`, `_init_kokoro_worker`, and `intra_op_threads = 12 // 3 = 4` | `6e4d103` |
| Parallel individual chapter export (`PAR-07`) concurrency and `PAR-05` `package_audiobook` order / progress assertions were missing | `tests/test_pipeline.py:331-381` used a barrier only in `synthesize` | Added `Barrier(3)` on `export_single_chapter`, `package_audiobook` order spy `[1, 2, 3]`, and `ch.completed_chunks == ch.total_chunks` / `progress_percent == 100.0` assertions | `6e4d103` |
| Single-chapter / `effective_workers == 1` no-pool execution (`PAR-02` AC 1) was not verified at the pipeline layer | `tests/test_pipeline.py:265-267` only called `resolve_worker_count` | Added pipeline integration assertions forbidding `ProcessPoolExecutor` and `ThreadPoolExecutor` for 1-chapter (`max_workers=8`) and 2-chapter (`max_workers=1`) runs | `6e4d103` |
| CLI `--workers` wiring, Web API `1`/`16`/`17` boundaries and `default_workers` formula, and `app.js` `workersSelect` rules (`PAR-08` AC 1..4) were incomplete | `tests/test_pipeline.py:486-525` only ran `convert --help` and omitted `1`/`16`/`17` | Invoked `convert <file> --workers 3` (and `0`/`17`), tested `POST /api/jobs` for `1`/`16`/`17`, exact `GET /api/settings` formula, and `/static/app.js` `workersSelect`/`FormData` logic | `6e4d103` |
