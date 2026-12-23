"""Themes, profiles, portrait and the shared header and footer."""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build import build_site, json_block, load_config
from check_artifacts import audit
from fork import CONFIG_KEYS_TO_REPLACE, readiness_issues
from score_identity_eval import load_eval
from site_shell import DEFAULT_THEME, THEMES, validate_portrait, validate_profiles

SAMPLE = json.loads((ROOT / "site.config.example.json").read_text(encoding="utf-8"))
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000" "1f15c489")


def luminance(color: str) -> float:
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class SiteCase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)
        self.template = self.repo / "template"
        shutil.copytree(ROOT / "template", self.template)
        self.site = self.repo / "site"

    def config(self, **changes) -> dict:
        path = self.repo / "site.config.json"
        config = {key: value for key, value in dict(SAMPLE, **changes).items() if value is not None}
        path.write_text(json.dumps(config), encoding="utf-8")
        return load_config(str(path))

    def build(self, **changes) -> dict[str, str]:
        config = self.config(**changes)
        with patch("sys.stdout"):
            build_site(str(self.template), str(self.site), dict(config, **json_block(config)))
        return {path.relative_to(self.site).as_posix(): path.read_text(encoding="utf-8")
                for path in self.site.rglob("*")
                if path.suffix in (".html", ".md", ".txt", ".css", ".svg", ".json", ".xml")}

    def person(self, files: dict[str, str]) -> dict:
        """Return the JSON-LD Person of the built homepage."""
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', files["index.html"], re.S):
            data = json.loads(block)
            for node in data.get("@graph", [data]):
                if node.get("@type") == "Person":
                    return node
                if isinstance(node.get("mainEntity"), dict) and node["mainEntity"].get("@type") == "Person":
                    person = node["mainEntity"]
                    if "name" in person:
                        return person
        self.fail("no Person in the homepage JSON-LD")


class ThemeTests(SiteCase):
    def test_every_theme_keeps_readable_contrast_in_light_and_dark(self) -> None:
        self.assertIn(DEFAULT_THEME, THEMES)
        for name, theme in THEMES.items():
            for scheme in (0, 1):
                color = {key: pair[scheme] for key, pair in theme.items()}
                for text in ("fg", "muted", "accent"):
                    for ground in ("bg", "surface"):
                        with self.subTest(theme=name, scheme=("light", "dark")[scheme], pair=(text, ground)):
                            self.assertGreaterEqual(contrast(color[text], color[ground]), 4.5)
                with self.subTest(theme=name, scheme=scheme, pair="on-accent"):
                    self.assertGreaterEqual(contrast(color["on-accent"], color["accent"]), 4.5)

    def test_the_configured_theme_reaches_the_stylesheet_and_the_icon(self) -> None:
        files = self.build(THEME="cobalt")
        self.assertIn("--accent: light-dark(%s, %s);" % THEMES["cobalt"]["accent"], files["site.css"])
        self.assertIn(THEMES["cobalt"]["accent"][0], files["favicon.svg"])

    def test_a_config_without_the_new_keys_uses_the_default_theme(self) -> None:
        files = self.build(THEME=None, PORTRAIT=None, PORTRAIT_ALT=None, PROFILES=None)
        self.assertIn("--accent: light-dark(%s, %s);" % THEMES[DEFAULT_THEME]["accent"], files["site.css"])

    def test_an_unknown_theme_is_refused_with_the_choices(self) -> None:
        for value in ("neon", ["spruce"], {"name": "spruce"}, 7):
            with self.subTest(value=value):
                with self.assertRaisesRegex(SystemExit, "THEME must be one of: spruce, cobalt"):
                    self.config(THEME=value)


class ProfileTests(SiteCase):
    def test_a_site_builds_without_x_or_linkedin_and_never_mentions_them(self) -> None:
        for absent in ("", None):
            with self.subTest(value=absent):
                files = self.build(X_HANDLE=absent, LINKEDIN_SLUG=absent)
                for name, text in files.items():
                    self.assertNotRegex(text, r"linkedin\.com|//x\.com|twitter:creator|profile:username", name)
                    self.assertNotIn("| LinkedIn |", text, name)
                self.assertEqual(self.person(files).get("sameAs", []), [])
                self.assertFalse(audit(self.site))

    def test_extra_profiles_reach_every_place_that_lists_profiles(self) -> None:
        url = "https://github.com/example"
        files = self.build(PROFILES=[{"label": "GitHub", "url": url}])
        for name in ("index.html", "profile.md", "profile.html", "contact.md", "contact.html", "faq.md", "press.md"):
            with self.subTest(page=name):
                self.assertIn("github.com/example", files[name])
        self.assertEqual(self.person(files)["sameAs"],
                         ["https://www.linkedin.com/in/your-linkedin-slug", "https://x.com/yourhandle", url])

    def test_unusable_profiles_are_refused(self) -> None:
        good = {"label": "GitHub", "url": "https://github.com/example"}
        for value in ("https://github.com/example", [good["url"]], [{"label": "GitHub"}], [good, good],
                      [dict(good, label="LinkedIn")], [dict(good, label="| Git")], [dict(good, label="[Git](x)")],
                      [dict(good, url="http://github.com/example")], [dict(good, url="javascript:alert(1)")],
                      [dict(good, url="https://user:pass@github.com/")], [dict(good, url='https://a.example/"><b>')],
                      [dict(good, url="https://a.example:99999/")],
                      [dict(good, url="https://a.example/John_Smith_Jr.")], [dict(good, url="https://a.example/?")], [dict(good, extra=1)]):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_profiles(value)
                with self.assertRaisesRegex(SystemExit, "PROFILES"):
                    self.config(PROFILES=value)

    def test_underscores_in_an_address_stay_in_every_page(self) -> None:
        url = "https://www.instagram.com/_ines_"
        files = self.build(PROFILES=[{"label": "Instagram", "url": url}])
        for name in ("press.html", "profile.html", "contact.html", "faq.html"):
            with self.subTest(page=name):
                self.assertIn('<a href="%s">%s</a>' % (url, url), files[name])
                self.assertNotIn("<em>ines", files[name])

    def test_a_template_that_needs_an_absent_handle_says_which_file(self) -> None:
        with (self.template / "now.md").open("a", encoding="utf-8") as page:
            page.write("\nFollow https://x.com/{{X_HANDLE}} for news.\n")
        with self.assertRaisesRegex(ValueError, r"now\.md uses \{\{X_HANDLE\}\}"):
            self.build(X_HANDLE="")

    def test_fork_readiness_accepts_an_absent_profile_and_not_the_sample_one(self) -> None:
        (self.repo / "site.config.example.json").write_text(json.dumps(SAMPLE), encoding="utf-8")
        for value, expected in (("", False), ("yourhandle", True)):
            with self.subTest(value=value):
                self.config(X_HANDLE=value)
                self.assertEqual(any("X_HANDLE" in issue for issue in readiness_issues(self.repo)), expected)
        self.assertIn("X_HANDLE", CONFIG_KEYS_TO_REPLACE)

    def test_the_identity_eval_skips_questions_about_absent_profiles(self) -> None:
        data = ROOT / "eval" / "identity_questions.json"
        full = [question["id"] for question in load_eval(data, SAMPLE)["questions"]]
        without = [question["id"] for question in load_eval(data, dict(SAMPLE, X_HANDLE=""))["questions"]]
        self.assertEqual(without, [name for name in full if name != "x_profile"])
        self.assertIn("linkedin", without)


class PortraitTests(SiteCase):
    def test_a_portrait_reaches_the_page_the_link_preview_and_the_structured_data(self) -> None:
        (self.template / "portrait.png").write_bytes(PNG)
        files = self.build(PORTRAIT="portrait.png", PORTRAIT_ALT='At a "desk"')
        address = "https://%s/portrait.png" % SAMPLE["DOMAIN"]
        self.assertIn('<img class="portrait" src="/portrait.png" alt="At a &quot;desk&quot;">', files["index.html"])
        for name in ("index.html", "profile.html", "writing/example-depth-page.html"):
            with self.subTest(page=name):
                self.assertIn('<meta property="og:image" content="%s">' % address, files[name])
        self.assertEqual(self.person(files)["image"], address)
        self.assertFalse(audit(self.site))

    def test_without_a_portrait_no_image_is_claimed(self) -> None:
        files = self.build()
        self.assertNotIn("og:image", files["index.html"])
        self.assertNotIn('class="portrait"', files["index.html"])
        self.assertNotIn("image", self.person(files))

    def test_a_missing_or_unsafe_portrait_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "PORTRAIT names portrait.jpg"):
            self.build(PORTRAIT="portrait.jpg")
        for value in ("../me.jpg", "/me.jpg", "me.svg", "https://a.example/me.jpg", "me", 'a".jpg', 7):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_portrait(value)


class ShellTests(SiteCase):
    def test_every_page_has_the_same_header_and_marks_the_current_one(self) -> None:
        files = self.build()
        for name, text in files.items():
            if name.endswith(".html"):
                with self.subTest(page=name):
                    self.assertEqual(text.count('<header class="site-header">'), 1)
                    self.assertEqual(text.count('<link rel="stylesheet" href="/site.css">'), 1)
                    self.assertIn('<a href="/search.html"', text)
        self.assertIn('<a href="/profile.html" aria-current="page">', files["profile.html"])

    def test_items_on_one_line_stay_apart_in_extracted_text(self) -> None:
        article = self.template / "writing" / "two.md"
        article.write_text("<!--\ntitle: Two\nabout: Alpha, Beta\npublished: 2026-01-01\nupdated: 2026-01-02\n-->\n"
                           "# Two\n\nText.\n", encoding="utf-8")
        files = self.build(PROFILES=[{"label": "GitHub", "url": "https://github.com/example"}])
        for name in ("index.html", "writing.html", "writing/two.html"):
            with self.subTest(page=name):
                self.assertNotRegex(files[name], r"</a><a |</span><span|</span><a |</a><span")

    def test_a_stylesheet_the_fork_wrote_is_not_taken_for_the_shared_one(self) -> None:
        (self.template / "site.css").write_text("body { color: teal; }\n", encoding="utf-8")
        files = self.build()
        for name in ("search.html", "profile.html", "writing/example-depth-page.html"):
            with self.subTest(page=name):
                self.assertNotIn('href="/site.css"', files[name])
                self.assertIn(".table-scroll", files[name])
        self.assertEqual(files["site.css"], "body { color: teal; }\n")

    def test_a_config_key_the_fork_already_uses_keeps_its_value(self) -> None:
        with (self.template / "now.md").open("a", encoding="utf-8") as page:
            page.write("\n{{INITIALS}} says {{SITE_FOOTER}}\n")
        files = self.build(INITIALS="J.R.R.T.", SITE_FOOTER="my <footer>")
        self.assertIn("J.R.R.T. says my &lt;footer&gt;", files["now.md"])

    def test_the_header_leaves_out_a_core_page_the_fork_removed(self) -> None:
        (self.template / "contact.md").unlink()
        for name, text in self.build().items():
            if name.endswith(".html"):
                header = text.split('<header class="site-header">', 1)[1].split("</header>", 1)[0]
                self.assertNotIn("/contact.html", header, name)

    def test_the_homepage_footer_links_only_a_profile_that_is_published(self) -> None:
        self.assertIn('<a href="/profile.md">This page in Markdown</a>', self.build()["index.html"])
        (self.template / "profile.md").unlink()
        shutil.rmtree(self.site)
        footer = self.build()["index.html"].split('<footer class="site-footer">', 1)[1]
        self.assertNotIn("/profile.md", footer)

    def test_articles_on_an_older_homepage_keep_its_colors_and_a_readable_width(self) -> None:
        (self.template / "site.css").unlink()
        index = self.template / "index.html"
        old = "<style>:root { --mine: #123456; } body { margin: 0; } .wrap { max-width: 46rem; }</style>"
        index.write_text(index.read_text(encoding="utf-8").replace("{{HEAD_ASSETS}}", old), encoding="utf-8")
        page = self.build()["writing/example-depth-page.html"]
        self.assertIn(old, page)
        self.assertRegex(page.split(old, 1)[1], r"body \{[^}]*max-width: 48rem; padding: 2rem")
        self.assertIn(".table-scroll { overflow-x: auto", page)

    def test_a_template_made_before_the_stylesheet_still_builds(self) -> None:
        for name in ("site.css", "favicon.svg"):
            (self.template / name).unlink()
        shutil.rmtree(self.template / "fonts")
        page = self.build()["profile.html"]
        self.assertNotIn("/site.css", page)
        self.assertNotIn("/favicon.svg", page)
        self.assertIn("<style>", page)
        self.assertFalse(audit(self.site))

    def test_the_stylesheet_loads_nothing_from_another_host(self) -> None:
        css = (ROOT / "template" / "site.css").read_text(encoding="utf-8")
        for address in re.findall(r"url\(([^)]*)\)", css):
            self.assertTrue((ROOT / "template" / address.strip("\"'").lstrip("/")).is_file(), address)
        self.assertNotIn("@import", css)
        if re.search(r"animation|transition|scroll-behavior", css):
            self.assertIn("prefers-reduced-motion", css)


if __name__ == "__main__":
    unittest.main()
