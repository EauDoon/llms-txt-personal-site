"""Trace reader routes and plan withdrawals without changing a source."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from article import article_links


class ArticleLinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.template = Path(tmp.name)
        writing = self.template / 'writing'
        writing.mkdir()
        self.cfg = {'DOMAIN': 'sample.test', 'LAST_UPDATED': '2026-02-03'}
        for name, text in {
            'start': '[Read](one.html#intro) [Elsewhere](https://other.test/writing/two.md)',
            'one': '[Back](start.md) [Next](/writing/two.md?reader=1)',
            'two': '[Link](https://sample.test/writing/one.md)',
            'outside': '[Link](one.md) [Link](one.md)',
            'draft': '<!--\nstatus: draft\n-->\n[Hidden](one.md)'
        }.items():
            (writing / (name + '.md')).write_text(text, encoding='utf-8')

    def test_shortest_routes_ignore_drafts_and_external_hosts(self):
        report = article_links(self.template, self.cfg, 'start')
        self.assertEqual(report['paths']['two'], ['start', 'one', 'two'])
        self.assertEqual(report['unreachable'], ['outside'])
        with self.assertRaises(ValueError):
            article_links(self.template, self.cfg, 'draft')

    def test_remove_a_set_without_flagging_links_inside_it(self):
        report = article_links(self.template, self.cfg, withdraw=['one', 'two'])
        self.assertEqual(report['repairs'], [
            {'source': 'outside', 'target': 'one', 'hrefs': ['one.md']},
            {'source': 'start', 'target': 'one', 'hrefs': ['one.html#intro']}])
        with self.assertRaises(ValueError):
            article_links(self.template, self.cfg, withdraw=['one', 'one'])
