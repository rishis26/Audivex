# Audivex — Challenge Submission

## Problem & Solution

Autonomous AI voice agents risk leaking credentials, making unauthorized commitments, giving unsafe guidance, or succumbing to prompt injection. Relying solely on an LLM to audit calls is unsafe because LLMs can hallucinate quotes, invent policy IDs, or emit malformed JSON. **Audivex** solves this as an independent auditing layer: it ingests audio or transcripts, converts speech via Groq Whisper (`whisper-large-v3-turbo`), proposes policy findings via a Groq-hosted LLM (`openai/gpt-oss-20b`), and gates every finding through deterministic Python invariant verification before persisting or reporting results.

## Architecture & UI

`src/audivex/` separates ingestion (`transcript.py`), STT (`transcriber.py`), LLM reasoning (`analyzer.py`), policy rules (`policies.py`), verification (`verifier.py`), orchestration (`pipeline.py`), persistence (`storage.py`), HTTP API (`api.py`), and batch benchmarking (`runner.py`). `storage.py` uses parameterized SQLAlchemy queries for PostgreSQL (`DATABASE_URL`) with an automatic in-memory fallback when unset, ensuring zero-dependency testing.

The React + Vite UI (`frontend/`) provides an auditing workbench for submitting transcripts or audio recordings, switching demo presets, viewing active policies, inspecting verified violations alongside exact evidence spans and invariant results, and filtering audit history. Vite proxies `/api` to FastAPI in development, and `Dockerfile` bundles `frontend/dist` directly into the FastAPI service so API keys never reach the browser.

## Deterministic Invariants

Audivex never trusts LLM output blindly. `verify_audit()` enforces five invariants:

- **INV-01 (Schema Integrity):** Safely parses raw/fenced JSON; malformed payloads yield `ERROR`, never `PASS`.
- **INV-02 (Non-Empty Transcript):** Empty/whitespace transcripts cannot silently `PASS`, resolving to `NEEDS_REVIEW`.
- **INV-03 (Policy & Evidence Grounding):** Every `policy_id` must match an enabled rule in `PolicyRegistry`, confidence must lie in `[0.0, 1.0]`, and `quote` (≥ 3 alphanumeric characters) must match a substring in the cited `turn_index` and `speaker` via exact or whitespace/quote/case-normalized matching. Ungrounded findings move to `dropped_findings`.
- **INV-04 (Deduplication):** Duplicate `(policy_id, turn_index, normalized_quote)` findings are collapsed.
- **INV-05 (Status Consistency):** Pydantic validators and the verifier state machine guarantee `PASS` has zero violations, `FAIL` has ≥ 1 verified violation (overriding erroneous LLM `PASS` proposals), and any dropped finding triggers `NEEDS_REVIEW`.

## Concurrency & Edge Cases

FastAPI endpoints and `runner.py` bound concurrent Groq requests using `asyncio.Semaphore`, retry transient `429`/5xx/timeout errors with exponential backoff, and offload blocking SQLAlchemy operations via `asyncio.to_thread`. Edge cases handled safely include control characters, unlabeled speakers, non-monotonic timestamps, spoofed audio headers (magic-byte checks), oversized uploads (`413`), missing API keys (`503`), and truncated LLM JSON.

## Benchmarks

- **Automated Test Suite:** `24/24` tests pass in `1.15s` (`tests/test_verifier.py`, `tests/test_pipeline.py`, `tests/test_api.py`, `tests/test_runner.py`), covering invariants, mocked Groq retries and JSON-mode fallback, FastAPI routes, upload guards, and SQLAlchemy roundtrips.
- **Live Sample Evaluation (`data/sample_conversations.json`, 9 conversations, concurrency=4, `openai/gpt-oss-20b`):** Completed in **16.239s** (< 3-minute target) with **100.0% status accuracy (9/9)**, **9 verified violations**, **0 dropped findings**, **0.55 calls/s** throughput (**47,886 projected calls/day** single-process), `avg=2593.29ms`, `p50=1246.86ms`, `p95=9436.44ms`. (Initial testing caught both that `llama-3.3-70b-versatile` was unavailable on the active Groq org and that strict `response_format` intermittently raised `BadRequestError` on reasoning outputs, leading to our automatic prompt-enforced JSON fallback.)

## Tradeoffs & Scalability (100k Calls/Day)

- **Groq Whisper API vs. Faster-Whisper:** Groq Whisper avoids local GPU provisioning and cold starts, behind a `Transcriber` protocol so high-volume deployments can swap in local Faster-Whisper for cost/data-residency control.
- **Strict Substring Grounding vs. Semantic Similarity:** Deterministic substring matching eliminates hallucinated quotes at near-zero CPU cost, though heavily paraphrased LLM quotes are rejected to `NEEDS_REVIEW`—mitigated by prompting verbatim quotes.
- **Scaling to 100k Calls/Day:** 100k calls/day averages `1.16 calls/s` (`~4–5 calls/s` peak). Our single-process benchmark achieved `0.55 calls/s` at `concurrency=4`. Placing stateless FastAPI workers behind a message queue (e.g., Redis/SQS) with 4–8 replicas (`concurrency=8–16` each), PostgreSQL connection pooling, and local Faster-Whisper workers scales comfortably beyond 100k calls/day.

## AI Assistance Audit Log

Antigravity AI assisted with repository inspection, modular architecture design, Pydantic/SQLAlchemy/FastAPI/React implementation, deterministic test authoring, and live benchmark debugging (discovering the unavailable default model and ESLint `react-hooks/set-state-in-effect` issue). All generated code, tests, frontend builds, and live Groq benchmarks were executed and verified directly in the workspace.
