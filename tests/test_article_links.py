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

    def test_paths_to_one_article_keep_the_reading_direction(self):
        report = article_links(self.template, self.cfg, to='two')
        self.assertEqual(report['paths'], {'two': ['two'], 'one': ['one', 'two'],
                                          'outside': ['outside', 'one', 'two'], 'start': ['start', 'one', 'two']})
        self.assertEqual(article_links(self.template, self.cfg, to='outside')['unreachable'],
                         ['one', 'start', 'two'])
        for args in [{'to': 'draft'}, {'to': 'two', 'start': 'one'}, {'to': 'two', 'withdraw': ['two']}]:
            with self.assertRaises(ValueError):
                article_links(self.template, self.cfg, **args)

    def test_incoming_retirement_excludes_withdrawn_and_unreachable_readers(self):
        writing = self.template / 'writing'
        (writing / 'start.md').write_text('[Read](one.md) [Next](alt.md)', encoding='utf-8')
        (writing / 'alt.md').write_text('[Then](final.md)', encoding='utf-8')
        (writing / 'final.md').write_text('[End](two.md)', encoding='utf-8')
        (writing / 'unrelated.md').write_text('No links', encoding='utf-8')
        report = article_links(self.template, self.cfg, withdraw=['one'], to='two')
        self.assertEqual(report['stranded'], [['outside', 'one', 'two']])
        self.assertEqual(report['detours'], [{'before': ['start', 'one', 'two'],
                                             'after': ['start', 'alt', 'final', 'two']}])
        self.assertEqual(report['to'], 'two')
        self.assertEqual(len(report['repairs']), 3)

    def test_critical_pairs_only_report_joint_losses(self):
        writing = self.template / 'writing'
        (writing / 'start.md').write_text('[Read](one.md) [Alt](alt.md)', encoding='utf-8')
        (writing / 'alt.md').write_text('[End](two.md)', encoding='utf-8')
        (writing / 'one.md').write_text('[End](two.md) [Solo](solo.md)', encoding='utf-8')
        (writing / 'solo.md').write_text('Only one route', encoding='utf-8')
        pairs = lambda: article_links(self.template, self.cfg, 'start', critical_pairs=True)['critical_pairs']
        self.assertEqual(pairs(), [{'withdraw': ['alt', 'one'], 'stranded': ['two']}])
        (writing / 'start.md').write_text('[Direct](two.md) [Read](one.md) [Alt](alt.md)', encoding='utf-8')
        self.assertEqual(pairs(), [])
        for args in [dict(to='two'), dict(start='start', critical=True), dict(start='start', withdraw=['one'])]:
            with self.assertRaises(ValueError):
                article_links(self.template, self.cfg, critical_pairs=True, **args)

    def test_critical_ignores_detours_unreachable_articles_and_cycles(self):
        links = lambda: article_links(self.template, self.cfg, 'start', critical=True)['critical']
        self.assertEqual(links(), [{'withdraw': 'one', 'stranded': ['two']}])
        writing = self.template / 'writing'
        (writing / 'two.md').write_text('[Read](end.md)', encoding='utf-8')
        (writing / 'end.md').write_text('End', encoding='utf-8')
        self.assertEqual(links(), [{'withdraw': 'one', 'stranded': ['end', 'two']},
                                   {'withdraw': 'two', 'stranded': ['end']}])
        (writing / 'start.md').write_text('[First](one.md) [Skip](two.md) [End](end.md)', encoding='utf-8')
        self.assertEqual(links(), [])
        with self.assertRaises(ValueError):
            article_links(self.template, self.cfg, 'start', ['two'], critical=True)

    def test_remove_a_set_without_flagging_links_inside_it(self):
        report = article_links(self.template, self.cfg, withdraw=['one', 'two'])
        self.assertEqual(report['repairs'], [
            {'source': 'outside', 'target': 'one', 'hrefs': ['one.md']},
            {'source': 'start', 'target': 'one', 'hrefs': ['one.html#intro']}])
        with self.assertRaises(ValueError):
            article_links(self.template, self.cfg, withdraw=['one', 'one'])

    def test_retirement_separates_newly_lost_and_longer_routes(self):
        writing = self.template / 'writing'
        (writing / 'start.md').write_text('[Read](one.md) [Next](alt.md)', encoding='utf-8')
        (writing / 'alt.md').write_text('[Then](final.md)', encoding='utf-8')
        (writing / 'final.md').write_text('[End](two.md)', encoding='utf-8')
        (writing / 'one.md').write_text('[Next](two.md) [Lost](lost.md)', encoding='utf-8')
        (writing / 'lost.md').write_text('[Back](one.md)', encoding='utf-8')
        report = article_links(self.template, self.cfg, 'start', ['one'])
        self.assertEqual(report['stranded'], [['start', 'one', 'lost']])
        self.assertEqual(report['detours'], [{'before': ['start', 'one', 'two'],
                                             'after': ['start', 'alt', 'final', 'two']}])
        self.assertEqual(len(report['repairs']), 4)
        for chosen in (['start'], ['one', 'one'], ['draft']):
            with self.assertRaises(ValueError):
                article_links(self.template, self.cfg, 'start', chosen)
