#!/usr/bin/env python3
"""Cascade delegation: the paid agent (Claude, Antigravity...) only orchestrates
and checks; free models (Nemotron and others) do and review the work.

Commands:
  check         inspect hardware, project type, Ollama and API keys, and suggest models
  estimate      work out whether delegating a task is worth it
  run           run subtasks as a cascade (one model does, others review in turn)
  list-models   show the configured models and which are ready

Uses only the Python 3.9+ standard library.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "models.json"
EXAMPLE_CONFIG = ROOT / "config" / "models.example.json"

PROVIDERS = {
    "ollama": {"base": "http://127.0.0.1:11434/v1", "key": None, "per_minute": 0, "local": True},
    "lmstudio": {"base": "http://127.0.0.1:1234/v1", "key": None, "per_minute": 0, "local": True},
    "nvidia": {"base": "https://integrate.api.nvidia.com/v1", "key": "NVIDIA_API_KEY", "per_minute": 40, "local": False},
    "openrouter": {"base": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY", "per_minute": 20, "local": False},
}

COOLDOWNS: dict[str, float] = {}
COOLDOWNS_LOCK = threading.Lock()


def is_in_cooldown(provider: str) -> tuple[bool, int]:
    with COOLDOWNS_LOCK:
        until = COOLDOWNS.get(provider, 0.0)
    remaining = int(until - time.time())
    if remaining > 0:
        return True, remaining
    return False, 0


def set_cooldown(provider: str, seconds: int) -> None:
    with COOLDOWNS_LOCK:
        COOLDOWNS[provider] = time.time() + seconds

# ---------------------------------------------------------------- hardware

def _ram_gb() -> float:
    system = platform.system()
    try:
        if system == "Linux":
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 / 1024
        if system == "Darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=10)
            return int(out.stdout.strip()) / 1024 ** 3
        if system == "Windows":
            import ctypes

            class MEM(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MEM()
            m.dwLength = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024 ** 3
    except Exception:
        pass
    return 0.0


def _vram_gb() -> float:
    if not shutil.which("nvidia-smi"):
        return 0.0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
        return max((int(x) for x in out.stdout.split() if x.strip().isdigit()), default=0) / 1024
    except Exception:
        return 0.0


def usable_memory(ram_gb: float, vram_gb: float, apple_silicon: bool) -> float:
    """Memory a local model can use with some headroom."""
    return ram_gb * 0.75 if apple_silicon else max(vram_gb, ram_gb * 0.5)


def recommend_nemotron(ram_gb: float, vram_gb: float, apple_silicon: bool) -> str | None:
    """Pick the largest local Nemotron that fits comfortably in memory."""
    memory = usable_memory(ram_gb, vram_gb, apple_silicon)
    if memory >= 24:
        return "nemotron-3-nano:30b"
    if memory >= 3.5:
        return "nemotron-3-nano:4b"
    return None


CODE_EXTENSIONS = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".c", ".cc", ".cpp", ".h",
                   ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".gd", ".lua", ".dart", ".sql",
                   ".html", ".css", ".vue", ".svelte", ".sh"}
TEXT_EXTENSIONS = {".md", ".txt", ".docx", ".rst", ".tex", ".odt", ".csv"}
IGNORED_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".godot"}


def project_type(folder: Path, limit: int = 5000) -> str:
    """'code' or 'text', by counting the project's file extensions."""
    code = text = seen = 0
    for _root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for name in files:
            ext = Path(name).suffix.lower()
            code += ext in CODE_EXTENSIONS
            text += ext in TEXT_EXTENSIONS
            seen += 1
            if seen >= limit:
                break
        if seen >= limit:
            break
    return "text" if text > code else "code"


def recommend_models(ram_gb: float, vram_gb: float, apple_silicon: bool, kind: str) -> list[str]:
    """Two local models from different families, for cross-review.

    Nemotron handles general reasoning; the second one depends on the project:
    Qwen2.5-Coder for code, Gemma 3 for text.
    """
    memory = usable_memory(ram_gb, vram_gb, apple_silicon)
    models = []
    nemotron = recommend_nemotron(ram_gb, vram_gb, apple_silicon)
    if nemotron:
        models.append(nemotron)
    if kind == "code":
        tiers = ((14, "qwen2.5-coder:14b"), (6, "qwen2.5-coder:7b"), (3, "qwen2.5-coder:3b"),
                 (1.5, "qwen2.5-coder:1.5b"))
    else:
        tiers = ((12, "gemma3:12b"), (5, "gemma3:4b"), (1.5, "gemma3:1b"))
    for minimum, name in tiers:
        if memory >= minimum:
            models.append(name)
            break
    return models


def _ollama_running() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2):
            return True
    except Exception:
        return False


def _ollama_models() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as resp:
            data = json.load(resp)
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def _lmstudio_running() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:1234/v1/models", timeout=2):
            return True
    except Exception:
        return False


def _lmstudio_models() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:1234/v1/models", timeout=3) as resp:
            data = json.load(resp)
            return [m.get("id", "") for m in data.get("data", []) if m.get("id")]
    except Exception:
        return []


def check(args) -> int:
    ram, vram = _ram_gb(), _vram_gb()
    apple = platform.system() == "Darwin" and platform.machine() == "arm64"
    kind = args.type or project_type(Path(args.project))
    local = recommend_models(ram, vram, apple, kind)
    ollama = shutil.which("ollama")
    report = {
        "system": f"{platform.system()} {platform.machine()}",
        "ram_gb": round(ram, 1),
        "vram_gb": round(vram, 1),
        "apple_silicon": apple,
        "ollama_installed": bool(ollama),
        "ollama_running": _ollama_running(),
        "api_keys": {p: bool(os.environ.get(c["key"])) for p, c in PROVIDERS.items() if c["key"]},
        "project_type": kind,
        "recommended_local_models": local,
    }
    steps = []
    if local:
        if not ollama:
            steps.append("Install Ollama: https://ollama.com/download")
        for name in local:
            steps.append(f"Download the local model: ollama pull {name}")
        if len(local) < 2:
            steps.append("Only one local model fits: use a cloud model as the reviewer.")
    else:
        steps.append("Not enough memory for a local model: use cloud models only.")
    if not report["api_keys"].get("nvidia"):
        steps.append("Create a free NVIDIA key at https://build.nvidia.com/settings/api-keys "
                     "and store it in the NVIDIA_API_KEY environment variable")
    if not report["api_keys"].get("openrouter"):
        steps.append("(Optional) Create an OpenRouter key at https://openrouter.ai/keys and store it in "
                     "OPENROUTER_API_KEY, to get more free models for review")
    if not DEFAULT_CONFIG.exists():
        steps.append("Copy config/models.example.json to config/models.json and adjust it")
    report["next_steps"] = steps
    print(json.dumps(report, indent=2))
    return 0

# ---------------------------------------------------------------- estimate

def estimate_cost(input_tokens: int, output_tokens: int, subtasks: int = 1,
                  output_weight: float = 5.0, brief_tokens: int = 400,
                  result_fraction: float = 0.35, test_tokens: int = 1500) -> dict:
    """Compare the paid agent's token cost doing the work itself vs. delegating.

    Output costs about 5x input on paid models, hence the weight.
    When delegating, the paid agent writes one brief per subtask (output),
    reads the final result (input, only the part it needs to check) and runs
    the tests.
    """
    direct = input_tokens + output_tokens * output_weight
    delegated = (subtasks * brief_tokens * output_weight
                 + output_tokens * result_fraction
                 + test_tokens)
    savings = 1 - delegated / direct if direct else 0.0
    return {
        "direct_cost": round(direct),
        "delegated_cost": round(delegated),
        "savings": round(savings, 2),
        "worth_it": savings >= 0.4,
    }


def estimate(args) -> int:
    tokens_in = args.input_tokens
    for path in args.file or []:
        tokens_in += Path(path).stat().st_size // 4  # ~4 characters per token
    result = estimate_cost(tokens_in, args.output_tokens, args.subtasks)
    result["input_tokens"] = tokens_in
    print(json.dumps(result, indent=2))
    return 0 if result["worth_it"] else 3

# ---------------------------------------------------------------- models

def load_config(path: Path | None = None) -> dict:
    path = path or (DEFAULT_CONFIG if DEFAULT_CONFIG.exists() else EXAMPLE_CONFIG)
    return json.loads(Path(path).read_text(encoding="utf-8"))


class RateLimiter:
    """Respect each provider's requests-per-minute limit."""

    def __init__(self):
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, provider: str):
        per_minute = PROVIDERS.get(provider, {}).get("per_minute", 0)
        if not per_minute:
            return
        interval = 60 / per_minute
        with self._lock:
            now = time.monotonic()
            ready = self._last.get(provider, 0) + interval
            delay = max(0.0, ready - now)
            self._last[provider] = now + delay
        if delay:
            time.sleep(delay)


LIMITER = RateLimiter()


def call_model(model: dict, messages: list[dict], attempts: int = 3) -> str:
    provider = PROVIDERS[model["provider"]]
    headers = {"Content-Type": "application/json"}
    if provider["key"]:
        key = os.environ.get(provider["key"])
        if not key:
            raise RuntimeError(f"Missing environment variable {provider['key']}")
        headers["Authorization"] = f"Bearer {key}"
    body = json.dumps({"model": model["id"], "messages": messages,
                       "temperature": model.get("temperature", 0.2),
                       "max_tokens": model.get("max_tokens", 4096)}).encode()
    for attempt in range(attempts):
        LIMITER.wait(model["provider"])
        request = urllib.request.Request(provider["base"] + "/chat/completions", body, headers)
        try:
            with urllib.request.urlopen(request, timeout=model.get("timeout", 300)) as resp:
                data = json.load(resp)
            return data["choices"][0]["message"]["content"] or ""
        except urllib.error.HTTPError as e:
            if e.code == 429:
                set_cooldown(model["provider"], 60)
            elif e.code in (402, 403):
                set_cooldown(model["provider"], 300)
            if e.code in (429, 500, 502, 503) and attempt < attempts - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise RuntimeError("no response")

# ---------------------------------------------------------------- cascade

DO_PROMPT = ("You are an executor. Complete the task below in full and reply with the final "
             "result only, no explanations.\n\nTASK:\n{task}")
REVIEW_PROMPT = ("You are a strict reviewer. Another model completed the task below. Look for "
                 "mistakes, missing parts and quality problems.\n"
                 "If it is correct and complete, reply with exactly: APPROVED\n"
                 "Otherwise, reply with the full corrected version only.\n\n"
                 "TASK:\n{task}\n\nCURRENT RESULT:\n{result}")


def model_order(models: list[dict], start: int, rounds: int) -> list[dict]:
    """Executor followed by reviewers, switching model every round."""
    n = len(models)
    return [models[(start + i) % n] for i in range(rounds + 1)]


def cascade(task: str, models: list[dict], start: int, rounds: int, call=call_model) -> dict:
    order = model_order(models, start, rounds)
    history = []
    result = call(order[0], [{"role": "user", "content": DO_PROMPT.format(task=task)}])
    history.append({"step": "do", "model": order[0]["id"]})
    approved = False
    for reviewer in order[1:]:
        answer = call(reviewer, [{"role": "user", "content": REVIEW_PROMPT.format(task=task, result=result)}])
        if answer.strip().upper().startswith("APPROVED"):
            history.append({"step": "review", "model": reviewer["id"], "changed": False})
            approved = True
            break
        result = answer
        history.append({"step": "review", "model": reviewer["id"], "changed": True})
    return {"result": result, "approved_by_last_reviewer": approved, "history": history}


FINAL_CLOUD_PROMPT = (
    "You are the final senior reviewer in a 3-stage cascade. Two local models have already "
    "implemented and cross-reviewed the task below. Fix any remaining subtle bugs, edge cases, "
    "or architectural issues.\n"
    "Reply with ONLY a JSON object containing two keys:\n"
    '  "summary": a concise 3-6 bullet summary of what was built and verified,\n'
    '  "result": the complete, ready-to-use final code or output.\n\n'
    "TASK:\n{task}\n\nLOCAL-REVIEWED RESULT:\n{result}"
)


def read_context_files(paths: list[str] | None, max_chars: int = 24000) -> str:
    """Read local context files directly on disk so the paid orchestrator never pastes them."""
    if not paths:
        return ""
    chunks: list[str] = []
    remaining = max_chars
    for raw_path in paths:
        if remaining <= 0:
            break
        p = Path(raw_path)
        if not p.is_file():
            chunks.append(f"--- FILE: {raw_path} (not found) ---")
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > remaining:
            text = text[:remaining] + "\n... [truncated]"
        chunks.append(f"--- FILE: {raw_path} ---\n{text}")
        remaining -= len(text)
    return "\n\n".join(chunks)


def _split_tier_models(models: list[dict]) -> tuple[list[dict], list[dict]]:
    local_models: list[dict] = []
    cloud_models: list[dict] = []
    for m in models:
        is_local = m.get("tier") == "local" or PROVIDERS.get(m["provider"], {}).get("local", False)
        if is_local:
            local_models.append(m)
        else:
            cloud_models.append(m)
    return local_models, cloud_models


def _parse_cloud_json(raw: str, fallback_result: str) -> tuple[str, str]:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and "result" in obj:
            return str(obj.get("summary", "")).strip(), str(obj["result"])
    except Exception:
        pass
    return "Reviewed and refined by final cloud stage.", text or fallback_result


def tiered_cascade_batch(
    subtasks: list[dict],
    models: list[dict],
    context_files: list[str] | None = None,
    verify_command: str | None = None,
    local_only: bool = False,
    call=None,
) -> dict:
    """Three-stage cascade optimized for VRAM and orchestrator token savings:

    Stage 1 (Local Model A, unlimited): executes ALL subtasks first (zero VRAM ping-pong).
    Stage 2 (Local Model B, unlimited, different family): single VRAM swap, reviews ALL subtasks.
    Stage 2.5 (optional verify_command): deterministic check; failures loop back to Local A.
    Stage 3 (Free Cloud Limited): final senior review + concise summary, with graceful fallback.
    """
    call = call or call_model
    local_models, cloud_models = _split_tier_models(models)
    if not local_models and not cloud_models:
        raise ValueError("No active models configured.")

    shared_ctx = read_context_files(context_files)
    author_model = local_models[0] if local_models else cloud_models[0]
    local_reviewer = local_models[1] if len(local_models) >= 2 else None
    cloud_reviewers = [] if local_only else cloud_models

    items: list[dict] = []
    for idx, st in enumerate(subtasks):
        st_ctx = read_context_files(st.get("context_files"))
        combined_ctx = "\n\n".join(c for c in (shared_ctx, st_ctx) if c)
        full_task = f"{st['task']}\n\nCONTEXT FILES:\n{combined_ctx}" if combined_ctx else st["task"]
        items.append({
            "id": str(st.get("id", f"subtask_{idx + 1}")),
            "task": full_task,
            "result": "",
            "summary": "",
            "history": [],
            "error": None,
        })

    # Stage 1: run ALL subtasks on Local Model A before swapping VRAM
    for item in items:
        try:
            item["result"] = call(author_model, [{"role": "user", "content": DO_PROMPT.format(task=item["task"])}])
            item["history"].append({"stage": "stage1_local_a", "model": author_model["id"], "provider": author_model["provider"]})
        except Exception as exc:
            item["error"] = f"Stage 1 failed: {exc}"

    # Stage 2: single VRAM swap -> Local Model B reviews ALL subtasks
    if local_reviewer:
        for item in items:
            if item["error"]:
                continue
            try:
                ans = call(local_reviewer, [{"role": "user", "content": REVIEW_PROMPT.format(task=item["task"], result=item["result"])}])
                approved = ans.strip().upper().startswith("APPROVED")
                if not approved and ans.strip():
                    item["result"] = ans
                item["history"].append({
                    "stage": "stage2_local_b",
                    "model": local_reviewer["id"],
                    "provider": local_reviewer["provider"],
                    "changed": not approved,
                })
            except Exception as exc:
                item["history"].append({"stage": "stage2_local_b", "model": local_reviewer["id"], "error": str(exc)})

    # Stage 2.5: optional deterministic verification before spending cloud quota
    verify_status = None
    if verify_command:
        proc = subprocess.run(verify_command, shell=True, capture_output=True, text=True, timeout=120)
        verify_status = {
            "command": verify_command,
            "returncode": proc.returncode,
            "output": (proc.stdout + "\n" + proc.stderr).strip()[-1000:],
        }
        if proc.returncode != 0:
            for item in items:
                if item["error"]:
                    continue
                fix_prompt = (
                    f"{item['task']}\n\nPREVIOUS RESULT:\n{item['result']}\n\n"
                    f"VERIFICATION COMMAND FAILED ({verify_command}):\n{verify_status['output']}\n\n"
                    "Return the complete corrected result only."
                )
                try:
                    item["result"] = call(author_model, [{"role": "user", "content": fix_prompt}])
                    item["history"].append({"stage": "stage2_5_verify_fix", "model": author_model["id"]})
                except Exception as exc:
                    item["history"].append({"stage": "stage2_5_verify_fix", "error": str(exc)})

    # Stage 3: Free Cloud Limited final review (with automatic fallback to Local B output)
    if cloud_reviewers:
        for item in items:
            if item["error"]:
                continue
            reviewed = False
            for cm in cloud_reviewers:
                in_cd, cd_rem = is_in_cooldown(cm["provider"])
                if in_cd:
                    item["history"].append({"stage": "stage3_cloud", "model": cm["id"], "skipped": f"cooldown {cd_rem}s"})
                    continue
                try:
                    raw_cloud = call(cm, [{"role": "user", "content": FINAL_CLOUD_PROMPT.format(task=item["task"], result=item["result"])}])
                    summary, final_res = _parse_cloud_json(raw_cloud, item["result"])
                    item["summary"] = summary
                    item["result"] = final_res
                    item["history"].append({"stage": "stage3_cloud", "model": cm["id"], "provider": cm["provider"]})
                    reviewed = True
                    break
                except Exception as exc:
                    item["history"].append({"stage": "stage3_cloud", "model": cm["id"], "error": str(exc)})
            if not reviewed and not item["summary"]:
                item["summary"] = "Completed by local cascade (cloud stage skipped or unavailable)."
    else:
        for item in items:
            if not item["error"] and not item["summary"]:
                item["summary"] = "Completed by unlimited local cascade (Model A -> Model B)."

    return {
        "stages": {
            "local_a": author_model["id"],
            "local_b": local_reviewer["id"] if local_reviewer else None,
            "cloud_reviewers": [m["id"] for m in cloud_reviewers],
        },
        "verify": verify_status,
        "subtasks": {item["id"]: {k: item[k] for k in ("summary", "result", "history", "error")} for item in items},
    }


def run_tiered(args) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    models = [m for m in cfg["models"] if m.get("active", True)]
    subtasks = json.loads(Path(args.subtasks).read_text(encoding="utf-8"))
    res = tiered_cascade_batch(
        subtasks=subtasks,
        models=models,
        context_files=args.context_file or [],
        verify_command=args.verify_cmd,
        local_only=args.local_only,
    )
    Path(args.output).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    errors = sum(1 for v in res["subtasks"].values() if v.get("error"))
    print(f"Tiered cascade done: {len(res['subtasks']) - errors} ok, {errors} errors. Output: {args.output}")
    return 1 if errors else 0


def run(args) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    models = [m for m in cfg["models"] if m.get("active", True)]
    if args.local_only:
        models = [m for m in models if m["provider"] == "ollama"]
    if len(models) < 2:
        print("Configure at least 2 active models for cross-review.", file=sys.stderr)
        return 2
    subtasks = json.loads(Path(args.subtasks).read_text(encoding="utf-8"))
    rounds = max(1, min(args.rounds, 3))
    output = {}
    with cf.ThreadPoolExecutor(max_workers=args.parallel) as pool:
        futures = {pool.submit(cascade, st["task"], models, i, rounds): st.get("id", str(i))
                   for i, st in enumerate(subtasks)}
        for fut in cf.as_completed(futures):
            ident = futures[fut]
            try:
                output[ident] = fut.result()
            except Exception as e:  # one failing subtask doesn't stop the others
                output[ident] = {"error": str(e)}
    Path(args.output).write_text(json.dumps(output, indent=2), encoding="utf-8")
    errors = sum(1 for v in output.values() if "error" in v)
    print(f"{len(output) - errors} subtasks done, {errors} with errors. Results in {args.output}")
    return 1 if errors else 0


def remote_models(provider_name: str) -> list[str]:
    provider = PROVIDERS[provider_name]
    headers = {}
    if provider["key"] and os.environ.get(provider["key"]):
        headers["Authorization"] = f"Bearer {os.environ[provider['key']]}"
    with urllib.request.urlopen(urllib.request.Request(provider["base"] + "/models", headers=headers),
                                timeout=30) as r:
        return sorted(m["id"] for m in json.load(r).get("data", []))


def list_models(args) -> int:
    if args.remote:
        for ident in remote_models(args.remote):
            if not args.filter or args.filter.lower() in ident.lower():
                print(ident)
        return 0
    cfg = load_config(Path(args.config) if args.config else None)
    for m in cfg["models"]:
        provider = PROVIDERS[m["provider"]]
        ready = _ollama_running() if m["provider"] == "ollama" else bool(os.environ.get(provider["key"]))
        state = "ready" if ready else "needs setup"
        print(f"{'active  ' if m.get('active', True) else 'inactive'}  {m['provider']:10} {m['id']:45} {state}")
    return 0

# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="inspect hardware, project and setup")
    c.add_argument("--project", default=".", help="project folder, to tell code from text")
    c.add_argument("--type", choices=["code", "text"], help="force the project type")
    c.set_defaults(func=check)

    e = sub.add_parser("estimate", help="is delegating worth it?")
    e.add_argument("--input-tokens", type=int, default=0, help="tokens the task needs to read")
    e.add_argument("--output-tokens", type=int, required=True, help="tokens the task will produce")
    e.add_argument("--subtasks", type=int, default=1)
    e.add_argument("--file", action="append", help="file the task reads (added to the input)")
    e.set_defaults(func=estimate)

    r = sub.add_parser("run", help="run subtasks as a cascade")
    r.add_argument("subtasks", help='JSON file: [{"id": "...", "task": "..."}]')
    r.add_argument("--output", default="cascade-result.json")
    r.add_argument("--rounds", type=int, default=2, help="review rounds (1 to 3)")
    r.add_argument("--parallel", type=int, default=4)
    r.add_argument("--local-only", action="store_true", help="use Ollama models only (nothing leaves the computer)")
    r.add_argument("--config")
    r.set_defaults(func=run)

    t = sub.add_parser("tiered", help="run 3-stage tiered cascade (Local A -> Local B -> Cloud Final Review)")
    t.add_argument("subtasks", help='JSON file: [{"id": "...", "task": "..."}]')
    t.add_argument("--output", default="tiered-result.json")
    t.add_argument("--context-file", action="append", help="file read directly from disk into cascade context")
    t.add_argument("--verify-cmd", help="optional shell check run before cloud stage")
    t.add_argument("--local-only", action="store_true", help="skip cloud stage")
    t.add_argument("--config")
    t.set_defaults(func=run_tiered)

    m = sub.add_parser("list-models", help="show configured or available models")
    m.add_argument("--config")
    m.add_argument("--remote", choices=sorted(PROVIDERS), help="list the models the provider offers right now")
    m.add_argument("--filter", help="e.g. nemotron, free")
    m.set_defaults(func=list_models)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
