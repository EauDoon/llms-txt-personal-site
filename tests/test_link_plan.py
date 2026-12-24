"""Exercise the article-link CLI on isolated sources and check minimum plans."""
from itertools import combinations
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from article import entry_links


class LinkPlan(unittest.TestCase):
    def test_real_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / 'scripts', root / 'scripts')
            shutil.copyfile(ROOT / 'site.config.example.json', root / 'site.config.json')
            writing = root / 'template' / 'writing'
            writing.mkdir(parents=True)
            bodies = {
                'start': ('[Good](end.html) [Missing](removed.md?q=1#f) [Repeat](removed.md?q=1#f) '
                          '[Other](https://other.invalid/writing/removed.md) [Extra](info.html) '
                          '[Draft](/writing/draft.html) [Self](#heading)'),
                'end': 'End', 'draft': '<!--\nstatus: draft\n-->\n[Ignored](no.md)',
                'cycle': '[Next](peer.md)', 'peer': '[Back](cycle.md) [End](end.md)',
                'solo': '[Self](solo.html)',
            }
            for name, body in bodies.items():
                (writing / (name + '.md')).write_text(body, encoding='utf-8')
            (writing / 'info.html').write_text('Extra', encoding='utf-8')

            def run(*args, ok=True):
                result = subprocess.run([sys.executable, str(root / 'scripts/article.py'), 'links', *args],
                                        cwd=root, text=True, capture_output=True, timeout=15)
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                return result.stdout

            self.assertEqual(json.loads(run('--audit', '--json'))['unavailable'], [
                {'source': 'start', 'href': '/writing/draft.html', 'reason': 'draft'},
                {'source': 'start', 'href': 'removed.md?q=1#f', 'reason': 'missing'}])
            self.assertIn('removed.md?q=1#f (missing)', run('--audit'))
            args = ['--from', 'start', '--connect']
            result = json.loads(run(*args, '--json'))
            self.assertEqual(result['minimum'], 2)
            self.assertEqual(result['links'], [{'target': 'cycle', 'choices': ['cycle', 'peer']},
                                               {'target': 'solo', 'choices': ['solo']}])
            self.assertIn('Minimum new links from start: 2', run(*args))
            run('--connect', ok=False)
            run('--audit', '--withdraw', 'solo', ok=False)
            self.assertEqual((writing / 'start.md').read_text(encoding='utf-8'), bodies['start'])
            (writing / 'start.md').write_text('[Cycle](peer.md) [Solo](solo.md)', encoding='utf-8')
            self.assertEqual(json.loads(run(*args, '--json'))['minimum'], 0)
            self.assertIn('No unavailable', run('--audit'))

    def test_minimum_against_exhaustive_subsets(self):
        nodes = 'abc'
        edges = [(a, b) for a in nodes for b in nodes if a != b]
        for mask in range(1 << len(edges)):
            graph = {name: set() for name in nodes}
            for i, (source, target) in enumerate(edges):
                if mask & (1 << i):
                    graph[source].add(target)

            def covers(selection):
                reached = set(selection)
                for _ in nodes:
                    reached = reached.union(*(graph[x] for x in reached))
                return reached == set(nodes)

            plan = entry_links(graph, set(nodes))
            self.assertTrue(covers(row['target'] for row in plan))
            self.assertEqual(len(plan), next(n for n in range(4) if any(map(covers, combinations(nodes, n)))))

    def test_long_chain(self):
        chain = {str(i): [str(i + 1)] for i in range(5000)}
        chain['5000'] = []
        self.assertEqual(entry_links(chain, set(chain)), [{'target': '0', 'choices': ['0']}])
