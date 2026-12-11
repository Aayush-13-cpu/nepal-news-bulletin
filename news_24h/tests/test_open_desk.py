import json
import sys
import unittest
import numpy as np
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "scripts"))
sys.path.insert(0, str(HERE.parent / "scripts"))
import desk_open as d  # noqa: E402

SCHEMA = json.loads(d.SCHEMA.read_text(encoding="utf-8"))
RICH = "प्रधानमन्त्रीले आज संसदमा बजेट प्रस्तुत गर्नुभयो र १२०० अर्ब रुपैयाँको योजना ल्याउनुभयो। " * 12


def story(sid, img=True, official=False, outlets=2, value=5, chars=3000):
    return {"news_value": value, "text_chars": chars, "story_id": sid, "headline": f"शीर्षक {sid}", "lang": "ne", "outlet": "A", "corroborating_outlets": ["A", "B", "C"][:outlets],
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
        "beat1": "प्रधानमन्त्रीले आज संसदमा बजेट प्रस्तुत गर्नुभयो। " * 3, "beat2": "उहाँले १२०० अर्ब रुपैयाँको योजना ल्याउनुभयो। " * 3,
        "beat3": "विपक्षीले बजेटको आलोचना गरे र सत्ता पक्षले बचाउ गर्‍यो। " * 3,
        "tease_ne": "संसदमा नयाँ बजेट, के छ योजनामा", "recap_ne": "प्रधानमन्त्रीले संसदमा बजेट प्रस्तुत गर्नुभयो।",
        "value_kind": "data", "value_ne": "बजेटको आकार १२०० अर्ब रुपैयाँ छ।"}


class Plan(unittest.TestCase):
    def test_caps_lead_focus_and_thin_budget(self):
        sports = [story(f"s{i}", value=9) for i in range(6)]
        world = [story(f"w{i}", value=8) for i in range(9)]
        home = [story("p1", value=7, outlets=3), story("p2", value=6, img=False, chars=100), story("p3", value=4)]
        tasks = d.build_tasks(data((("political", "national"), home), (("sports", "national"), sports), (("political", "international"), world)))
        ids = [t["story_id"] for t in tasks]
        self.assertLessEqual(len(ids), 16)
        self.assertEqual(sum(i.startswith("s") for i in ids), 4)                           # sports cap
        self.assertLessEqual(sum(i.startswith("w") for i in ids), 0.4 * len(ids))           # international cap
        self.assertIn("p3", ids)                                                            # kept over the capped high scorers
        self.assertEqual([t["story_id"] for t in tasks if t["focus"]], ["p1"])              # most outlets, not the lead
        self.assertNotIn("p2", ids)                                                         # headline-only: 12 stories with text is enough
        for t in tasks:
            t["source"] = "छोटो सार" if t["story_id"] == "p3" else RICH
        d.budget(tasks)
        self.assertTrue(next(t for t in tasks if t["story_id"] == "p3")["single_beat"])
        self.assertEqual(d.visual_for(story("x", img=False))[0], "DATA_CARD")
        self.assertEqual(next(t for t in tasks if t["story_id"] == "s0")["cue"], "bed_sports")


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

    def test_compose_matches_contract_and_running_order(self):
        import verify_dossier as v
        stories = [story("p1", value=9), story("p2", value=7, outlets=3), story("p3", value=5), story("p4", value=3), story("p5", value=2)]
        tasks = d.build_tasks(data((("political", "national"), stories)))
        for t in tasks:
            t["source"] = RICH
        d.budget(tasks)
        plan_data = {"tasks": tasks, "social": {}, "generated_at_npt": "2026-12-01T05:00:00+05:45"}
        board = d.compose(plan_data, {t["story_id"]: GOOD for t in tasks}, SCHEMA)
        self.assertEqual(set(board[0]), {"beat_id", "segment", "scope", "story_id", "narration_text_ne", "estimated_duration_sec", "visual_type",
                                         "asset_ref", "lower_third_title_ne", "lower_third_source_ne", "audio_cue"})
        self.assertIn("२०८३ मंसिर १५", board[0]["narration_text_ne"])
        self.assertNotRegex("".join(b["narration_text_ne"] for b in board), r"[0-9]")   # spoken digits are Devanagari
        self.assertEqual([b.get("role") for b in board if b.get("story_id") == "p2"], ["focus"] * 3)
        errors = v.programme_checks(board, {s["story_id"]: s for s in stories})
        self.assertEqual([e for e in errors if "estimated length" not in e], [])        # five fake stories are too short, nothing else

    def test_photos_capped_second_beats_first(self):
        row = lambda v, s: {"visual_type": v, "asset_ref": "img-x" if v == "IMAGE_PAN" else None, "estimated_duration_sec": s}
        board = [row("SEGMENT_BUMPER", 10), row("IMAGE_PAN", 20), row("IMAGE_PAN", 20), row("IMAGE_PAN", 20), row("IMAGE_PAN", 20)]
        d.cap_photos(board, ["intro", "story1", "story2", "story1", "story2"])
        self.assertEqual([r["visual_type"] for r in board], ["SEGMENT_BUMPER", "IMAGE_PAN", "DATA_CARD", "IMAGE_PAN", "DATA_CARD"])   # 40 of 90 s: under 45%, the first beats keep theirs
        self.assertIsNone(board[2]["asset_ref"])


class Voice(unittest.TestCase):
    def test_chunks_split_sentences_and_long_clauses(self):
        import voice_open as v
        parts = v.chunks("पहिलो वाक्य हो। " + " ".join(["शब्द"] * 30) + "।")
        self.assertEqual(parts[0], ("पहिलो वाक्य हो।", v.SENTENCE_PAUSE))
        self.assertTrue(all(len(p.split()) <= v.MAX_WORDS for p, _ in parts))
        self.assertEqual(parts[-1][1], v.SENTENCE_PAUSE)

    def test_edge_sentence_events_match_our_sentences(self):
        import voice_open as v
        ours = v.sentences("नमस्कार, आज वि.सं. २०८३ मंसिर। पहिलो समाचार। दोस्रो समाचार।")
        events = [(0.1, 1.0, "नमस्कार, आज वि.सं."), (1.0, 2.0, "२०८३ मंसिर।"), (2.1, 3.0, "पहिलो समाचार।"), (3.1, 4.0, "दोस्रो समाचार।")]
        self.assertEqual(v.match_sentences(ours, events), [[0.1, 2.0], [2.1, 3.0], [3.1, 4.0]])   # the abbreviation split folds back
        self.assertEqual(v.match_sentences(ours, events[:2]), [])                                 # unmatched: renderer finds the pauses

    def test_level_evens_loudness_and_fades_edges(self):
        import voice_open as v
        sr = 1000
        quiet, loud = (np.sin(np.linspace(0, 60, sr)) * a for a in (0.05, 0.6))
        a, b = v.level(quiet.astype(np.float32), sr), v.level(loud.astype(np.float32), sr)
        self.assertAlmostEqual(float(np.sqrt(np.mean(a[50:-50] ** 2))), float(np.sqrt(np.mean(b[50:-50] ** 2))), places=3)
        self.assertEqual((a[0], a[-1]), (0.0, 0.0))

    def test_numbers_are_spoken_as_nepali_words(self):
        import voice_open as v
        self.assertEqual(v.say_numbers("आज २०८३ साल मंसिर २१ गते।"), "आज दुई हजार त्रियासी साल मंसिर एक्काइस गते।")
        self.assertEqual(v.say_numbers("सेयर ८.७% ले घट्यो"), "सेयर आठ दशमलव सात प्रतिशत ले घट्यो")
        self.assertEqual(v.say_numbers("१,२५,००० रुपैयाँ"), "एक लाख पच्चीस हजार रुपैयाँ")
        self.assertEqual(v.say_numbers("2.40 डलर"), "दुई दशमलव चार शून्य डलर")
        self.assertEqual(v.nepali_number(3_45_67_89_012), "तीन अर्ब पैँतालीस करोड सतसट्ठी लाख उनान्नब्बे हजार बाह्र")
        self.assertEqual(v.nepali_number(100), "एक सय")
        self.assertEqual((v.nepali_number(52), v.nepali_number(54)), ("बावन्न", "चौवन्न"))   # government textbook spellings
        self.assertEqual(len(v.chunks(v.say_numbers("१। २।"))), 2)   # sentence breaks unchanged, so render cut points still line up

    def test_lexicon_is_tts_only_and_keeps_sentence_breaks(self):
        import voice_open as v
        for written, spoken in v.LEXICON.items():
            self.assertIn(spoken, v.say_text(f"अघि {written} पछि"), written)
        text = "डा. राम NRB मा छन्। Notts County ले २–१ जित्यो।"
        self.assertEqual(len(v.chunks(text)), len(v.chunks(v.say_numbers(v.say_text(text)))))
        self.assertIn("डाक्टर राम एनआरबी", v.say_text(text))
        self.assertEqual(v.say_text("NEPSEमा NEPSE छ"), "नेप्सेमा नेप्से छ")
        self.assertEqual(v.say_text("आर्थिक वर्ष २०८१/८२ मा ४–२ ले"), "आर्थिक वर्ष २०८१ ८२ मा ४ २ ले")   # never "प्रति"/"विरुद्ध" in a year or score
        self.assertEqual(v.say_text("गति ६० किमी/घण्टा"), "गति ६० किमी प्रति घण्टा")
        self.assertEqual(v.say_text("काम शुरु. अब"), "काम शुरु. अब")                       # रु. inside a word is not रुपैयाँ
        self.assertEqual(v.say_text("मूल्य $5"), "मूल्य 5 डलर")

    def test_round_trip_qc_regenerates_bad_sentence(self):
        import numpy as np
        import voice_open as v

        class Fake:
            sr = 16000
            def speak(self, texts, seed):
                return [np.full(self.sr, 0.5, dtype=np.float32) for _ in texts]
        calls = []
        def transcribe(audio, sr):
            calls.append((audio, sr))
            return "गलत" if len(calls) < 3 else "पहिलो वाक्य हो।"
        _, _, qc = v.synth_beat(Fake(), "पहिलो वाक्य हो।", transcribe, return_qc=True)
        self.assertEqual((qc[0]["attempts"], qc[0]["cer"]), (2, 0.0))
        self.assertTrue(v.qc_passes([{"sentences": qc}]))

    def test_synth_beat_batches_with_a_fake_voice(self):
        import numpy as np
        import voice_open as v

        class Fake:
            sr = 16000
            def speak(self, texts, seed):
                return [np.full(self.sr * max(1, len(t.split())) // 2, 0.5, dtype=np.float32) for t in texts]
        audio, spans = v.synth_beat(Fake(), "पहिलो वाक्य हो। दोस्रो वाक्य पनि हो। तेस्रो।")
        self.assertGreater(len(audio), Fake.sr)
        self.assertEqual(len(spans), 3)                                   # one [start, end] per sentence, in order
        self.assertTrue(all(a < b <= c for (a, b), (c, _) in zip(spans, spans[1:])))
        self.assertLessEqual(float(np.abs(audio).max()), 0.9)


class Render(unittest.TestCase):
    def test_loudness_target_and_true_peak(self):
        import render_bulletin as r
        self.assertEqual((r.TARGET_LUFS, r.TRUE_PEAK_DBTP), (-14, -1))
    def test_ticker_shows_what_is_coming_never_the_story_on_screen(self):
        import render_bulletin as r
        titles = ["क", "ख", "ग", "घ"]
        self.assertEqual(r.upcoming(titles, "ख"), ["ग", "घ", "क"])
        self.assertEqual(r.upcoming(titles, "घ"), ["क", "ख", "ग"])
        self.assertEqual(r.upcoming(titles, "अरू"), titles)            # bumpers and cards keep the full list

    def test_has_video_rejects_audio_only_clip(self):
        import subprocess
        import tempfile
        import render_bulletin as r
        with tempfile.TemporaryDirectory() as tmp:
            audio, video = Path(tmp) / "a.mp4", Path(tmp) / "v.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "1", str(audio)], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64", "-t", "1", str(video)], check=True)
            self.assertFalse(r.has_video(audio))
            self.assertTrue(r.has_video(video))

    def test_sentence_bounds_cut_in_the_pause(self):
        import numpy as np
        import render_bulletin as r
        tone = np.sin(np.arange(r.SR) * 0.05).astype(np.float32)
        audio = np.concatenate([tone, np.zeros(int(0.4 * r.SR), np.float32), tone])
        bounds = r.sentence_bounds(audio, ["एक।", "दुई।"])
        self.assertAlmostEqual(bounds[1], 1.2, delta=0.05)
        self.assertEqual(r.sentence_bounds(audio, ["एक।", "दुई।"], [[0, 1.0], [1.4, 2.4]])[1], 1.2)   # voice_open timings win

    def test_plan_keeps_one_camera_run_per_story_and_wipes_between(self):
        import render_bulletin as r
        beat = lambda ref, cue="bed_neutral", kind="IMAGE_PAN": {"asset_ref": ref, "visual_type": kind, "audio_cue": cue}
        board = [beat(None, "intro_sting", "SEGMENT_BUMPER"), beat("img-a"), beat("img-a"), beat("img-b")]
        plans = r.plan(board, [5.0, 10.0, 8.0, 6.0])
        self.assertEqual([p["wipe_in"] for p in plans], [False, True, False, True])
        self.assertEqual(plans[1]["run_index"], plans[2]["run_index"])
        self.assertAlmostEqual(plans[2]["run_offset"], plans[1]["frames"] / r.FPS)
        self.assertEqual(plans[3]["start"], sum(p["frames"] for p in plans[:3]) / r.FPS)


class Package(unittest.TestCase):
    def test_chapters_follow_youtube_rules(self):
        import package_youtube as y
        b = lambda seg, sid=None, kind="IMAGE_PAN", **kw: {"segment": seg, "story_id": sid, "visual_type": kind, "lower_third_title_ne": f"T{sid}", **kw}
        board = [b("open", kind="SEGMENT_BUMPER"), b("political", "a", role="lead"), b("political", "a"), b("political", "b"),
                 b("sports", "c"), b("close", kind="SEGMENT_BUMPER", role="recap"), b("close", kind="SEGMENT_BUMPER")]
        marks = y.chapters(board, [0, 40, 70, 100, 104, 150, 190], {})
        self.assertEqual(marks, [(0.0, "मुख्य समाचार"), (40, "Ta"), (104, "Tc"), (150, "समाचार सारांश")])   # b lasted 4 s: merged into Ta
        self.assertEqual([y.stamp(t) for t, _ in marks], ["0:00", "0:40", "1:44", "2:30"])
        self.assertEqual(y.stamp(3725), "1:02:05")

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
