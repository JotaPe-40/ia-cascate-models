# Cascade delegation

A skill for Claude Code, Antigravity and other agents: the paid agent splits the task, free models do and review each other's work, and the paid agent only checks the end result with tests. The goal is to spend as few paid tokens as possible.

```
large task
   └─ paid agent splits it and estimates what is worth delegating
        ├─ subtask 1 → model A does it → model B reviews → model C reviews
        ├─ subtask 2 → model B does it → model C reviews → model A reviews
        └─ ...
   └─ paid agent applies the results and runs the tests
```

Each model family makes different mistakes, so the reviewer is always a different model.

## Getting started

```bash
git clone https://github.com/JotaPe-40/ia-cascate-models
cd ia-cascate-models
python scripts/cascade.py check --project ../your-project
```

Then ask your agent: **"use the cascade-delegation skill to set things up"**. It reads the check result, asks what it needs and walks you through the setup (install Ollama, download the models, create the free NVIDIA key). If everything is already set up, it goes straight to splitting the tasks.

To use it as a skill, copy this folder into your agent's skills folder (in Claude Code, `~/.claude/skills/cascade-delegation`).

## Commands

| Command | What it does |
|---|---|
| `check` | Inspects memory, graphics card, Ollama and API keys, tells whether the project is code or text, and suggests local models |
| `estimate` | Works out whether delegating is worth it (exits with code 3 when it isn't) |
| `run` | Runs the subtasks in parallel, as a cascade, and saves the results as JSON |
| `list-models` | Shows the configured models, or with `--remote nvidia` the ones the provider offers |

## Suggested models

| Project | Local models (largest that fits) |
|---|---|
| Code | Nemotron 3 Nano (4b or 30b) + Qwen2.5-Coder (1.5b to 14b) |
| Text | Nemotron 3 Nano (4b or 30b) + Gemma 3 (1b to 12b) |

## Providers

| Provider | Cost | Key |
|---|---|---|
| Ollama (local) | free, uses your own computer | none |
| NVIDIA (build.nvidia.com) | free with limits | `NVIDIA_API_KEY` |
| OpenRouter (`:free` models) | free, 20/min and 50/day without credits | `OPENROUTER_API_KEY` |
| Groq (groq.com) | free with limits | `GROQ_API_KEY` |
| Google AI Studio (aistudio.google.com) | free with limits | `GEMINI_API_KEY` |
| Mistral (mistral.ai) | free tier with limits | `MISTRAL_API_KEY` |

Free cloud tiers may store requests. For private code, use `--local-only`.

## Tests

```bash
python -m unittest discover -s tests
```

Uses only the Python 3.9+ standard library.

## License

MIT. See the LICENSE file.
