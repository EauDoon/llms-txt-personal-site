"""Test recipient tools independently of the operator's review database."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from editorial_diff import editorial_report
from review_reply import FORMAT, MAX_ANCHORS, load_response, make_anchors, validate_anchors


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ReviewReplyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(ROOT / 'scripts', self.root / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        before, after = self.root / 'before', self.root / 'after'

        def site(where, pages):
            where.mkdir()
            records = {}
            for name, text in pages.items():
                data = text.encode('utf-8')
                (where / name).write_bytes(data)
                records[name] = {'path': name, 'sha256': digest(data), 'bytes': len(data)}
            return records

        old = site(before, {'a.md': 'old words', 'index.html': '<script>OLD HIDDEN</script><p>Hello</p>'})
        new = site(after, {'a.md': 'new words', 'index.html': '<script>NEW HIDDEN</script><p>Hello</p>',
                           'cover.png': 'Inventory only', 'clipped.md': 'A line\n' * 30,
                           'unshown.md': 'a' * 2001})
        report = editorial_report(before, old, after, new)
        self.report = report
        self.anchors = make_anchors(report)
        side = {'revision': 2, 'warning_count': 0, 'manifest_sha256': 'a' * 64}
        self.packet = {
            'format': 'site-editorial-dossier/2', 'request_id': '0123456789ab4defa123456789abcdef',
            'focus': None, 'entries_shown': len(report['entries']), 'omitted_paths': 0,
            'review_text': 'Visible work.\n',
            'receipt': {'format': 'site-publication-review/1', 'candidate': side,
                        'baseline': dict(side, revision=1, manifest_sha256='b' * 64),
                        'changes': {'changed': 2, 'added': 3, 'removed': 0, 'unchanged': 0},
                        'decisions': {'approvals': 0, 'requests_for_changes': 0, 'latest': None},
                        'gate_warnings_changed': False},
            'anchors': self.anchors,
        }
        self.dossier = self.root / 'packet.json'
        self.pin = self.write(self.dossier, self.packet)

    def write(self, target, payload):
        data = json.dumps(payload, ensure_ascii=True).encode()
        target.write_bytes(data)
        return digest(data)

    def cli(self, *args, fail=False):
        result = subprocess.run([sys.executable, '-B', str(self.root / 'scripts' / 'review_reply.py'), *map(str, args)],
                                cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=10)
        if fail:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertNotIn('Traceback', result.stderr)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_anchors_only_describe_exact_displayed_lines(self):
        self.assertEqual(self.anchors, make_anchors(self.report))
        self.assertEqual({a['path'] for a in self.anchors}, {'a.md', 'clipped.md'})
        by_side = {(a['path'], a['side']): a for a in self.anchors}
        self.assertEqual(by_side['clipped.md', 'after']['end'], 16)
        for side, phrase in [('before', 'old words'), ('after', 'new words')]:
            row = by_side['a.md', side]
            self.assertEqual(row['start'], row['end'])
            self.assertEqual(row['file_sha256'], digest(phrase.encode()))
            self.assertEqual(row['excerpt_sha256'], digest(json.dumps([phrase]).encode()))
            fields = {k: v for k, v in row.items() if k != 'id'}
            self.assertEqual(row['id'], digest(json.dumps(fields, sort_keys=True, separators=(',', ':')).encode()))
        listing = self.cli('anchors', self.dossier, '--expected-id', self.pin)
        self.assertEqual(listing['anchors'], self.anchors)
        self.assertEqual(listing['dossier_sha256'], self.pin)

    def test_reproducible_reply_and_explicit_no_findings(self):
        first, second = (self.anchors[i]['id'] for i in (0, 1))
        one = ['--finding', first, 'note', 'Use the source wording.']
        two = ['--finding', second, 'blocking', 'Please verify the date.']
        ids = []
        for file, args in [('a.json', one + two), ('b.json', two + one)]:
            output = self.cli('compose', self.dossier, file, '--expected-id', self.pin, *args)
            ids.append(output['response_sha256'])
            reply = load_response(self.root / file, ids[-1])
            self.assertEqual(reply['format'], FORMAT)
            self.assertEqual(reply['dossier_sha256'], self.pin)
            self.assertEqual(reply['manifest_sha256'], 'a' * 64)
            self.assertEqual(reply['revision'], 2)
            self.assertEqual({row['anchor_id'] for row in reply['findings']}, {first, second})
        self.assertEqual(ids[0], ids[1])
        self.assertEqual((self.root / 'a.json').read_bytes(), (self.root / 'b.json').read_bytes())
        self.cli('compose', self.dossier, 'a.json', '--expected-id', self.pin, '--no-findings', fail=True)
        self.assertEqual(digest((self.root / 'a.json').read_bytes()), ids[0])
        output = self.cli('compose', self.dossier, 'none.json', '--expected-id', self.pin, '--no-findings')
        self.assertEqual(load_response(self.root / 'none.json', output['response_sha256'])['findings'], [])

    def test_validation_refuses_anchor_substitution_insertion_and_overlap(self):
        for key, value in [('start', 0), ('start', True), ('end', 21), ('path', '../outside.md'),
                           ('path', 'a\u202e.md'), ('path', '.git/config.md'), ('file_sha256', 'n' * 64),
                           ('excerpt_sha256', 'a' * 64), ('id', '0' * 64), ('side', 'prev'), ('kind', 'html-text')]:
            row = dict(self.anchors[0], **{key: value})
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_anchors([row])
        for rows in ([self.anchors[0]] * 2, [self.anchors[0]] * (MAX_ANCHORS + 1), {}):
            with self.assertRaises(ValueError):
                validate_anchors(rows)
        row = dict(self.anchors[0], end=2)
        row['id'] = digest(json.dumps({k: v for k, v in row.items() if k != 'id'},
                                      sort_keys=True, separators=(',', ':')).encode())
        with self.assertRaisesRegex(ValueError, 'overlap'):
            validate_anchors([self.anchors[0], row])

    def test_compose_rejects_unknown_ids_raw_controls_duplicate_messages_and_legacy(self):
        aid = self.anchors[0]['id']
        args = ('compose', self.dossier, 'rejected.json', '--expected-id', self.pin)
        for findings in [
            ['--finding', '0' * 64, 'note', 'Ordinary text'],
            ['--finding', aid, 'high', 'Ordinary text'],
            ['--finding', aid, 'note', 'escape\x1b'],
            ['--finding', aid, 'note', 'direction\u202e'],
            ['--finding', aid, 'note', 'line\u2029break'],
            ['--finding', aid, 'note', 'q' * 501],
            ['--finding', aid, 'note', 'Duplicate'] * 2,
            ['--no-findings', '--finding', aid, 'note', 'Conflict'],
            [],
        ]:
            with self.subTest(case=findings[:3]):
                self.cli(*args, *findings, fail=True)
                self.assertFalse((self.root / 'rejected.json').exists())
        legacy = {k: v for k, v in self.packet.items() if k not in ('request_id', 'anchors')}
        legacy['format'] = 'site-editorial-dossier/1'
        legacy_pin = self.write(self.dossier, legacy)
        self.cli('anchors', self.dossier, '--expected-id', self.pin, fail=True)
        self.assertIn('read-only', self.cli('compose', self.dossier, 'rejected.json',
                                            '--expected-id', legacy_pin, '--no-findings', fail=True))

    def test_private_reply_cannot_enter_local_publication_sources_or_outputs(self):
        for name in ('template', 'site', 'example', '.git', '.publication-local'):
            directory = self.root / name
            directory.mkdir()
            target = directory / 'reply.json'
            error = self.cli('compose', self.dossier, target, '--expected-id', self.pin,
                             '--finding', self.anchors[0]['id'], 'concern', 'Private note.', fail=True)
            self.assertIn('away from repository', error)
            self.assertFalse(target.exists())

    @unittest.skipUnless(os.name == 'nt', 'requires Windows native short names')
    def test_windows_short_and_long_spelling_share_publication_boundary(self):
        import ctypes
        from ctypes import wintypes
        from publication import safe_output
        parent = self.root / 'Long name for editorial worktree'
        public = parent / 'template'
        public.mkdir(parents=True)
        short_name = ctypes.windll.kernel32.GetShortPathNameW
        short_name.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        short_name.restype = wintypes.DWORD
        full = str(public.resolve(strict=True))
        needed = short_name(full, None, 0)
        if not needed:
            self.skipTest('NTFS short names are unavailable')
        buf = ctypes.create_unicode_buffer(needed)
        self.assertTrue(short_name(full, buf, needed))
        if os.path.normcase(full) == os.path.normcase(buf.value):
            self.skipTest('volume does not provide a distinct short path')
        for workspace, destination in ((parent.resolve(), Path(buf.value)), (Path(buf.value).parent, Path(full))):
            with self.assertRaisesRegex(ValueError, 'away from repository'):
                safe_output(workspace, destination / 'reply.json')
        separate = self.root / 'reviewer'
        separate.mkdir()
        self.assertEqual(safe_output(parent, separate / 'reply.json'), separate.resolve() / 'reply.json')

    def test_response_reader_rejects_corruption_over_limit_and_noncanonical_fields(self):
        reply = {'format': FORMAT, 'dossier_sha256': self.pin, 'manifest_sha256': 'a' * 64,
                 'revision': 2, 'findings': []}
        path = self.root / 'reply.json'
        pin = self.write(path, reply)
        with self.assertRaises(ValueError):
            load_response(path, '0' * 64)
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaises(ValueError):
            load_response(path, pin)
        for bad in [dict(reply, revision=True), dict(reply, extra='unknown'), dict(reply, findings=[{}]),
                    dict(reply, findings=[{'anchor_id': 'a' * 64, 'severity': 'note', 'message': 'bad\nline'}]),
                    dict(reply, findings=[{}] * 17)]:
            pin = self.write(path, bad)
            with self.assertRaises(ValueError):
                load_response(path, pin)
        raw = b'{"format":1,"format":2}'
        path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            load_response(path, digest(raw))
        data = b'{}' + b' ' * 16384
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'size'):
            load_response(path, digest(data))

    def test_hidden_html_is_never_anchored_as_displayed_text(self):
        target = self.root / 'visible'
        target.mkdir()
        page = '<script>NEVER INCLUDED</script><!-- private --><p>Public &amp; readable</p>'
        data = page.encode()
        (target / 'index.html').write_bytes(data)
        files = {'index.html': {'path': 'index.html', 'bytes': len(data), 'sha256': digest(data)}}
        anchor, = make_anchors(editorial_report(None, {}, target, files))
        self.assertEqual(anchor['kind'], 'html-text')
        self.assertEqual(anchor['excerpt_sha256'], digest(b'["Public & readable"]'))
        self.assertEqual(anchor['file_sha256'], digest(data))
        self.assertNotIn('NEVER INCLUDED', json.dumps(anchor))


if __name__ == '__main__':
    unittest.main()
