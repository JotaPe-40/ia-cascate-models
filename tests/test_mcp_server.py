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
        self.assertEqual(
            names,
            [
                "cascade_status",
                "cascade_estimate",
                "cascade_run",
                "cascade_start",
                "cascade_job_status",
                "cascade_single",
                "cascade_verify_loop",
            ],
        )

    def test_large_gdscript_context_file_extracts_api_signatures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big_gd = Path(tmp) / "game_shell.gd"
            filler = "\tvar x := 1\n" * 400
            big_gd.write_text(
                "class_name GameShell\nextends Node2D\nsignal floor_loaded(id: String)\n"
                "func boot_shell() -> void:\n" + filler + "func get_camera() -> Camera2D:\n\treturn null\n",
                encoding="utf-8",
            )
            ctx = cascade.read_context_files([str(big_gd)], per_file_full_limit=500)
            self.assertIn("API SIGNATURES ONLY", ctx)
            self.assertIn("class_name GameShell", ctx)
            self.assertIn("func get_camera() -> Camera2D:", ctx)

    def test_malformed_cloud_json_envelope_never_leaks_into_result(self) -> None:
        broken_json = '{"summary": "fixed", "result": "extends Node\nunescaped newline"}'
        summary, result = cascade._parse_cloud_json(broken_json, "```gdscript\nextends Node\n```")
        self.assertIn("malformed JSON", summary)
        self.assertEqual(result.strip(), "extends Node")
        self.assertTrue(cascade.is_suspicious_json_envelope('{"summary": "x", "result": "y"}', "test.gd"))
        self.assertFalse(cascade.is_suspicious_json_envelope('{"summary": "x", "result": "y"}', "data.json"))

    def test_safe_write_output_refuses_concurrent_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "test.gd"
            initial = cascade.snapshot_file_state(target)
            # Orchestrator writes the file while cascade is still running
            target.write_text("# written by orchestrator\n", encoding="utf-8")
            res = cascade.safe_write_output(target, "# stale cascade output\n", initial)
            self.assertFalse(res["written"])
            self.assertIn("conflict", res)
            self.assertEqual(target.read_text(encoding="utf-8"), "# written by orchestrator\n")

    def test_async_cascade_start_and_job_status(self) -> None:
        import time as _time

        def fake_call(model, messages):
            if model["tier"] == "cloud":
                return json.dumps({"summary": "async ok", "result": "FINAL_ASYNC_CODE"})
            return "DRAFT_CODE"

        with mock.patch.object(mcp_server, "_active_models", return_value=[LOCAL_A, LOCAL_B, CLOUD_1]):
            with mock.patch.object(cascade, "call_model", side_effect=fake_call):
                started = mcp_server.tool_cascade_start({"task": "Generate async module"})
                self.assertTrue(started["ok"])
                job_id = started["job_id"]
                final_status = None
                for _ in range(50):
                    st = mcp_server.tool_cascade_job_status({"job_id": job_id})
                    if st["status"] != "running":
                        final_status = st
                        break
                    _time.sleep(0.02)

        self.assertIsNotNone(final_status)
        self.assertEqual(final_status["status"], "done")
        self.assertEqual(final_status["result"]["subtasks"]["main"]["result"], "FINAL_ASYNC_CODE")

    def test_cloud_delimiter_format_parses_unescaped_code_cleanly(self) -> None:
        cloud_raw = (
            "===SUMMARY===\n"
            "- Fixed return typing\n"
            "- Handled null preset\n"
            "===RESULT===\n"
            'class_name DifficultyResolver\n\nstatic func label() -> String:\n\treturn "Hard \\"Mode\\""\n'
        )
        summary, result = cascade._parse_cloud_json(cloud_raw, "fallback")
        self.assertIn("Fixed return typing", summary)
        self.assertIn('class_name DifficultyResolver', result)
        self.assertIn('return "Hard \\"Mode\\""', result)

    def test_stage2_prose_regression_is_rejected_keeping_stage1_code(self) -> None:
        stage1_code = (
            "class_name DifficultyResolver\n"
            "extends RefCounted\n\n"
            "static func resolve(preset: String, overrides: Dictionary) -> Dictionary:\n"
            "\tvar out := {\"preset\": preset}\n"
            "\tfor k in overrides.keys():\n"
            "\t\tout[k] = overrides[k]\n"
            "\treturn out\n"
        )
        stage2_prose = "The CameraConfig file looks fine. You should check zoom bounds in CameraConfig."

        def fake_call(model, messages):
            if model["id"] == LOCAL_A["id"]:
                return stage1_code
            if model["id"] == LOCAL_B["id"]:
                return stage2_prose
            return f"===SUMMARY===\n- Kept Stage 1 code\n===RESULT===\n{stage1_code}"

        res = cascade.tiered_cascade_batch(
            [{"id": "r1", "task": "Implement DifficultyResolver"}],
            [LOCAL_A, LOCAL_B, CLOUD_1],
            call=fake_call,
        )
        hist = res["subtasks"]["r1"]["history"]
        stage2_entry = next(h for h in hist if h["stage"] == "stage2_local_b")
        self.assertTrue(stage2_entry["rejected_regression"])
        self.assertFalse(stage2_entry["changed"])
        self.assertIn("class_name DifficultyResolver", res["subtasks"]["r1"]["result"])


if __name__ == "__main__":
    unittest.main()
