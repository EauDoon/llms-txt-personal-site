"""Create and review local articles; never publish or deploy them."""
import argparse
import html
from collections import deque
from datetime import date, timedelta
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit
import re
import sys
import unicodedata
import uuid
from pathlib import Path

from build import fill, is_link_like, load_config
from check_artifacts import origin
from build_llms_index import _safe_label
from publishing import FIELDS, article_metadata, review_articles
from build_writing_html import md_to_html, parse_front_matter
from build_sitemap import validate_last_updated
from console_output import configure, dump_json
from version import __version__

ROOT = Path(__file__).resolve().parents[1]


def one_line(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or len(value.splitlines()) != 1 or any(ord(c) < 32 for c in value):
        raise ValueError('%s must be a nonempty single line of at most %d characters' % (label, limit))
    return value.strip()


def create_article(repo, slug, title, description='', topics=(), body_path=None, published=None, updated=None):
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug) or len(slug) > 80:
        raise ValueError('slug must contain at most 80 lowercase letters, digits and single hyphens')
    if re.fullmatch(r'(con|prn|aux|nul|com[1-9]|lpt[1-9])', slug):
        raise ValueError('slug is reserved by Windows')
    title = one_line(title, 'title', 200)
    if description:
        description = one_line(description, 'description', 500)
    if len(topics) > 12:
        raise ValueError('at most 12 topics are allowed')
    topics = [one_line(topic, 'topic', 80) for topic in topics]
    if any(',' in topic for topic in topics):
        raise ValueError('a topic cannot contain a comma')
    template = Path(repo) / 'template'
    writing = template / 'writing'
    for directory in (Path(repo), template, writing):
        if directory.exists() or directory.is_symlink():
            if is_link_like(directory) or not directory.is_dir():
                raise ValueError('article directory must be a real directory')
    if not template.is_dir():
        raise ValueError('template directory is missing')
    # Escape comment syntax and template delimiters before inserting metadata.
    def metadata(value):
        return html.escape(value, quote=False).replace('{', '&#123;').replace('}', '&#125;')
    lines = ['<!--', 'status: draft', 'title: ' + metadata(title)]
    for key, value in (('published', published), ('updated', updated)):
        if value is not None:
            lines.append(key + ': ' + validate_last_updated(value, '--' + key))
    if published and updated and published > updated:
        raise ValueError('article published date cannot follow updated date')
    if description:
        lines.append('desc: ' + metadata(description))
    if topics:
        lines.append('about: ' + metadata(', '.join(dict.fromkeys(topics))))
    heading = _safe_label(title).replace('{', '&#123;').replace('}', '&#125;')
    body = '# ' + heading + '\n\n'
    if body_path is not None:
        from build_inventory import MAX_FILE_BYTES
        source = Path(body_path)
        if is_link_like(source) or not source.is_file() or source.stat().st_size > MAX_FILE_BYTES:
            raise ValueError('body source must be a bounded real file')
        body = source.read_text(encoding='utf-8-sig')
        if not body.strip() or '\x00' in body:
            raise ValueError('body source must contain nonempty UTF-8 Markdown')
        imported_metadata, _ = parse_front_matter(body)
        if FIELDS.intersection(imported_metadata):
            raise ValueError('body source must not start with metadata; supply metadata through options')
    lines += ['-->', body]
    writing.mkdir(exist_ok=True)
    reserved = {slug + '.md', slug + '.html'}
    if any(path.name.casefold() in reserved for path in writing.iterdir()):
        raise FileExistsError('article source or HTML companion already exists')
    target = writing / (slug + '.md')
    with target.open('x', encoding='utf-8', newline='') as stream:
        stream.write('\n'.join(lines))
    return target


def maintenance(template, cfg, as_of, days, ahead=None, *, topics=()):
    """Keep explicit article review dates separate from the site fallback."""
    today = date.fromisoformat(validate_last_updated(as_of, '--as-of'))
    if days < 1:
        raise ValueError('--days must be positive')
    if ahead is not None and not 1 <= ahead <= (date.max - today).days:
        raise ValueError('--ahead must be positive and within the supported calendar')
    groups = {}
    def topic_key(topic):
        return unicodedata.normalize('NFC', ' '.join(topic.split())).casefold()

    selected = {topic_key(topic) for topic in topics}
    if '' in selected:
        raise ValueError('--topic needs a nonempty topic')
    articles = review_articles(template, cfg, body_groups=groups, include_topics=bool(selected))['articles']
    included = set()
    due, undated, future, upcoming = [], [], [], []
    for article in articles:
        path = article['path']
        if article['errors']:
            raise ValueError(path + ': ' + ', '.join(article['errors']))
        if selected and not any(topic_key(t) in selected for t in article['topics']):
            continue
        included.add(path)
        if article['status'] != 'published':
            continue
        updated = article['updated']
        if not updated:
            undated.append(path)
            continue
        age = (today - date.fromisoformat(updated)).days
        if age < 0:
            future.append(path)
        elif age >= days:
            due.append({'path': path, 'updated': updated, 'age_days': age})
        elif ahead is not None and days - age <= ahead:
            upcoming.append({'path': path, 'due_on': (today + timedelta(days=days - age)).isoformat()})
    matches = sorted(sorted(paths) for group in groups.values()
                     if len(paths := included.intersection(group)) > 1)
    report = {'version': 1, 'as_of': as_of, 'days': days,
              'due': sorted(due, key=lambda row: (row['updated'], row['path'])),
              'undated': undated, 'future': future, 'matching_bodies': matches}
    if selected:
        report.update(topics=sorted(selected), matched_articles=len(included))
    if ahead is not None:
        report.update(ahead=ahead, upcoming=sorted(upcoming, key=lambda row: (row['due_on'], row['path'])))
    return report


def calendar_bytes(report, domain):
    """Export explicit review dates as all-day, local iCalendar events."""
    dates = [(date.fromisoformat(row['updated']) + timedelta(days=report['days']), row['path'])
             for row in report['due']]
    dates.extend((date.fromisoformat(row['due_on']), row['path']) for row in report.get('upcoming', []))
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//llms.txt personal site//Article reviews//EN']
    stamp = report['as_of'].replace('-', '') + 'T000000Z'
    for due, path in sorted(dates):
        uid = uuid.uuid5(uuid.NAMESPACE_URL, 'https://' + domain + '/' + quote(path) + '#review-' + due.isoformat())
        label = path.replace('\\', '\\\\').replace(',', '\\,').replace(';', '\\;')
        label = label.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\\n')
        lines.extend(['BEGIN:VEVENT', 'UID:' + str(uid), 'DTSTAMP:' + stamp,
                      'DTSTART;VALUE=DATE:' + due.isoformat().replace('-', ''),
                      'SUMMARY:Review ' + label, 'TRANSP:TRANSPARENT', 'END:VEVENT'])
    lines.append('END:VCALENDAR')
    # RFC 5545 counts octets, including the space on a continuation line.
    output = bytearray()
    for line in lines:
        width = 0
        for char in line:
            encoded = char.encode('utf-8')
            if width + len(encoded) > 75:
                output.extend(b'\r\n ')
                width = 1
            output.extend(encoded)
            width += len(encoded)
        output.extend(b'\r\n')
    return bytes(output)


def show_maintenance(report):
    if 'topics' in report:
        print('Topics: %s (%d matching articles)' % (', '.join(report['topics']), report['matched_articles']))
    print('As of %s, due after %d days' % (report['as_of'], report['days']))
    for row in report['due']:
        print('Due  %s  %s (%d days)' % (row['path'], row['updated'], row['age_days']))
    for field, label in (('undated', 'No article date'), ('future', 'Future date')):
        for path in report[field]:
            print(label + '  ' + path)
    for paths in report['matching_bodies']:
        print('Matching text  ' + ', '.join(paths))
    for row in report.get('upcoming', []):
        print('Coming due  %s  %s' % (row['due_on'], row['path']))
    if not any(report.get(k) for k in ('due', 'undated', 'future', 'matching_bodies', 'upcoming')):
        print('No findings.')


class BodyAnchors(HTMLParser):
    """Read authored links after Markdown processing, without generated navigation."""

    def __init__(self):
        super().__init__()
        self.hrefs = set()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get('href')
        if tag == 'a' and href:
            self.hrefs.add(href)


def entry_links(graph, unreachable):
    """One link into each source component reaches all disconnected articles."""
    # Work only on the unreachable subgraph. Finish times and the reverse
    # traversal identify cycles without recursion on long reading chains.
    reverse = {name: [] for name in unreachable}
    for source in unreachable:
        for dest in graph[source]:
            if dest in reverse:
                reverse[dest].append(source)
    finished = []
    seen = set()
    for root in unreachable:
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(graph[root]))]
        while stack:
            source, edges = stack[-1]
            target = next(edges, None)
            if target is None:
                finished.append(source)
                stack.pop()
            elif target in reverse and target not in seen:
                seen.add(target)
                stack.append((target, iter(graph[target])))

    component = {}
    groups = []
    for root in reversed(finished):
        if root in component:
            continue
        group = []
        pending = [root]
        component[root] = root
        while pending:
            node = pending.pop()
            group.append(node)
            for previous in reverse[node]:
                if previous not in component:
                    component[previous] = root
                    pending.append(previous)
        # A component with an incoming link from elsewhere needs no new entry.
        if not any(component[parent] != root for node in group for parent in reverse[node]):
            groups.append(sorted(group))
    return [{'target': group[0], 'choices': group} for group in sorted(groups)]


def article_links(template, cfg, start=None, withdraw=(), *, to=None, critical=False, critical_pairs=False,
                  audit=False, connect=False):
    if audit and (start is not None or withdraw or to is not None or critical or critical_pairs or connect):
        raise ValueError('use --audit alone')
    if connect and (start is None or withdraw or to is not None or critical or critical_pairs):
        raise ValueError('use --connect with --from only')
    if to is not None and (start is not None or critical or critical_pairs):
        raise ValueError('use --to alone or with --withdraw')
    if critical_pairs and (start is None or withdraw or critical):
        raise ValueError('use --critical-pairs with --from only')
    if critical and (start is None or withdraw):
        raise ValueError('use --critical with --from and no withdrawal')
    articles = {}
    drafts = set()
    unavailable = []
    for row in review_articles(template, cfg)['articles']:
        if row['errors']:
            raise ValueError(row['path'] + ': ' + ', '.join(row['errors']))
        if row['status'] == 'published':
            articles[Path(row['path']).stem] = row['path']
        elif row['status'] == 'draft':
            drafts.add('/' + str(Path(row['path']).with_suffix('')).replace('\\', '/'))
    chosen = [slug for slug in (start, to) if slug is not None] + list(withdraw or ())
    if (not chosen and not audit) or len(set(chosen)) != len(chosen) or any(name not in articles for name in chosen):
        raise ValueError('choose each published article slug once')

    base = 'https://' + cfg['DOMAIN'] + '/'
    site_origin = origin(urlsplit(base))
    targets = {'/' + path[:-3] + ext: slug for slug, path in articles.items() for ext in ('.md', '.html')}
    graph = {}
    for slug, path in articles.items():
        page = base + quote(path[:-3] + '.html')
        source = (template / path).read_text(encoding='utf-8')
        _, body = article_metadata(fill(source, cfg, markdown=True))
        links = BodyAnchors()
        links.feed(md_to_html(body))
        links.close()
        graph[slug] = {}
        for href in sorted(links.hrefs):
            parsed = urlsplit(urljoin(page, href))
            if parsed.scheme not in ('https', 'http') or origin(parsed) != site_origin:
                continue
            destination = unquote(parsed.path)
            target = targets.get(destination)
            if audit and not target and re.fullmatch(r'/writing/[^/]+\.(?:html|md)', destination):
                # Standalone HTML in the template is already a real destination.
                if destination.endswith('.html') and (template / destination[1:]).is_file():
                    continue
                reason = 'draft' if destination.rsplit('.', 1)[0] in drafts else 'missing'
                unavailable.append({'source': slug, 'href': href, 'reason': reason})
            if target and target != slug:
                graph[slug].setdefault(target, []).append(href)

    if audit:
        return {'version': 1, 'unavailable': unavailable}

    def routes(excluded, edges=graph, root=start):
        paths = {root: [root]}
        queue = deque([root])
        while queue:
            source = queue.popleft()
            for target in sorted(edges[source]):
                if target not in paths and target not in excluded:
                    paths[target] = paths[source] + [target]
                    queue.append(target)
        return paths

    if to is not None:
        reverse = {slug: [] for slug in articles}
        for source, targets in graph.items():
            for target in targets:
                reverse[target].append(source)
        def incoming(excluded):
            return {slug: path[::-1] for slug, path in routes(excluded, reverse, to).items()}

        if not withdraw:
            paths = incoming(set())
            return {'version': 1, 'to': to, 'paths': paths, 'unreachable': sorted(set(articles) - paths.keys())}

    if not withdraw:
        if connect:
            reachable = {start}
            pending = [start]
            while pending:
                for target in graph[pending.pop()]:
                    if target not in reachable:
                        reachable.add(target)
                        pending.append(target)
            links = entry_links(graph, set(articles) - reachable)
            return {'version': 1, 'from': start, 'minimum': len(links), 'links': links}
        paths = routes(set())
        if critical_pairs:
            # One member of each pair must interrupt an original shortest path.
            # The other interrupts an alternative remaining after that removal.
            candidates = {slug for path in paths.values() for slug in path[1:-1]}
            losses = []
            for first in sorted(candidates):
                alternate = routes({first})
                seconds = {slug for path in alternate.values() for slug in path[1:-1]}
                for second in sorted(seconds):
                    if second in candidates and second < first:
                        continue
                    lost = alternate.keys() - routes({first, second}).keys() - {second}
                    if lost:
                        # Exclude losses already caused by the second withdrawal alone.
                        joint = lost & routes({second}).keys()
                        if joint:
                            losses.append({'withdraw': sorted([first, second]), 'stranded': sorted(joint)})
            losses.sort(key=lambda row: (-len(row['stranded']), row['withdraw']))
            return {'version': 1, 'start': start, 'critical_pairs': losses}
        if critical:
            # A lost route must pass through the omitted article on its original path.
            candidates = {slug for path in paths.values() for slug in path[1:-1]}
            losses = []
            for slug in candidates:
                lost = paths.keys() - routes({slug}).keys() - {slug}
                if lost:
                    losses.append({'withdraw': slug, 'stranded': sorted(lost)})
            losses.sort(key=lambda row: (-len(row['stranded']), row['withdraw']))
            return {'version': 1, 'start': start, 'critical': losses}
        return {'version': 1, 'paths': paths, 'unreachable': sorted(set(articles) - paths.keys())}

    retired = set(withdraw)
    repairs = [{'source': source, 'target': target, 'hrefs': graph[source][target]}
               for source in sorted(set(articles) - retired)
               for target in sorted(graph[source].keys() & retired)]
    report = {'version': 1, 'withdraw': sorted(retired), 'repairs': repairs}
    if start is not None or to is not None:
        trace = routes if to is None else incoming
        before, after = trace(set()), trace(retired)
        report['start' if to is None else 'to'] = start if to is None else to
        report.update(stranded=[], detours=[])
        for slug in sorted(before.keys() - retired):
            if slug not in after:
                report['stranded'].append(before[slug])
            elif len(after[slug]) > len(before[slug]):
                report['detours'].append({'before': before[slug], 'after': after[slug]})
    return report


def show_links(report):
    if 'unavailable' in report:
        if not report['unavailable']:
            print('No unavailable article links.')
        for row in report['unavailable']:
            print('%s -> %s (%s)' % (row['source'], row['href'], row['reason']))
    elif 'minimum' in report:
        print('Minimum new links from %s: %d' % (report['from'], report['minimum']))
        for row in report['links']:
            print('Link to ' + row['target'] + '.html' +
                  (' or another article in ' + ', '.join(row['choices']) if len(row['choices']) > 1 else ''))
    elif 'critical_pairs' in report:
        if not report['critical_pairs']:
            print('No pair strands an article reachable after either withdrawal alone.')
        for row in report['critical_pairs']:
            print('Removing %s together strands %s' % (' and '.join(row['withdraw']), ', '.join(row['stranded'])))
    elif 'critical' in report:
        if not report['critical']:
            print('No single withdrawal strands another reachable article.')
        for row in report['critical']:
            print('Removing %s strands %s' % (row['withdraw'], ', '.join(row['stranded'])))
    elif 'paths' in report:
        for path in report['paths'].values():
            print(' -> '.join(path))
        for slug in report['unreachable']:
            if 'to' in report:
                print('No body-link path from ' + slug + ' to ' + report['to'])
            else:
                print('No body-link path to ' + slug)
    else:
        print('%d article pairs need repair' % len(report['repairs']))
        for row in report['repairs']:
            print(row['source'] + ' -> ' + row['target'] + ' via ' + ', '.join(row['hrefs']))
        for path in report.get('stranded', []):
            print('Lost route  ' + ' -> '.join(path))
        for pair in report.get('detours', []):
            print('Detour  ' + ' -> '.join(pair['before']) + '  becomes  ' + ' -> '.join(pair['after']))


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    commands = parser.add_subparsers(dest='command', required=True)
    new = commands.add_parser('new', help='create an unpublished article without overwriting')
    new.add_argument('slug')
    new.add_argument('--title', required=True)
    new.add_argument('--description', default='')
    new.add_argument('--topic', action='append', default=[])
    new.add_argument('--body-file', type=Path, help='import UTF-8 Markdown body into the new draft')
    new.add_argument('--published', help='declared publication date, YYYY-MM-DD; article remains a draft')
    new.add_argument('--updated', help='declared article review date, YYYY-MM-DD')
    review = commands.add_parser('review', help='report local editorial status without building')
    review.add_argument('--json', action='store_true', help='emit a machine-readable report')
    review.add_argument('--strict', action='store_true', help='also fail on published-article warnings')
    queue = commands.add_parser('maintenance', help='find stale articles and matching body text')
    queue.add_argument('--as-of', required=True, help='reference date (YYYY-MM-DD)')
    queue.add_argument('--days', type=int, required=True, help='minimum age in days, inclusive')
    queue.add_argument('--ahead', type=int, help='also list reviews coming due in the next N days')
    queue.add_argument('--topic', action='append', default=[], help='exact topic, repeat for a union')
    output = queue.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true')
    output.add_argument('--calendar', action='store_true', help='write dated review events as UTF-8 iCalendar')
    links = commands.add_parser('links', help='trace published article links or plan withdrawals')
    links.add_argument('--from', dest='start', metavar='SLUG', help='trace paths or measure withdrawal impact from here')
    links.add_argument('--withdraw', action='append', metavar='SLUG', help='show links to repair, repeat for a set')
    links.add_argument('--to', metavar='SLUG', help='find reading paths into one article from every other article')
    links.add_argument('--critical', action='store_true', help='rank single withdrawals that break routes from --from')
    links.add_argument('--critical-pairs', action='store_true', help='find pairs that jointly break a route from --from')
    links.add_argument('--audit', action='store_true', help='list same-site links to drafts or missing articles')
    links.add_argument('--connect', action='store_true', help='plan the fewest new links from --from')
    links.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.command == 'links':
            if args.start is None and not args.withdraw and args.to is None and not args.audit and not args.connect:
                parser.error('choose --from, --withdraw or --to, or run --audit')
            report = article_links(ROOT / 'template', load_config(), args.start, args.withdraw,
                                   to=args.to, critical=args.critical, critical_pairs=args.critical_pairs,
                                   audit=args.audit, connect=args.connect)
            if args.json:
                dump_json(report)
            else:
                show_links(report)
            return 0
        if args.command == 'maintenance':
            cfg = load_config()
            report = maintenance(ROOT / 'template', cfg, args.as_of, args.days, args.ahead, topics=args.topic)
            if args.calendar:
                for key, reason in [('undated', 'no review date'), ('future', 'future review date')]:
                    for path in report[key]:
                        print('Not scheduled (%s): %s' % (reason, path), file=sys.stderr)
                sys.stdout.buffer.write(calendar_bytes(report, cfg['DOMAIN']))
            elif args.json:
                dump_json(report)
            else:
                show_maintenance(report)
            return 0
        if args.command == 'review':
            report = review_articles(ROOT / 'template', load_config())
            if args.json:
                dump_json(report)
            else:
                print('%d published articles, %d drafts' % (report['published'], report['drafts']))
                for row in report['articles']:
                    print('%s [%s]' % (row['path'], row['status']))
                    for issue in row['errors'] + row['warnings']:
                        print('  - ' + issue)
            return int(bool(report['errors'] or (args.strict and report['publication_warnings'])))
        path = create_article(ROOT, args.slug, args.title, args.description, args.topic, args.body_file,
                              args.published, args.updated)
    except (OSError, UnicodeError, ValueError) as exc:
        parser.exit(1, 'Article command failed: %s\n' % exc)
    print('Created draft: ' + str(path.relative_to(ROOT)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
