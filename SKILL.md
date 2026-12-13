---
name: cascade-delegation
description: Splits a large task into subtasks and delegates them to free models (NVIDIA Nemotron and others, local through Ollama or in the cloud), which do and review each other's work in a cascade. The paid agent (Claude, Antigravity) only orchestrates and checks the end result with tests, to spend as few tokens as possible. Use when the user asks to delegate, save tokens, use Nemotron or free models, or run this skill's setup command.
---

# Cascade delegation

You are the orchestrator. The free models do the heavy work; you split the task, decide what is worth delegating and check the final result.

## 1. Setup command (first time on a computer)

1. Run `python scripts/cascade.py check --project <project folder>` and read the JSON. It detects whether the project is mostly code or text; if it gets it wrong, pass `--type code` or `--type text`.
2. Show the user, in a few lines: memory, graphics card, whether Ollama is installed, which API keys exist, and the recommended local models (one Nemotron plus one from another family that suits the project: Qwen2.5-Coder for code, Gemma 3 for text, at the largest size that fits in memory). Ask whether they want to follow that suggestion or change it.
3. Ask before going on:
   - whether they want local models (nothing leaves the computer), cloud models, or both;
   - whether the project's code may be sent to cloud providers (free tiers may store or use requests; private code or code with secrets should stay local).
4. Walk them through `next_steps`, one step at a time, and wait for them to confirm each one. Never ask them to paste an API key into the chat: it goes in an environment variable or a `.env` file that is not committed.
5. Create `config/models.json` from the example with the chosen models (at least 2 active, from different families). Check the ids with `python scripts/cascade.py list-models --remote nvidia --filter nemotron` and `list-models`.

## 2. Using it on a project

If `config/models.json` already exists and `list-models` shows at least 2 ready models, skip step 1 and start here.

1. **Understand the task** and which files it needs to read.
2. **Split it** into independent subtasks, each with everything the model needs to know (it cannot see the project): goal, relevant code excerpts, answer format and definition of done.
3. **Estimate** each subtask or the whole set:
   `python scripts/cascade.py estimate --output-tokens N --file path [--subtasks K]`
   Exit code 0 = worth it; exit code 3 = not worth it, do it yourself. Rule of thumb: delegating pays off when the task produces a lot of text or reads large files; for small tasks, writing the request and reading the answer costs about the same as doing it.
4. **Delegate** what is worth it: write `subtasks.json` (`[{"id": "...", "task": "..."}]`) and run
   `python scripts/cascade.py run subtasks.json --rounds 2` (add `--local-only` if the code must not leave the computer).
   Each subtask goes to one model; then another model reviews it, switching model every round, until a reviewer approves or the rounds run out (at most 3; more than that barely improves the result).
5. **Check cheaply**: apply the results and run the project's automated tests. Read only what fails. If there are no tests, write the tests first (you can delegate that too). Without automated checks, similar mistakes can slip past every reviewer.
6. Redo only the subtasks that failed, sending the test error along.

## Rules

- Never send passwords, keys, `.env` files or personal data to the models.
- Respect free-tier limits: OpenRouter's free models accept 20 requests per minute and 50 per day without credits; the script already spaces out requests.
- Tell the user how much was delegated and what you still had to do yourself.
