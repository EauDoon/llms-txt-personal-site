"""Offline recovery from two public ZIPs after the authoring workspace is unavailable."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import publication_rollback as rollback


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name)
        author, cls.reader = root / 'author', root / 'recovery'
        for actor in (author, cls.reader):
            actor.mkdir()
            shutil.copytree(ROOT / 'scripts', actor / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT / 'template', author / 'template')
        config = author / 'site.config.json'
        shutil.copyfile(ROOT / 'site.config.example.json', config)

        def command(*args):
            result = subprocess.run([sys.executable, 'scripts/publication.py', *map(str, args)], cwd=author,
                                    capture_output=True, text=True, timeout=60)
            if result.returncode:
                raise RuntimeError(result.stderr)
            return json.loads(result.stdout)

        def approved(name):
            staged = command('stage')
            number, digest = staged['revision'], staged['digest']
            command('decide', number, 'approve', '--digest', digest, '--reviewer', 'private-test-reviewer',
                    '--reason', 'private-test-rationale')
            command('bundle', number, cls.reader / name)
            return digest

        page = author / 'template/about.md'
        previous = page.read_text(encoding='utf-8') + '\nQuarterly release notes.\n'
        page.write_text(previous, encoding='utf-8')
        old_only = author / 'template/target-only.txt'
        old_only.write_text('Restored document.', encoding='utf-8')
        cls.target_id = approved('target.zip')
        old_only.unlink()
        page.write_text(previous.replace('Quarterly', 'Monthly'), encoding='utf-8')
        (author / 'template/current-only.txt').write_text('Later publication.', encoding='utf-8')
        cls.current_id = approved('current.zip')
        foreign = json.loads(config.read_text(encoding='utf-8'))
        config.write_text(json.dumps(dict(foreign, DOMAIN='another.example')), encoding='utf-8')
        cls.other_id = approved('different-site.zip')
        # Recipient holds only the scripts, ZIPs and independently saved IDs.
        shutil.rmtree(author)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.current = self.reader / 'current.zip'
        self.target = self.reader / 'target.zip'
        self.pair = [self.current, self.target, '--current-id', self.current_id, '--target-id', self.target_id]

    def cli(self, cmd, *args, status=0):
        result = subprocess.run([sys.executable, str(self.reader / 'scripts/publication_rollback.py'), cmd, *map(str, args)],
                                cwd=self.work, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        if status == 2:
            self.assertEqual(result.stdout, '')
            return result.stderr
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)

    def test_review_prepare_and_detect_stale_overlay_without_private_state(self):
        plan = self.cli('plan', *self.pair)
        self.assertIn('current-only.txt', plan['retire'])
        self.assertIn('target-only.txt', plan['restore'])
        self.assertIn('about.md', plan['replace'])
        focused = self.cli('plan', *self.pair, '--path', 'about.html')
        self.assertEqual(focused['plan_id'], plan['plan_id'])
        edit = focused['editorial']['entries'][0]['hunks'][0]
        self.assertIn('Monthly release notes.', ' '.join(edit['before_lines']))
        self.assertIn('Quarterly release notes.', ' '.join(edit['after_lines']))
        directory = self.work / 'restored'
        args = [*self.pair, directory, '--plan-id', plan['plan_id']]
        self.assertTrue(self.cli('prepare', *args)['exact'])
        self.assertTrue(self.cli('check', *args)['exact'])
        # The embedded manifest is still the trusted target manifest. A later-only
        # file in the copy, a removed target file and a same-length byte edit all matter.
        manifest = (directory / 'content-manifest.json').read_bytes()
        (directory / 'current-only.txt').write_text('Later publication.', encoding='utf-8')
        (directory / 'target-only.txt').unlink()
        page = directory / 'about.md'
        original = page.read_bytes()
        page.write_bytes(original.replace(b'Quarterly', b'QuArterly'))
        unknown = directory / 'private-canary-name'
        unknown.mkdir()
        (unknown / 'private-canary-text').write_text('private-canary-contents', encoding='utf-8')
        drift = self.cli('check', *args, status=1)
        self.assertEqual(drift['retired_paths_present'], ['current-only.txt'])
        self.assertEqual(drift['missing'], ['target-only.txt'])
        self.assertEqual(drift['changed'], ['about.md'])
        self.assertEqual(drift['unknown_entries'], 1)
        self.assertFalse(drift['exact'])
        self.assertEqual(hashlib.sha256(manifest).hexdigest(), self.target_id)
        for report in (plan, focused, drift):
            for marker in ('private-canary', 'private-test', str(self.work), str(self.reader)):
                self.assertNotIn(marker, json.dumps(report))
        # A fresh preparation can be checked and retried without changing the observed tree.
        clean = self.work / 'clean'
        clean_args = [*self.pair, clean, '--plan-id', plan['plan_id']]
        self.assertTrue(self.cli('prepare', *clean_args)['exact'])
        self.assertTrue(self.cli('check', *clean_args)['exact'])
        self.assertIn('fresh destination', self.cli('prepare', *clean_args, status=2))
        self.assertTrue((directory / 'current-only.txt').is_file())

    def test_swapped_plan_wrong_origins_pins_and_damaged_input(self):
        plan = self.cli('plan', *self.pair)
        reverse = [self.target, self.current, '--current-id', self.target_id, '--target-id', self.current_id]
        opposite = self.cli('plan', *reverse)
        self.assertEqual(opposite['restore'], plan['retire'])
        self.assertNotEqual(opposite['plan_id'], plan['plan_id'])
        dest = self.work / 'unused'
        self.assertIn('plan ID differs', self.cli('prepare', *reverse, dest, '--plan-id', plan['plan_id'], status=2))
        self.assertIn('--target-id', self.cli('plan', self.current, self.target, '--current-id', self.current_id, status=2))
        self.assertIn('expected candidate ID', self.cli('plan', self.current, self.target, '--current-id', self.target_id,
                      '--target-id', self.target_id, status=2))
        self.assertIn('origins differ', self.cli('prepare', self.current, self.reader / 'different-site.zip', dest,
                      '--current-id', self.current_id, '--target-id', self.other_id, '--plan-id', plan['plan_id'], status=2))
        broken = self.work / 'damaged.zip'
        broken.write_bytes(self.current.read_bytes()[:-7])
        self.cli('prepare', broken, self.target, dest, '--current-id', self.current_id, '--target-id', self.target_id,
                 '--plan-id', plan['plan_id'], status=2)
        self.assertFalse(dest.exists())
        no_change = self.cli('plan', self.target, self.target, '--current-id', self.target_id, '--target-id', self.target_id)
        self.assertEqual([no_change[key] for key in ('retire', 'restore', 'replace')], [[], [], []])
        self.assertGreater(no_change['unchanged'], 10)
        self.assertIn('absent from both', self.cli('plan', *self.pair, '--path', 'unshared', status=2))

    def test_tree_file_directory_transitions_and_unrecognized_entries(self):
        body = b'one'
        digest = hashlib.sha256(body).hexdigest()
        before = {'article/retired.txt': digest, 'topics': digest}
        after = {'article': digest, 'topics/index.html': digest}
        (self.work / 'article').mkdir()
        (self.work / 'article/retired.txt').write_bytes(body)
        (self.work / 'topics').write_bytes(body)
        result = rollback.check_tree(self.work, before, after)
        self.assertEqual(result['wrong_type'], ['article', 'topics'])
        self.assertEqual(result['retired_paths_present'], ['article/retired.txt'])
        self.assertEqual(result['missing'], ['topics/index.html'])
        self.assertFalse(result['exact'])

    def test_readback_bounds_unknown_entries_and_known_file_bytes(self):
        for i in range(3):
            (self.work / f'private-{i}').write_bytes(b'undisclosed')
        with patch.object(rollback, 'MAX_FILES', 2):
            with self.assertRaisesRegex(ValueError, 'entry limit'):
                rollback.check_tree(self.work, {}, {})
        with patch.object(rollback, 'MAX_FILE_BYTES', 2):
            with self.assertRaisesRegex(ValueError, 'byte limits'):
                rollback.check_tree(self.work, {}, {'private-0': '0' * 64})

    @unittest.skipUnless(os.name == 'posix', 'symlink and FIFO fixture requires POSIX')
    def test_readback_never_reads_link_or_special_file(self):
        external = self.work / 'private-external'
        external.write_text('confidential', encoding='utf-8')
        site = self.work / 'site'
        site.mkdir()
        (site / 'about.md').symlink_to(external)
        os.mkfifo(site / 'feed.xml')
        (site / 'unknown').symlink_to(self.work, target_is_directory=True)
        expected = {name: '0' * 64 for name in ('about.md', 'feed.xml')}
        result = rollback.check_tree(site, {}, expected)
        self.assertEqual(result['wrong_type'], ['about.md', 'feed.xml'])
        self.assertEqual(result['unknown_entries'], 1)
        self.assertNotIn('external', json.dumps(result))
        self.assertEqual(external.read_text(encoding='utf-8'), 'confidential')


if __name__ == '__main__':
    unittest.main()
