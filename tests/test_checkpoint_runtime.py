import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from checkpoint_runtime import (
    Step, StepLog, Checkpoint, CheckpointStore, DurableRuntime,
    MetricsCollector, CheckpointChain, RuntimeError_, build_demo_steps,
)


class TestStep(unittest.TestCase):
    def test_empty_name_rejected(self):
        with self.assertRaises(ValueError):
            Step("", lambda s: s)

    def test_negative_retries_rejected(self):
        with self.assertRaises(ValueError):
            Step("x", lambda s: s, max_retries=-1)


class TestCheckpoint(unittest.TestCase):
    def test_digest_stable(self):
        c = Checkpoint("r", state={"a": 1, "b": 2})
        self.assertEqual(c.digest(), Checkpoint("r", state={"b": 2, "a": 1}).digest())

    def test_to_from_dict_roundtrip(self):
        c = Checkpoint("r", state={"a": 1}, completed=["s1"])
        c.logs.append(StepLog("s1", "ok", 1, 0.0))
        restored = Checkpoint.from_dict(c.to_dict())
        self.assertEqual(restored.state, {"a": 1})
        self.assertEqual(len(restored.logs), 1)


class TestCheckpointStore(unittest.TestCase):
    def test_save_load(self):
        with tempfile.TemporaryDirectory() as d:
            st = CheckpointStore(str(Path(d) / "cp.json"))
            self.assertFalse(st.exists())
            st.save(Checkpoint("r", state={"x": 1}))
            self.assertTrue(st.exists())
            self.assertEqual(st.load().state, {"x": 1})

    def test_load_missing_raises(self):
        with tempfile.TemporaryDirectory() as d:
            st = CheckpointStore(str(Path(d) / "none.json"))
            with self.assertRaises(RuntimeError_):
                st.load()

    def test_clear(self):
        with tempfile.TemporaryDirectory() as d:
            st = CheckpointStore(str(Path(d) / "cp.json"))
            st.save(Checkpoint("r"))
            st.clear()
            self.assertFalse(st.exists())


class TestDurableRuntime(unittest.TestCase):
    def test_normal_run(self):
        with tempfile.TemporaryDirectory() as d:
            rt = DurableRuntime("r", build_demo_steps(), CheckpointStore(str(Path(d) / "c.json")))
            cp = rt.run({"origin": "x"})
            self.assertEqual(cp.state["count"], 3)
            self.assertEqual(len(cp.completed), 3)

    def test_duplicate_step_names_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError_):
                DurableRuntime("r", [Step("x", lambda s: s), Step("x", lambda s: s)],
                               CheckpointStore(str(Path(d) / "c.json")))

    def test_fail_at_saves_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            st = CheckpointStore(str(Path(d) / "c.json"))
            rt = DurableRuntime("r", build_demo_steps(), st)
            with self.assertRaises(RuntimeError_):
                rt.run({}, fail_at="transform")
            cp = st.load()
            self.assertEqual(cp.completed, ["fetch"])
            self.assertEqual(cp.cursor, 1)

    def test_resume_skips_completed(self):
        with tempfile.TemporaryDirectory() as d:
            st = CheckpointStore(str(Path(d) / "c.json"))
            rt = DurableRuntime("r", build_demo_steps(), st)
            with self.assertRaises(RuntimeError_):
                rt.run({}, fail_at="transform")
            rt2 = DurableRuntime("r", build_demo_steps(), st)
            cp = rt2.resume()
            skipped = [l for l in cp.logs if l.status == "skipped"]
            self.assertEqual(len(skipped), 1)
            self.assertEqual(cp.state["count"], 3)

    def test_verify_state(self):
        with tempfile.TemporaryDirectory() as d:
            rt = DurableRuntime("r", build_demo_steps(), CheckpointStore(str(Path(d) / "c.json")))
            cp = rt.run({})
            self.assertTrue(rt.verify_state(cp.digest()))
            self.assertFalse(rt.verify_state("bad"))

    def test_retry_budget(self):
        with tempfile.TemporaryDirectory() as d:
            calls = {"n": 0}
            def flaky(s):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise ValueError("x")
                s["ok"] = True
                return s
            rt = DurableRuntime("r", [Step("f", flaky, max_retries=3)],
                                CheckpointStore(str(Path(d) / "c.json")))
            rt.run({})
            self.assertEqual(calls["n"], 3)

    def test_status_shape(self):
        with tempfile.TemporaryDirectory() as d:
            rt = DurableRuntime("r", build_demo_steps(), CheckpointStore(str(Path(d) / "c.json")))
            rt.run({})
            st = rt.status()
            self.assertIn("digest", st)
            self.assertEqual(st["completed"], 3)


class TestMetricsAndChain(unittest.TestCase):
    def test_metrics_collect(self):
        cp = Checkpoint("r")
        cp.logs = [StepLog("a", "ok", 1, 0.0), StepLog("a", "retry", 1, 0.0)]
        m = MetricsCollector().collect(cp)
        self.assertEqual(m["a"].calls, 1)
        self.assertEqual(m["a"].retries, 1)

    def test_metrics_summary(self):
        cp = Checkpoint("r")
        cp.logs = [StepLog("a", "ok", 1, 0.0)]
        s = MetricsCollector().summary(cp)
        self.assertEqual(s["total_calls"], 1)

    def test_chain_append_restore(self):
        with tempfile.TemporaryDirectory() as d:
            chain = CheckpointChain(str(Path(d) / "ch"), "r")
            chain.append(Checkpoint("r", state={"v": 1}))
            chain.append(Checkpoint("r", state={"v": 2}))
            self.assertEqual(len(chain.versions), 2)
            self.assertEqual(chain.restore(0).state, {"v": 1})
            self.assertEqual(chain.latest().state, {"v": 2})

    def test_chain_out_of_range(self):
        with tempfile.TemporaryDirectory() as d:
            chain = CheckpointChain(str(Path(d) / "ch"), "r")
            with self.assertRaises(RuntimeError_):
                chain.restore(0)


if __name__ == "__main__":
    unittest.main()
