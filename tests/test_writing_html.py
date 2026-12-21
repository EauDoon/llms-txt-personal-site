from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_writing_html import markdown_display, md_to_html, page_description, render_page, run


class WritingHtmlTests(unittest.TestCase):
    def test_hard_breaks_in_prose_lists_and_quotes(self):
        source = "West  \nEast\\\nSouth\nNorth  \n\n> One  \n> Two\n\n+ A  \n  B"
        self.assertEqual(md_to_html(source),
                         "<p>West<br>East<br>South North</p>\n<blockquote><p>One<br>Two</p></blockquote>"
                         "\n<ul>\n<li>A<br>B</li>\n</ul>")
        self.assertIn("West\nEast\nSouth North", markdown_display(source)[0])
        self.assertEqual(md_to_html("One\\\\\nTwo"), "<p>One\\\\ Two</p>")
        self.assertEqual(md_to_html("~~~\n1) Keep  \n+ this\n~~~"), "<pre><code>1) Keep  \n+ this</code></pre>")
        self.assertEqual(md_to_html("\x60one  \ntwo\x60"), "<p><code>one two</code></p>")

    def test_parenthesized_steps_keep_nested_bullets_and_numbering(self):
        source = "Intro\n10) Exit\n    + Left\n    + Right\n11) Arrive\n1. Restart"
        self.assertEqual(md_to_html(source), '<p>Intro</p>\n<ol start="10">\n<li>Exit\n<ul>\n'
                         '<li>Left</li>\n<li>Right</li>\n</ul></li>\n<li>Arrive</li>\n</ol>\n'
                         '<ol>\n<li>Restart</li>\n</ol>')
        self.assertEqual(md_to_html("2)nd +3\n+4 days"), "<p>2)nd +3 +4 days</p>")
        self.assertEqual(md_to_html("1234567890) year"), "<p>1234567890) year</p>")

    def test_underlined_headings_keep_prose_and_separate_rules_distinct(self):
        source = "Day one\n===\n\nFirst\nstop\n---\nThe bridge opens at noon. Buses follow.\n\n---\n\n~~~\nSample\n===\n~~~"
        page = render_page("notes", source, {"FULL_NAME": "Sample", "LAST_UPDATED": "2026-01-01"})
        self.assertIn('<h1 id="day-one">Day one</h1>', page)
        self.assertIn('<a href="#first-stop">First stop</a>', page)
        self.assertIn('<h2 id="first-stop">First stop</h2>', page)
        self.assertIn('<meta name="description" content="The bridge opens at noon.">', page)
        self.assertIn('<hr>\n<pre><code>Sample\n===</code></pre>', page)
        self.assertIn('<table>', md_to_html("Route | Time\n--- | ---\nA | 10"))
        self.assertEqual(md_to_html("Text\n  - = -"), "<p>Text</p>\n<ul>\n<li>= -</li>\n</ul>")

    def test_tilde_fences_keep_code_and_comments_literal(self) -> None:
        self.assertEqual(
            md_to_html("~~~html\n<!-- visible sample -->\n# code heading\n~~~\nAfter."),
            '<pre><code class="language-html">&lt;!-- visible sample --&gt;\n# code heading</code></pre>\n<p>After.</p>',
        )

    def test_tilde_fences_interrupt_paragraphs_and_list_continuations(self) -> None:
        self.assertEqual(md_to_html("Before.\n~~~\ncode\n~~~"),
                         '<p>Before.</p>\n<pre><code>code</code></pre>')
        self.assertEqual(md_to_html("- Item\n  ~~~\ncode\n  ~~~"),
                         '<ul>\n<li>Item</li>\n</ul>\n<pre><code>code</code></pre>')

    def test_fence_closer_must_match_character_and_length(self) -> None:
        self.assertEqual(
            md_to_html("~~~~\n~~~\n```\n~~~~~ \t\nAfter."),
            '<pre><code>~~~\n```</code></pre>\n<p>After.</p>',
        )
        self.assertEqual(
            md_to_html("```\n~~~\n```\nAfter."),
            '<pre><code>~~~</code></pre>\n<p>After.</p>',
        )

    def test_unmatched_block_prefixes_render_as_literal_paragraphs(self) -> None:
        rendered = md_to_html("| not a table\n>not a quote\n# Next section")

        self.assertEqual(
            rendered,
            "<p>| not a table</p>\n<p>&gt;not a quote</p>\n<h1>Next section</h1>",
        )

    def test_quoted_steps_keep_numbers_children_and_reply_boundaries(self):
        md = "> 3. Print\n>    - Colour copy\n>\n> 4. Archive\n> > - Reviewed\n>5 days"
        page = render_page("guide", md, {"LAST_UPDATED": "2026-09-01"})
        self.assertIn('<blockquote><ol start="3">\n<li>Print\n<ul>\n<li>Colour copy</li>\n</ul></li>'
                      '\n<li>Archive</li>\n</ol><blockquote><ul>\n<li>Reviewed</li>\n</ul>'
                      '</blockquote></blockquote>\n<p>&gt;5 days</p>', page)
        self.assertEqual(md_to_html("> No list  \n> here"), "<blockquote><p>No list<br>here</p></blockquote>")

    def test_table_code_pipes_stay_in_their_column(self):
        md = "Example | Value\n--- | ---\n`A | B` | union\n``x ` | y`` | quoted\n`open | next"
        table = md_to_html(md)
        self.assertIn("<td><code>A | B</code></td><td>union</td>", table)
        self.assertIn("<td><code>x ` | y</code></td><td>quoted</td>", table)
        self.assertIn("<td>`open</td><td>next</td>", table)
        self.assertEqual(table.count("<td>"), 6)
        escaped = md_to_html("| A | B |\n| - | - |\n| `a\\|b` | c\\|d |")
        self.assertIn("<td><code>a|b</code></td><td>c|d</td>", escaped)

    def test_quote_preserves_replies_and_following_comparison(self):
        self.assertEqual(
            md_to_html("> New\n> reply\n>\n> > **Earlier**\n> > note\n>\n> Update\n>5 minutes"),
            "<blockquote><p>New reply</p><blockquote><p><strong>Earlier</strong> note</p>"
            "</blockquote><p>Update</p></blockquote>\n<p>&gt;5 minutes</p>",
        )
        self.assertEqual(md_to_html("> First\n>\n> Second"),
                         "<blockquote><p>First</p><p>Second</p></blockquote>")

    def test_blank_lines_between_items_keep_one_numbered_list(self) -> None:
        # Each item used to open its own <ol>, so steps 1, 2 and 3 separated
        # by blank lines all displayed as "1.".
        self.assertEqual(
            md_to_html("1. One\n\n2. Two\n\n\n3. Three"),
            "<ol>\n<li>One</li>\n<li>Two</li>\n<li>Three</li>\n</ol>",
        )
        self.assertEqual(
            md_to_html("- One\n\n- Two\n\nAfter."),
            "<ul>\n<li>One</li>\n<li>Two</li>\n</ul>\n<p>After.</p>",
        )
        # A different bullet after a blank line starts a new list, as in CommonMark.
        self.assertEqual(
            md_to_html("- One\n\n* Two"),
            "<ul>\n<li>One</li>\n</ul>\n<ul>\n<li>Two</li>\n</ul>",
        )
        self.assertEqual(
            md_to_html("1. One\n\n- Other kind"),
            "<ol>\n<li>One</li>\n</ol>\n<ul>\n<li>Other kind</li>\n</ul>",
        )

    def test_nested_checklist_keeps_parent_steps_and_wrapped_labels(self) -> None:
        source = (
            "1. Prepare\n"
            "   - Check **files**\n"
            "   - Check dates\n"
            "     1. Verify the year\n"
            "        and month\n"
            "     2. Confirm\n"
            "2. Send\n"
            "   - Email\n\n"
            "   - Notify\n"
            "3. Archive"
        )
        self.assertEqual(
            md_to_html(source),
            "<ol>\n<li>Prepare\n<ul>\n<li>Check <strong>files</strong></li>\n"
            "<li>Check dates\n<ol>\n<li>Verify the year and month</li>\n"
            "<li>Confirm</li>\n</ol></li>\n</ul></li>\n"
            "<li>Send\n<ul>\n<li>Email</li>\n<li>Notify</li>\n</ul></li>\n"
            "<li>Archive</li>\n</ol>",
        )

    def test_sublist_starts_at_parent_text_column_and_preserves_start(self) -> None:
        self.assertEqual(
            md_to_html("10. Collect\n\n    4. Check\n    5. File\n11. Confirm\n\nDone."),
            '<ol start="10">\n<li>Collect\n<ol start="4">\n<li>Check</li>\n'
            '<li>File</li>\n</ol></li>\n<li>Confirm</li>\n</ol>\n<p>Done.</p>',
        )
        self.assertEqual(
            md_to_html("10. Collect\n   11. Confirm"),
            '<ol start="10">\n<li>Collect</li>\n<li>Confirm</li>\n</ol>',
        )
        self.assertEqual(
            md_to_html("- Heading\n  - Subtask\n\n  * More\n- Next"),
            "<ul>\n<li>Heading\n<ul>\n<li>Subtask</li>\n</ul>\n"
            "<ul>\n<li>More</li>\n</ul></li>\n<li>Next</li>\n</ul>",
        )

    def test_numbered_list_resumed_after_a_block_keeps_its_number(self) -> None:
        self.assertEqual(
            md_to_html("1. Run this:\n\n```\nmake\n```\n\n2. Then this.\n3. Done."),
            "<ol>\n<li>Run this:</li>\n</ol>\n<pre><code>make</code></pre>\n"
            '<ol start="2">\n<li>Then this.</li>\n<li>Done.</li>\n</ol>',
        )
        self.assertEqual(md_to_html("01. Padded"), "<ol>\n<li>Padded</li>\n</ol>")
        self.assertEqual(md_to_html("0. Zero"), '<ol start="0">\n<li>Zero</li>\n</ol>')
        # Past nine digits the number is not a CommonMark start; never parse it.
        self.assertEqual(md_to_html("1" * 5000 + ". Huge"), "<ol>\n<li>Huge</li>\n</ol>")

    def test_emphasis_renders_and_word_internal_delimiters_stay_literal(self) -> None:
        for markdown, expected in (
            ("Some *italic*, _under_ and **bold**.",
             "<p>Some <em>italic</em>, <em>under</em> and <strong>bold</strong>.</p>"),
            ("*a **b** c* and **a *b* c** and ***both***",
             "<p><em>a <strong>b</strong> c</em> and <strong>a <em>b</em> c</strong> and "
             "<em><strong>both</strong></em></p>"),
            ("snake_case_name, 2*3*4, @_handle_ and _local_@example.com.",
             "<p>snake_case_name, 2*3*4, @_handle_ and _local_@example.com.</p>"),
            ("mid*word* and _ spaced _ and * spaced * and *unclosed",
             "<p>mid*word* and _ spaced _ and * spaced * and *unclosed</p>"),
            ("\\*escaped\\* and \\_escaped\\_", "<p>\\*escaped\\* and \\_escaped\\_</p>"),
            ("`*code*` and &#42;entity&#42;", "<p><code>*code*</code> and *entity*</p>"),
            ("**a *b** c*", "<p>**a *b** c*</p>"),
            ("# *Title* here", "<h1><em>Title</em> here</h1>"),
        ):
            with self.subTest(markdown=markdown):
                self.assertEqual(md_to_html(markdown), expected)

    def test_emphasis_never_formats_a_link_destination(self) -> None:
        rendered = md_to_html("[*label*](https://e.test/a_b_c) and https://e.test/x_y_z "
                              "and [x](https://e.test/**d**) and *https://e.test/q*")
        self.assertEqual(re.findall(r'href="([^"]*)"', rendered),
                         ["https://e.test/a_b_c", "https://e.test/x_y_z", "https://e.test/**d**", "https://e.test/q"])
        self.assertIn('<a href="https://e.test/a_b_c"><em>label</em></a>', rendered)
        self.assertIn('<em><a href="https://e.test/q">https://e.test/q</a></em>', rendered)

    def test_active_and_ambiguous_markdown_links_render_inert(self) -> None:
        for target in (
            "JaVaScRiPt:alert%281%29",
            " \tjavascript:alert%281%29",
            "java\tscript:alert%281%29",
            "data:text/html,payload",
            "vbscript:msgbox%281%29",
            "file:///private.txt",
            "//other.example/path",
            "\\\\other.example\\path",
            r"\//outside.example/path",
            r"/\outside.example/path",
            r"folder\page.md",
            "javascript:https://safe.example/path",
        ):
            with self.subTest(target=target):
                rendered = md_to_html("[<unsafe> & link](%s)" % target)
                self.assertNotIn("<a href=", rendered)
                self.assertIn("&lt;unsafe&gt; &amp; link", rendered)

    def test_unsafe_markdown_link_text_is_not_autolinked(self) -> None:
        for markdown in (
            "[label](javascript:https://safe.example/path)",
            "[https://safe.example/path](javascript:alert%281%29)",
        ):
            with self.subTest(markdown=markdown):
                rendered = md_to_html(markdown)
                self.assertNotIn("<a href=", rendered)
                self.assertIn("https://safe.example/path", rendered)

    def test_relative_and_explicit_safe_markdown_links_remain_links(self) -> None:
        for target in (
            "../about.md",
            "/profile.md",
            "#evidence",
            "http://example.test/path",
            "HTTPS://example.test/path?x=1&y=2",
            "mailto:person%40example.test",
        ):
            with self.subTest(target=target):
                rendered = md_to_html("[<safe> & link](%s)" % target)
                self.assertIn("<a href=", rendered)
                self.assertIn("&lt;safe&gt; &amp; link", rendered)
        self.assertIn(
            'href="HTTPS://example.test/path?x=1&amp;y=2"',
            md_to_html("[query](HTTPS://example.test/path?x=1&y=2)"),
        )

    def test_bare_url_autolink_excludes_sentence_punctuation(self) -> None:
        # A full stop is a legal path character, so a greedy match publishes a
        # destination that resolves nowhere.
        for markdown, expected in (
            ("See https://employer.example.com. Next", '<a href="https://employer.example.com">'),
            ("More https://a.test/b, here", '<a href="https://a.test/b">'),
            ("End https://a.test/b! Now", '<a href="https://a.test/b">'),
            ("Q https://a.test/b? Then", '<a href="https://a.test/b">'),
            ("Semi https://a.test/b; Next", '<a href="https://a.test/b">'),
        ):
            with self.subTest(markdown=markdown):
                self.assertIn(expected, md_to_html(markdown))
                for terminator in ".,;:!?":
                    self.assertNotIn(
                        '<a href="https://a.test/b%s"' % terminator, md_to_html(markdown)
                    )

    def test_bare_url_inside_emphasis_does_not_link_the_delimiter(self) -> None:
        # The URL pattern accepts * and _, so *https://a.test/b* used to publish
        # href="https://a.test/b*", a page that does not exist.
        rendered = md_to_html("See *https://a.test/b* and _https://a.test/c_. Also https://a.test/d_e.")
        self.assertEqual(re.findall(r'href="([^"]*)"', rendered),
                         ["https://a.test/b", "https://a.test/c", "https://a.test/d_e"])

    def test_bare_url_trailing_underscore(self) -> None:
        def anchor(url):
            return f'<a href="{url}">{url}</a>'

        url = "https://a.test/guide"
        cases = (
            ("path", f"See {url}_", f"See {anchor(url + '_')}"),
            ("repeated underscores before punctuation", f"{url}__!?", anchor(url + "__") + "!?"),
            ("query value", f"{url}?tag=read_, next", anchor(url + "?tag=read_") + ", next"),
            ("fragment after parentheses", f"({url}(v2)#part_).", "(" + anchor(url + "(v2)#part_") + ")."),
            ("underscore emphasis", f"_{url}_.", f"<em>{anchor(url)}</em>."),
            ("underscore in emphasized URL", f"_Read {url}__!", f"<em>Read {anchor(url + '_')}</em>!"),
            ("asterisk strong", f"**{url}_**", f"<strong>{anchor(url + '_')}</strong>"),
            ("escaped opener", rf"\_{url}_", r"\_" + anchor(url + "_")),
            ("punctuation inside emphasis", f"_Read {url}._", f"<em>Read {anchor(url)}.</em>"),
            ("independent spans", f"_{url}_ and {url}_ and _notes_",
             f"<em>{anchor(url)}</em> and {anchor(url + '_')} and <em>notes</em>"),
        )
        for case, markdown, expected in cases:
            with self.subTest(case=case):
                self.assertEqual(md_to_html(markdown), f"<p>{expected}</p>")

    def test_bare_url_autolink_keeps_interior_path_characters(self) -> None:
        rendered = md_to_html("Path https://a.test/x.b/c?d=1. done")

        self.assertIn('<a href="https://a.test/x.b/c?d=1">', rendered)
        self.assertIn("</a>. done", rendered)

    def test_markdown_link_title_is_not_part_of_the_href(self) -> None:
        # The destination ends at the first space. A title, or a stray second
        # token, was published inside the href, so the link resolved nowhere.
        rendered = md_to_html('[Docs](https://example.com/a "The title")')
        self.assertEqual(rendered, '<p><a href="https://example.com/a">Docs</a></p>')
        single = md_to_html("[Docs](https://example.com/a 'The title')")
        self.assertEqual(single, '<p><a href="https://example.com/a">Docs</a></p>')
        spaced = md_to_html("[Docs](https://example.com/a leftover)")
        self.assertNotIn("<a href=", spaced)
        self.assertIn("https://example.com/a leftover", spaced)

    def test_image_syntax_is_not_a_bang_followed_by_a_link(self) -> None:
        # ![alt](url) was parsed as a link, leaving the image marker visible
        # and publishing the picture URL as an anchor instead of an image.
        rendered = md_to_html("![Logo](https://example.com/a.png)")
        self.assertEqual(
            rendered,
            '<p><img src="https://example.com/a.png" alt="Logo"></p>',
        )
        local = md_to_html("![Logo](/media/a.png)")
        self.assertEqual(local, '<p><img src="/media/a.png" alt="Logo"></p>')
        unsafe = md_to_html("![Logo](javascript:alert(1))")
        self.assertNotIn("<a href=", unsafe)
        self.assertNotIn("<img", unsafe)
        self.assertNotIn("!<", unsafe)
        self.assertIn("Logo", unsafe)

    def test_linked_images_keep_their_alt_text_and_destination(self) -> None:
        rendered = md_to_html(
            '[![Run &amp; walk](/chart.png "Chart")](week.html "Full week") '
            '[See ![Map](map.png)](route.html) ![Key](key.png)'
        )
        self.assertEqual(
            rendered,
            '<p><a href="week.html"><img src="/chart.png" alt="Run &amp; walk"></a> '
            '<a href="route.html">See <img src="map.png" alt="Map"></a> '
            '<img src="key.png" alt="Key"></p>',
        )

    def test_balanced_parentheses_stay_in_link_destinations(self) -> None:
        # Wikipedia-style paths are legal URLs. Stopping at the first ")"
        # publishes a destination that does not exist.
        rendered = md_to_html(
            "See [wiki](https://en.wikipedia.org/wiki/Foo_(bar)).\n\n"
            "Bare https://en.wikipedia.org/wiki/Foo_(bar)."
        )

        self.assertEqual(rendered.count('href="https://en.wikipedia.org/wiki/Foo_(bar)"'), 2)
        self.assertNotIn('href="https://en.wikipedia.org/wiki/Foo_(bar"', rendered)
        self.assertIn("</a>.", rendered)
        wrapped = md_to_html("(see https://example.com/a).")
        self.assertIn('href="https://example.com/a"', wrapped)
        self.assertNotIn('href="https://example.com/a)"', wrapped)

    def test_angle_bracket_url_inside_a_markdown_link_stays_one_anchor(self) -> None:
        # The autolinker runs on text that is already an anchor. A label or
        # destination written as <https://...> is escaped to &lt;...&gt; and
        # then wrapped in a second anchor, so the markup is no longer HTML.
        label = md_to_html("[see <https://example.com/a>](https://example.com/b)")
        self.assertEqual(
            label,
            '<p><a href="https://example.com/b">see &lt;https://example.com/a&gt;</a></p>',
        )
        destination = md_to_html("[Docs](<https://example.com/a>)")
        self.assertEqual(
            destination,
            '<p><a href="https://example.com/a">Docs</a></p>',
        )

    def test_angle_bracket_urls_do_not_include_the_escaped_closer(self) -> None:
        # The source is escaped before autolinking, so <https://example.com/a>
        # becomes a destination of https://example.com/a&gt and the semicolon
        # is left behind as sentence punctuation.
        rendered = md_to_html("See <https://example.com/a>.")
        self.assertIn('<a href="https://example.com/a">https://example.com/a</a>.', rendered)
        self.assertNotIn("&gt", rendered)
        self.assertNotIn("&lt;", rendered)
        paren = md_to_html("See <https://en.wikipedia.org/wiki/Foo_(bar)>.")
        self.assertIn('href="https://en.wikipedia.org/wiki/Foo_(bar)"', paren)
        self.assertNotIn("&gt", paren)

    def test_closing_fence_may_have_trailing_whitespace(self) -> None:
        # A closing fence is backticks and nothing else, but CommonMark allows
        # spaces or a tab after them. Leaving those on the line keeps the fence
        # open, so the rest of the page is published as code.
        rendered = md_to_html("```\ncode\n``` \nAfter the fence.\n")
        self.assertEqual(rendered, "<pre><code>code</code></pre>\n<p>After the fence.</p>")
        tabbed = md_to_html("```python\ncode\n```\t\nAfter the fence.\n")
        self.assertEqual(
            tabbed,
            '<pre><code class="language-python">code</code></pre>\n<p>After the fence.</p>',
        )
        self.assertNotIn("After the fence.", rendered.split("</code>")[0])

    def test_four_space_backtick_line_stays_inside_the_fence(self) -> None:
        # A closer may be indented by at most three spaces. Four spaces is
        # sample content; treating it as a closer renders the rest as prose.
        rendered = md_to_html("```\nline\n    ```\nstill code\n```\n")
        self.assertEqual(rendered, "<pre><code>line\n    ```\nstill code</code></pre>")
        listed = md_to_html("- item\n  ```text\n<!-- literal -->\n  ```\nAfter\n")
        self.assertIn('<pre><code class="language-text">&lt;!-- literal --&gt;</code></pre>', listed)
        self.assertIn("<p>After</p>", listed)
        self.assertNotIn("<!-- literal -->", listed)

    def test_description_keeps_the_opening_sentence_without_a_heading(self) -> None:
        # The description skipped line 0 on the assumption that it was the
        # title. A page with no heading therefore published an empty
        # description and dropped its only sentence.
        rendered = render_page(
            "notes",
            "The opening fact is enough. The rest is detail.\n",
            {
                "DOMAIN": "person.example",
                "FULL_NAME": "Signed Person",
                "EMAIL": "signed@person.example",
                "LAST_UPDATED": "2026-08-31",
                "JOB_TITLE": "Signed Role",
            },
        )
        self.assertIn(
            '<meta name="description" content="The opening fact is enough.">',
            rendered,
        )
        self.assertNotIn("The rest is detail.", rendered.split('name="description"', 1)[1].split(">", 1)[0])

    def test_article_summary_skips_code_and_subheadings_but_keeps_inline_code(self):
        from build_writing_html import article_description
        cfg = {"LAST_UPDATED": "2026-01-01"}
        sample = "# Walkthrough\n\n## Example\n\n~~~sh\nnot-a-description\n~~~\n\n"
        prose = "Run `status` to see changes. Then review them."
        for body, desc in [(sample + prose, "Run status to see changes."), (sample, "")]:
            self.assertEqual(article_description({}, body), desc)
            output = render_page("walkthrough", body, cfg)
            self.assertIn(f'<meta name="description" content="{desc}">', output)
            self.assertIn("not-a-description", output)
        self.assertEqual(article_description({"desc": "Authored."}, sample + prose), "Authored.")

    def test_article_summaries_stop_at_full_width_sentence_marks(self):
        cfg = {"LAST_UPDATED": "2026-08-31", "SITE_LANGUAGE": "ja"}
        for first in ("上午九点开放。", "「本日開館！」", "何時ですか？", "本当！？"):
            page = render_page("guide", "# Guide\n\n" + first + "次回は来週です。", cfg)
            self.assertIn(f'<meta name="description" content="{first}">', page)
            self.assertIn(first + "次回は来週です。", page)
        explicit = render_page("guide", "<!--\ndesc: 一。二。\n-->\n\n# Guide\n\nContent.", cfg)
        self.assertIn('<meta name="description" content="一。二。">', explicit)

    def test_translated_links_follow_the_unique_heading_without_changing_bookmarks(self):
        md = ("# Guide\n\n[Local](#营业时间) [Encoded](#%E8%90%A5%E4%B8%9A%E6%97%B6%E9%97%B4) "
              "[Other](/other#营业时间) [Ambiguous](#交通) [Invalid](#%FF)\n\n"
              "## **营业时间**\n\n## 交通\n\n## 交通")
        page = render_page("guide", md, {"LAST_UPDATED": "2026-08-31"})
        self.assertIn('<h2 id="section"><strong>营业时间</strong></h2>', page)
        self.assertIn('<a href="#section">Local</a> <a href="#section">Encoded</a>', page)
        self.assertIn('<a href="/other#营业时间">Other</a>', page)
        self.assertIn('<a href="#交通">Ambiguous</a>', page)
        self.assertIn('<a href="#%FF">Invalid</a>', page)
        self.assertIn('<h2 id="section-3">交通</h2>', page)

    def test_page_description_stops_at_the_first_sentence(self) -> None:
        # A domain or email contains a period that is not the end of the
        # sentence. The following sentence must not be published as the
        # description of the page.
        rendered = (
            "Title\n"
            "you@yourname.com is the only confirmed address. Any other address is not."
        )
        self.assertEqual(
            page_description(rendered),
            "you@yourname.com is the only confirmed address.",
        )
        self.assertEqual(page_description("Title\nLast updated: 2026-01-01\nOne fact. Another fact."), "One fact.")
        # A closing quote or parenthesis sits between the stop and the next
        # sentence. Treating only ". " plus a capital as a boundary publishes
        # both sentences as the description.
        self.assertEqual(
            page_description('Title\nShe said "Go now." Then she left the room.'),
            'She said "Go now."',
        )
        self.assertEqual(
            page_description("Title\nThe result is final. (See the note.) More follows here."),
            "The result is final.",
        )

    def test_writing_index_is_generated_from_markdown_not_edited_html(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory)
            writing = site / "writing"
            writing.mkdir()
            (writing / "signed-work.md").write_text(
                "<!--\ntitle: Signed Work\n-->\n\n# Signed Work\n",
                encoding="utf-8",
            )
            (site / "index.html").write_text(
                "<h2>Writing</h2>\n"
                "<!-- BEGIN GENERATED WRITING INDEX -->\n"
                "<ul><li><a href=\"/writing/example-depth-page.html\">"
                "Example depth page</a></li></ul>\n"
                "<!-- END GENERATED WRITING INDEX -->\n",
                encoding="utf-8",
            )

            run(
                str(site),
                {
                    "DOMAIN": "person.example",
                    "FULL_NAME": "Signed Person",
                    "EMAIL": "signed@person.example",
                    "LAST_UPDATED": "2026-08-31",
                    "JOB_TITLE": "Signed Role",
                },
            )

            index = (site / "index.html").read_text(encoding="utf-8")
            self.assertIn(
                '<a href="/writing/signed-work.html">Signed Work</a>',
                index,
            )
            self.assertNotIn("example-depth-page", index)


if __name__ == "__main__":
    unittest.main()
