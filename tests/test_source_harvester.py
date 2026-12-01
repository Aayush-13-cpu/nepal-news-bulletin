from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import source_harvester


class SourceHarvesterTests(unittest.TestCase):
    def test_canonical_url_deduplicates_tracking_and_fragments(self):
        self.assertEqual(
            source_harvester.canonical_url("https://WWW.NRB.ORG.NP/notices/?utm_source=x&edition=1#summary"),
            "https://nrb.org.np/notices?edition=1",
        )

    def test_link_collector_preserves_anchor_text_without_running_html(self):
        parser = source_harvester.LinkCollector()
        parser.feed('<a href="/documents/a.pdf">Official <b>notice</b></a><script>alert(1)</script>')
        self.assertEqual(parser.links, [("/documents/a.pdf", "Official notice")])

    def test_approval_requires_selected_registry_host_or_government_domain(self):
        registry = {"cat": [{"url": "https://example.org", "tier": 1}]}
        self.assertTrue(source_harvester.is_approved_source("https://example.org/report.pdf", registry, "cat"))
        self.assertTrue(source_harvester.is_approved_source("https://ministry.gov.np/report.pdf", registry, "cat"))
        self.assertFalse(source_harvester.is_approved_source("https://untrusted.example/report.pdf", registry, "cat"))


if __name__ == "__main__":
    unittest.main()
