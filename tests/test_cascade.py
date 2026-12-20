import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import cascade  # noqa: E402

A = {"provider": "ollama", "id": "a"}
B = {"provider": "nvidia", "id": "b"}
C = {"provider": "openrouter", "id": "c"}


class TestEstimate(unittest.TestCase):
    def test_small_task_not_worth_it(self):
        self.assertFalse(cascade.estimate_cost(300, 200)["worth_it"])

    def test_large_task_worth_it(self):
        r = cascade.estimate_cost(40_000, 8_000, subtasks=4)
        self.assertTrue(r["worth_it"])
        self.assertGreater(r["savings"], 0.5)

    def test_many_small_subtasks_not_worth_it(self):
        self.assertFalse(cascade.estimate_cost(2_000, 1_000, subtasks=10)["worth_it"])


class TestHardware(unittest.TestCase):
    def test_nemotron_by_memory(self):
        self.assertEqual(cascade.recommend_nemotron(64, 24, False), "nemotron-3-nano:30b")
        self.assertEqual(cascade.recommend_nemotron(16, 0, False), "nemotron-3-nano:4b")
        self.assertEqual(cascade.recommend_nemotron(36, 0, True), "nemotron-3-nano:30b")
        self.assertIsNone(cascade.recommend_nemotron(4, 0, False))


class TestRecommendation(unittest.TestCase):
    def test_code_gets_code_model(self):
        self.assertEqual(cascade.recommend_models(16, 0, False, "code"),
                         ["nemotron-3-nano:4b", "qwen2.5-coder:7b"])

    def test_text_gets_gemma(self):
        self.assertEqual(cascade.recommend_models(64, 24, False, "text"),
                         ["nemotron-3-nano:30b", "gemma3:12b"])

    def test_weak_pc_gets_small_model_only(self):
        self.assertEqual(cascade.recommend_models(4, 0, False, "code"), ["qwen2.5-coder:1.5b"])

    def test_project_type(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.py", "b.py", "README.md"):
                Path(d, n).write_text("x")
            self.assertEqual(cascade.project_type(Path(d)), "code")
            for n in ("c1.md", "c2.md", "c3.md"):
                Path(d, n).write_text("x")
            self.assertEqual(cascade.project_type(Path(d)), "text")


class TestCascade(unittest.TestCase):
    def test_reviewer_is_never_the_last_author(self):
        order = cascade.model_order([A, B, C], start=1, rounds=3)
        self.assertEqual([m["id"] for m in order], ["b", "c", "a", "b"])
        for before, after in zip(order, order[1:]):
            self.assertNotEqual(before["id"], after["id"])

    def test_stops_when_reviewer_approves(self):
        calls = []

        def fake(model, messages):
            calls.append(model["id"])
            return "version 1" if len(calls) == 1 else "APPROVED"

        r = cascade.cascade("task", [A, B, C], 0, 3, call=fake)
        self.assertEqual(calls, ["a", "b"])
        self.assertEqual(r["result"], "version 1")
        self.assertTrue(r["approved_by_last_reviewer"])

    def test_reviewer_fix_is_passed_on(self):
        seen = []

        def fake(model, messages):
            seen.append(messages[0]["content"])
            return {"a": "v1", "b": "v2", "c": "APPROVED"}[model["id"]]

        r = cascade.cascade("t", [A, B, C], 0, 2, call=fake)
        self.assertEqual(r["result"], "v2")
        self.assertIn("v2", seen[-1])

    def test_round_limit(self):
        n = []
        cascade.cascade("t", [A, B], 0, 2, call=lambda m, msg: n.append(1) or "another version")
        self.assertEqual(len(n), 3)  # do + 2 reviews


class TestVram(unittest.TestCase):
    def test_vram_falls_back_to_sysfs(self):
        with unittest.mock.patch("sys.platform", "linux"), \
             unittest.mock.patch.object(cascade, "_vram_nvidia", return_value=0.0), \
             unittest.mock.patch.object(cascade, "_vram_amd_tool", return_value=0.0), \
             unittest.mock.patch.object(cascade, "_vram_linux_sysfs", return_value=12.0):
            self.assertEqual(cascade._vram_gb(), 12.0)

    def test_vram_prefers_nvidia(self):
        with unittest.mock.patch.object(cascade, "_vram_nvidia", return_value=16.0), \
             unittest.mock.patch.object(cascade, "_vram_amd_tool", return_value=99.0):
            self.assertEqual(cascade._vram_gb(), 16.0)

    def test_vram_zero_without_gpu(self):
        with unittest.mock.patch.object(cascade, "_vram_nvidia", return_value=0.0), \
             unittest.mock.patch.object(cascade, "_vram_amd_tool", return_value=0.0), \
             unittest.mock.patch.object(cascade, "_vram_linux_sysfs", return_value=0.0), \
             unittest.mock.patch.object(cascade.platform, "system", return_value="Linux"):
            self.assertEqual(cascade._vram_gb(), 0.0)


class TestConfig(unittest.TestCase):
    def test_example_is_valid(self):
        cfg = cascade.load_config(cascade.EXAMPLE_CONFIG)
        active = [m for m in cfg["models"] if m.get("active", True)]
        self.assertGreaterEqual(len(active), 2)
        for m in cfg["models"]:
            self.assertIn(m["provider"], cascade.PROVIDERS)


if __name__ == "__main__":
    unittest.main()
