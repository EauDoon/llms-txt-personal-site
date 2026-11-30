import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import editorial_diff as diff


class EditorialDiffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.before = Path(temp.name) / 'base'
        self.after = Path(temp.name) / 'after'
        self.before.mkdir()
        self.after.mkdir()

    def snapshot(self, directory, contents):
        rows = {}
        for name, value in contents.items():
            body = value.encode('utf-8') if isinstance(value, str) else value
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            rows[name] = {'path': name, 'sha256': hashlib.sha256(body).hexdigest(), 'bytes': len(body)}
        return rows

    def compare(self, before, after, path=None):
        return diff.editorial_report(self.before, self.snapshot(self.before, before), self.after,
                                     self.snapshot(self.after, after), path)

    def test_changed_phrase_and_both_directions_with_precise_locations(self):
        report = self.compare({'writing/note.md': '# Note\n\nShips once a week.', 'retired.md': 'Old wording'},
                              {'writing/note.md': '# Note\n\nShips twice a month.', 'new.md': 'A new arrival'})
        self.assertEqual(report['changed_paths'], 3)
        entries = {e['path']: e for e in report['entries']}
        self.assertEqual(entries['new.md']['hunks'][0]['after_lines'], ['A new arrival'])
        self.assertEqual(entries['retired.md']['hunks'][0]['before_lines'], ['Old wording'])
        hunk = entries['writing/note.md']['hunks'][0]
        self.assertIn('Ships twice a month.', hunk['after_lines'])
        self.assertIn({'before_line': 3, 'after_line': 3, 'before': 'once', 'after': 'twice'}, hunk['word_edits'])
        self.assertEqual(report['omitted_paths'], 0)

    def test_html_only_shows_static_body_phrases_and_companions_stay_inventory(self):
        html = ('<head><title>secret-head</title></head><body><!-- secret-comment -->'
                '<script>secret-script</script><style>secret-style</style><div hidden>secret-hidden</div>'
                '<div style="display: none !important">secret-inline</div><template>secret-template</template>'
                '<div aria-hidden="true">secret-aria</div><p>Ships <b>now</b> &amp; later.</p></body>')
        report = self.compare({}, {'index.html': html, 'profile.md': 'Words', 'profile.html': 'secret-twin',
                                   'picture.png': b'secret-binary', 'search-index.json': 'secret-index'})
        rows = {e['path']: e for e in report['entries']}
        self.assertEqual(rows['index.html']['hunks'][0]['after_lines'], ['Ships now & later.'])
        self.assertNotIn('secret-', json.dumps(report))
        self.assertEqual(rows['picture.png']['kind'], 'inventory')
        self.assertIn('profile.md', rows['profile.html']['omission'])

    def test_html_focus_honors_rendered_path_and_overview_shows_render_only_edits(self):
        old = {'profile.md': 'Original summary', 'profile.html': '<p>Old rendered copy</p>'}
        new = {'profile.md': 'Original summary', 'profile.html': '<p>New rendered copy</p>'}
        row, = self.compare(old, new)['entries']
        self.assertEqual(row['kind'], 'html-text')
        self.assertEqual(row['hunks'][0]['after_lines'], ['New rendered copy'])
        new['profile.md'] = 'Edited summary'
        overview = self.compare(old, new)['entries']
        html, = [item for item in overview if item['path'] == 'profile.html']
        self.assertEqual(html['kind'], 'inventory')
        self.assertIn('focus this HTML path', html['omission'])
        focused, = self.compare(old, new, 'profile.html')['entries']
        self.assertEqual(focused['kind'], 'html-text')
        self.assertEqual(focused['hunks'][0]['before_lines'], ['Old rendered copy'])
        self.assertEqual(focused['hunks'][0]['after_lines'], ['New rendered copy'])

    def test_representation_only_changes_and_focus_on_unchanged(self):
        old = {'index.html': '<p>Same</p>', 'same.md': 'Frozen'}
        new = {'index.html': '<p class="lead">Same</p>', 'same.md': 'Frozen'}
        self.assertIn('No changed text', self.compare(old, new)['entries'][0]['omission'])
        report = self.compare(old, new, 'same.md')
        self.assertEqual(report['changed_paths'], 0)
        self.assertEqual(report['entries'][0]['change'], 'unchanged')

    def test_focus_rejects_unknown_paths_traversal_and_case_aliases(self):
        for name in ('../outside.md', '/index.md', 'A.md', 'foo/../a.md', 'x\\a.md', '.git/config'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.compare({}, {'a.md': 'Body'}, name)
        record = {'path': 'b.md', 'bytes': 1, 'sha256': '0' * 64}
        with self.assertRaisesRegex(ValueError, 'inventory record'):
            diff.editorial_report(None, {}, self.after, {'a.md': record})
        with self.assertRaisesRegex(ValueError, 'colliding'):
            diff.editorial_report(None, {}, self.after, {'x/one.md': record, 'X/two.md': record})

    def test_hash_verified_for_both_reviewed_sides_and_uninventoried_files_ignored(self):
        old = self.snapshot(self.before, {'a.md': 'old'})
        new = self.snapshot(self.after, {'a.md': 'new'})
        (self.after / 'private.md').write_text('NOT PUBLIC', encoding='utf-8')
        self.assertNotIn('NOT PUBLIC', json.dumps(diff.editorial_report(self.before, old, self.after, new)))
        for directory, original in ((self.before, 'old'), (self.after, 'new')):
            with self.subTest(directory=directory):
                (directory / 'a.md').write_text('BAD', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'snapshot file changed'):
                    diff.editorial_report(self.before, old, self.after, new)
                (directory / 'a.md').write_text(original, encoding='utf-8')

    def test_link_to_another_source_rejected_even_if_bytes_match(self):
        new = self.snapshot(self.after, {'article.md': 'words'})
        same = self.before / 'private.md'
        same.write_text('words', encoding='utf-8')
        target = self.after / 'article.md'
        target.unlink()
        try:
            target.symlink_to(same)
        except OSError:
            self.skipTest('symlinks unavailable for this account')
        with self.assertRaises(ValueError):
            diff.editorial_report(None, {}, self.after, new)

    def test_report_and_input_limits_give_explicit_omissions_and_focus(self):
        contents = {f'p{i:02}.md': str(i) for i in range(50)}
        all_pages = self.compare({}, contents)
        self.assertEqual(all_pages['omitted_paths'], 10)
        self.assertEqual(self.compare({}, contents, 'p49.md')['entries'][0]['hunks'][0]['after_lines'], ['49'])
        with patch.object(diff, 'MAX_PAGE_BYTES', 1):
            self.assertIn('byte limit', self.compare({}, contents, 'p49.md')['entries'][0]['omission'])
        for text in ('x' * 2001, 'x\n' * 1001):
            self.assertIn('line count or line length', self.compare({}, {'large.md': text})['entries'][0]['omission'])
        excerpt = self.compare({}, {'long.md': 'A row\n' * 100})['entries'][0]
        self.assertEqual(excerpt['hunks'][0]['after_omitted'], 84)
        self.assertIn('Excerpt limit', excerpt['omission'])
        many = {f'p{i:02}.md': (('雪' * 180) + '\n') * 15 for i in range(40)}
        report = self.compare({}, many)
        self.assertLessEqual(len(json.dumps(report, ensure_ascii=True, indent=2).encode()), report['limits']['report_bytes'])
        self.assertGreater(report['omitted_paths'], 0)

    def test_initial_revision_invalid_text_nested_html_and_missing_base(self):
        files = self.snapshot(self.after, {'bad.md': b'\xff', 'deep.html': '<div>' * 97 + 'hidden',
                                          'zero.md': b'Zero\x00bytes'})
        report = diff.editorial_report(None, {}, self.after, files)
        self.assertTrue(all(e['omission'] and not e['hunks'] for e in report['entries']))
        with self.assertRaisesRegex(ValueError, 'invalid snapshot'):
            diff.editorial_report(None, files, self.after, {})


if __name__ == '__main__':
    unittest.main()
