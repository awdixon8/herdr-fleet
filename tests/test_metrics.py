import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import metrics


class Metrics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "turns.jsonl"

    def write(self, *rows):
        base = {"date": "2026-11-16", "card": "A", "role": "implementer", "agent": "qwen", "model": "m1",
                "round": 1, "minutes": 10, "result": "accepted", "cause": ""}
        self.file.write_text("".join(json.dumps({**base, **row}) + "\n" for row in rows))

    def test_rates_ignore_blocked_turns_and_unmeasured_minutes(self):
        self.write({}, {"round": 2, "minutes": 30, "result": "rework"}, {"card": "B", "minutes": None},
                   {"card": "B", "minutes": 500, "result": "blocked"}, {"agent": "luna", "model": "m2", "minutes": 4})
        rows, problems = metrics.load(self.file)
        self.assertEqual(problems, [])
        qwen, luna = sorted(metrics.summarise(rows), key=lambda g: g["agent"], reverse=True)
        self.assertEqual((qwen["cards"], qwen["turns"], qwen["accepted"], qwen["rework"], qwen["blocked"]), (2, 4, 2, 1, 1))
        self.assertEqual(qwen["accepted_pct"], 67, "two of the three turns that were judged")
        self.assertEqual(qwen["median_minutes"], 20, "the blocked turn and the unmeasured one are left out")
        self.assertEqual((luna["turns"], luna["accepted_pct"], luna["median_minutes"]), (1, 100, 4))

    def test_a_model_change_in_the_same_role_is_a_separate_line(self):
        self.write({"role": "test", "agent": "test", "model": "m1"}, {"role": "test", "agent": "test", "model": "m2", "result": "rework"})
        groups = metrics.summarise(metrics.load(self.file)[0])
        self.assertEqual([(g["model"], g["accepted_pct"]) for g in groups], [("m1", 100), ("m2", 0)])

    def test_a_bad_line_is_reported_and_not_counted(self):
        self.write({}, {"result": "great"})
        with self.file.open("a") as handle:
            handle.write("not json\n" + json.dumps({"card": "A"}) + "\n")
        rows, problems = metrics.load(self.file)
        self.assertEqual(len(rows), 1)
        self.assertEqual([p.split(":")[0] for p in problems], ["line 2", "line 3", "line 4"])
        self.assertIsNone(metrics.summarise([{**rows[0], "result": "blocked"}])[0]["accepted_pct"], "nothing judged, no rate")


if __name__ == "__main__":
    unittest.main()
