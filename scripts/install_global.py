#!/usr/bin/env python3
"""
Global installer for ia-cascate-models (Antigravity & Claude Code).

Installs:
  - Skill (SKILL.md) globally so /cascade-delegation & /setup-opennemotron work in every project
  - Global orchestration rule (Antigravity)
  - MCP server registration ("ia-cascade") preserving existing servers and API keys
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MCP_SERVER_SCRIPT = REPO_ROOT / "scripts" / "mcp_server.py"
SKILL_SOURCE = REPO_ROOT / "SKILL.md"
RULE_SOURCE = REPO_ROOT / "rules" / "ia-cascade-orchestration.md"


def merge_mcp_json(config_path: Path, local_provider: str, local_a: str, local_b: str) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    if config_path.is_file():
        raw = config_path.read_text(encoding="utf-8").strip()
        if raw:
            data = json.loads(raw)

    servers = data.setdefault("mcpServers", {})
    existing_env = servers.get("ia-cascade", {}).get("env", {})

    # Preserve existing keys from ia-cascade or legacy nemotron-router if present
    legacy_env = servers.get("nemotron-router", {}).get("env", {})
    nvidia_key = existing_env.get("NVIDIA_API_KEY") or legacy_env.get("NVIDIA_API_KEY") or ""
    openrouter_key = existing_env.get("OPENROUTER_API_KEY") or legacy_env.get("OPENROUTER_API_KEY") or ""

    servers["ia-cascade"] = {
        "command": sys.executable,
        "args": [str(MCP_SERVER_SCRIPT)],
        "env": {
            "NVIDIA_API_KEY": nvidia_key,
            "OPENROUTER_API_KEY": openrouter_key,
            "LOCAL_PROVIDER": local_provider,
            "CASCADE_LOCAL_A": local_a,
            "CASCADE_LOCAL_B": local_b,
        },
    }
    config_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def install_antigravity(home: Path, local_provider: str, local_a: str, local_b: str) -> None:
    cfg_root = home / ".gemini" / "config"
    skill_dir = cfg_root / "skills" / "cascade-delegation"
    skill_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SKILL_SOURCE, skill_dir / "SKILL.md")

    if RULE_SOURCE.is_file():
        rules_dir = cfg_root / "rules"
        rules_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(RULE_SOURCE, rules_dir / "ia-cascade-orchestration.md")

    merge_mcp_json(cfg_root / "mcp_config.json", local_provider, local_a, local_b)
    print(f"[antigravity] Installed global skill, rule, and MCP entry in {cfg_root}")


def install_claude(home: Path, local_provider: str, local_a: str, local_b: str) -> None:
    skill_dir = home / ".claude" / "skills" / "cascade-delegation"
    skill_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SKILL_SOURCE, skill_dir / "SKILL.md")

    merge_mcp_json(home / ".claude.json", local_provider, local_a, local_b)
    print(f"[claude] Installed global skill in {skill_dir} and MCP entry in {home / '.claude.json'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Install ia-cascate-models globally for Antigravity and/or Claude Code.")
    parser.add_argument("--agent", choices=["antigravity", "claude", "all"], default="all")
    parser.add_argument("--local-provider", choices=["ollama", "lmstudio"], default="ollama")
    parser.add_argument("--local-a", default="nemotron-3-nano:4b")
    parser.add_argument("--local-b", default="qwen2.5-coder:3b")
    args = parser.parse_args()

    home = Path.home()
    if args.agent in ("antigravity", "all"):
        install_antigravity(home, args.local_provider, args.local_a, args.local_b)
    if args.agent in ("claude", "all"):
        install_claude(home, args.local_provider, args.local_a, args.local_b)

    print("Done. Restart Antigravity / Claude Code to load the global skill and ia-cascade MCP server.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
