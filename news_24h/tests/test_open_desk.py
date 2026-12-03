import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "scripts"))
sys.path.insert(0, str(HERE.parent / "scripts"))
import desk_open as d  # noqa: E402

SCHEMA = json.loads(d.SCHEMA.read_text(encoding="utf-8"))
RICH = "प्रधानमन्त्रीले आज संसदमा बजेट प्रस्तुत गर्नुभयो र १२०० अर्ब रुपैयाँको योजना ल्याउनुभयो। " * 12


def story(sid, img=True, official=False, outlets=2):
    return {"story_id": sid, "headline": f"शीर्षक {sid}", "lang": "ne", "outlet": "A", "corroborating_outlets": ["A", "B"][:outlets],
            "published_npt": "2026-12-01T10:00:00+05:45", "url": f"https://x.test/{sid}", "official_tier1": official,
            "single_source_tier3": outlets == 1, "velocity_score": 3, "outlet_count": outlets, "img_ids": ["img-1"] if img else [],
            "doc_ids": [], "related": [], "text_file": None, "summary": "छोटो सार"}


def data(*stories_by_bucket):
    buckets = [{"segment": seg, "scope": scope, "stories": stories, "broll_clips": [], "social_posts": []}
               for (seg, scope), stories in stories_by_bucket]
    return {"buckets": buckets, "generated_at_npt": "2026-12-01T05:00:00+05:45", "window": {}}


class FakeLLM:
    def __init__(self, *answers):
        self.answers = list(answers)

    def create_chat_completion(self, **_):
        return {"choices": [{"message": {"content": json.dumps(self.answers.pop(0), ensure_ascii=False)}}]}


def task(words=20, single=False):
    return {"story_id": "s1", "headline": "बजेट", "related": [], "source": RICH, "outlets": ["Setopati"], "words_per_beat": words,
            "single_beat": single, "single_source": False, "official": False, "published_npt": "x"}


GOOD = {"headline_ne": "संसदमा बजेट प्रस्तुत", "source_ne": "सेतोपाटी", "brief": "प्रधानमन्त्रीले बजेट ल्याउनुभयो।",
        "beat1": "प्रधानमन्त्रीले आज संसदमा बजेट प्रस्तुत गर्नुभयो। " * 3, "beat2": "उहाँले १२०० अर्ब रुपैयाँको योजना ल्याउनुभयो। " * 3}


class Plan(unittest.TestCase):
    def test_structure_and_thin_budget(self):
        beats, tasks = d.build_plan(data((("political", "national"), [story("p1"), story("p2", img=False)]),
                                         (("sports", "international"), [story("s1")])), SCHEMA)
        tasks[0]["source"], tasks[1]["source"], tasks[2]["source"] = RICH, "छोटो सार", RICH
        d.budget(beats, tasks)
        parts = [(b["part"], b.get("story_id")) for b in beats]
        self.assertEqual((parts[0], parts[-1]), (("intro", None), ("outro", None)))
        self.assertNotIn(("story2", "p2"), parts)                      # thin source -> one beat only
        self.assertTrue(tasks[1]["single_beat"])
        self.assertEqual([b["beat_id"] for b in beats], [f"BEAT_{i:02d}" for i in range(1, len(beats) + 1)])
        self.assertEqual(next(b for b in beats if b.get("story_id") == "p2")["visual_type"], "DATA_CARD")
        self.assertEqual(next(b for b in beats if b.get("story_id") == "s1")["audio_cue"], "bed_sports")


class Guards(unittest.TestCase):
    def test_numbers_must_come_from_source(self):
        self.assertEqual(d.unsupported_numbers("१२०० अर्ब र ५ जना", RICH), [])
        self.assertEqual(d.unsupported_numbers("मूल्य ४५०० पुग्यो", RICH), ["4500"])
        self.assertEqual(d.drop_unsupported("बजेट आयो। मूल्य ४५०० पुग्यो।", RICH), "बजेट आयो।")

    def test_good_answer_passes_first_time(self):
        out, issues = d.write_story(FakeLLM(GOOD), task())
        self.assertEqual((issues, out["headline_ne"]), ([], GOOD["headline_ne"]))

    def test_english_answer_is_fatal_after_retries(self):
        english = {**GOOD, "beat1": "The prime minister presented the budget today in parliament. " * 3}
        _, issues = d.write_story(FakeLLM(english, english, english), task())
        self.assertTrue(any(i.startswith("FATAL") for i in issues))

    def test_invented_number_is_cut_and_outlet_label_falls_back(self):
        bad = {**GOOD, "source_ne": "Setopati", "beat2": GOOD["beat2"] + "मूल्य ९९९९ पुग्यो।"}
        out, issues = d.write_story(FakeLLM(bad, bad, bad), task())
        self.assertNotIn("९९९९", out["beat2"])
        self.assertFalse(any(i.startswith("FATAL") for i in issues))
        self.assertEqual(out["source_ne"], "Setopati")

    def test_compose_matches_contract(self):
        beats, tasks = d.build_plan(data((("political", "national"), [story("p1")])), SCHEMA)
        tasks[0]["source"] = RICH
        d.budget(beats, tasks)
        plan_data = {"beats": beats, "tasks": tasks, "social": {}, "generated_at_npt": "2026-12-01T05:00:00+05:45"}
        board = d.compose(plan_data, {"p1": GOOD}, SCHEMA)
        self.assertEqual(set(board[0]), {"beat_id", "segment", "scope", "narration_text_ne", "estimated_duration_sec", "visual_type",
                                         "asset_ref", "lower_third_title_ne", "lower_third_source_ne", "audio_cue"})
        self.assertIn("२०८३ मंसिर १५", board[0]["narration_text_ne"])
        self.assertNotRegex("".join(b["narration_text_ne"] for b in board), r"[0-9]")   # spoken digits are Devanagari


class Voice(unittest.TestCase):
    def test_chunks_split_sentences_and_long_clauses(self):
        import voice_open as v
        parts = v.chunks("पहिलो वाक्य हो। " + " ".join(["शब्द"] * 30) + "।")
        self.assertEqual(parts[0], ("पहिलो वाक्य हो।", v.SENTENCE_PAUSE))
        self.assertTrue(all(len(p.split()) <= v.MAX_WORDS for p, _ in parts))
        self.assertEqual(parts[-1][1], v.SENTENCE_PAUSE)

    def test_synth_beat_batches_with_a_fake_voice(self):
        import numpy as np
        import voice_open as v

        class Fake:
            sr = 16000
            def speak(self, texts, seed):
                return [np.full(self.sr * max(1, len(t.split())) // 2, 0.5, dtype=np.float32) for t in texts]
        audio = v.synth_beat(Fake(), "पहिलो वाक्य हो। दोस्रो वाक्य पनि हो। तेस्रो।")
        self.assertGreater(len(audio), Fake.sr)
        self.assertLessEqual(float(np.abs(audio).max()), 0.9)


class KaggleStage(unittest.TestCase):
    def test_storyboard_only_dossier_stages_voice_and_render(self):
        import tarfile
        import tempfile
        from unittest import mock
        import kaggle_job as k
        with tempfile.TemporaryDirectory() as tmp:
            dossier = Path(tmp) / "daily-2026-12-03"
            (dossier / "production").mkdir(parents=True)
            with self.assertRaises(SystemExit):
                k.stage(dossier, Path(tmp) / "out")
            (dossier / "production/storyboard.json").write_text("[]")
            with mock.patch.object(k, "REPO_FILES", ()), mock.patch.object(k, "FONTS", ()):
                job = k.stage(dossier, Path(tmp) / "out")
            with tarfile.open(job) as tar:
                self.assertEqual(tar.extractfile("job/steps.txt").read(), b"voice render")


if __name__ == "__main__":
    unittest.main()
