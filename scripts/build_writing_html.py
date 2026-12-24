"""Generate an HTML companion for every writing/*.md page.

Why: Markdown alone says nothing a machine can parse about WHO wrote it. These
HTML versions carry Article schema whose author points at the Person record on
the homepage, which is the link that ties your name to your subject matter.

Front matter is read from the top of each Markdown file:

    <!--
    title: The page title
    desc: One sentence for meta description and schema
    about: Topic one, Topic two, Topic three
    -->
"""
import html
import json
import os
import re
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit
import site_shell
from build_sitemap import validate_last_updated

WRITING_INDEX_BEGIN = "<!-- BEGIN GENERATED WRITING INDEX -->"
WRITING_INDEX_END = "<!-- END GENERATED WRITING INDEX -->"
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)
CHARACTER_REFERENCE = re.compile(r'&(?:#[0-9]+|#[xX][0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);')


def inline_parts(text):
    """Yield prose and literal code using matching backtick-run lengths."""
    position = 0
    for match in INLINE_CODE.finditer(text):
        yield False, text[position:match.start()]
        yield True, match[2].replace("\n", " ")
        position = match.end()
    yield False, text[position:]


STRONG = re.compile(r"\*\*([^*]+)\*\*")
# An underscore at the end of a URL can close an open span, but cannot open
# one. Source text is HTML-escaped before any internal markers are inserted.
URL_UNDERSCORE = "<url-underscore>"
# *text* and _text_ are emphasis when the delimiters do not touch a letter,
# digit or @ on the outside, so snake_case_name, 2*3*4, @_handle_ and
# _local_@example.com stay literal. A delimiter after a backslash is never
# one, so \*literal\* keeps its text. Rendered tags may sit inside the span.
EMPHASIS = re.compile(
    r"(?<![\w*@\\])\*(?![\s*])((?:[^*<]|<[^>]*>)+?)(?<![\s*\\])\*(?![\w*@])"
    rf"|(?<![\w@\\])_(?![\s_])((?:[^_<]|<[^>]*>)+?)(?<![\s_\\])(?:_|{URL_UNDERSCORE})(?![\w@])"
)


def balanced_markup(fragment):
    """Return whether every strong and em tag in fragment opens and closes inside it."""
    depth = 0
    for tag in re.finditer(r"<(/?)(?:strong|em)>", fragment):
        depth += -1 if tag[1] else 1
        if depth < 0:
            return False
    return depth == 0


def emphasis(text):
    """Render **strong** and *em* or _em_ in escaped text, never crossing tags.

    Emphasis runs on both sides of strong so that either nests inside the
    other: *a **b** c* and **a *b* c**.
    """
    def em(match):
        body = match[1] if match[1] is not None else match[2]
        return "<em>%s</em>" % body if balanced_markup(body) else match[0]
    def strong(match):
        return "<strong>%s</strong>" % match[1] if balanced_markup(match[1]) else match[0]
    text = EMPHASIS.sub(em, text)
    text = STRONG.sub(strong, text)
    return EMPHASIS.sub(em, text)


def script_json(value):
    """Serialize data without allowing HTML script termination."""
    return (json.dumps(value, ensure_ascii=True).replace("<", "\\u003c")
            .replace(">", "\\u003e").replace("&", "\\u0026"))


# Punctuation that ends a sentence rather than a URL. A bare link followed by
# "text." must point at the address, not at a path whose last character is a
# full stop, so the punctuation stays outside the anchor.
LINK_TRAILING = ".,;:!?"
# A bare URL can also sit inside emphasis, as in *https://example.com/a*.
# The closing delimiter ends the URL, as in GitHub's autolink extension, so
# the link points at /a rather than /a*.
BARE_TRAILING = LINK_TRAILING + "*"


def _quoted_title(value):
    """Return whether leftover destination text is a markdown link title."""
    return (
        len(value) >= 2
        and "\n" not in value
        and (
            (value[0] == value[-1] == '"')
            or (value[0] == value[-1] == "'")
            or (value[0] == "(" and value[-1] == ")")
        )
    )


def markdown_destination(target):
    """Return the URL, dropping a title that would otherwise sit in the href.

    A space ends an unbracketed destination. What follows must be a quoted
    title; a stray second token is not a URL. Angle brackets delimit the
    destination and are not part of it.
    """
    target = target.strip()
    if not target:
        return None
    if target[0] == "<":
        match = re.fullmatch(r"<([^<>]*)>(?:\s+(.+))?", target, re.S)
        if not match:
            return None
        destination, title = match.group(1).strip(), match.group(2)
        if title is not None and not _quoted_title(title.strip()):
            return None
        return destination or None
    match = re.fullmatch(r"(\S+)(?:\s+(.+))?", target, re.S)
    if not match:
        return None
    destination, title = match.group(1), match.group(2)
    if title is not None and not _quoted_title(title.strip()):
        return None
    return destination


def url_anchor(url):
    return '<a href="%s">%s</a>' % (url, url)


def parse_front_matter(md):
    md = re.sub(r'^[\s\ufeff]+', '', md)
    m = re.match(r"\s*<!--(.*?)-->", md, re.DOTALL)
    meta = {}
    if m:
        for line in m.group(1).strip().split("\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = html.unescape(v.strip())
        md = md[m.end():].lstrip()
    return meta, md


def fence_line(line):
    """Return a fence line indented by at most three spaces, else None.

    Four spaces is sample content. strip() would treat that line as a closer,
    end the fence early, and render the rest of the sample as prose.
    """
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3 or (stripped[:1].isspace()):
        return None
    return stripped


def opening_fence(line):
    candidate = fence_line(line)
    if candidate is None:
        return None
    match = re.fullmatch(r"(`{3,}|~{3,})(.*)", candidate)
    # CommonMark forbids backticks in a backtick fence's info string, but
    # tilde fences may describe literal backticks.
    if match and match[1][0] == "`" and "`" in match[2]:
        return None
    return match


def closes_fence(line, marker):
    """A closer repeats the opening fence character, then only spaces or tabs.

    `strip("`")` treats a trailing space as content, so the fence never
    closes and the rest of the page is rendered as code.
    """
    candidate = fence_line(line)
    if candidate is None:
        return False
    return re.fullmatch(re.escape(marker[0]) + r"{%d,}[ \t]*" % len(marker), candidate) is not None


def strip_guidance_comments(md):
    """Keep fenced examples literal and omit only comments outside them."""
    return "\n".join(lines_without_comments(md)[0])


# What can stand before a fence inside a quote or a list item, or 4 or more spaces.
FENCE_CONTAINER = re.compile(r"(?:[ \t]*(?:>|(?:[-*+]|\d{1,9}[.)])(?=[ \t])))+[ \t]*|[ \t]{4,}|[ ]*\t[ \t]*")


def _nested_fence(line):
    """Return the fence marker that opens in a quote or a list item, and whether it is quoted."""
    container = FENCE_CONTAINER.match(line)
    fence = opening_fence(line[container.end():]) if container else None
    return (fence[1], ">" in container[0]) if fence else None


def _leaves_container(line, quoted):
    return not line.lstrip().startswith(">") if quoted else line[:1] not in ("", " ", "\t")


def lines_without_comments(md, *, nested_fences=False):
    """Return one line for each source line, and whether a comment never closes.

    The HTML pages show a fence only at the top level. With nested_fences, a
    fence in a quote or a list item also keeps its comments, for readers of the
    Markdown.
    """
    output, marker, in_comment, nested = [], None, False, None
    for line in md.split("\n"):
        if nested is not None:
            if not _leaves_container(line, nested[1]):
                output.append(line)
                if closes_fence(line.lstrip(" \t>"), nested[0]):
                    nested = None
                continue
            nested = None
        if nested_fences and marker is None and not in_comment:
            nested = _nested_fence(line)
            if nested is not None:
                output.append(line)
                continue
        if marker is not None:
            output.append(line)
            if closes_fence(line, marker):
                marker = None
            continue
        fence = opening_fence(line) if not in_comment else None
        if fence:
            marker = fence[1]
            output.append(line)
            continue
        visible, position = [], 0
        while position < len(line):
            token = "-->" if in_comment else "<!--"
            boundary = line.find(token, position)
            code = INLINE_CODE.search(line, position) if not in_comment else None
            if code and (boundary < 0 or code.start() < boundary):
                visible.append(line[position:code.end()])
                position = code.end()
                continue
            if boundary < 0:
                if not in_comment:
                    visible.append(line[position:])
                break
            if not in_comment:
                visible.append(line[position:boundary])
            in_comment = not in_comment
            position = boundary + len(token)
        clean = "".join(visible)
        # A comment can precede a fence on the same source line.
        fence = opening_fence(clean)
        if fence and not in_comment:
            marker = fence[1]
        output.append(clean)
    return output, in_comment


def md_to_html(md, *, closed_url_underscores=None):
    """Render Markdown and optionally record source URLs shortened by emphasis."""
    return _plain_image_codes(_render_markdown(md, closed_url_underscores=closed_url_underscores))


def _plain_image_codes(rendered):
    # Only generated code tags are literal here. Authored angle brackets and
    # quotes have already been escaped, including those inside code spans.
    return re.sub(r'<img src="[^"]*" alt="[^"]*">',
                  lambda image: image[0].replace("<code>", "").replace("</code>", ""), rendered)


def _render_markdown(md, *, closed_url_underscores=None):
    md = strip_guidance_comments(md)
    lines = md.split("\n")
    out, i = [], 0
    marker_line = re.compile(r"^(\s*)([-*+]|\d+\.|\d{1,9}\))\s+(\S.*)$")
    # Every open list keeps its last item open to contain any sublists.
    # Each level records the current item's text column and marker kind.
    lists = []

    def close_list():
        _, kind = lists.pop()
        out[-1] += "</li>"
        out.append("</ol>" if kind in ".)" else "</ul>")

    def close():
        while lists:
            close_list()

    def inline(s):
        literal_code, parts = [], []
        # Character references are literal text, not Markdown delimiters.
        # Keep them inert while recognizing formatting and links, then escape
        # their decoded values for HTML. URL validation sees decoded values.
        prefix = 'LITERALENTITYTOKEN'
        while prefix in s:
            prefix += 'X'
        entities = {}
        token_pattern = re.compile(re.escape(prefix) + r'\d+END')
        def entity(match):
            token = prefix + str(len(entities)) + 'END'
            entities[token] = html.escape(html.unescape(match[0]), quote=True)
            return token
        def restore_entities(value, escaped=True):
            return token_pattern.sub(lambda match: (entities.get(match[0], match[0]) if escaped
                                     else html.unescape(entities.get(match[0], match[0]))), value)
        for code, value in inline_parts(s):
            if code:
                marker = '<span data-literal-code="%d"></span>' % len(literal_code)
                literal_code.append((marker, '<code>%s</code>' % html.escape(value, quote=True)))
                parts.append(marker)
            else:
                value = CHARACTER_REFERENCE.sub(entity, value)
                parts.append(html.escape(value, quote=True))
        s = "".join(parts)
        # Emphasis runs after every link and URL is held in a placeholder, so
        # an underscore or asterisk in a destination is never formatted.
        rendered_links = []
        def hold(fragment):
            placeholder = '<span data-rendered-link="%d"></span>' % len(rendered_links)
            rendered_links.append((placeholder, fragment))
            return placeholder

        def link(match):
            label, escaped_target = match.groups()
            raw = restore_entities(html.unescape(escaped_target), escaped=False).strip()
            # A title or a second token used to be copied into the href.
            # Angle brackets stay delimiters, as in [Docs](<https://example.com/a>).
            target = markdown_destination(raw)
            href = escaped_target if target == raw else html.escape(target or "", quote=True)
            try:
                scheme = urlsplit(target).scheme.lower() if target is not None else "unsafe"
            except ValueError:
                scheme = "unsafe"
            unsafe = (
                not target
                or target.startswith("//")
                or "\\" in target
                or any(ord(character) < 0x20 or ord(character) == 0x7f for character in target)
                or scheme not in {"", "http", "https", "mailto"}
            )
            if unsafe:
                return hold("%s (%s)" % (emphasis(label), escaped_target))
            # Hold the anchor out of the autolink pass. A label that itself
            # contains <https://...> would otherwise be wrapped again.
            return hold('<a href="%s">%s</a>' % (href, emphasis(label)))
        def image(match):
            # ![alt](url) is an image. The link parser otherwise consumes
            # [alt](url) and leaves the "!" in the page as a broken link.
            alt, escaped_target = match.groups()
            raw = restore_entities(html.unescape(escaped_target), escaped=False).strip()
            target = markdown_destination(raw)
            try:
                scheme = urlsplit(target).scheme.lower() if target else "unsafe"
            except ValueError:
                scheme = "unsafe"
            safe = (
                target
                and scheme in {"", "http", "https"}
                and not target.startswith("//")
                and "\\" not in target
                and not any(ord(character) < 0x20 or ord(character) == 0x7f for character in target)
            )
            if not safe:
                return hold("%s (%s)" % (alt, escaped_target))
            src = escaped_target if target == raw else html.escape(target, quote=True)
            # Apply the prose rules while literal code and entities are still held.
            alt = re.sub(r"</?(?:strong|em)>", "", emphasis(alt)).replace("\n", " ")
            return hold('<img src="%s" alt="%s">' % (src, alt))
        # One level of parentheses is part of the destination. Cutting at the
        # first ")" turns https://en.wikipedia.org/wiki/Foo_(bar) into a path
        # that never existed.
        url_body = r"https?://[^\s<),()]+(?:\([^\s<)]*\)[^\s<),()]*)*"
        destination = r"\(((?:[^()]|\([^()]*\))+)\)"
        s = re.sub(r"!\[([^\]]*)\]" + destination, image, s)
        s = re.sub(r"\[([^\]]+)\]" + destination, link, s)

        def bracketed(match):
            # HTML escaping already turned the angle brackets into entities.
            # Autolinking the bare URL would swallow "&gt" and publish a path
            # that ends in that entity.
            url = match.group(1)
            trimmed = url.rstrip(LINK_TRAILING)
            if not re.match(r"https?://[^/?#]+", trimmed):
                return match.group(0)
            return hold(url_anchor(trimmed)) + url[len(trimmed):]

        literal_underscores = []

        def bare(match):
            url = match[0]
            trimmed = url.rstrip(BARE_TRAILING)
            tail = url[len(trimmed):]
            if not re.match(r"https?://[^/?#]+", trimmed):
                return url
            if trimmed.endswith("_"):
                # Offer only the last underscore to the emphasis parser. If it
                # closes a span, the preceding punctuation belongs inside it.
                stem = trimmed[:-1].rstrip(BARE_TRAILING)
                if re.match(r"https?://[^/?#]+", stem):
                    marker = hold(url_anchor(stem)) + trimmed[len(stem):-1] + URL_UNDERSCORE
                    literal_underscores.append((marker, trimmed, stem))
                    return marker + tail
            return hold(url_anchor(trimmed)) + tail

        s = re.sub(r"&lt;(" + url_body + r")&gt;", bracketed, s)
        # An opening _ is emphasis, not part of a word, so _https://..._ links.
        s = re.sub(r"(?<![\">=/])(?<![^\W_])(" + url_body + r")", bare, s)
        s = emphasis(s)
        # A marker still next to its link was literal URL content.
        for marker, trimmed, stem in literal_underscores:
            if closed_url_underscores is not None and marker not in s:
                closed_url_underscores.append(tuple(
                    restore_entities(html.unescape(url), escaped=False) for url in (trimmed, stem)
                ))
            s = s.replace(marker, url_anchor(trimmed))
        s = s.replace(URL_UNDERSCORE, "_")
        # An image is held before the link containing it. Restore the outer
        # link first so its label exposes the image placeholder.
        for placeholder, rendered in reversed(rendered_links):
            s = s.replace(placeholder, rendered)
        for marker, code in literal_code:
            s = s.replace(marker, code)
        return restore_entities(s.replace("\n", "<br>"))

    def table_cells(row):
        # Only an odd run of backslashes escapes a pipe, including at row end.
        cells, cell = [], []
        backslashes = 0
        # A literal pipe within a complete code span belongs to that cell.
        # Unmatched backticks must not swallow a real column boundary.
        row = row.removeprefix("|")
        spans = iter(INLINE_CODE.finditer(row))
        span = next(spans, None)
        for index, char in enumerate(row):
            if span and index == span.end():
                span = next(spans, None)
            in_code = span is not None and span.start() <= index
            if char == "|" and backslashes % 2 == 0 and not in_code:
                cells.append("".join(cell).strip())
                cell.clear()
            else:
                if char == "|" and backslashes % 2:
                    cell.pop()  # Remove the escape before inline formatting.
                cell.append(char)
            backslashes = backslashes + 1 if char == "\\" else 0
        if cell or not cells:
            cells.append("".join(cell).strip())
        return cells

    def table_header(index):
        # A real divider distinguishes a table from prose containing pipes.
        if index + 1 >= len(lines) or "|" not in lines[index]:
            return None
        divider = lines[index + 1].strip()
        if "|" not in divider:
            return None
        rules = table_cells(divider)
        if not all(re.fullmatch(r":?-+:?", rule) for rule in rules):
            return None
        header = table_cells(lines[index].strip())
        return header if len(header) == len(rules) else None

    def flow(rows):
        # Decide breaks only between lines in this block. A final marker
        # cannot insert an extra line before a list, heading or blank line.
        parts = []
        for row in rows[:-1]:
            value = row.strip()
            if row.endswith("  "):
                parts.append(value + "\n")
            elif row.endswith("\\") and (len(row) - len(row.rstrip("\\"))) % 2:
                parts.append(value[:-1] + "\n")
            else:
                parts.append(value + " ")
        parts.append(rows[-1].strip())
        return inline("".join(parts))

    def list_item(match):
        nonlocal i
        spaces, marker, _ = match.groups()
        indent = len(spaces.expandtabs(4))
        column = len(match.string[:match.start(3)].expandtabs(4))
        kind = marker[-1]

        # A child starts at or beyond the parent's text, even when the
        # number has several digits. Dedenting can finish several levels.
        while len(lists) > 1 and indent < lists[-2][0]:
            close_list()
        new_list = not lists or indent >= lists[-1][0]
        if not new_list:
            _, previous = lists[-1]
            # As before, changing bullet style starts a separate list
            # after a blank line. Switching to or from numbers always does.
            new_list = kind != previous and (previous in ".)" or kind in ".)" or not lines[i - 1].strip())
            if new_list:
                close_list()
            else:
                out[-1] += "</li>"
                lists.pop()

        if new_list:
            if kind in ".)":
                # A resumed ordered list keeps its number. Nine digits is
                # the CommonMark limit.
                number = marker[:-1].lstrip("0") or "0"
                start = ' start="%s"' % number if number != "1" and len(number) <= 9 else ""
                out.append("<ol%s>" % start)
            else:
                out.append("<ul>")
        lists.append((column, kind))
        buf = [lines[i][match.start(3):]]
        i += 1
        while i < len(lines):
            line, stripped = lines[i], lines[i].strip()
            if (not stripped or not line[0].isspace()
                    or re.match(r"^(#{1,6}\s|[-*+]\s|\d+\.\s|\d{1,9}\)\s|\||>|`{3,}|~{3,}|---$)", stripped)):
                break
            buf.append(line)
            i += 1
        out.append("<li>%s" % flow(buf))

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()

        if not s:
            # The next item decides whether to continue, nest or close.
            i += 1
            continue

        fence = opening_fence(s)
        if fence:
            close()
            marker, language = fence.groups()
            language = language.strip()
            i += 1
            code = []
            while i < len(lines) and not closes_fence(lines[i], marker):
                code.append(lines[i]); i += 1
            if i < len(lines):
                i += 1
            css = ' class="language-%s"' % language if re.fullmatch(r"[A-Za-z0-9_-]{1,32}", language) else ""
            out.append("<pre><code%s>%s</code></pre>" % (css, html.escape("\n".join(code))))
            continue

        if s == "---":
            close(); out.append("<hr>"); i += 1; continue

        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            close()
            lvl = len(m.group(1))
            out.append("<h%d>%s</h%d>" % (lvl, inline(m.group(2)), lvl))
            i += 1; continue

        if s.startswith(("> ", ">\t")):
            close()
            quote, paragraph = [], []
            depth = 0
            has_list = False
            while True:
                line = lines[i].strip() if i < len(lines) else ""
                prefix = re.match(r"(?:>(?:[ \t]+|$))+", line)
                level = prefix[0].count(">") if prefix else 0
                text = line[prefix.end():] if prefix else ""
                if paragraph and (level != depth or (not text and not has_list)):
                    if has_list:
                        # The prefix already consumed all reply markers. Reuse
                        # the list parser at this depth, including blank lines.
                        quote.append(_render_markdown("\n".join(paragraph),
                                                      closed_url_underscores=closed_url_underscores))
                    else:
                        quote.append("<p>%s</p>" % flow(paragraph))
                    paragraph.clear()
                    has_list = False
                quote.append("<blockquote>" * (level - depth) if level > depth
                             else "</blockquote>" * (depth - level))
                if not level:
                    break
                depth = level
                if text or has_list:
                    # Strip just one space after the final marker so nested
                    # items retain their indentation relative to the parent.
                    start = prefix[0].rfind(">") + 2
                    body = lines[i].lstrip()[start:]
                    has_list = has_list or bool(marker_line.match(body))
                    paragraph.append(body)
                i += 1
            out.append("".join(quote))
            continue

        # table
        hdr = table_header(i)
        if hdr:
            close()
            out.append("<table><thead><tr>" + "".join("<th>%s</th>" % inline(c) for c in hdr) + "</tr></thead><tbody>")
            i += 2
            while i < len(lines):
                row = lines[i].strip()
                if "|" not in row or re.match(r"^(#{1,6}\s|[-*+]\s|\d+\.\s|\d{1,9}\)\s|>|`{3,}|~{3,})", row):
                    break
                cells = table_cells(row)
                if not row.startswith("|") and len(cells) == 1:
                    break
                out.append("<tr>" + "".join("<td>%s</td>" % inline(c) for c in cells) + "</tr>")
                i += 1
            out.append("</tbody></table>")
            continue

        m = marker_line.match(ln.rstrip())
        if m:
            list_item(m)
            continue

        close()
        buf = []
        tag = "p"
        while i < len(lines) and lines[i].strip() and not table_header(i):
            # A Setext underline belongs only to the paragraph immediately
            # above it. A separate --- is still a horizontal rule.
            if buf and re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", lines[i]):
                tag = "h1" if lines[i].lstrip().startswith("=") else "h2"
                i += 1
                break
            if re.match(r"^(#{1,6}\s|[-*+]\s|\d+\.\s|\d{1,9}\)\s|\||>|`{3,}|~{3,}|---$)", lines[i].strip()):
                break
            buf.append(lines[i]); i += 1
        # A reserved block prefix is not necessarily a valid block. Consume it
        # as literal paragraph text when none of the block parsers matched so
        # malformed table or quote-like prose cannot stall the renderer.
        if not buf:
            buf.append(s); i += 1
        out.append("<%s>%s</%s>" % (tag, flow(buf), tag))

    close()
    return "\n".join(out)


def markdown_display(md, *, prose_only=False, exclude_headings=False):
    """Return rendered text and the first real H1's text from one HTML parse."""
    return _rendered_display(md_to_html(md), prose_only=prose_only, exclude_headings=exclude_headings)


def _rendered_display(content, *, prose_only=False, exclude_headings=False):
    class Text(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
            self.skip_block = None
            self.heading, self.in_heading, self.heading_done = [], False, False
            self.image_paragraph = None

        def handle_starttag(self, tag, attrs):
            if ((prose_only and tag in {"pre", "table"}) or
                    ((prose_only or exclude_headings) and tag in {"h1", "h2", "h3", "h4", "h5", "h6"})):
                self.skip_block = tag
            if tag == "h1" and not self.heading_done:
                self.in_heading = True
            if prose_only and tag == "p":
                self.image_paragraph = len(self.parts)
            if tag == "br" and self.skip_block is None:
                self.parts.append("\n")
            if tag == "img":
                alt = dict(attrs).get("alt") or ""
                if self.skip_block is None:
                    self.parts.append(alt)
                if self.in_heading:
                    self.heading.append(alt)

        def handle_data(self, value):
            if value.strip():
                self.image_paragraph = None
            if self.skip_block is None:
                self.parts.append(value)
            if self.in_heading:
                self.heading.append(value)

        def handle_endtag(self, tag):
            # Keep inline alt text in a sentence, but a standalone picture
            # should not replace the first prose sentence in an article summary.
            if tag == "p" and self.image_paragraph is not None:
                del self.parts[self.image_paragraph:]
                self.image_paragraph = None
            if tag == self.skip_block:
                self.skip_block = None
            if tag == "h1" and self.in_heading:
                self.in_heading, self.heading_done = False, True
            if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "tr"}:
                self.parts.append("\n")
            elif tag in {"td", "th"}:
                self.parts.append("\t")

    text = Text()
    text.feed(content)
    text.close()
    return "".join(text.parts).strip(), "".join(text.heading).strip()


# Lines that restate the page rather than describe it, so they make a poor
# meta description.
DESCRIPTION_NOISE = re.compile(r"^(Last updated:|\d{4}-\d{2}-\d{2}\b|By\s)")


def first_sentence(text):
    """Return text through the first sentence boundary.

    A period inside an email or hostname is not a boundary: the next word
    there is lowercase. A new sentence in this site's prose starts with a
    capital letter. Full-width sentence marks can end a sentence without
    intervening whitespace. A closing quote or parenthesis can sit between the stop
    and that next sentence, as in `now." Then` or `final. (See`.
    """
    text = " ".join(text.split())
    # Keep the stop and any closing quote or parenthesis. Splitting on that
    # closer would publish `now.` and drop the quote that belongs to it.
    match = re.search(r"""(?<=[.!?])['")\]]*(?=\s+[A-Z("])|[。！？]+[’”」』）】》"']*""", text)
    return text[:match.end()] if match else text


def page_description(rendered, heading=None):
    """Return a page's first real sentence, or '' when it has none.

    A description has to say something. Publishing an empty one leaves a search
    result or an assistant with nothing to summarize the page from, so an
    article that declares no `desc` borrows its own leading prose instead.
    The rest of that paragraph is a second sentence and must not ride along.

    Callers that know the rendered heading pass it. Line 0 is the title only
    when it is that heading; a page with no heading starts on its first sentence.
    """
    lines = [line.strip() for line in rendered.splitlines() if line.strip()]
    title = " ".join(heading.split()) if heading else ""
    if heading is None or (title and lines and lines[0] == title):
        lines = lines[1:]
    for line in lines:
        if DESCRIPTION_NOISE.match(line):
            continue
        return first_sentence(line)
    return ""


def article_title(meta, body, slug, *, heading=None):
    """Prefer an explicit title, then the first visible H1, then the file stem."""
    if meta.get("title"):
        return meta["title"]
    if heading is None:
        heading = markdown_display(body)[1]
    return heading or slug.replace("-", " ").title()


def article_description(meta, body):
    """Return the authored desc, or the article's own first sentence.

    The article's meta description, its llms.txt link, the writing directory
    and the feed summary all use this, so an article without a desc is still
    described the same way everywhere instead of by an empty string.
    """
    if meta.get("desc"):
        return meta["desc"]
    text, _ = markdown_display(body, prose_only=True)
    return page_description(text, heading="")


def reading_estimate(md):
    # ponytail: whitespace words at 220/min; use locale-aware segmentation if needed.
    words = len(markdown_display(md)[0].split())
    return 'About %d min read' % max(1, (words + 219) // 220)



def document_title(title, name):
    """Name the site owner once in a page title.

    A heading that already carries the name, such as the profile's own name or
    "Name: public record", would otherwise read "Name | Name" in search
    results and link previews.
    """
    return title if name and name in title else "%s | %s" % (title, name)


SHELL = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{document_title}</title>
<meta name="description" content="{desc}">
<meta name="author" content="{name}">
<link rel="canonical" href="https://{domain}/writing/{slug}.html">
<link rel="alternate" type="text/markdown" href="/writing/{slug}.md" title="This page in Markdown">
<link rel="describedby" href="/llms.txt">
<link rel="alternate" type="application/atom+xml" href="/feed.xml" title="Writing feed">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{name}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="https://{domain}/writing/{slug}.html">
{image}<meta name="twitter:card" content="summary">
<script type="application/ld+json">
{{
  "@context": "https://schema.org",
  "@type": "Article",
  "@id": "https://{domain}/writing/{slug}.html#article",
  "headline": {title_json},
  "description": {desc_json},
  "url": "https://{domain}/writing/{slug}.html",
  "mainEntityOfPage": "https://{domain}/writing/{slug}.html",
  "inLanguage": {lang_json},
{published_line}
  "dateModified": "{date}",
  "author": {{
    "@type": "Person",
    "@id": "https://{domain}/#person",
    "name": {name_json},
    "url": "https://{domain}/",
    "jobTitle": {title_role_json}
  }},
  "publisher": {{ "@type": "Person", "@id": "https://{domain}/#person", "name": {name_json} }},
  "about": [{about_json}]
}}
</script>
{style}
</head>
<body>
<a class="skip" href="#main-content">Skip to content</a>
{header}
<main id="main-content"{layout}>
{content}
<!-- GENERATED RELATED WRITING -->
</main>
{footer}
</body>
</html>
"""


# Follows the homepage's own inline style on a template without site.css. That
# style gave width and padding to a wrapper the articles no longer have.
OLD_TEMPLATE_STYLE = """<style>
body { box-sizing: border-box; max-width: 48rem; padding: 2rem 1.25rem; margin: auto; overflow-wrap: anywhere; }
:focus-visible { outline: 3px solid currentColor; outline-offset: 4px; }
.skip { position: absolute; left: 1rem; top: -5rem; padding: .5rem; background: white; color: black; }
.skip:focus { top: 1rem; }
pre, .table-scroll { overflow-x: auto; max-width: 100%; }
pre { padding: 1rem; background: var(--code-bg, transparent); }
h2, h3, h4 { scroll-margin-top: 1rem; }
.site-nav ul, .site-footer ul { display: flex; flex-wrap: wrap; gap: 0 1.25rem; padding: 0; list-style: none; }
.meta span, .meta a { margin-right: .75rem; }
.outline { border-left: 3px solid var(--line, #ddd); padding-left: 1rem; margin: 2rem 0; }
@media print { nav, .skip { display: none; } a { color: inherit; } body { max-width: none; padding: 0; } }
</style>"""


def lay_out(content, outline="", meta="", title=""):
    """Order one page for reading: title, facts about it, outline, then text.

    title is the heading to supply when the Markdown has none of its own.
    """
    first = re.match(r"\s*(<h1\b[^>]*>.*?</h1>)", content, re.DOTALL)
    head = ""
    if first:
        head, content = first[1], content[first.end():]
    elif title and "<h1" not in content:
        head = "<h1>%s</h1>" % html.escape(title)
    if head or meta:
        head = '<header class="page-head">%s%s</header>\n' % (head, '<p class="meta">%s</p>' % meta if meta else "")
    return '%s%s<div class="prose">%s</div>' % (head, outline, content)


def render_with_outline(md):
    # Earlier releases included inline code in the fragment of an image
    # heading. Derive IDs before removing the code tags from its description.
    return article_outline(_render_markdown(md))


def article_outline(content):
    """Add stable unique fragment IDs to rendered headings, excluding code."""
    used = {"main-content"}
    entries = []
    local_targets = {}
    def heading(match):
        level, label = match.groups()
        # Keep old bookmarks stable even when an image names the heading.
        plain = html.unescape(re.sub(r"<[^>]+>", "", label))
        base = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-") or "section"
        identifier, suffix = base, 2
        while identifier in used:
            identifier = "%s-%d" % (base, suffix); suffix += 1
        used.add(identifier)
        # A translated heading can have an ASCII bookmark like "section".
        # Keep that bookmark. Only redirect an exact, unambiguous local label.
        name = plain.strip()
        if not name.isascii():
            local_targets[name] = identifier if name not in local_targets else None
        if level != "1":
            title = _rendered_display(_plain_image_codes(label))[0] if "<img " in label else plain
            title = title.strip() or "Section %d" % (len(entries) + 1)
            entries.append('<li><a href="#%s">%s</a></li>' % (identifier, html.escape(title)))
        return '<h%s id="%s">%s</h%s>' % (level, identifier, label, level)
    content = re.sub(r"<h([1-6])>(.*?)</h\1>", heading, content)

    def local_link(match):
        try:
            name = unquote(html.unescape(match[1]), errors="strict")
        except UnicodeDecodeError:
            return match[0]
        target = local_targets.get(name)
        return '<a href="#%s">' % target if target else match[0]

    if local_targets:
        content = re.sub(r'<a href="#([^"]+)">', local_link, content)
    content = content.replace("<table>", '<div class="table-scroll" role="region" aria-label="Article table" tabindex="0"><table>')
    content = content.replace("</table>", "</table></div>")
    outline = '<nav class="outline" aria-label="On this page"><p>On this page</p><ul>%s</ul></nav>' % "".join(entries) if entries else ""
    return _plain_image_codes(content), outline


def render_page(slug, source, cfg, style=""):
    """Render one writing page without requiring its slug to be a local filename.

    style replaces the shared stylesheet; run() passes the homepage's own
    inline style when the template has no site.css.
    """
    meta, md = parse_front_matter(source)
    title = article_title(meta, md, slug)
    content, outline = render_with_outline(md)
    desc = article_description(meta, md)
    about = [a.strip() for a in meta.get("about", "").split(",") if a.strip()]
    modified = validate_last_updated(meta.get("updated") or cfg.get("LAST_UPDATED"))
    published = validate_last_updated(meta["published"]) if meta.get("published") else None
    if published and published > modified:
        raise ValueError("article published date cannot follow updated date")
    language = cfg.get("SITE_LANGUAGE") or "en"
    # Only dates the article declares are shown; the site date is in the footer.
    declared = [("Published", published), ("Updated", modified if meta.get("updated") else None)]
    facts = " ".join('<span>%s <time datetime="%s">%s</time></span>' % (label, value, value)
                    for label, value in declared if value)
    facts = (facts + " <span>%s</span>" % reading_estimate(md)).strip()
    route = "/writing/%s.md" % quote(slug, safe="-._~")
    image = site_shell.social_image(cfg)
    return SHELL.format(
        lang=html.escape(language, quote=True),
        lang_json=script_json(language),
        title=html.escape(title, quote=True),
        document_title=html.escape(document_title(title, cfg.get("FULL_NAME", "")), quote=True),
        desc=html.escape(desc, quote=True),
        slug=quote(slug, safe="-._~"),
        domain=html.escape(cfg.get("DOMAIN", ""), quote=True),
        name=html.escape(cfg.get("FULL_NAME", ""), quote=True),
        date=modified,
        published_line='"datePublished": %s,' % script_json(published) if published else "",
        title_json=script_json(title),
        desc_json=script_json(desc),
        name_json=script_json(cfg.get("FULL_NAME", "")),
        title_role_json=script_json(cfg.get("JOB_TITLE", "")),
        about_json=", ".join(script_json(a) for a in about),
        style=style or site_shell.head_assets(cfg),
        image=image + "\n" if image else "",
        header=site_shell.site_header(cfg, "writing"),
        footer=site_shell.site_footer(cfg, route),
        layout=' class="outlined"' if outline else "",
        content=lay_out(content, outline, facts, title),
    )


def update_writing_index(site_dir, entries):
    """Replace the home-page writing list from canonical Markdown pages."""
    index_path = os.path.join(site_dir, "index.html")
    if not os.path.isfile(index_path):
        return
    with open(index_path, encoding="utf-8") as source:
        document = source.read()
    pattern = re.compile(
        re.escape(WRITING_INDEX_BEGIN)
        + r".*?"
        + re.escape(WRITING_INDEX_END),
        re.DOTALL,
    )
    if not pattern.search(document):
        return
    lines = [WRITING_INDEX_BEGIN]
    if entries:
        lines.append('<ul class="entries">')
        for slug, title, summary, declared in entries:
            lines.append(
                '  <li><h3><a href="/writing/%s.html">%s</a></h3>%s%s</li>'
                % (quote(slug, safe="-._~"), html.escape(title, quote=True),
                   "<p>%s</p>" % html.escape(summary) if summary else "",
                   '<p class="meta"><time datetime="{0}">{0}</time></p>'.format(declared) if declared else "")
            )
        lines.append("</ul>")
    else:
        lines.append("<p>No writing has been published yet.</p>")
    lines.append(WRITING_INDEX_END)
    document = pattern.sub(lambda match: "\n".join(lines), document, count=1)
    with open(index_path, "w", encoding="utf-8", newline="") as output:
        output.write(document)


def run(site_dir, cfg):
    wr = os.path.join(site_dir, "writing")
    idx = os.path.join(site_dir, "index.html")
    style = ""
    if not cfg.get("SHARED_DESIGN") and os.path.exists(idx):
        with open(idx, encoding="utf-8") as index:
            m = re.search(r"<style>.*?</style>", index.read(), re.DOTALL)
        style = "%s\n%s" % (m.group(0), OLD_TEMPLATE_STYLE) if m else ""

    entries = []
    if os.path.isdir(wr):
        for f in sorted(os.listdir(wr)):
            if not f.endswith(".md"):
                continue
            slug = f[:-3]
            with open(os.path.join(wr, f), encoding="utf-8") as source:
                markdown = source.read()
            meta, body = parse_front_matter(markdown)
            title = article_title(meta, body, slug)
            entries.append((slug, title, article_description(meta, body),
                            meta.get("updated") or meta.get("published") or ""))
            page = render_page(slug, markdown, cfg, style)
            with open(os.path.join(wr, slug + ".html"), "w", encoding="utf-8", newline="") as output:
                output.write(page)
            print("  wrote writing/%s.html" % slug)
    # The order of /writing.html: latest declared date first, then by title.
    entries.sort(key=lambda entry: (entry[1].casefold(), entry[0]))
    entries.sort(key=lambda entry: entry[3], reverse=True)
    update_writing_index(site_dir, entries)
