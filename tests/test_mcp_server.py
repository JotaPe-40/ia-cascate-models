import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import cascade  # noqa: E402
import mcp_server  # noqa: E402


LOCAL_A = {"provider": "ollama", "id": "nemotron-3-nano:4b", "tier": "local"}
LOCAL_B = {"provider": "ollama", "id": "qwen2.5-coder:3b", "tier": "local"}
CLOUD_1 = {"provider": "nvidia", "id": "nvidia/nemotron-3-ultra-550b-a55b", "tier": "cloud"}


class TestTieredCascade(unittest.TestCase):
    def setUp(self) -> None:
        cascade.COOLDOWNS.clear()

    def test_vram_friendly_stage_order_runs_all_local_a_before_local_b(self) -> None:
        call_order: list[str] = []

        def fake_call(model, messages):
            call_order.append(model["id"])
            if model["id"] == LOCAL_A["id"]:
                return "draft_code"
            if model["id"] == LOCAL_B["id"]:
                return "reviewed_code"
            return json.dumps({"summary": "- polished", "result": "final_code"})

        subtasks = [
            {"id": "s1", "task": "Write func 1"},
            {"id": "s2", "task": "Write func 2"},
        ]
        res = cascade.tiered_cascade_batch(subtasks, [LOCAL_A, LOCAL_B, CLOUD_1], call=fake_call)

        # Must run ALL Local A tasks first, then ALL Local B tasks (single VRAM swap), then Cloud
        self.assertEqual(
            call_order,
            [LOCAL_A["id"], LOCAL_A["id"], LOCAL_B["id"], LOCAL_B["id"], CLOUD_1["id"], CLOUD_1["id"]],
        )
        self.assertEqual(res["subtasks"]["s1"]["result"], "final_code")
        self.assertEqual(res["subtasks"]["s2"]["summary"], "- polished")

    def test_4gb_vram_8gb_ram_recommends_nemotron_and_qwen_3b(self) -> None:
        rec = cascade.recommend_models(8.0, 4.0, False, "code")
        self.assertEqual(rec, ["nemotron-3-nano:4b", "qwen2.5-coder:3b"])

    def test_cloud_failure_falls_back_gracefully_to_local_b_output(self) -> None:
        def fake_call(model, messages):
            if model["id"] == LOCAL_A["id"]:
                return "draft_a"
            if model["id"] == LOCAL_B["id"]:
                return "polished_by_b"
            raise urllib.error.HTTPError("https://integrate.api.nvidia.com/v1", 429, "Rate limit", {}, None)

        res = cascade.tiered_cascade_batch(
            [{"id": "t1", "task": "Do work"}],
            [LOCAL_A, LOCAL_B, CLOUD_1],
            call=fake_call,
        )
        self.assertEqual(res["subtasks"]["t1"]["result"], "polished_by_b")
        self.assertIn("local cascade", res["subtasks"]["t1"]["summary"].lower())

    def test_context_files_and_output_file_via_mcp_tool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctx_file = Path(tmp) / "input.py"
            ctx_file.write_text("VALUE = 42\n", encoding="utf-8")
            out_file = Path(tmp) / "out.py"

            seen_prompts: list[str] = []

            def fake_call(model, messages):
                seen_prompts.append(messages[0]["content"])
                if model["tier"] == "cloud":
                    return json.dumps({"summary": "Done", "result": "VALUE = 84\n"})
                return "VALUE = 84\n"

            with mock.patch.object(mcp_server, "_active_models", return_value=[LOCAL_A, LOCAL_B, CLOUD_1]):
                with mock.patch.object(cascade, "call_model", side_effect=fake_call):
                    res = mcp_server.tool_cascade_run({
                        "task": "Double VALUE",
                        "context_files": [str(ctx_file)],
                        "output_file": str(out_file),
                    })

            self.assertTrue(res["ok"])
            self.assertEqual(res["written_to"], str(out_file))
            self.assertEqual(out_file.read_text(encoding="utf-8"), "VALUE = 84\n")
            self.assertIn("VALUE = 42", seen_prompts[0])

    def test_mcp_stdio_handshake_and_tools(self) -> None:
        script = str(SCRIPTS_DIR / "mcp_server.py")
        proc = subprocess.Popen(
            [sys.executable, script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        out, _err = proc.communicate("\n".join(json.dumps(r) for r in reqs) + "\n", timeout=15)
        self.assertEqual(proc.returncode, 0)
        lines = [json.loads(line) for line in out.strip().splitlines()]
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "ia-cascade")
        names = [t["name"] for t in lines[1]["result"]["tools"]]
        self.assertEqual(names, ["cascade_status", "cascade_estimate", "cascade_run", "cascade_single", "cascade_verify_loop"])


if __name__ == "__main__":
    unittest.main()
