# ia-cascate-models

Zero-dependency **3-stage AI Cascade MCP server & cross-agent skill** (Antigravity + Claude Code) that saves paid orchestrator tokens by running generation, cross-family local review, and free cloud final review **outside the paid agent's context window**.

## Why a 3-Stage Cascade?

If a paid agent (Claude / Antigravity) sends small prompts back and forth and reads every intermediate draft, the ping-pong can burn **more** tokens than doing the work directly.

`ia-cascate-models` solves this by executing the entire pipeline inside a local Python MCP server (`scripts/mcp_server.py`):

1. **One concise call in:** The paid agent passes the task (or subtask list) plus `context_files` (paths on disk — no pasting whole files into the prompt) and optional `verify_command` / `output_file`.
2. **Stage 1 — Unlimited Local Model A** (e.g. `nemotron-3-nano:4b`): executes **all** subtasks first (zero VRAM thrashing on 4 GB GPUs like GTX 1650).
3. **Stage 2 — Unlimited Local Model B** (different family, e.g. `qwen2.5-coder:3b` for code or `gemma3:4b` for text): performs **one single VRAM swap** and cross-reviews all subtasks.
4. **Stage 2.5 — Optional deterministic check (`verify_command`):** runs real tests/linters; failures loop back to Local A without spending cloud quota.
5. **Stage 3 — Limited Free Cloud Final Reviewer** (NVIDIA NIM `nemotron-3-ultra-550b-a55b` → `nemotron-3.5-lightning-30b-a3b` → OpenRouter `:free`): polishes the already-reviewed result and returns a concise summary + ready-to-use output (with automatic HTTP 429 cooldown and graceful fallback to Stage 2).

## Hardware Matrix (Auto-Detected by `/cascade-delegation`)

| Hardware | Recommended Runtime | Model A (Unlimited) | Model B (Unlimited, Cross-Family) |
|---|---|---|---|
| ≤ 8 GB RAM or 4–6 GB VRAM (e.g. GTX 1650) | **Ollama** (`OLLAMA_MAX_LOADED_MODELS=1`) | `nemotron-3-nano:4b` | `qwen2.5-coder:3b` (code) / `gemma3:4b` (text) |
| 16 GB RAM & 8–12 GB VRAM | **Ollama** (or LM Studio) | `nemotron-3-nano:4b` | `qwen2.5-coder:7b` (code) / `gemma3:4b` (text) |
| 32+ GB RAM or 16–24+ GB VRAM | **Ollama** or **LM Studio** | `nemotron-3-nano:30b` | `qwen2.5-coder:14b` (code) / `gemma3:12b` (text) |
| No dedicated GPU | Cloud-first | NVIDIA NIM / OpenRouter `:free` | Optional CPU fallback |

## Global Installation (Works Across All Projects)

```bash
git clone https://github.com/JotaPe-40/ia-cascate-models.git
cd ia-cascate-models
python scripts/install_global.py --agent all --local-provider ollama --local-a nemotron-3-nano:4b --local-b qwen2.5-coder:3b
```

Then add your free API keys (never committed to Git):
- **Antigravity:** `~/.gemini/config/mcp_config.json` (Windows: `%USERPROFILE%\.gemini\config\mcp_config.json`)
- **Claude Code:** `~/.claude.json` under `mcpServers.ia-cascade.env`

Restart Antigravity / Claude Code and invoke `/cascade-delegation` (or `/setup-opennemotron`) for the guided hardware quiz, model pull, optional RTK installation, and end-to-end smoke test.

## CLI & Tests

```bash
# Inspect hardware & setup
python scripts/cascade.py check --project .

# Estimate token ROI before delegating
python scripts/cascade.py estimate --output-tokens 6000 --file path/to/big_file.py --subtasks 3

# Run 3-stage tiered cascade from CLI
python scripts/cascade.py tiered subtasks.json --output result.json --context-file src/app.py

# Run full unit test suite
python -m unittest discover -s tests -v
```
