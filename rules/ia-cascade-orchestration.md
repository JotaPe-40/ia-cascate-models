---
trigger: model_decision
description: >-
  Use when the ia-cascade MCP server is connected so medium/large tasks are
  delegated in a single 3-stage cascade (Local Model A -> Local Model B ->
  Free Cloud Final Reviewer) without token-wasting ping-pong.
---

# Global IA Cascade Orchestration Rule

When the `ia-cascade` MCP server (`cascade_status`, `cascade_estimate`,
`cascade_run`, `cascade_start`, `cascade_job_status`, `cascade_single`,
`cascade_verify_loop`) is available:

1. **Check ROI and pick the right targets before delegating (`cascade_estimate`):**
   - Do trivial edits (5–15 lines in a single file) directly.
   - Best targets for the cascade: pure/isolated modules (`core/`, `gameplay/`,
     utilities), unit tests for small classes, data JSON/YAML, boilerplate, and
     multi-file batches.
   - Avoid delegating integration tests tightly coupled to huge orchestrators
     unless you pass their real API surface.
2. **Avoid 3-minute MCP timeouts without skipping stages:**
   - For medium/large tasks or batches on 4 GB VRAM GPUs, call **`cascade_start`**
     (returns `job_id` immediately) and check with **`cascade_job_status`**
     until `status == "done"` — all 3 stages run to completion with zero timeout.
   - Use synchronous `cascade_run` only for short, fast tasks (< 90 s).
3. **Never ping-pong intermediate drafts through your context:**
   - Pass `context_files` (disk paths — large files are auto-summarized to API
     signatures), optional `verify_command`, and optional `output_file` (safe
     against concurrent overwrites and raw JSON envelopes).
   - When delegating unit tests, include **1 short existing test file** in
     `context_files` alongside the module under test so the cascade matches the
     exact assertion framework style (e.g. fluent gdUnit4 assertions).
4. **Keep `max_tokens >= 256` on reasoning models** (Nemotron 3/3.5 emit
   reasoning tokens before final content).
5. **Respect repository gates:**
   - Never send secrets or `.env` files to cloud models (use `local_only: true`
     for private/sensitive code).
   - Cascade pre-reviews optimize quality *before* — never instead of — any
     repository-mandated independent review or CI check.
