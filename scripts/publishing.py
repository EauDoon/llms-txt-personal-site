"""Explicit editorial metadata and public-artifact selection."""
import re
import os
import unicodedata
from pathlib import Path, PurePosixPath

from build_writing_html import parse_front_matter
from build_sitemap import validate_last_updated

FIELDS = {'title', 'desc', 'about', 'published', 'updated', 'status'}


def article_topics(meta):
    topics = [' '.join(value.split()) for value in meta.get('about', '').split(',') if value.strip()]
    if len(topics) > 12 or any(len(topic) > 80 for topic in topics):
        raise ValueError('article about metadata allows at most 12 topics of 80 characters each')
    return list(dict.fromkeys(topics))


def article_metadata(source):
    source = re.sub(r'^[\s\ufeff]+', '', source)
    leading = re.match(r'\s*<!--(.*?)-->', source, re.DOTALL)
    if source.lstrip().startswith('<!--') and leading is None:
        raise ValueError('article metadata comment is not closed')
    seen = set()
    if leading:
        for line in leading[1].splitlines():
            line = line.strip()
            if not line:
                continue
            if ':' not in line:
                if re.search(r'\bstatus\b', line, re.IGNORECASE):
                    raise ValueError('article status must use status: draft or status: published')
                continue
            key = line.split(':', 1)[0].strip().lower()
            if key not in FIELDS or key in seen:
                raise ValueError('unknown or duplicate article metadata field: ' + key)
            seen.add(key)
    meta, body = parse_front_matter(source)
    status = meta.get('status', 'published')
    if status not in {'draft', 'published'}:
        raise ValueError('article status must be exactly draft or published')
    article_topics(meta)
    return dict(meta, status=status), body


def article_status(source, status):
    """Set the source status without reserializing its Markdown body."""
    leading = re.match(r'\s*<!--(.*?)-->', source, re.DOTALL)
    if leading:
        meta = leading[1]
        status_field = re.compile(r'(?im)^[^\S\n]*status[^\S\n]*:[^\n]*$')
        if status_field.search(meta):
            meta = status_field.sub('status: ' + status, meta, count=1)
        else:
            meta = '\nstatus: ' + status + '\n' + meta
        source = source[:leading.start(1)] + meta + source[leading.end(1):]
    else:
        source = '<!--\nstatus: ' + status + '\n-->\n' + source
    return source


def validate_article_dates(meta, fallback):
    if meta.get('updated'):
        updated = validate_last_updated(meta['updated'], 'article updated date')
    else:
        updated = validate_last_updated(fallback)
    published = meta.get('published')
    if published:
        validate_last_updated(published, 'article published date')
        if published > updated:
            raise ValueError('article published date cannot follow updated date')
    return updated


def publication_exclusions(sources, fill, cfg):
    """Select drafts before any source bytes are copied into the public stage.

    The caller has already checked source types, links, count and byte budgets.
    A draft also suppresses a same-stem hand-written HTML companion.
    """
    excluded = set()
    for source, _, relative in sources:
        path = PurePosixPath(relative.replace('\\', '/'))
        if not path.parts or path.parts[0].casefold() != 'writing' or path.suffix.casefold() != '.md':
            continue
        try:
            with open(source, encoding='utf-8') as stream:
                text = stream.read()
        except UnicodeDecodeError as exc:
            raise ValueError('template file is not UTF-8 text: %s' % path) from exc
        raw, _ = article_metadata(text)
        if raw['status'] == 'draft':
            excluded.update((str(path).casefold(), str(path.with_suffix('.html')).casefold()))
        else:
            meta, _ = article_metadata(fill(text, cfg))
            try:
                validate_article_dates(meta, cfg['LAST_UPDATED'])
            except ValueError as exc:
                # Name the article: the config date is not the one at fault.
                raise ValueError('%s: %s' % (path, exc)) from exc
    return excluded


def review_articles(template, cfg, *, body_groups=None, include_topics=False):
    """Read bounded article sources and report editorial work without mutation."""
    from build import fill, is_link_like
    from build_inventory import MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES
    from build_writing_html import article_title, markdown_display
    template = Path(template)
    writing = template / 'writing'
    if not template.is_dir():
        raise ValueError('template directory is missing')
    for path in (template, writing):
        if path.exists() and (is_link_like(path) or not path.is_dir()):
            raise ValueError('editorial review requires real directories')
    records, total = [], 0
    def title_key(value):
        return unicodedata.normalize('NFC', ' '.join(value.split())).casefold()
    for directory, dirs, files in os.walk(writing):
        for name in dirs + files:
            if is_link_like(Path(directory) / name):
                raise ValueError('editorial review refuses link-like sources')
        for name in sorted(files):
            path = Path(directory) / name
            if path.suffix.lower() != '.md':
                continue
            total += path.stat().st_size
            if len(records) >= MAX_FILES or path.stat().st_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                raise ValueError('editorial review exceeds the source budget')
            record = {'path': path.relative_to(template).as_posix(), 'status': 'invalid', 'title': path.stem,
                      'errors': [], 'warnings': []}
            try:
                source = path.read_text(encoding='utf-8')
                raw, _ = article_metadata(source)
                meta, body = article_metadata(fill(source, cfg))
                text, heading = markdown_display(body, exclude_headings=True)
                record.update(status=raw['status'], title=article_title(meta, body, path.stem, heading=heading),
                              published=meta.get('published'), updated=meta.get('updated'))
                if include_topics:
                    record['topics'] = [t.strip() for t in meta.get('about', '').split(',') if t.strip()]
                if path.parent != writing:
                    # The builder renders only writing/<name>.md and refuses a
                    # published nested article; a nested draft is never built.
                    if raw['status'] == 'published':
                        record['errors'].append('nested article directories are not built; '
                                                'move it directly under writing/')
                    else:
                        record['warnings'].append('nested drafts are never built; move it '
                                                  'directly under writing/ before publishing')
                if path.suffix != '.md':
                    # The builder refuses a published notes.MD, which every
                    # generator except the sitemap would skip.
                    rename = 'rename it to %s; the build reads only the lowercase .md suffix' % (path.stem + '.md')
                    if raw['status'] == 'published':
                        record['errors'].append(rename)
                    else:
                        record['warnings'].append(rename + ' before publishing')
                validate_article_dates(meta, cfg['LAST_UPDATED'])
                for key in ('title', 'desc', 'about'):
                    if not meta.get(key):
                        record['warnings'].append('add ' + key + ' metadata')
                if not meta.get('updated'):
                    record['warnings'].append('review date uses site LAST_UPDATED; add updated for an article-specific date')
                if meta.get('title') and heading and title_key(meta['title']) != title_key(heading):
                    record['warnings'].append('article heading differs from title metadata; review reader-facing identity')
                if body_groups is not None and text.strip():
                    body_groups.setdefault(title_key(text), []).append(record['path'])
                if not text.strip():
                    record['warnings'].append('add article body before publication')
            except (OSError, UnicodeError, ValueError) as exc:
                record['errors'].append(str(exc))
            records.append(record)
    records.sort(key=lambda record: record['path'])
    titles = {}
    for record in records:
        if not record['errors']:
            titles.setdefault(title_key(record['title']), []).append(record)
    for duplicates in titles.values():
        if len(duplicates) > 1:
            for record in duplicates:
                others = ', '.join(other['path'] for other in duplicates[:6] if other is not record)
                if len(duplicates) > 6:
                    others += ' (and more; %d articles share this title)' % len(duplicates)
                record['warnings'].append('duplicate title also used by: ' + others)
    return {'version': 1, 'scope': 'Local editorial structure, not fact verification or publication approval.',
            'articles': records, 'drafts': sum(r['status'] == 'draft' for r in records),
            'published': sum(r['status'] == 'published' for r in records),
            'errors': sum(len(r['errors']) for r in records),
            'publication_warnings': sum(len(r['warnings']) for r in records if r['status'] == 'published')}
