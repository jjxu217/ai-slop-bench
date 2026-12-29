import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from paired_panel import exact_p, holm, load_file, strict, wilson
from run_harbor_codex import parse_codex_jsonl


class PairedAnalysisTests(unittest.TestCase):
    def test_discordant_pairs(self):
        self.assertEqual(exact_p(0, 0), 1)
        self.assertEqual(exact_p(1, 1), 1)
        self.assertEqual(exact_p(0, 6), 0.03125)
        self.assertEqual(exact_p(8, 3), 0.2265625)
        self.assertEqual(exact_p(3, 8), exact_p(8, 3))

    def test_holm_order_and_monotonicity(self):
        self.assertEqual(holm({"b": .012, "a": .01, "c": .8}), {"a": .03, "b": .03, "c": .8})
        self.assertEqual(holm({"a": .8, "b": .9}), {"a": 1, "b": 1})

    def test_wilson_boundaries(self):
        self.assertAlmostEqual(wilson(0, 25)[1], .13319, places=5)
        self.assertAlmostEqual(wilson(25, 25)[0], .86681, places=5)
        self.assertAlmostEqual(wilson(0, 25)[0], 0)

    def test_reply_only_not_a_strict_pass(self):
        for mode in ("reply", "file", "reconnected_file", "reply_only"):
            self.assertEqual(strict({"delivery": mode, "passed": 1}), int(mode != "reply_only"))
            self.assertEqual(strict({"delivery": mode, "passed": 0}), 0)

    def test_missing_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rows.jsonl"
            row = json.dumps(dict(model="m", arm="arm-a", task="t")) + "\n"
            for text in ("", row * 2):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_file(path, {("m", "arm-a", "t")})

    def test_reconnect_only_cleared_by_success(self):
        retry = json.dumps(dict(type="error", message="Reconnecting... 1/5")) + "\n"
        done = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 3}})
        self.assertTrue(parse_codex_jsonl(retry)["failed_event"])
        result = parse_codex_jsonl(retry + done)
        self.assertTrue(result["recovered"])
        self.assertFalse(result["failed_event"])
        self.assertEqual(result["usage"]["input_tokens"], 3)
        failed = json.dumps({"type": "turn.failed"}) + "\n"
        self.assertTrue(parse_codex_jsonl(failed + done)["failed_event"])


if __name__ == "__main__":
    unittest.main()
