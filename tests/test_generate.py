import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import generate


class Generate(unittest.TestCase):
    RELEASES = [{"tagName": "news-2026-12-30-3", "publishedAt": "2026-12-30T09:00:00Z"}, {"tagName": "bulletin-2026-12-30-pm", "publishedAt": "2026-12-30T08:00:00Z"},
                {"tagName": "bulletin-2026-12-30-am", "publishedAt": "2026-12-29T20:00:00Z"}]

    def test_each_kind_gets_its_own_new_release(self):
        self.assertEqual(generate.newest(self.RELEASES, "long", "2026-12-30T07:00:00Z"), "bulletin-2026-12-30-pm")
        self.assertEqual(generate.newest(self.RELEASES, "short", "2026-12-30T07:00:00Z"), "news-2026-12-30-3")
        with self.assertRaises(RuntimeError):  # never an old video presented as today's
            generate.newest(self.RELEASES, "long", "2026-12-30T08:30:00Z")

    def test_one_failure_does_not_stop_the_other(self):
        done = []

        def start(kind, inputs):
            if kind == "long":
                raise RuntimeError("no runner")
            return {}
        with mock.patch.object(sys, "argv", ["generate.py"]), mock.patch.object(generate, "start", start), mock.patch.object(generate, "finish", lambda kind, run, redo: done.append(kind)):
            self.assertEqual(generate.main(), 1)
        self.assertEqual(done, ["short"])


if __name__ == "__main__":
    unittest.main()
