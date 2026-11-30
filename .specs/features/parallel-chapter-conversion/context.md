# Context — Parallel Chapter Conversion

## User Decisions (Grill-Me + Model Router)

1. **Concurrency Strategy:** Hybrid — `ProcessPoolExecutor` per chapter for `kokoro-onnx` (isolating `libespeak-ng` and dividing `intra_op_num_threads = max(1, cpu_count // workers)` per worker) + automatic `ThreadPoolExecutor` fallback for injected/custom `TTSEngine` instances + parallel FFmpeg `export_single_chapter` via `ThreadPoolExecutor`.
2. **Parallelism Configuration:** Auto-tuning by default (`min(4, max(1, cpu_count // 4))`, yielding `4` workers on 16-core machines, capped at `len(chapters)`), plus explicit override via CLI (`--workers`), API (`max_workers`), and Web UI (`Auto` or `1..8`).
3. **Single-Chapter Behavior:** Bypass pools and execute directly in the current process/thread when a document has only `1` chapter (or `effective_workers == 1`), avoiding spawn overhead.
4. **Model Routing (`agy-model-router`):** Tiered Cognitive Split via `invoke_subagent` — `inherit` for core implementation, `flash` for CLI/Web UI wiring, `pro` for the independent Verifier (`author != verifier`).
5. **Quota Fallback Policy:** Automatic fallback with user notification (`pro -> inherit -> flash`) if any tier reaches `0%` quota.
