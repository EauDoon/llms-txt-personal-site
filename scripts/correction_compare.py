"""Evaluate a selected passage in verified frozen site files without inferring factual accuracy."""
from difflib import SequenceMatcher
import hashlib
import json
import re
import unicodedata

from editorial_diff import ExcerptLimit, MAX_HUNK_LINES, frozen_lines
from publication_evidence import display
from review_reply import validate_anchors


def sha(value):
    data = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii')
    return hashlib.sha256(data).hexdigest()


def words(text):
    return re.findall(r'\w+', unicodedata.normalize('NFKC', text).casefold())


def unique_word_span(haystack, needle):
    """Return the first token coordinate and whether another match exists, including overlaps."""
    text = ' ' + ' '.join(haystack) + ' '
    phrase = ' ' + ' '.join(needle) + ' '
    start = text.find(phrase)
    if start == -1:
        return None, False
    return text.count(' ', 0, start), text.find(phrase, start + 1) != -1


def select_lines(value, anchor):
    m = re.fullmatch(r'([1-9][0-9]{0,3}):([1-9][0-9]{0,3})', value)
    if not m:
        raise ValueError('select an inclusive line range such as 25:25')
    start, end = map(int, m.groups())
    if not anchor['start'] <= start <= end <= anchor['end']:
        raise ValueError('selected lines must be inside the issued finding anchor')
    return start - 1, end


def excerpt(lines, start, end):
    return {'start': start + 1, 'end': end, 'lines': lines[start:end]}


def assess(old, new, start, end, quote):
    """A substitution needs unique old wording, a local replacement, and changed quote tokens."""
    selected = words(' '.join(old[start:end]))
    phrase = words(quote)
    offset, duplicate = unique_word_span(selected, phrase)
    if offset is None or duplicate:
        raise ValueError('challenged words must occur exactly once within the selected lines')
    if unique_word_span(words(' '.join(old)), phrase)[1]:
        return {'status': 'ambiguous', 'reason': 'original wording occurs repeatedly on the reviewed page'}
    if unique_word_span(words(' '.join(new)), phrase)[0] is not None:
        return {'status': 'retained', 'reason': 'challenged wording still occurs on the evaluated page'}
    # The comparison aligns text lines, tolerating line movement and whitespace-only changes.
    left = [' '.join(words(line)) for line in old]
    right = [' '.join(words(line)) for line in new]
    for tag, i, j, a, b in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if j <= start or end <= i:
            continue
        if tag == 'delete' and i <= start and j >= end:
            return {'status': 'removed', 'reason': 'selected wording was deleted'}
        if tag != 'replace' or i != start or j != end or b - a > MAX_HUNK_LINES:
            continue
        # Require a unique unchanged neighboring line to localize the substitution.
        # Broad rewrites and context-free full-file replacements remain operator judgments.
        neighbors = []
        for old_side, new_side in ((reversed(left[:i]), reversed(right[:a])), (iter(left[j:]), iter(right[b:]))):
            old_context = next((line for line in old_side if line), None)
            new_context = next((line for line in new_side if line), None)
            if old_context and old_context == new_context and left.count(old_context) == right.count(old_context) == 1:
                neighbors.append(old_context)
        if not neighbors:
            continue
        replacement = words(' '.join(new[a:b]))
        if not replacement or max(len(selected), len(replacement)) > 512:
            continue
        # A nearby changed word must not turn deletion of the actual quote into a substitution.
        ops = SequenceMatcher(None, selected, replacement, autojunk=False).get_opcodes()
        for action, x, y, u, v in ops:
            if action == 'replace' and max(x, offset) < min(y, offset + len(phrase)) and v > u:
                return {'status': 'substituted', 'after': excerpt(new, a, b),
                        'replacement_tokens': replacement[u:v],
                        'reason': 'the selected wording was replaced in the aligned text'}
    return {'status': 'unverified', 'reason': 'no bounded substitution aligns with the selected lines and words'}


def comparison(con, args, frozen):
    found = con.execute('SELECT f.anchor, q.anchors, q.digest, q.revision, q.baseline '
                        'FROM review_findings f JOIN review_responses r ON r.digest=f.response '
                        'JOIN review_requests q ON q.digest=r.request WHERE f.id=? AND q.revision=?',
                        (args.finding, args.revision)).fetchone()
    if found is None:
        raise ValueError('unknown finding on this revision')
    anchors = validate_anchors(json.loads(found['anchors']))
    anchor = next((a for a in anchors if a['id'] == found['anchor']), None)
    if anchor is None:
        raise ValueError('stored finding anchor is absent')
    start, end = select_lines(args.lines, anchor)
    quote = args.quote
    if (not 1 <= len(quote) <= 500 or not words(quote)
            or any(unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') for c in quote)):
        raise ValueError('supply bounded single-line challenged wording')
    if args.on < args.revision:
        raise ValueError('evaluate the finding revision or a later revision')
    # Cache within this evaluation; a before-side anchor can involve all three revisions.
    cache = {}
    def snapshot(number):
        if number not in cache:
            cache[number] = frozen(number)
        return cache[number]
    src = found['revision'] if anchor['side'] == 'after' else found['baseline']
    source_id, source_files, source_dir = snapshot(src)
    issued_id, issued_files, issued_dir = snapshot(found['revision'])
    final_id, final_files, final_dir = snapshot(args.on)
    if final_id != args.digest:
        raise ValueError('evaluated revision digest does not match')
    path = anchor['path']
    html = anchor['kind'] == 'html-text'
    original = source_files.get(path)
    if not original or original['sha256'] != anchor['file_sha256']:
        raise ValueError('reviewed file differs from the issued anchor')
    lines = frozen_lines(source_dir, original, html)
    hunk = lines[anchor['start'] - 1:anchor['end']]
    if sha([display(line) for line in hunk]) != anchor['excerpt_sha256']:
        raise ValueError('reviewed lines differ from the issued anchor')
    selected = lines[start:end]
    location, duplicates = unique_word_span(words(' '.join(selected)), words(quote))
    if location is None or duplicates:
        raise ValueError('challenged words must occur exactly once within the selected lines')
    report = {'format': 'site-finding-comparison/1', 'finding': args.finding, 'request': found['digest'],
              'anchor_id': anchor['id'], 'path': path, 'representation': anchor['kind'], 'side': anchor['side'],
              'source_revision': src, 'source_manifest': source_id, 'source_file_sha256': original['sha256'],
              'issued_revision': found['revision'], 'issued_manifest': issued_id,
              'evaluated_revision': args.on, 'evaluated_manifest': final_id, 'quote': quote,
              'before': excerpt(lines, start, end), 'after': None}
    current = final_files.get(path)
    report['evaluated_file_sha256'] = current['sha256'] if current else None
    try:
        if found['revision'] != src:
            issued = issued_files.get(path)
            positions = []
            if issued:
                at_issue = frozen_lines(issued_dir, issued, html)
                positions = [i for i in range(len(at_issue) - len(selected) + 1)
                             if at_issue[i:i + len(selected)] == selected]
            if len(positions) != 1:
                return dict(report, status='baseline_only', reason='the selected baseline passage was not unique and intact at issue')
            lines = at_issue
            start, end = positions[0], positions[0] + len(selected)
        if not current:
            return dict(report, status='removed', reason='reviewed path is absent from the evaluated revision')
        new = frozen_lines(final_dir, current, html)
    except ExcerptLimit as exc:
        return dict(report, status='unverified', reason=str(exc))
    verdict = assess(lines, new, start, end, quote)
    report.update(verdict)
    if report['status'] == 'substituted':
        report['proof_sha256'] = sha(report)
    return report
