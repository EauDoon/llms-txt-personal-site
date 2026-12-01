"""Find current article links whose same-site supporting file changed between two verified inventories."""
import json
from html.parser import HTMLParser
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

from build_writing_html import md_to_html, parse_front_matter
from check_artifacts import origin
from editorial_diff import ExcerptLimit, MAX_PAGE_BYTES, MAX_READ_BYTES, frozen_lines, wording_hunks
from publication_bundle import MANIFEST, check_names
from publication_rollback import origin as site_root

MAX_ARTICLES = 128
MAX_LINKS_PER_ARTICLE = 256
MAX_LINKS = 2048
MAX_SOURCES = 100


class BodyLinks(HTMLParser):
    def __init__(self, limit):
        super().__init__(convert_charrefs=True)
        self.limit = limit
        self.links = []
        self.omitted = 0

    def handle_starttag(self, tag, attrs):
        key = {'a': 'href', 'img': 'src'}.get(tag)
        if key:
            value = dict(attrs).get(key)
            if value:
                if len(self.links) < self.limit:
                    self.links.append(value)
                else:
                    self.omitted += 1


def public_target(link, site, article):
    """Classify a renderer-emitted URL without consulting the host or filesystem."""
    companion = article[:-3] + '.html'
    try:
        u = urlsplit(urljoin(site + quote(companion), link))
        if u.scheme not in ('http', 'https'):
            return 'external', None
        if origin(u) != origin(urlsplit(site)):
            return 'external', None
        if u.query:
            return 'query', None
        path = unquote(u.path, errors='strict').removeprefix('/')
        if path.endswith('/') or not path:
            path += 'index.html'
        check_names([path])
        if path in (article, companion):
            return 'self', None
        return 'local', path
    except (ValueError, UnicodeError):
        return 'unresolved', None


def scan_article(directory, record, site, remaining_links):
    """Render one verified Markdown source and classify its direct links in the supplied public origin."""
    lines = frozen_lines(directory, record, False)
    _, body = parse_front_matter('\n'.join(lines))
    links = BodyLinks(min(MAX_LINKS_PER_ARTICLE, remaining_links))
    links.feed(md_to_html(body))
    links.close()
    targets = set()
    counts = {'external': 0, 'query': 0, 'self': 0, 'unresolved': 0, 'links_omitted': links.omitted}
    for link in links.links:
        kind, path = public_target(link, site, record['path'])
        if kind == 'local':
            targets.add(path)
        else:
            counts[kind] += 1
    return targets, counts, len(links.links)


def resolved_member(files, path):
    if path in files:
        return path
    index = path + '/index.html'
    return index if index in files else None


def wording(before_dir, before, after_dir, after, name):
    html = name.lower().endswith(('.html', '.htm'))
    if not html and not name.lower().endswith(('.txt', '.md')):
        return {'hunks': [], 'omission': 'Only byte evidence is available for this file type'}
    try:
        old = frozen_lines(before_dir, before, html)
        new = frozen_lines(after_dir, after, html)
    except ExcerptLimit as exc:
        return {'hunks': [], 'omission': str(exc)}
    hunks, clipped = wording_hunks(old, new)
    omission = 'Wording excerpt truncated' if clipped else None
    if not hunks:
        omission = 'No changed lines in this representation'
    return {'hunks': hunks, 'omission': omission}


def report(before_dir, before, after_dir, after, *, source=None, article=None, body_snapshot=None):
    site = site_root(json.loads((after_dir / MANIFEST).read_bytes()).get('site'))
    old_site = site_root(json.loads((before_dir / MANIFEST).read_bytes()).get('site'))
    if site != old_site:
        raise ValueError('citation comparison requires matching site origins')
    if source is not None:
        check_names([source])
    # Rescue can examine the archived article before it exists in the current site.
    body_dir, bodies = body_snapshot or (after_dir, after)
    names = sorted(n for n in bodies if re.fullmatch(r'writing/[^/]+\.md', n))
    if article is not None:
        if article not in names:
            raise ValueError('article must be an exact published writing Markdown path')
        names = [article]
    coverage = {'articles_in_scope': len(names), 'articles_scanned': 0, 'articles_omitted': 0, 'links_omitted': 0,
                'external': 0, 'query': 0, 'self': 0, 'unresolved': 0, 'sources_omitted': 0,
                'limited_articles': []}

    def limited(name, reason):
        if len(coverage['limited_articles']) < 12:
            coverage['limited_articles'].append({'article': name, 'reason': reason})

    cited = {}
    read = seen = 0
    for name in names[:MAX_ARTICLES]:
        size = bodies[name]['bytes']
        if size > MAX_PAGE_BYTES or size + read > MAX_READ_BYTES or seen == MAX_LINKS:
            limited(name, 'page size or aggregate scan budget')
            continue
        read += size
        try:
            targets, counts, used_links = scan_article(body_dir, bodies[name], site, MAX_LINKS - seen)
        except ExcerptLimit as exc:
            limited(name, str(exc))
            continue
        coverage['articles_scanned'] += 1
        for key, count in counts.items():
            coverage[key] += count
        if counts['links_omitted']:
            limited(name, 'rendered link limit')
        seen += used_links
        for path in targets:
            cited.setdefault(path, set()).add(name)
    for name in names[MAX_ARTICLES:MAX_ARTICLES + 12]:
        limited(name, 'article count limit')
    coverage['articles_omitted'] = len(names) - coverage['articles_scanned']
    sources = []
    unchanged = review = 0
    for path in sorted(cited):
        old = resolved_member(before, path)
        new = resolved_member(after, path)
        if source is not None and source not in (path, old, new):
            continue
        old_hash = before[old]['sha256'] if old else None
        new_hash = after[new]['sha256'] if new else None
        if not new:
            state = 'removed' if old else 'unavailable'
        elif not old:
            state = 'added'
        elif old_hash != new_hash or old != new:
            state = 'changed'
        else:
            state = 'unchanged'
        if state == 'unchanged':
            unchanged += 1
            if source is None:
                continue
        else:
            review += 1
        if len(sources) >= MAX_SOURCES:
            coverage['sources_omitted'] += 1
            continue
        row = {'source': path, 'articles': sorted(cited[path]), 'state': state,
               'before_member': old, 'after_member': new, 'before_sha256': old_hash, 'after_sha256': new_hash}
        if source is not None and state != 'unchanged':
            row['wording'] = wording(before_dir, before.get(old), after_dir, after.get(new), new or old or path)
        sources.append(row)
    partial = any(coverage[k] for k in ('articles_omitted', 'links_omitted', 'query', 'unresolved', 'sources_omitted'))
    return {'format': 'site-citation-impact/1', 'baseline_manifest': before[MANIFEST]['sha256'],
            'candidate_manifest': after[MANIFEST]['sha256'], 'article_body_manifest': bodies[MANIFEST]['sha256'],
            'source_focus': source, 'article_focus': article,
            'coverage': coverage, 'complete_local_inventory': not partial, 'sources_needing_review': review,
            'unchanged_sources': unchanged, 'sources': sources}
