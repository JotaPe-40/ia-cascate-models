---
name: cascade-delegation
description: >-
  Hardware-aware setup and 3-stage cascade delegation (Unlimited Local Model A ->
  Unlimited Local Model B -> Limited Free Cloud Final Reviewer) via the ia-cascade
  MCP server, plus optional RTK token compression. Use when the user invokes
  /cascade-delegation, /setup-opennemotron, or asks to delegate, save tokens, or
  configure free Nemotron/Qwen cascade orchestration.
user-invocable: true
---

# Cascade Delegation & Setup (`/cascade-delegation` / `/setup-opennemotron`)

You are the paid orchestrator (Antigravity / Claude). To **genuinely save tokens**,
never ping-pong intermediate drafts through your own context window: run the
entire 3-stage cascade **inside the `ia-cascade` MCP server** and receive only
the final polished code + short summary.

Respond in the user's language (Portuguese or English). Never commit API keys
into any Git repository.

---

## 1. Guided Setup (First Time on a Machine)

### 1.1 Silent Hardware & Environment Detection
Run read-only checks before asking anything:
- `python scripts/cascade.py check --project .` (detects RAM, GPU/VRAM, OS, project type, Ollama, and env vars).
- Check `rtk --version` and `lms --version` (LM Studio CLI) if present.

### 1.2 Interactive Quiz (Confirm Detected Hardware & Preferences)
Present a short quiz (using `ask_question` / `AskUserQuestion` when available, or numbered choices) with detected values pre-filled:

1. **RAM & GPU/VRAM tier:**
   - `<= 8 GB RAM` or `4-6 GB VRAM` (e.g., GTX 1650)
   - `16 GB RAM` and `8-12 GB VRAM`
   - `32+ GB RAM` or `16-24+ GB VRAM`
   - `No dedicated GPU` (cloud-first)
2. **Local runtime recommendation (Ollama vs LM Studio) + complementary Model A & Model B:**
   Put the recommended choice first:
   - `<= 8 GB RAM` or `4-6 GB VRAM` → **Ollama** (no heavy Electron GUI) + **Model A `nemotron-3-nano:4b`** + **Model B `qwen2.5-coder:3b`** (code) or **`gemma3:4b`** (text) + VRAM guardrails (`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_FLASH_ATTENTION=1`).
   - `16 GB RAM` & `8-12 GB VRAM` → **Ollama** (or LM Studio if GUI preferred) + `nemotron-3-nano:4b` + `qwen2.5-coder:7b` (code) / `gemma3:4b` (text).
   - `32+ GB RAM` or `16-24+ GB VRAM` → **Ollama** or **LM Studio** + `nemotron-3-nano:30b` (or `nemotron-3.5-lightning`) + `qwen2.5-coder:14b`.
   - `No dedicated GPU` → Cloud-first (NVIDIA NIM + OpenRouter `:free`), optional Ollama CPU fallback.
3. **Privacy / Cloud consent:**
   - Ask whether project code may be sent to free cloud tiers (NVIDIA NIM / OpenRouter `:free`) or must stay `--local-only`.
4. **Optional RTK global activation:**
   - Ask whether to install and enable **RTK** globally to compress terminal output.
5. **Explicit execution permission:**
   - Show the exact commands to be executed (install runtime, set VRAM env vars, pull Model A & Model B, install RTK if missing, register global MCP) and wait for explicit approval before running them.

### 1.3 Automated Installation (After Permission)
- **Ollama (if missing):**
  - Windows: `winget install Ollama.Ollama` (or `https://ollama.com/download`)
  - macOS/Linux: `curl -fsSL https://ollama.com/install.sh | sh`
  - On `<= 8 GB RAM` or `<= 6 GB VRAM`, set:
    - Windows: `setx OLLAMA_MAX_LOADED_MODELS 1`, `setx OLLAMA_NUM_PARALLEL 1`, `setx OLLAMA_FLASH_ATTENTION 1`
    - macOS/Linux: export the same variables in `~/.bashrc` / `~/.zshrc`
  - Pull BOTH complementary local models:
    - `ollama pull <model_a>` (e.g. `nemotron-3-nano:4b`)
    - `ollama pull <model_b>` (e.g. `qwen2.5-coder:3b` or `gemma3:4b`)
- **LM Studio (if chosen):**
  - Windows: `winget install ElementLabs.LMStudio` (or `https://lmstudio.ai`) and enable the local server (`http://127.0.0.1:1234/v1`).
- **RTK (if accepted and missing):**
  - Windows: `winget install rtk-ai.rtk`
  - macOS/Linux: `curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/refs/heads/master/install.sh | sh`
  - Global init: `rtk init -g --agent antigravity --auto-patch` (Antigravity) or `rtk init -g --agent claude --auto-patch` (Claude Code).

### 1.4 Guided Free Cloud API Keys (Zero-Leak Rule)
Never ask the user to paste keys in chat or commit them to Git. Guide them step-by-step:
1. **NVIDIA NIM (free tier — `nvidia/nemotron-3-ultra-550b-a55b` & `nvidia/nemotron-3.5-lightning-30b-a3b`):**
   - Sign in at `https://build.nvidia.com` (Google, GitHub, or email).
   - If asked to create/join an organization: HighnoonStudios team members use **`HighnoonStudios`** (external users may use their own org name).
   - Open any Nemotron model → **Get API Key** → **Generate Key** (`nvapi-...`).
2. **OpenRouter (free backup — `:free` routes only):**
   - Sign in at `https://openrouter.ai/settings/keys` → **Create Key** (leave credit limit empty, no card needed) → copy `sk-or-v1-...`.

### 1.5 Global Activation & Smoke Test
1. Copy `config/models.example.json` to `config/models.json` with the chosen active models.
2. Run the global installer:
   `python scripts/install_global.py --agent all --local-provider <ollama|lmstudio> --local-a <model_a> --local-b <model_b>`
3. Tell the user where to save the keys (never inside Git):
   - Antigravity: `~/.gemini/config/mcp_config.json` (Windows: `%USERPROFILE%\.gemini\config\mcp_config.json`)
   - Claude Code: `~/.claude.json` under `"mcpServers.ia-cascade.env"` (avoid passing raw keys on the command line so they never enter shell history).
4. Ask the user to restart/reload the agent, then run a smoke test:
   - `cascade_status` (confirm Local A + Local B + Cloud keys)
   - `cascade_single` on `local_a` (`max_tokens: 256`) and `local_b` (`max_tokens: 256`) — skip if cloud-only
   - `cascade_single` on `cloud_heavy` (`max_tokens: 512`) — skip if `--local-only`

---

## 2. Using the 3-Stage Cascade on Any Project

1. **Gate with `cascade_estimate` first:**
   - Do small edits (5–15 lines in 1 file) yourself — delegating tiny edits costs more tokens than doing them directly.
   - Delegate medium/large tasks, multi-file batches, test suites, boilerplate, and broad reviews (`worth_it: true`).
2. **Call `cascade_run` ONCE (zero ping-pong):**
   - Pass `context_files` (paths on disk) instead of pasting full files into your prompt.
   - Pass `verify_command` when a deterministic check exists (syntax, linter, unit tests) so local models self-fix before touching cloud quota.
   - Pass `output_file` for single-file outputs so the MCP writes the finished code directly and returns only a concise summary + status.
3. **How the MCP executes internally (0 paid orchestrator tokens):**
   - **Stage 1 (Local Model A, unlimited):** runs ALL subtasks first (avoids VRAM swaps).
   - **Stage 2 (Local Model B, unlimited, different family):** single VRAM swap, reviews ALL subtasks.
   - **Stage 2.5 (Optional `verify_command`):** failures loop back to Local A without spending cloud quota.
   - **Stage 3 (Free Cloud Limited):** final senior review + 3–6 bullet summary, with automatic HTTP 429 cooldown and fallback to Local B.
4. **Final check by orchestrator:**
   - Review the concise summary and final diff, run the project's real test suite, and respect any project-mandated review gates (e.g. `AGENTS.md`).

## Rules
- Never send passwords, API keys, `.env` files, or secrets to cloud models.
- Never replace repository-mandated independent review gates with local-only reviews; use the cascade to pre-optimize before final review.
