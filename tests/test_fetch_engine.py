from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_engine
import media_harvester


def page(body, status=200, ctype="text/html"):
    return {"status": status, "content": body, "content_type": ctype}


class FetchEngineTests(unittest.TestCase):
    def test_gov_np_match_is_suffix_not_substring(self):
        self.assertTrue(fetch_engine.is_gov_np("https://lawcommission.gov.np/x.pdf"))
        self.assertFalse(fetch_engine.is_gov_np("https://gov.np.evil.com/x"))

    def test_blocked_detection(self):
        real = b"<html><body>" + b"word " * 50 + b"</body></html>"
        self.assertFalse(fetch_engine.looks_blocked(page(real)))
        self.assertTrue(fetch_engine.looks_blocked(page(real, status=403)))
        self.assertTrue(fetch_engine.looks_blocked(page(b"<title>Just a moment...</title>" + real)))
        beacon = b"<script>a.src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'</script>"
        self.assertFalse(fetch_engine.looks_blocked(page(real + beacon)))  # Cloudflare's beacon on a normal article
        self.assertTrue(fetch_engine.looks_blocked(page(b"<div id=root></div><script>" + b"x " * 500 + b"</script>")))
        self.assertFalse(fetch_engine.looks_blocked(page(b"%PDF-1.7 tiny", ctype="application/pdf")))
        self.assertFalse(fetch_engine.looks_blocked(page(b"<div id=root></div>", status=404)))  # dead, not walled
        fortiweb = b"<html><head><title> The URL you requested has been blocked </title></head><body class=\"block\"><div class=\"main\">" \
                   b"<h3>Web Page Blocked!</h3><div class=\"notice\"><p>The page cannot be displayed. Please contact the administrator " \
                   b"for additional information.</p><p>URL: www.nrb.org.np/<br>Attack ID: 20000051<br></p></div></div></body></html>"
        self.assertTrue(fetch_engine.looks_blocked(page(fortiweb, status=500)))  # real nrb.org.np wall, served as HTTP 500

    def test_cdx_latest_takes_last_row(self):
        rows = [["urlkey", "timestamp", "original"], ["a", "2019", "http://x/"], ["a", "2024", "http://x/"]]
        self.assertEqual(fetch_engine.cdx_latest(rows), ("2024", "http://x/"))
        with self.assertRaises(fetch_engine.FetchError):
            fetch_engine.cdx_latest([])

    def test_browser_tiers_are_capped_across_threads(self):
        import threading
        import time
        live, peak, lock = [0], [0], threading.Lock()

        def browser(url):   # stands in for a headless Chromium launch
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.05)
            with lock:
                live[0] -= 1
            return {**page(b"<html><body>" + b"word " * 50 + b"</body></html>"), "final_url": url, "ssl_verified": True}

        walled = {**page(b"<title>Just a moment...</title>", 403), "final_url": "u"}
        with mock.patch.object(fetch_engine, "tier1", return_value=walled), mock.patch.object(fetch_engine, "tier2", browser), \
                mock.patch.object(fetch_engine, "AsyncWebCrawler", object), mock.patch.object(fetch_engine, "BROWSERS", threading.BoundedSemaphore(2)):
            threads = [threading.Thread(target=fetch_engine.fetch, args=(f"https://x.test/{i}",)) for i in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(peak[0], 2)

    def test_dead_link_skips_browsers_and_uses_wayback(self):
        snap = {**page(b"%PDF", ctype="application/pdf"), "final_url": "https://a.gov.np/x.pdf", "wayback_url": "https://web.archive.org/web/1id_/x"}
        with mock.patch.object(fetch_engine, "tier1", return_value={**page(b"nope", 404), "final_url": "u"}), \
             mock.patch.object(fetch_engine, "tier2") as t2, mock.patch.object(fetch_engine, "wayback", return_value=snap), \
             mock.patch.object(fetch_engine, "_warn"):
            result = fetch_engine.fetch("https://a.gov.np/x.pdf")
        t2.assert_not_called()
        self.assertEqual((result["tier"], result["fetched_via"]), (4, "wayback_fallback"))


class MediaHarvesterTests(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(media_harvester.seconds("1:30"), 90)
        self.assertEqual(media_harvester.seconds("00:01:30.5"), 90.5)
        with self.assertRaises(ValueError):
            media_harvester.seconds("1m")

    def test_batch_resumes_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            dossier, urls = Path(tmp), Path(tmp) / "urls.txt"
            urls.write_text("https://a.gov.np/1.pdf\nhttps://a.gov.np/1.pdf#frag\nhttps://a.gov.np/2.pdf\n")
            calls = []
            def flaky(_, job):
                calls.append(job.url)
                if job.url.endswith("2.pdf") and calls.count(job.url) == 1: raise ValueError("wifi dropped")
                return "doc-x"
            args = SimpleNamespace(urls_file=urls, kind="doc", category="c", tier=1)
            with mock.patch.dict(media_harvester.COMMANDS, {"doc": flaky}), mock.patch.object(media_harvester, "log"):
                self.assertFalse(media_harvester.batch(dossier, args))
                self.assertTrue(media_harvester.batch(dossier, args))
            self.assertEqual(calls, ["https://a.gov.np/1.pdf", "https://a.gov.np/2.pdf", "https://a.gov.np/2.pdf"])

    def test_batch_skips_url_already_in_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            dossier, urls = Path(tmp), Path(tmp) / "urls.txt"
            (dossier / "documents").mkdir()
            (dossier / "documents/manifest.json").write_text('{"documents": [{"doc_id": "doc-old", "source_url": "https://a.gov.np/1.html"}]}')
            urls.write_text("https://WWW.a.gov.np/1.html\n")
            fetch = mock.Mock()
            with mock.patch.dict(media_harvester.COMMANDS, {"doc": fetch}):
                self.assertTrue(media_harvester.batch(dossier, SimpleNamespace(urls_file=urls, kind="doc", category="c", tier=1)))
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
