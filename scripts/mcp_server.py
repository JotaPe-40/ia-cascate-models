#!/usr/bin/env python3
"""
ia-cascade MCP Server (Stdio, zero external dependencies).

Runs the entire 3-stage cascade OUTSIDE the paid orchestrator's context window:
  Stage 1: Unlimited Local Model A (e.g., nemotron-3-nano:4b) - batch execution
  Stage 2: Unlimited Local Model B (e.g., qwen2.5-coder:3b)  - single VRAM swap review
  Stage 2.5: Optional deterministic verify_command
  Stage 3: Free Cloud Limited (NVIDIA NIM / OpenRouter :free) - final polish & summary

The paid agent (Claude / Antigravity) sends 1 concise request (with file paths,
not pasted code) and receives only the final ready-to-use output + short summary.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cascade  # noqa: E402

SERVER_NAME = "ia-cascade"
SERVER_VERSION = "2.3.0"

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def log(msg: str) -> None:
    sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
    sys.stderr.flush()


def _active_models(config_path: str | None = None) -> list[dict[str, Any]]:
    cfg = cascade.load_config(Path(config_path) if config_path else None)
    models = [m for m in cfg["models"] if m.get("active", True)]

    local_provider = os.environ.get("LOCAL_PROVIDER", "").strip().lower()
    if local_provider in ("ollama", "lmstudio"):
        for m in models:
            if m.get("tier") == "local" or cascade.PROVIDERS.get(m["provider"], {}).get("local"):
                m["provider"] = local_provider

    model_a = os.environ.get("CASCADE_LOCAL_A", "").strip()
    model_b = os.environ.get("CASCADE_LOCAL_B", "").strip()
    local_idx = 0
    for m in models:
        if m.get("tier") == "local" or cascade.PROVIDERS.get(m["provider"], {}).get("local"):
            if local_idx == 0 and model_a:
                m["id"] = model_a
            elif local_idx == 1 and model_b:
                m["id"] = model_b
            local_idx += 1

    return models


def tool_cascade_status(args: dict[str, Any]) -> dict[str, Any]:
    models = _active_models(args.get("config"))
    ollama_on = cascade._ollama_running()
    lmstudio_on = cascade._lmstudio_running()
    nim_cd, nim_rem = cascade.is_in_cooldown("nvidia")
    or_cd, or_rem = cascade.is_in_cooldown("openrouter")

    return {
        "server": f"{SERVER_NAME} {SERVER_VERSION}",
        "active_models": [{"provider": m["provider"], "id": m["id"], "tier": m.get("tier", "auto"), "role": m.get("role", "")} for m in models],
        "providers": {
            "ollama_local": {"online": ollama_on, "installed_models": cascade._ollama_models() if ollama_on else []},
            "lmstudio_local": {"online": lmstudio_on, "installed_models": cascade._lmstudio_models() if lmstudio_on else []},
            "nvidia_cloud_free": {"configured": bool(os.environ.get("NVIDIA_API_KEY")), "in_cooldown": nim_cd, "cooldown_remaining_s": nim_rem},
            "openrouter_cloud_free": {"configured": bool(os.environ.get("OPENROUTER_API_KEY")), "in_cooldown": or_cd, "cooldown_remaining_s": or_rem},
        },
    }


def tool_cascade_estimate(args: dict[str, Any]) -> dict[str, Any]:
    tokens_in = int(args.get("input_tokens", 0))
    for path in args.get("files") or []:
        p = Path(path)
        if p.is_file():
            tokens_in += p.stat().st_size // 4
    res = cascade.estimate_cost(
        input_tokens=tokens_in,
        output_tokens=int(args["output_tokens"]),
        subtasks=int(args.get("subtasks", 1)),
    )
    res["input_tokens"] = tokens_in
    return res


def _execute_cascade_job(args: dict[str, Any], on_stage=None) -> dict[str, Any]:
    models = _active_models(args.get("config"))
    subtasks = args.get("subtasks")
    if not subtasks:
        subtasks = [{"id": "main", "task": str(args["task"])}]

    output_file = args.get("output_file")
    initial_state = cascade.snapshot_file_state(output_file) if output_file else (False, 0)

    res = cascade.tiered_cascade_batch(
        subtasks=subtasks,
        models=models,
        context_files=args.get("context_files") or [],
        verify_command=args.get("verify_command"),
        local_only=bool(args.get("local_only", False)),
        on_stage=on_stage,
    )

    if output_file and len(res["subtasks"]) == 1:
        only_item = next(iter(res["subtasks"].values()))
        if not only_item.get("error"):
            write_res = cascade.safe_write_output(output_file, only_item["result"], initial_state)
            if write_res.get("written"):
                return {
                    "ok": True,
                    "written_to": write_res["written_to"],
                    "summary": only_item["summary"],
                    "stages": res["stages"],
                    "verify": res["verify"],
                    "history": only_item["history"],
                }
            return {
                "ok": False,
                "error": write_res.get("conflict") or write_res.get("error") or "Safe write aborted.",
                "summary": only_item["summary"],
                "result": only_item["result"],
                "stages": res["stages"],
                "history": only_item["history"],
            }

    return {"ok": True, **res}


def tool_cascade_run(args: dict[str, Any]) -> dict[str, Any]:
    return _execute_cascade_job(args)


def tool_cascade_start(args: dict[str, Any]) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:10]
    started = time.monotonic()
    with JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "stage": "queued",
            "started_at": started,
            "result": None,
            "error": None,
        }

    def _on_stage(stage_name: str) -> None:
        with JOBS_LOCK:
            if job_id in JOBS:
                JOBS[job_id]["stage"] = stage_name

    def _worker() -> None:
        try:
            res = _execute_cascade_job(args, on_stage=_on_stage)
            with JOBS_LOCK:
                JOBS[job_id]["status"] = "done" if res.get("ok") else "failed"
                JOBS[job_id]["stage"] = "done"
                JOBS[job_id]["elapsed_seconds"] = round(time.monotonic() - started, 2)
                JOBS[job_id]["result"] = res
        except Exception as exc:
            with JOBS_LOCK:
                JOBS[job_id]["status"] = "failed"
                JOBS[job_id]["stage"] = "error"
                JOBS[job_id]["elapsed_seconds"] = round(time.monotonic() - started, 2)
                JOBS[job_id]["error"] = str(exc)

    thread = threading.Thread(target=_worker, name=f"cascade-job-{job_id}", daemon=True)
    thread.start()
    return {
        "ok": True,
        "job_id": job_id,
        "status": "running",
        "message": "Cascade started in background (no 3-minute MCP timeout). Poll with cascade_job_status.",
    }


def tool_cascade_job_status(args: dict[str, Any]) -> dict[str, Any]:
    job_id = str(args["job_id"])
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return {"ok": False, "error": f"Unknown job_id: {job_id}"}
        status = job["status"]
        stage = job["stage"]
        elapsed = job.get("elapsed_seconds") if status != "running" else round(time.monotonic() - job["started_at"], 2)
        result = job.get("result")
        error = job.get("error")

    payload: dict[str, Any] = {
        "ok": True,
        "job_id": job_id,
        "status": status,
        "stage": stage,
        "elapsed_seconds": elapsed,
    }
    if status != "running":
        if result is not None:
            payload["result"] = result
        if error is not None:
            payload["error"] = error
    return payload


def tool_cascade_single(args: dict[str, Any]) -> dict[str, Any]:
    models = _active_models(args.get("config"))
    local_models, cloud_models = cascade._split_tier_models(models)
    tier = str(args.get("tier", "local_a")).lower().strip()

    chosen: dict[str, Any] | None = None
    if tier == "local_a" and local_models:
        chosen = local_models[0]
    elif tier == "local_b" and len(local_models) >= 2:
        chosen = local_models[1]
    elif tier in ("cloud_heavy", "cloud") and cloud_models:
        chosen = cloud_models[0]
    elif tier == "cloud_fast" and cloud_models:
        chosen = cloud_models[-1]
    else:
        chosen = local_models[0] if local_models else (cloud_models[0] if cloud_models else None)

    if not chosen:
        return {"ok": False, "error": "No matching active model available."}

    model_copy = dict(chosen)
    if args.get("max_tokens"):
        model_copy["max_tokens"] = int(args["max_tokens"])

    messages: list[dict[str, str]] = []
    if args.get("system_prompt"):
        messages.append({"role": "system", "content": str(args["system_prompt"])})
    messages.append({"role": "user", "content": str(args["prompt"])})

    content = cascade.call_model(model_copy, messages)
    return {"ok": True, "provider": model_copy["provider"], "model": model_copy["id"], "content": content}


def tool_cascade_verify_loop(args: dict[str, Any]) -> dict[str, Any]:
    prompt = str(args["prompt"])
    tier = str(args.get("tier", "local_a"))
    max_retries = max(0, min(int(args.get("max_retries", 2)), 5))
    rules = args.get("validation_rules") or {}
    must_contain = [str(x) for x in rules.get("must_contain", [])]
    must_not_contain = [str(x) for x in rules.get("must_not_contain", [])]
    require_json = bool(rules.get("valid_json", False))

    current_prompt = prompt
    history: list[dict[str, Any]] = []
    last_content = ""

    for attempt in range(1, max_retries + 2):
        res = tool_cascade_single({"prompt": current_prompt, "tier": tier, "max_tokens": args.get("max_tokens", 2048)})
        if not res.get("ok"):
            return {"ok": False, "attempts": attempt, "error": res.get("error"), "history": history}
        last_content = res["content"]
        errors: list[str] = []
        if require_json:
            try:
                json.loads(last_content)
            except Exception as exc:
                errors.append(f"Invalid JSON: {exc}")
        for tok in must_contain:
            if tok not in last_content:
                errors.append(f"Missing required substring: {tok!r}")
        for tok in must_not_contain:
            if tok in last_content:
                errors.append(f"Contains forbidden substring: {tok!r}")
        history.append({"attempt": attempt, "model": res["model"], "errors": errors})
        if not errors:
            return {"ok": True, "attempts": attempt, "model": res["model"], "content": last_content, "history": history}
        current_prompt = (
            f"{prompt}\n\nYour previous answer failed validation:\n"
            + "\n".join(f"- {e}" for e in errors)
            + "\n\nFix ONLY those issues and return the complete corrected output."
        )

    return {"ok": False, "attempts": max_retries + 1, "error": "Validation failed after max retries.", "last_content": last_content, "history": history}


TOOLS_SCHEMA = [
    {
        "name": "cascade_status",
        "description": "Check active cascade models (Local A, Local B, Cloud Free), Ollama/LM Studio status, cloud API keys, and rate-limit cooldowns.",
        "inputSchema": {"type": "object", "properties": {"config": {"type": "string"}}, "additionalProperties": False},
    },
    {
        "name": "cascade_estimate",
        "description": "Estimate whether delegating a task to the cascade saves paid orchestrator tokens (worth_it=true when savings >= 40%).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_tokens": {"type": "integer"},
                "input_tokens": {"type": "integer"},
                "subtasks": {"type": "integer"},
                "files": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["output_tokens"],
        },
    },
    {
        "name": "cascade_run",
        "description": (
            "Run the full 3-stage cascade outside the paid agent's context: "
            "Stage 1 Local Model A (batch, unlimited) -> Stage 2 Local Model B (single VRAM swap, unlimited) -> "
            "optional verify_command -> Stage 3 Free Cloud final review & summary. "
            "Pass context_files so the MCP reads files from disk without spending orchestrator tokens, and optional output_file to write ready code directly."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Single task description (if subtasks is omitted)."},
                "subtasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "task": {"type": "string"},
                            "context_files": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["task"],
                    },
                },
                "context_files": {"type": "array", "items": {"type": "string"}},
                "verify_command": {"type": "string", "description": "Optional deterministic command run before cloud stage."},
                "output_file": {"type": "string", "description": "Optional path to write final output directly (returns only summary + status)."},
                "local_only": {"type": "boolean", "description": "Keep everything local (skip cloud stage)."},
                "config": {"type": "string"},
            },
        },
    },
    {
        "name": "cascade_start",
        "description": (
            "Start the full 3-stage cascade asynchronously in the background and return a job_id immediately. "
            "Use this instead of cascade_run for medium/large tasks or batches on 4GB VRAM GPUs so all 3 stages "
            "complete without hitting the 3-minute synchronous MCP client timeout."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "subtasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "task": {"type": "string"},
                            "context_files": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["task"],
                    },
                },
                "context_files": {"type": "array", "items": {"type": "string"}},
                "verify_command": {"type": "string"},
                "output_file": {"type": "string"},
                "local_only": {"type": "boolean"},
                "config": {"type": "string"},
            },
        },
    },
    {
        "name": "cascade_job_status",
        "description": "Check the current stage and final result of a background job started with cascade_start.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
    {
        "name": "cascade_single",
        "description": "Run a single prompt on a specific cascade tier (local_a, local_b, cloud_fast, cloud_heavy).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "system_prompt": {"type": "string"},
                "tier": {"type": "string", "enum": ["local_a", "local_b", "cloud_fast", "cloud_heavy"]},
                "max_tokens": {"type": "integer"},
                "config": {"type": "string"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "cascade_verify_loop",
        "description": "Run a local micro-task or pre-review with automatic validation and retry loop.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "tier": {"type": "string", "enum": ["local_a", "local_b", "cloud_fast", "cloud_heavy"]},
                "max_retries": {"type": "integer"},
                "max_tokens": {"type": "integer"},
                "validation_rules": {
                    "type": "object",
                    "properties": {
                        "valid_json": {"type": "boolean"},
                        "must_contain": {"type": "array", "items": {"type": "string"}},
                        "must_not_contain": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
            "required": ["prompt"],
        },
    },
]

TOOL_HANDLERS = {
    "cascade_status": tool_cascade_status,
    "cascade_estimate": tool_cascade_estimate,
    "cascade_run": tool_cascade_run,
    "cascade_start": tool_cascade_start,
    "cascade_job_status": tool_cascade_job_status,
    "cascade_single": tool_cascade_single,
    "cascade_verify_loop": tool_cascade_verify_loop,
}


def send_response(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_request(req: dict[str, Any]) -> None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}
    if req_id is None:
        return

    if method == "initialize":
        send_response({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        })
        return

    if method == "ping":
        send_response({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        send_response({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}})
        return

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        handler = TOOL_HANDLERS.get(tool_name)
        if not handler:
            send_response({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"}})
            return
        try:
            res_obj = handler(arguments)
            is_err = isinstance(res_obj, dict) and res_obj.get("ok") is False
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res_obj, ensure_ascii=False, indent=2)}], "isError": is_err},
            })
        except Exception as exc:
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Tool execution error: {exc}"}], "isError": True},
            })
        return

    send_response({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})


def main() -> None:
    log("Started")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            log(f"Invalid JSON input: {exc}")
            continue
        if not isinstance(req, dict):
            log("Ignoring non-object JSON-RPC message")
            continue
        handle_request(req)


if __name__ == "__main__":
    main()
