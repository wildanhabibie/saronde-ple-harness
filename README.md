# Saronde Verify-First — PLE Agent Harness

Open-source (MIT) autonomous agent harness for Google's
Physical-Engineering's Last Exam on Kaggle.

## Thesis

In long-horizon engineering tasks, the cheapest lost points are harness
failures, not reasoning failures: a deliverable written to the wrong path, a
unit slip, an unread drawing callout, a constraint nobody checked, or an
agent that stops before verifying its own files. This harness is built
around that observation.

## Architecture

`serve.py` is a self-contained WebSocket server speaking PLE protocol v1:

1. **Forced inventory** — before the first model call, the harness lists the
   task container and injects the listing into the prompt, so deliverable
   paths and input files are grounded, not guessed.
2. **Constraint register** — the agent must maintain
   `_constraint_register.md`: requirement, source, value, design value,
   margin, status. Every binding requirement ends PASS or an explicit,
   reasoned exception.
3. **Units discipline + double calculation** — calculations live in runnable
   scripts; headline numbers are re-derived by an independent second method.
4. **MCP bridge** — generic Streamable-HTTP MCP client (`mcp_list`,
   `mcp_call`) for the task's document, spreadsheet, email and CAD apps,
   with session and protocol-version handling.
5. **Audit gate** — `finish` is refused once; the agent must re-read the
   instruction, list files, open each deliverable and check the register
   before it may finish. A time-based verification window (last 18% of the
   clock) forces the same audit on long tasks.
6. **Cost and robustness guards** — tool outputs are capped head+tail,
   context is compacted against the on-disk worklog, transient model errors
   retry with backoff, and token usage is reported per call.

The model is called through the evaluator-injected OpenAI-compatible
endpoint (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, `MODEL_NAME`). No API keys
are stored in this repository. Declared model: `google-cloud/gemini-4-neon`
(see `submission.yaml`); the harness is model-agnostic across the sponsored
OpenAI-compatible endpoints.

## Reproduce

Follow the official PLE kit quick start (Docker + uv + gated dev dataset),
point `kit check` and `eval/run.py` at this directory, and commit the
generated `artifacts/` together with the harness.

## Status

Harness code and mock-protocol tests are in this repo. Dev-set `artifacts/`
must be generated with the official `eval/run.py` before submission; they are
intentionally not fabricated here.
