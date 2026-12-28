import json
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "scripts"))
sys.path.insert(0, str(HERE.parent / "scripts"))
import news_24h as n  # noqa: E402
import verify_dossier as v  # noqa: E402

RULES = n.compile_schema(json.loads(n.SCHEMA_PATH.read_text(encoding="utf-8")))
# The 8 ranked titles in daily-2026-12-05..07 that the news desk had to write off as non-news (facts/error_and_gap_log.md)
NOT_NEWS_SEEN = ["कस्तो रहला तपाईँको यो साता ? हेर्नुहोस् साप्ताहिक राशिफल",
                 "Naturgy Energy Group, S.A. (GAS.MU) | Stock Price & Latest News",
                 "Fukuvi Chemical Industry Co Ltd (7871.T) | Stock Price & Latest News",
                 "Counterpoint Quantitative International Equity ETF (CPQI.N) | Stock Price & Latest News",
                 "Nepal v Uganda - ICC Men's Cricket World Cup Qualifier Playoff, Match 5 - Cricket Score Centre - Live Cricket Scores",
                 "Scottish Mortgage Investment Trust PLC (1IZ1.MU) | Stock Price & Latest News",
                 "South Manganese Investment Ltd (1091.HK) | Stock Price & Latest News",
                 "APTOPIX Israel Palestinians West Bank"]


def item(title, url="https://x.test/a", lang="ne", segment="auto", scope="auto", tier=3, outlet="A", kind="rss", minutes=0):
    return {"title": title, "url": url, "outlet": outlet, "feed_id": "f", "kind": kind, "tier": tier, "lang": lang,
            "segment_hint": segment, "scope_hint": scope, "summary": "", "published": datetime.now(n.NPT) - timedelta(minutes=minutes)}


class Classify(unittest.TestCase):
    def test_segments_and_scopes(self):
        self.assertEqual(n.classify(item("नेप्से २० अंकले बढ्यो"), RULES), ("financial", "national"))
        self.assertEqual(n.classify(item("Fed holds interest rate as Wall Street rallies", lang="en"), RULES), ("financial", "international"))
        self.assertEqual(n.classify(item("Nepal beat UAE in T20 cricket", lang="en"), RULES), ("sports", "national"))
        self.assertEqual(n.classify(item("अमेरिकी संसदमा बजेट पारित"), RULES)[1], "international")
        self.assertEqual(n.classify(item("मौसम सफा रहने"), RULES), (None, None))
        self.assertEqual(n.classify(item("anything", segment="sports", scope="international"), RULES), ("sports", "international"))

    def test_undated_entry_is_dropped(self):
        feed = {"id": "f", "name": "F", "kind": "rss", "tier": 3, "lang": "ne", "segment": "auto", "scope": "auto"}
        self.assertIsNone(n.to_item({"title": "t", "link": "https://x.test"}, feed))
        dated = n.to_item({"title": "t - Kantipur", "link": "https://x.test", "published_parsed": time.gmtime(), "source": {"title": "Kantipur"}},
                          {**feed, "kind": "google_news"})
        self.assertEqual((dated["title"], dated["outlet"]), ("t", "Kantipur"))

    def test_not_news_page_titles(self):
        self.assertEqual([t for t in NOT_NEWS_SEEN if not n.NOT_NEWS.search(t)], [])
        news = ["Naturgy stock price falls 5% after Spanish court ruling", "Nepal beat Uganda by 5 wickets to stay alive in qualifier",
                "AP photographers capture West Bank raids", "नेप्से २० अंकले बढ्यो",
                "Score Centre opens at Mulpani stadium after Rs 50m upgrade", "Score center data exposes match-fixing at Nepal cricket league",
                "Horoscope column sparks debate over Nepal media regulation", "राशिफल हेरेर निर्णय गर्ने नेताहरू",
                "आजको राशिफल नमान्ने अभियान"]   # Codex review: a story about horoscopes, not a horoscope page
        self.assertEqual([t for t in news if n.NOT_NEWS.search(t)], [])

    def test_run_drops_not_news_story_candidates_only(self):
        rss = {"id": "r", "name": "R", "url": "https://x.test/rss", "kind": "rss", "tier": 3, "lang": "en", "segment": "auto", "scope": "auto"}
        yt = {**rss, "id": "y", "kind": "youtube"}
        real = ["Nepal beat Uganda by 5 wickets in World Cup qualifier", "नेप्से २० अंकले बढ्यो"]
        entries = lambda titles, host: [{"title": t, "link": f"https://{host}/{i}", "published_parsed": time.gmtime()} for i, t in enumerate(titles)]
        polled = {"r": entries(NOT_NEWS_SEEN + real, "a.test"), "y": entries(NOT_NEWS_SEEN[:1], "y.test")}

        def no_network(dossier, story, members, cutoff=None):
            story.update(img_ids=[], _pdfs=[], _videos=[], _seconds=0.0)

        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "feeds.json"
            registry.write_text(json.dumps({"google_news_templates": {}, "feeds": [rss, yt]}))
            dossier = Path(tmp) / "daily-2026-12-08"
            with mock.patch.multiple(n, FEEDS_PATH=registry, enrich=no_network, poll=lambda f, t, d: (f, polled[f["id"]], None)), \
                    redirect_stdout(StringIO()):
                n.run(dossier, 24, 0)
            out = json.loads((dossier / "facts/breaking_24h_segmented.json").read_text(encoding="utf-8"))
        self.assertEqual(out["feeds"]["not_news_dropped"], len(NOT_NEWS_SEEN))   # the YouTube item is not counted: B-roll pool is untouched
        headlines = {s["headline"] for b in out["buckets"] for s in b["stories"]}
        self.assertEqual(headlines, set(real))

    def test_page_published(self):
        meta = '<meta property="article:published_time" content="2026-12-06T09:00:00+05:45">'
        self.assertEqual(n.page_published(meta).isoformat(), "2026-12-06T09:00:00+05:45")
        self.assertEqual(n.page_published('<meta content="2026-12-06T03:15:00Z" property="og:published_time">').hour, 3)
        self.assertEqual(n.page_published('<script type="application/ld+json">{"datePublished": "2026-12-01T10:00:00+0545"}</script>').day, 1)
        self.assertIsNone(n.page_published('<meta property="article:published_time" content="2026-12-06">'))   # date-only: ambiguous
        naive = n.page_published('{"datePublished": "2026-12-07 00:24:31"}')   # Ratopati: no offset -> latest possible instant
        self.assertEqual(naive.astimezone(n.NPT).isoformat(), "2026-12-07T18:09:31+05:45")
        self.assertIsNone(n.page_published("<p>no date</p>"))

    def test_stale_article_page_is_flagged_without_assets(self):
        cutoff = datetime.now(n.NPT) - timedelta(hours=24)
        old = (cutoff - timedelta(days=3)).isoformat()
        html = f'<html><head><meta property="article:published_time" content="{old}"></head><body><p>{"शब्द " * 200}</p></body></html>'
        page = {"content": html.encode(), "content_type": "text/html"}
        story = {"story_id": "pol-nat-1", "headline": "h", "summary": "s", "url": "https://a.test/1"}
        with mock.patch.object(n.fetch_engine, "fetch", return_value=page), mock.patch.object(n, "extract", return_value=("x" * 400, "trafilatura", [])), \
                mock.patch.object(n, "harvest_image") as image, mock.patch.object(n, "log"):
            n.enrich(Path("/nonexistent"), story, [item("h", url="https://a.test/1")], cutoff)
        self.assertIn("_stale", story)
        image.assert_not_called()

    def test_run_removes_stale_stories(self):
        rss = {"id": "r", "name": "R", "url": "https://x.test/rss", "kind": "rss", "tier": 3, "lang": "en", "segment": "auto", "scope": "auto"}
        titles = ["Nepal beat Uganda by 5 wickets in World Cup qualifier", "Nepal cricket team names new captain for Asia Cup"]
        entries = [{"title": t, "link": f"https://a.test/{i}", "published_parsed": time.gmtime()} for i, t in enumerate(titles)]

        def enrich(dossier, story, members, cutoff=None):
            story.update(img_ids=[], _pdfs=[], _videos=[], _seconds=0.0)
            if "captain" in story["headline"]:
                story["_stale"] = "2026-12-01T10:00:00+05:45"

        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "feeds.json"
            registry.write_text(json.dumps({"google_news_templates": {}, "feeds": [rss]}))
            dossier = Path(tmp) / "daily-2026-12-08"
            with mock.patch.multiple(n, FEEDS_PATH=registry, enrich=enrich, poll=lambda f, t, d: (f, entries, None)), redirect_stdout(StringIO()):
                n.run(dossier, 24, 0)
            out = json.loads((dossier / "facts/breaking_24h_segmented.json").read_text(encoding="utf-8"))
        self.assertEqual([s["headline"] for b in out["buckets"] for s in b["stories"]], titles[:1])
        self.assertEqual([s["headline"] for s in out["stale_dropped"]], titles[1:])

    def test_bluesky_author_feed(self):
        body = json.dumps({"feed": [
            {"post": {"uri": "at://did:plc:x/app.bsky.feed.post/3abc", "record": {"text": "नेप्से बढ्यो\nविस्तृत", "createdAt": "2026-12-01T03:00:00.000Z"}}},
            {"post": {"uri": "at://did:plc:x/app.bsky.feed.post/3def", "record": {"text": "", "createdAt": "2026-12-01T03:00:00Z"}}}]})
        entries = n.bluesky_entries(body, "a.bsky.social")
        self.assertEqual(len(entries), 1)  # empty (image-only) posts are skipped
        feed = {"id": "b", "name": "B", "kind": "bluesky", "tier": 3, "lang": "ne", "segment": "auto", "scope": "auto"}
        post = n.to_item(entries[0], feed)
        self.assertEqual((post["title"], post["url"]), ("नेप्से बढ्यो", "https://bsky.app/profile/a.bsky.social/post/3abc"))
        self.assertEqual(post["published"].isoformat(), "2026-12-01T08:45:00+05:45")


class Cluster(unittest.TestCase):
    def test_url_and_headline_dedup(self):
        clusters = n.cluster([
            item("Government announces new budget for fiscal year", url="https://a.test/1", outlet="A"),
            item("Government announces new budget for the fiscal year", url="https://b.test/2", outlet="B", minutes=5),
            item("Totally different sports story", url="https://c.test/3", outlet="C"),
            item("Same URL other title", url="https://a.test/1?utm_source=x", outlet="D"),
        ])
        self.assertEqual(sorted(len(c) for c in clusters), [1, 3])
        big = max(clusters, key=len)
        self.assertEqual(n.velocity(big)[0], 3)
        self.assertEqual(n.primary(big + [item("g", kind="google_news", tier=1)])["kind"], "rss")

    def test_same_event_in_other_words_is_one_story(self):
        a = item("World Bank targets $100 billion funding package for poorest countries", url="https://a.test/1", outlet="A")
        b = item("World Bank Targets $100 Billion Funding for Poorest Nations as US cuts aid", url="https://b.test/2", outlet="B")
        c = item("Why is SentinelOne stock surging today?", url="https://c.test/3", outlet="C")
        d = item("Why is PagerDuty stock surging today?", url="https://d.test/4", outlet="D")
        merged = n.merge_repeats(n.cluster([a, b, c, d]))
        self.assertEqual(sorted(len(m) for m in merged), [1, 1, 2])   # look-alike templates about other companies stay apart

    def test_story_covered_on_a_previous_day_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "daily-2026-12-05/facts"
            old.mkdir(parents=True)
            story = {"headline": "Barrick halts Reko Diq copper mine after deadly attack in Balochistan", "url": "https://a.test/1",
                     "summary": "", "related": [{"url": "https://b.test/2"}]}
            (old / "breaking_24h_segmented.json").write_text(json.dumps({"buckets": [{"stories": [story]}]}))
            seen = n.previous_coverage(Path(tmp) / "daily-2026-12-06", 3)
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(n.previous_coverage(Path(tmp) / "daily-2026-12-10", 3)), 0)   # older than the window
            same = n.cluster([item("Barrick halts Reko Diq copper mine after attack", url="https://b.test/2")])[0]   # yesterday's related URL
            fresh = n.cluster([item("Nepal A beat Thailand by 76 runs in T20 series", url="https://c.test/3")])[0]
            self.assertEqual(n.repeat_of(n.cluster_fingerprint(same), seen)["day"], "daily-2026-12-05")
            self.assertIsNone(n.repeat_of(n.cluster_fingerprint(fresh), seen))


class VerifyDaily(unittest.TestCase):
    def make(self, root, narration="[BEAT_01]\nनमस्कार\n[BEAT_02]\nसमाचार\n", ref=None):
        (root / "images").mkdir(parents=True)
        (root / "production").mkdir()
        (root / "images/a.jpg").write_bytes(b"img")
        img_id = "img-" + v.digest(root / "images/a.jpg")
        (root / "images/manifest.json").write_text(json.dumps({"images": [{"img_id": img_id, "filename": "a.jpg", "sha256": img_id[4:]}]}))
        beat = {"segment": "political", "scope": "national", "narration_text_ne": "समाचार", "estimated_duration_sec": 4,
                "lower_third_title_ne": "शीर्षक", "lower_third_source_ne": "स्रोत: क", "audio_cue": "bed_neutral"}
        board = [{**beat, "beat_id": "BEAT_01", "segment": "open", "scope": None, "visual_type": "SEGMENT_BUMPER", "asset_ref": None, "audio_cue": "intro_sting"},
                 {**beat, "beat_id": "BEAT_02", "visual_type": "IMAGE_PAN", "asset_ref": ref or img_id}]
        (root / "production/storyboard.json").write_text(json.dumps(board, ensure_ascii=False))
        (root / "production/narration_script_ne.txt").write_text(narration, encoding="utf-8")
        (root / "DAILY_BRIEF_NE.md").write_text("# दैनिक समाचार", encoding="utf-8")

    def check(self, mode="daily_news", **kw):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as out:
            self.make(Path(tmp), **kw)
            return v.main(["verify_dossier.py", "--mode", mode, tmp]), out.getvalue()

    def test_pass(self):
        self.assertEqual(self.check()[0], 0)

    def test_failures(self):
        self.assertEqual(self.check(ref="img-missing")[0], 1)
        self.assertEqual(self.check(narration="[BEAT_01]\nhello\n[BEAT_02]\nhttps://x.test\n")[0], 1)
        self.assertEqual(self.check(narration="[BEAT_01]\nनमस्कार\n")[0], 1)

    def test_repeated_story_in_one_bulletin(self):
        story = "काठमाडौँमा आज बिहान भएको भीषण सडक दुर्घटनामा बागमती प्रदेशका तीनजना यात्रुको मृत्यु भएको प्रहरीले जनाएको छ। दुर्घटनापछि राजमार्ग केही घण्टा अवरुद्ध भयो र स्थानीय प्रशासनले घाइतेहरूलाई अस्पताल पठाएको जनाएको छ।"
        other = "नेपाल राष्ट्र बैंकले मौद्रिक नीतिको अर्धवार्षिक समीक्षा सार्वजनिक गर्दै ब्याजदर करिडोर यथावत राखेको छ। बैंकले मुद्रास्फीति लक्ष्यभित्र रहेको र विदेशी विनिमय सञ्चिति बढेको उल्लेख गरेको छ।"
        beat = lambda i, title, text: {"beat_id": f"BEAT_{i:02d}", "segment": "political", "visual_type": "DATA_CARD", "lower_third_title_ne": title, "narration_text_ne": text}
        same_story_twice = [beat(1, "दुर्घटना", story), beat(2, "दुर्घटना", story), beat(3, "मौद्रिक नीति", other), beat(4, "सडक दुर्घटना", story)]
        self.assertEqual(len(v.repeated_stories(same_story_twice)), 2)   # BEAT_04 retells BEAT_01 and BEAT_02; the adjacent pair 01/02 is one story
        reused_title = [beat(1, "दुर्घटना", story), beat(2, "मौद्रिक नीति", other), beat(3, "दुर्घटना", other)]
        self.assertEqual(len(v.repeated_stories(reused_title)), 1)
        self.assertEqual(v.repeated_stories(same_story_twice[:3]), [])
        focus = [{**beat(i, "विश्लेषण: दुर्घटना", story), "story_id": "s1"} for i in (1, 2, 3)]
        self.assertEqual(v.repeated_stories(focus), [])                  # the focus story's own 3 beats in a row
        self.assertEqual(len(v.repeated_stories([*focus[:2], beat(3, "मौद्रिक नीति", other), {**focus[2], "beat_id": "BEAT_04"}])), 2)
        retold = story + " उद्धार टोलीले थप तीनजनालाई गम्भीर अवस्थामा काठमाडौँ ल्याएको र सरकारले मृतकका परिवारलाई राहत घोषणा गरेको छ।"
        self.assertEqual(len(v.repeated_stories([beat(1, "क", story), beat(2, "ख", other), beat(3, "ग", retold)])), 1)   # retold with extra detail

    def test_tampered_hash(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            self.make(Path(tmp))
            (Path(tmp) / "images/a.jpg").write_bytes(b"changed")
            self.assertEqual(v.main(["verify_dossier.py", "--mode", "daily_assets", tmp]), 1)

    def test_clip_contract_mismatch_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as out:
            root = Path(tmp); self.make(root)
            (root / "clips").mkdir(); (root / "clips/c.mp4").write_bytes(b"clip")
            clip_id = "clip-" + v.digest(root / "clips/c.mp4")
            (root / "clips/manifest.json").write_text(json.dumps({"clips": [{"clip_id": clip_id, "filename": "c.mp4", "sha256": clip_id[5:]}]}))
            board = json.loads((root / "production/storyboard.json").read_text())
            board[0]["story_id"] = None
            board[1].update({"story_id": "wrong", "visual_type": "BROLL_CLIP", "asset_ref": clip_id, "estimated_duration_sec": 40})
            (root / "production/storyboard.json").write_text(json.dumps(board, ensure_ascii=False))
            (root / "facts").mkdir()
            (root / "facts/clip_matches.json").write_text(json.dumps([{ "story_id": "right", "clip_id": clip_id, "decision": "accepted"}]))
            self.assertEqual(v.main(["verify_dossier.py", "--mode", "daily_news", tmp]), 1)
            self.assertIn("not an accepted clip", out.getvalue())


class ClipMatching(unittest.TestCase):
    def setUp(self):
        self.story = {"story_id": "road-2", "headline": "Pokhara road accident kills three", "text_excerpt": "Three people died near Pokhara after a bus crash.",
                      "outlet": "A", "published_npt": "2026-12-01T10:00:00+05:45"}

    def test_wrong_story_similar_headline_rejected(self):
        video = {"url": "https://youtube.test/x", "title": "Kathmandu road accident kills three", "summary": "A bus crash in Kathmandu", "outlet": "TV"}
        proof = n.clip_proof(self.story, video, "B", [])
        self.assertEqual(proof["decision"], "rejected:shared_names")

    def test_archive_rejected_and_article_embed_accepted_without_subtitles(self):
        archive = n.clip_proof(self.story, {"url": "https://youtube.test/a", "title": "फाइल footage Pokhara accident", "outlet": "TV"}, "A")
        embed = n.clip_proof(self.story, {"url": "https://youtube.test/e", "title": "", "outlet": "A"}, "A")
        self.assertEqual(archive["decision"], "rejected:archive")
        self.assertEqual(embed["decision"], "accepted")

    def test_common_words_are_not_names(self):
        common = n.common_tokens(["सरकारले बजेट पारित गरेको छ", "सरकारले नयाँ नियम गरेको", "सरकारले कर घटाएको गरेको", "सरकारले भन्यो गरेको"])
        self.assertEqual(common, frozenset({"सरकारले", "गरेको"}))
        story = {**self.story, "headline": "सरकारले पोखरामा बजेट गरेको", "text_excerpt": ""}
        video = {"url": "https://youtube.test/x", "title": "सरकारले काठमाडौंमा कर गरेको", "outlet": "TV"}
        self.assertEqual(n.clip_proof(story, video, "B", common=common)["decision"], "rejected:fuzz")

    def test_harvest_ignores_clip_ok_false_and_needs_two_transcript_hits(self):
        import tempfile
        from datetime import datetime
        when = datetime.fromisoformat(self.story["published_npt"])
        meta = {"url": "https://youtube.test/v", "title": "Pokhara bus crash Seti bridge three killed", "summary": "Pokhara Seti bridge bus crash",
                "outlet": "TV", "published": when, "lang": "ne"}
        story = {**self.story, "headline": "Pokhara bus crash near Seti bridge blocks road", "_videos": []}
        with tempfile.TemporaryDirectory() as tmp:
            vtt = Path(tmp) / "v.vtt"
            vtt.write_text("WEBVTT\n\n00:00:20.000 --> 00:00:22.000\nthe Seti bridge in Pokhara\n")
            for ok, expect_clip in ((False, False), (True, True)):
                bucket = {"stories": [story], "broll_clips": [], "_seconds": 0, "segment": "political", "scope": "national"}
                with mock.patch.object(n.mh, "subs", return_value=[vtt]) as subs, mock.patch.object(n.mh, "clip", return_value="clip-1") as clip, \
                        mock.patch.object(n, "log"):
                    rows = n.harvest_clip(Path(tmp), bucket, [{**meta, "clip_ok": ok}], "20261130")
                self.assertEqual(clip.called, expect_clip)
                if ok:
                    self.assertEqual(rows[0]["decision"], "accepted")
                    self.assertEqual(clip.call_args[0][1].start, "5")      # cue at 0:20 -> window 5..35
                    self.assertEqual(bucket["broll_clips"][0]["matched_story_id"], "road-2")
                else:
                    self.assertFalse(subs.called)
            vtt.write_text("WEBVTT\n\n00:00:20.000 --> 00:00:22.000\nweather today\n")   # transcript does not name the story
            bucket = {"stories": [story], "broll_clips": [], "_seconds": 0, "segment": "political", "scope": "national"}
            with mock.patch.object(n.mh, "subs", return_value=[vtt]), mock.patch.object(n.mh, "clip") as clip, mock.patch.object(n, "log"):
                rows = n.harvest_clip(Path(tmp), bucket, [{**meta, "clip_ok": True}], "20261130")
            self.assertFalse(clip.called)
            self.assertEqual(rows[0]["decision"], "rejected:transcript")

    def test_social_videos_match_on_rare_names_and_casualty_stories_get_none(self):
        stories = [{"story_id": "cuba", "headline": "Trump says US struck Cuba", "text_excerpt": "The base near Havana was hit, said President Trump. Officials in Cuba and Havana objected."},
                   {"story_id": "hasina", "headline": "Hasina turned back", "text_excerpt": "Former leader Sheikh Hasina was stopped as Bangladesh closed the crossing near Petrapole."}]
        video = lambda title: {"title": title, "summary": "", "url": title}
        filler = [video(f"Trump speaks about topic number {i}") for i in range(200)]
        rows = n.match_videos(stories, [video("Smoke over Havana as Cuba condemns Trump"), video("Sheikh Hasina at the Bangladesh border"), *filler])
        self.assertEqual({k: len(r) for k, r in rows.items()}, {"cuba": 1, "hasina": 1})    # "Trump" alone proves nothing
        self.assertEqual(n.SOCIAL_VIDEO.findall('<a href="https://twitter.com/AP/status/12?ref">x</a> https://x.com/AP'), ["https://twitter.com/AP/status/12"])
        bucket = {"stories": [{**self.story, "headline": "Bus crash kills three", "_videos": ["https://x.com/AP/status/1"]}], "broll_clips": [], "_seconds": 0}
        with mock.patch.object(n.mh, "clip") as clip, mock.patch.object(n, "log"):
            self.assertEqual(n.harvest_clip(Path("."), bucket, [], "20261130"), [])
        self.assertFalse(clip.called)

class Programme(unittest.TestCase):
    """The professional running order (verify_dossier.programme_checks) and the news_value score behind the lead."""
    OPEN = "Hello and welcome to Khulla Manch. One. Two. Three. Four."

    def board(self):
        beat = lambda i, sid, **kw: {"beat_id": f"BEAT_{i:02d}", "segment": "political", "scope": "international", "story_id": sid,
                                     "narration_text_ne": "News.", "estimated_duration_sec": 60, "visual_type": "DATA_CARD",
                                     "lower_third_title_ne": f"Title {sid}", **kw}
        return [beat(1, None, segment="open", scope=None, visual_type="SEGMENT_BUMPER", narration_text_ne=self.OPEN),
                beat(2, "a", role="lead", value_kind="why"), beat(3, "a", role="lead"),
                *[beat(4 + k, f"s{k}", value_kind="context") for k in range(6)],
                beat(10, None, segment="close", scope=None, role="recap", visual_type="SEGMENT_BUMPER"),
                beat(11, None, segment="close", scope=None, visual_type="SEGMENT_BUMPER",
                     narration_text_ne="Thank you. This bulletin is read by an artificial intelligence (AI) voice.")]

    def test_good_programme_passes(self):
        stories = {"a": {"news_value": 9, "segment": "political", "scope": "international"}, **{f"s{k}": {"news_value": 3} for k in range(6)}}
        self.assertEqual(v.programme_checks(self.board(), stories), [])

    def test_each_rule_fails_on_its_own(self):
        cases = {
            "lead story a has news_value": lambda b, st: st["s0"].update(news_value=20),
            "4 headline": lambda b, st: b[0].update(narration_text_ne="Hello. One."),
            "recap": lambda b, st: b[-2].pop("role"),
            "AI-voice disclosure": lambda b, st: b[-1].update(narration_text_ne="Thank you."),
            "value_kind line": lambda b, st: [x.pop("value_kind", None) for x in b[3:6]],
            "Nepal stories": lambda b, st: [x.update(scope="national") for x in b[3:9]],
            "estimated length": lambda b, st: [x.update(estimated_duration_sec=200) for x in b[1:9]],
            "use DATA_CARD": lambda b, st: b[3].update(narration_text_ne="Three people were injured in the crash.", visual_type="IMAGE_PAN"),
        }
        for message, breaks in cases.items():
            board, stories = self.board(), {"a": {"news_value": 9}, **{f"s{k}": {"news_value": 3} for k in range(6)}}
            breaks(board, stories)
            errors = v.programme_checks(board, stories)
            self.assertTrue(any(message in e for e in errors), (message, errors))

    def test_news_value_ranks_coverage_and_written_stories_first(self):
        from datetime import datetime
        now = datetime.fromisoformat("2026-12-01T12:00:00+05:45")
        story = {"headline": "x", "velocity_score": 3, "single_source_tier3": False, "published_npt": "2026-12-01T10:00:00+05:45",
                 "text_file": "facts/articles/x.txt"}
        self.assertEqual(n.news_value(story, now), 4)
        self.assertEqual(n.news_value({**story, "velocity_score": 6}, now), 7)
        self.assertEqual(n.news_value({**story, "text_file": None}, now), 2)                     # headline only
        self.assertEqual(n.news_value({**story, "headline": "Can they do it again?"}, now), 2)   # teaser

    def test_classifier_backlog_cases(self):
        rules = n.compile_schema(json.loads(n.SCHEMA_PATH.read_text(encoding="utf-8")))
        item = lambda title, **kw: {"title": title, "summary": "", "segment_hint": "auto", "scope_hint": "auto", "lang": "en", "kind": "rss", **kw}
        self.assertEqual(n.classify(item("Zenith Bank schools football cup final"), rules)[0], "sports")
        pib = item("Cabinet approves new railway projects, says PIB minister", scope_hint="national", kind="google_news", segment_hint="political")
        self.assertEqual(n.classify(pib, rules), ("political", "international"))
        kp = item("Nepal cabinet approves new railway projects", scope_hint="national", kind="google_news", segment_hint="political")
        self.assertEqual(n.classify(kp, rules), ("political", "national"))


if __name__ == "__main__":
    unittest.main()
