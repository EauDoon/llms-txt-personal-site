"""Recover one real public article into an authoring workspace and prove its eventual publication."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from build_inventory import run as inventory
from publication_bundle import MANIFEST, create_bundle, restore_bundle


def sha(data):
    return hashlib.sha256(data).hexdigest()


def cli(repo, *args, fail=None):
    call = subprocess.run([sys.executable, str(repo / 'scripts/publication.py'), *map(str, args)],
                          cwd=repo, text=True, encoding='utf-8', capture_output=True, timeout=90)
    if fail is not None:
        if not call.returncode or fail not in call.stderr or 'Traceback' in call.stderr:
            raise AssertionError((call.returncode, call.stdout, call.stderr))
        return
    if call.returncode:
        raise AssertionError(call.stderr + call.stdout)
    return json.loads(call.stdout)


def approve(repo, revision, name):
    cli(repo, 'decide', revision['revision'], 'approve', '--digest', revision['digest'],
        '--reviewer', 'private-test-reviewer', '--reason', 'private-test-decision')
    cli(repo, 'bundle', revision['revision'], name)


class ArticleRescueTests(unittest.TestCase):
    slug = 'field-notes'
    article = 'writing/field-notes.md'
    body = '# Field notes\n\nThe archived synthetic account and its [support](../support.txt).\n'

    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.fixture = Path(work.name)
        for n in ('scripts', 'template'):
            shutil.copytree(ROOT / n, cls.fixture / n, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(ROOT / 'site.config.example.json', cls.fixture / 'site.config.json')
        template = cls.fixture / 'template'
        note = template / cls.article
        note.write_text('<!--\nstatus: published\ntitle: Field notes\ndesc: Material from a public archive.\n'
                        'about: Field reports\npublished: 2026-01-01\nupdated: 2026-01-02\n-->\n' + cls.body,
                        encoding='utf-8', newline='')
        (template / 'support.txt').write_bytes(b'Independent source.\n')
        (template / 'old-release.txt').write_bytes(b'Retired and unrelated.\n')
        cls.earlier = cli(cls.fixture, 'stage')
        approve(cls.fixture, cls.earlier, 'earlier.zip')
        note.unlink()
        (template / 'old-release.txt').unlink()
        about = template / 'about.md'
        about.write_text(about.read_text(encoding='utf-8') + '\nCurrent accurate account.\n', encoding='utf-8')
        cls.latest = cli(cls.fixture, 'stage')
        approve(cls.fixture, cls.latest, 'current.zip')

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.repo = Path(work.name) / 'author'
        shutil.copytree(self.fixture, self.repo)
        self.note = self.repo / 'template' / self.article

    def args(self, rev=None, archive='earlier.zip', archived=None):
        rev = rev or self.latest
        return ('rescue-article', rev['revision'], archive, self.slug, '--digest', rev['digest'],
                '--archive-id', archived or self.earlier['digest'])

    def modified_archive(self, *, source=None, domain='yourname.com'):
        extracted = self.repo / 'archived-export'
        restore_bundle(self.repo / 'earlier.zip', extracted, self.earlier['digest'])
        if source is not None:
            (extracted / self.article).write_bytes(source)
        inventory(extracted, {'DOMAIN': domain, 'LAST_UPDATED': '2026-01-01'})
        digest = sha((extracted / MANIFEST).read_bytes())
        create_bundle(extracted, self.repo / 'altered.zip', digest)
        return self.args(archive='altered.zip', archived=digest)

    def test_selective_recovery_preserves_live_content_and_requires_independent_approval(self):
        args = self.args()
        plan = cli(self.repo, *args)
        self.assertEqual(plan, cli(self.repo, *args))
        self.assertNotIn('archived_body_excerpt', plan)
        readable = cli(self.repo, *args, '--show-article')
        self.assertEqual(readable['plan_id'], plan['plan_id'])
        self.assertEqual(readable['archived_body_excerpt'], {'markdown': self.body, 'truncated': False})
        self.assertFalse(self.note.exists())
        self.assertEqual(plan['promotion_preview']['status'], 'checked')
        self.assertEqual(set(plan['promotion_preview']['added']), {self.article, 'writing/field-notes.html'})
        self.assertNotIn('about.md', plan['promotion_preview']['changed'])
        self.assertEqual(plan['source']['body_sha256'], sha(self.body.encode('utf-8')))
        with zipfile.ZipFile(self.repo / 'earlier.zip') as old:
            archived = old.read(self.article)
            self.assertEqual(plan['source']['article_sha256'], sha(archived))
        cli(self.repo, *args, '--apply', '0' * 64, fail='plan differs')
        self.assertFalse(self.note.exists())
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: cli(self.repo, *args, '--apply', plan['plan_id']), range(2)))
        self.assertEqual({r['status'] for r in results}, {'draft created', 'identical draft present'})
        draft = self.note.read_bytes()
        self.assertEqual(sha(draft), plan['source']['draft_sha256'])
        self.assertEqual(draft, archived.replace(b'status: published', b'status: draft', 1))
        pending = cli(self.repo, 'stage')
        self.assertEqual(pending['digest'], self.latest['digest'])
        cli(self.repo, 'bundle', pending['revision'], 'still-current.zip')
        with zipfile.ZipFile(self.repo / 'still-current.zip') as z:
            self.assertNotIn(self.article, z.namelist())
            self.assertFalse(any(b'The archived synthetic account' in z.read(n) for n in z.namelist()))
        revived = cli(self.repo, 'stage', '--promote', self.slug)
        self.assertEqual(revived['digest'], plan['promotion_preview']['manifest'])
        cli(self.repo, 'bundle', revived['revision'], 'too-soon.zip', fail='operator approval')
        approve(self.repo, revived, 'revived.zip')
        with zipfile.ZipFile(self.repo / 'current.zip') as before, zipfile.ZipFile(self.repo / 'revived.zip') as after:
            new = {n: sha(after.read(n)) for n in after.namelist()}
            prior = {n: sha(before.read(n)) for n in before.namelist()}
            self.assertEqual(sorted(new.keys() - prior.keys()), plan['promotion_preview']['added'])
            self.assertEqual(sorted(prior.keys() - new.keys()), plan['promotion_preview']['removed'])
            self.assertEqual(sorted(n for n in prior.keys() & new.keys() if prior[n] != new[n]),
                             plan['promotion_preview']['changed'])
            self.assertEqual(after.read(self.article), archived)
            self.assertEqual(after.read('about.md'), before.read('about.md'))
            self.assertNotIn('old-release.txt', new)
            self.assertFalse(any(b'private-test-' in after.read(n) for n in new))

    def test_stale_pins_collision_and_lost_active_promotion(self):
        args = self.args()
        plan = cli(self.repo, *args)
        cli(self.repo, *self.args(archived='0' * 64), fail='expected candidate ID')
        self.note.with_suffix('.html').write_bytes(b'existing companion')
        cli(self.repo, *args, '--apply', plan['plan_id'], fail='already occupies')
        self.note.with_suffix('.html').unlink()
        self.note.write_bytes(b'existing private article')
        cli(self.repo, *args, '--apply', plan['plan_id'], fail='already occupies')
        self.assertEqual(self.note.read_bytes(), b'existing private article')
        self.note.unlink()
        about = self.repo / 'template/about.md'
        about.write_bytes(about.read_bytes() + b'\nAnother public edit.\n')
        cli(self.repo, *args, '--apply', plan['plan_id'], fail='inputs changed')
        newer = cli(self.repo, 'stage')
        cli(self.repo, *args, '--apply', plan['plan_id'], fail='superseded')
        refreshed = cli(self.repo, *self.args(newer))
        self.assertNotEqual(refreshed['plan_id'], plan['plan_id'])
        cli(self.repo, *self.args(newer), '--apply', plan['plan_id'], fail='plan differs')
        cli(self.repo, *self.args(newer), '--apply', refreshed['plan_id'])
        promoted = cli(self.repo, 'stage', '--promote', self.slug)
        self.note.unlink()
        cli(self.repo, *self.args(promoted), fail='already promotes')
        self.assertFalse(self.note.exists())

    def test_missing_support_is_held_for_local_repair_and_never_imported(self):
        (self.repo / 'template/support.txt').unlink()
        current = cli(self.repo, 'stage')
        args = self.args(current)
        plan = cli(self.repo, *args)
        self.assertEqual(plan['promotion_preview'], {'status': 'review required', 'check': 'artifact audit'})
        citation = plan['citation_impact']
        self.assertEqual(citation['article_body_manifest'], self.earlier['digest'])
        self.assertEqual(citation['candidate_manifest'], current['digest'])
        self.assertEqual([(r['source'], r['state']) for r in citation['sources']], [('support.txt', 'removed')])
        cli(self.repo, *args, '--apply', plan['plan_id'])
        self.assertFalse((self.repo / 'template/support.txt').exists())
        self.assertEqual(cli(self.repo, 'stage')['digest'], current['digest'])
        cli(self.repo, 'stage', '--promote', self.slug, fail='artifact audit failed')
        self.note.write_bytes(self.note.read_bytes().replace(b'[support](../support.txt)', b'reviewed source'))
        repaired = cli(self.repo, 'stage', '--promote', self.slug)
        approve(self.repo, repaired, 'repaired.zip')
        with zipfile.ZipFile(self.repo / 'repaired.zip') as bundle:
            self.assertNotIn('support.txt', bundle.namelist())
            self.assertIn(b'reviewed source', bundle.read(self.article))

    def test_legacy_plain_markdown_line_endings_and_bounded_preview(self):
        body = '# Field notes\r\n\r\n' + 'Published café.\r\n' * 35
        args = self.modified_archive(source=body.encode('utf-8-sig'))
        report = cli(self.repo, *args, '--show-article')
        self.assertEqual(report['promotion_preview']['check'], 'article review')
        excerpt = report['archived_body_excerpt']
        self.assertTrue(excerpt['truncated'])
        self.assertEqual(len(excerpt['markdown'].splitlines()), 20)
        self.assertTrue(body.startswith(excerpt['markdown']))
        cli(self.repo, *args, '--apply', report['plan_id'])
        self.assertEqual(self.note.read_bytes().split(b'-->\n', 1)[1], body.encode('utf-8'))
        self.assertEqual(cli(self.repo, 'stage')['digest'], self.latest['digest'])

    def test_foreign_origin_and_disguised_configuration_tokens(self):
        other = self.modified_archive(domain='unrelated.example')
        cli(self.repo, *other, fail='different site origins')
        shutil.rmtree(self.repo / 'archived-export')
        (self.repo / 'altered.zip').unlink()
        for raw in (b'# Recovered\n\n{{FULL_NAME}}', b'<!--\ntitle: &#123;&#123;FULL_NAME&#125;&#125;\n-->\n# Page'):
            args = self.modified_archive(source=raw)
            cli(self.repo, *args, fail='template substitutions')
            self.assertFalse(self.note.exists())
            shutil.rmtree(self.repo / 'archived-export')
            (self.repo / 'altered.zip').unlink()


if __name__ == '__main__':
    unittest.main()
