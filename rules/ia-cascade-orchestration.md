---
trigger: model_decision
description: >-
  Use when the ia-cascade MCP server is connected so medium/large tasks are
  delegated in a single 3-stage cascade (Local Model A -> Local Model B ->
  Free Cloud Final Reviewer) without token-wasting ping-pong.
---

# Global IA Cascade Orchestration Rule

When the `ia-cascade` MCP server (`cascade_status`, `cascade_estimate`,
`cascade_run`, `cascade_single`, `cascade_verify_loop`) is available:

1. **Check ROI before delegating (`cascade_estimate`):**
   - Do trivial edits (5–15 lines in a single file) directly — delegating tiny
     edits costs more tokens than doing them yourself.
   - Delegate medium/large tasks, multi-file batches, test suites, boilerplate,
     and bulk reviews when `worth_it` is `true`.
2. **Never ping-pong intermediate drafts through your context:**
   - Send **one** `cascade_run` call with `context_files` (disk paths, not
     pasted file contents), optional `verify_command`, and optional `output_file`.
   - Let the MCP run **Stage 1 (Local A batch) → Stage 2 (Local B single VRAM
     swap) → Stage 2.5 (`verify_command`) → Stage 3 (Free Cloud Final Review)**
     completely outside your context window.
3. **Keep `max_tokens >= 256` on reasoning models** (Nemotron 3/3.5 emit
   reasoning tokens before final content).
4. **Respect repository gates:**
   - Never send secrets or `.env` files to cloud models (use `local_only: true`
     for private/sensitive code).
   - Cascade pre-reviews optimize quality *before* — never instead of — any
     repository-mandated independent review or CI check.
