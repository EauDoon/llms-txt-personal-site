"""Bounded wording comparisons of two inventoried public-site snapshots."""
import difflib
import hashlib
import json
import os
import re
import stat
from html.parser import HTMLParser
from pathlib import Path

from build_inventory import MAX_FILES
from publication_bundle import check_location, check_names

MAX_PATHS = 40
MAX_PAGE_BYTES = 256 * 1024
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_LINES = 1000
MAX_LINE_CHARS = 2000
MAX_HUNK_LINES = 16
MAX_HUNKS = 6
MAX_ENTRY_BYTES = 20 * 1024
MAX_REPORT_BYTES = 160 * 1024

_BLOCK = set("address article aside blockquote br dd div dl dt figcaption figure footer form "
             "h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section table td th tr ul".split())
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN = set("head script style template noscript iframe object canvas".split())


class ExcerptLimit(ValueError):
    """The inventory row remains available when a text excerpt exceeds a bound."""


class _Text(HTMLParser):
    """Read static body wording by block. Never load scripts, CSS or URLs."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = []
        self.lines = []

    def boundary(self):
        if self.parts:
            line = " ".join("".join(self.parts).split())
            if line:
                self.lines.append(line)
            self.parts.clear()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        hidden = (bool(self.stack and self.stack[-1][1]) or tag in _HIDDEN
                  or 'hidden' in attributes or (attributes.get('aria-hidden') or '').strip().lower() == 'true'
                  or re.search(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!important\s*)?(?:;|$)',
                               attributes.get('style') or '', re.I) is not None)
        if not hidden and tag in _BLOCK:
            self.boundary()
        if tag not in _VOID:
            if len(self.stack) >= 96:
                raise ExcerptLimit('HTML nesting exceeds the excerpt limit')
            self.stack.append((tag, hidden))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                if not self.stack[i][1] and tag in _BLOCK:
                    self.boundary()
                del self.stack[i:]
                break

    def handle_data(self, data):
        if not self.stack or not self.stack[-1][1]:
            self.parts.append(data)


def frozen_lines(root, record, html):
    if record is None:
        return []
    if record['bytes'] > MAX_PAGE_BYTES:
        raise ExcerptLimit('Page exceeds the excerpt byte limit')
    target = check_location(Path(root) / record['path'])
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(target, flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != record['bytes']:
            raise ValueError('snapshot file changed: ' + record['path'])
        data = stream.read(record['bytes'] + 1)
    if len(data) != record['bytes'] or hashlib.sha256(data).hexdigest() != record['sha256']:
        raise ValueError('snapshot file changed: ' + record['path'])
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ExcerptLimit('Non-UTF-8 bytes have inventory evidence only') from None
    if '\x00' in text:
        raise ExcerptLimit('Binary content has inventory evidence only')
    if html:
        parser = _Text()
        parser.feed(text)
        parser.close()
        parser.boundary()
        lines = parser.lines
    else:
        lines = text.splitlines()
    if len(lines) > MAX_LINES or any(len(line) > MAX_LINE_CHARS for line in lines):
        raise ExcerptLimit('Page exceeds the excerpt line count or line length limit')
    return lines


def _kind(name, before, after, *, focused=False):
    if name.endswith('.md'):
        return 'markdown', None
    if name.endswith(('.html', '.htm')):
        twin = name.rsplit('.', 1)[0] + '.md'
        # In the overview, prefer a changed Markdown twin when it exists on
        # each side that supplies HTML. A template-only edit still needs a
        # rendered comparison, and explicit focus always honors the HTML path.
        if (not focused and before.get(twin) != after.get(twin)
                and all(name not in side or twin in side for side in (before, after))):
            return 'inventory', 'Changed Markdown companion: ' + twin + '; focus this HTML path for its rendered wording'
        return 'html-text', None
    return 'inventory', 'File type has inventory evidence only'


def _encoded_size(value):
    # Include indentation, enclosing arrays and the ASCII fallback used on
    # legacy consoles. This deliberately overestimates a standalone report.
    return len(json.dumps({"report": {"entries": [value]}}, ensure_ascii=True, indent=2).encode('ascii'))


def _word_edits(group, before, after):
    """Highlight short paired word replacements; the line hunk is authoritative."""
    edits = []
    for tag, i, j, k, end in group:
        if tag != 'replace' or j - i != 1 or end - k != 1:
            continue
        old, new = before[i].split(), after[k].split()
        if max(len(old), len(new)) > 160:
            continue
        for word_tag, a, b, c, d in difflib.SequenceMatcher(None, old, new).get_opcodes():
            if word_tag != 'equal':
                edits.append({'before_line': i + 1, 'after_line': k + 1,
                              'before': ' '.join(old[a:b]), 'after': ' '.join(new[c:d])})
                if len(edits) == 6:
                    return edits
    return edits


def wording_hunks(before, after):
    matcher = difflib.SequenceMatcher(None, before, after)
    hunks = []
    used = 0
    clipped = False
    for group in matcher.get_grouped_opcodes(n=1):
        if len(hunks) == MAX_HUNKS:
            clipped = True
            break
        _, start1, _, start2, _ = group[0]
        _, _, end1, _, end2 = group[-1]
        chunk = {'before_start': start1 + 1, 'after_start': start2 + 1,
                 'before_lines': before[start1:min(end1, start1 + MAX_HUNK_LINES)],
                 'after_lines': after[start2:min(end2, start2 + MAX_HUNK_LINES)],
                 'before_omitted': max(0, end1 - start1 - MAX_HUNK_LINES),
                 'after_omitted': max(0, end2 - start2 - MAX_HUNK_LINES),
                 'word_edits': _word_edits(group, before, after)}
        cost = _encoded_size(chunk)
        if cost + used > MAX_ENTRY_BYTES:
            clipped = True
            break
        hunks.append(chunk)
        used += cost
        clipped |= bool(chunk['before_omitted'] or chunk['after_omitted'])
    return hunks, clipped


def editorial_report(base_dir, base_files, after_dir, after_files, path=None):
    """Compare only public paths in the supplied, verified snapshot inventories."""
    for root, records in ((base_dir, base_files), (after_dir, after_files)):
        if len(records) > MAX_FILES + 1 or (root is None and records):
            raise ValueError('invalid snapshot inventory')
        check_names(records)
        for name, record in records.items():
            if (not isinstance(record, dict) or set(record) != {'path', 'bytes', 'sha256'}
                    or record.get('path') != name or type(record.get('bytes')) is not int or record['bytes'] < 0
                    or not isinstance(record.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', record['sha256'])):
                raise ValueError('invalid inventory record: ' + name)
    names = base_files.keys() | after_files.keys()
    if path is not None:
        check_names([path])
        if path not in names:
            raise ValueError('exact path absent from both reviewed inventories')
        names = {path}
    changed = [name for name in names if base_files.get(name) != after_files.get(name)]
    # Guarantee space for wording before spending the report on binary assets.
    selected = sorted(changed if path is None else names,
                      key=lambda name: (_kind(name, base_files, after_files)[0] == 'inventory', name))
    entries = []
    read = used = 0
    for name in selected[:MAX_PATHS]:
        before, after = base_files.get(name), after_files.get(name)
        if before is None:
            change = 'added'
        elif after is None:
            change = 'removed'
        elif before == after:
            change = 'unchanged'
        else:
            change = 'changed'
        kind, omission = _kind(name, base_files, after_files, focused=path is not None)
        entry = {'path': name, 'change': change, 'kind': kind, 'before': before, 'after': after,
                 'hunks': [], 'omission': omission}
        if kind != 'inventory' and change != 'unchanged':
            sizes = [r['bytes'] for r in (before, after) if r]
            if max(sizes) > MAX_PAGE_BYTES or read + sum(sizes) > MAX_READ_BYTES:
                entry['omission'] = 'Page or aggregate byte limit reached; inspect the frozen preview'
            else:
                read += sum(sizes)
                try:
                    old = frozen_lines(base_dir, before, kind == 'html-text')
                    new = frozen_lines(after_dir, after, kind == 'html-text')
                    entry['hunks'], clipped = wording_hunks(old, new)
                    if clipped:
                        entry['omission'] = 'Excerpt limit reached; inspect the frozen preview for all wording'
                    elif not entry['hunks']:
                        entry['omission'] = 'No changed text lines in this representation'
                except ExcerptLimit as exc:
                    entry['omission'] = str(exc)
        cost = _encoded_size(entry)
        # Reserve space for the schema, counters, list punctuation and focused path.
        if used + cost > MAX_REPORT_BYTES - 8192:
            break
        used += cost
        entries.append(entry)
    return {'version': 1, 'path': path, 'changed_paths': len(changed), 'entries': entries,
            'omitted_paths': len(selected) - len(entries),
            'limits': {'paths': MAX_PATHS, 'page_bytes': MAX_PAGE_BYTES, 'read_bytes': MAX_READ_BYTES,
                       'page_lines': MAX_LINES, 'line_chars': MAX_LINE_CHARS, 'hunks_per_path': MAX_HUNKS,
                       'lines_per_hunk_side': MAX_HUNK_LINES, 'report_bytes': MAX_REPORT_BYTES}}
