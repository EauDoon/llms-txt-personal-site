"""Recover a single published Markdown article as a draft in the current authoring workspace."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

import citation_impact
from build import is_link_like, load_config
from build_inventory import MAX_FILE_BYTES
from publication_bundle import MANIFEST, inspect_bundle
from publication_rollback import origin
from publishing import article_metadata, article_status
from review_build import snapshot


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_article(work, archive, archive_id, name, site):
    extracted = work / 'archived'
    extracted.mkdir()
    info = inspect_bundle(archive, archive_id, extracted, include_site=True)
    if origin(info['site']) != site:
        raise ValueError('archive and current workspace have different site origins')
    if name not in info['files']:
        raise ValueError('selected Markdown article is absent from the archive')
    data = (extracted / name).read_bytes()
    if digest(data) != info['files'][name]:
        raise ValueError('archived article changed during inspection')
    try:
        source = data.decode('utf-8-sig')
    except UnicodeError:
        raise ValueError('selected article requires UTF-8 Markdown') from None
    try:
        meta, body = article_metadata(source)
    except ValueError:
        raise ValueError('selected article has invalid publication metadata') from None
    if meta['status'] != 'published' or not body.strip() or '\x00' in source:
        raise ValueError('selected member must be nonempty published Markdown')
    if any(re.search(r'\{\{[A-Z0-9_]+\}\}', text) for text in (source, *meta.values())):
        raise ValueError('archived template substitutions must be reviewed outside the authoring template')
    draft = article_status(source, 'draft')
    draft_meta, draft_body = article_metadata(draft)
    if draft_meta != dict(meta, status='draft') or draft_body != body:
        raise ValueError('cannot preserve the selected article body and metadata as a draft')
    draft_bytes = draft.encode('utf-8')
    if len(draft_bytes) > MAX_FILE_BYTES:
        raise ValueError('recovered draft exceeds the article byte budget')
    source_ids = {'archive_manifest': archive_id, 'article_sha256': info['files'][name],
                  'body_sha256': digest(body.encode('utf-8')), 'draft_sha256': digest(draft_bytes)}
    shown = ''.join(body[:3000].splitlines(keepends=True)[:20])
    records = {p: {'path': p, 'bytes': (extracted / p).stat().st_size, 'sha256': checksum}
               for p, checksum in info['files'].items()}
    return draft_bytes, source_ids, {'markdown': shown, 'truncated': len(shown) < len(body)}, records


def destination(repo, slug, draft):
    template = repo / 'template'
    writing = template / 'writing'
    if is_link_like(template) or not template.is_dir():
        raise ValueError('recovery requires a real template directory')
    if os.path.lexists(writing) and (is_link_like(writing) or not writing.is_dir()):
        raise ValueError('recovery requires a real writing directory')
    target = writing / (slug + '.md')
    if writing.exists():
        for entry in writing.iterdir():
            if entry.name.casefold() not in (slug + '.md', slug + '.html'):
                continue
            if (entry.name != target.name or is_link_like(entry) or not entry.is_file()
                    or entry.stat().st_size != len(draft)):
                raise ValueError('a source or HTML companion already occupies this destination')
            with entry.open('rb') as stream:
                if stream.read(len(draft) + 1) != draft:
                    raise ValueError('a source or HTML companion already occupies this destination')
    return target


def projection_error(exc):
    message = str(exc)
    for prefix, label in (('selected articles need editorial work', 'article review'),
                          ('candidate artifact audit failed', 'artifact audit'),
                          ('candidate quality gate failed', 'quality gate')):
        if message.startswith(prefix):
            return label
    return 'candidate build'


def rescue(repo, row, objects, files, args, build_selection):
    slug = args.slug
    if (not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug) or len(slug) > 80
            or re.fullmatch(r'con|prn|aux|nul|com[1-9]|lpt[1-9]', slug)):
        raise ValueError('supply a flat, portable lowercase article slug')
    if args.digest != row['digest']:
        raise ValueError('current revision manifest differs from the supplied digest')
    name = 'writing/' + slug + '.md'
    recipe = json.loads(row['recipe'])
    if recipe.get(slug) == 'published':
        raise ValueError('current selection already promotes this slug')
    occupied = {name.casefold(), name[:-3].casefold() + '.html'}
    if any(path.casefold() in occupied for path in files):
        raise ValueError('selected path or companion is already in the current publication')
    cfg = load_config()
    site = origin(json.loads((objects / row['digest'] / MANIFEST).read_bytes()).get('site'))
    if origin('https://' + cfg['DOMAIN'] + '/') != site:
        raise ValueError('current configuration differs from the frozen site origin')
    with tempfile.TemporaryDirectory(dir=objects.parent, prefix='article-rescue-') as tmp:
        work = Path(tmp)
        draft, source, excerpt, archived_files = read_article(work, args.archive, args.archive_id, name, site)
        target = destination(repo, slug, draft)
        base = work / 'base'
        base.mkdir()
        try:
            _, rebuilt, warnings = build_selection(repo, recipe, base, cfg)
        except ValueError:
            raise ValueError('current authoring inputs cannot reproduce the staged revision; review and stage again') from None
        if rebuilt != row['digest'] or warnings != json.loads(row['warnings']):
            raise ValueError('current authoring inputs changed; review and stage again')
        promoted = work / 'promoted'
        promoted.mkdir()
        try:
            output, candidate, warnings = build_selection(repo, dict(recipe, **{slug: 'published'}), promoted, cfg,
                                                         recovered=(name, draft))
        except ValueError as exc:
            impact = {'status': 'review required', 'check': projection_error(exc)}
        else:
            predicted = snapshot(output)
            impact = {'status': 'checked', 'manifest': candidate, 'warning_count': len(warnings),
                      'added': sorted(predicted.keys() - files.keys()), 'removed': sorted(files.keys() - predicted.keys()),
                      'changed': sorted(p for p in predicted.keys() & files.keys() if predicted[p] != files[p])}
        archived_dir = work / 'archived'
        # Compare the archived article's links with current frozen support, including
        # when its promotion is held and no complete projected site is available.
        citations = citation_impact.report(archived_dir, archived_files, objects / row['digest'], files,
                                           article=name, body_snapshot=(archived_dir, archived_files))
        plan = {'format': 'site-article-rescue/1', 'site': site, 'revision': row['id'], 'current_manifest': row['digest'],
                'article': name, 'source': source, 'promotion_preview': impact, 'citation_impact': citations}
        plan_id = digest(json.dumps(plan, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii'))
        status = 'planned'
        if args.apply is not None:
            if args.apply != plan_id:
                raise ValueError('recovery plan differs; inspect a fresh plan before applying')
            target = destination(repo, slug, draft)
            if target.exists():
                status = 'identical draft present'
            else:
                staged = work / 'draft.md'
                staged.write_bytes(draft)
                target.parent.mkdir(exist_ok=True)
                os.link(staged, target)
                status = 'draft created'
        result = dict(plan, plan_id=plan_id, status=status)
        if args.show_article:
            result['archived_body_excerpt'] = excerpt
        return result
