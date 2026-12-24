"""What a template author writes for themselves must not reach readers."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build import build_site, fill, home_questions, json_block, without_guidance
from build_llms_full import run as build_llms_full
from build_writing_html import md_to_html


class PublishedGuidanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = json.loads((ROOT / "site.config.example.json").read_text(encoding="utf-8"))

    def build(self, template: Path, out: Path, **changes: str) -> None:
        config = dict(self.config, **changes)
        build_site(str(template), str(out), dict(config, **json_block(config)))

    def test_author_notes_stay_out_of_every_published_text(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            template, out = Path(directory) / "template", Path(directory) / "site"
            shutil.copytree(ROOT / "template", template)
            (template / "writing" / "note.md").write_text(
                "<!--\ntitle: Note\ndesc: A note.\npublished: 2026-01-01\nupdated: 2026-01-01\n-->\n"
                "# Note\n\nBefore.\n\n<!-- PRIVATE: check this figure\n     before launch -->\n\nAfter.\n\n"
                "```html\n<!-- shown on purpose -->\n```\n", encoding="utf-8")
            self.build(template, out)
            build_llms_full(str(out), self.config)

            for path in out.rglob("*"):
                if path.suffix in {".md", ".txt", ".html"}:
                    text = path.read_text(encoding="utf-8")
                    with self.subTest(path=path.relative_to(out).as_posix()):
                        self.assertNotIn("GUIDANCE, delete this", text)
                        self.assertNotIn("PRIVATE", text)
            note = (out / "writing" / "note.md").read_text(encoding="utf-8")
            self.assertTrue(note.startswith("<!--\ntitle: Note\n"))
            self.assertIn("Before.\n\nAfter.\n\n```html\n<!-- shown on purpose -->\n```", note)

    def test_only_comments_change(self) -> None:
        for text in (
            "# Title\n\nText with no comment.\n\n\nTwo blank lines stay.\n",
            "Use `<!-- inline -->` to hide a note.\n",
            "~~~\n<!-- fenced -->\n~~~\n",
            "- ```html\n  <!-- x -->\n  ```\n",
            "1. item\n\n    ```html\n    <!-- x -->\n\n    <!-- open\n    ```\n",
            "> ```html\n> <!-- x -->\n> ```\n",
            "> - ```\n>   <!-- x -->\n>   ```\n",
        ):
            with self.subTest(text=text):
                self.assertEqual(without_guidance(text, "page.md"), text)
        marker = "<!-- WRITING-LIST:START -->\n"
        self.assertEqual(without_guidance(marker, "index.html"), marker)
        self.assertEqual(without_guidance("<!-- note -->\n", "notes.txt"), "<!-- note -->\n")

    def test_a_note_after_a_nested_fence_goes(self) -> None:
        for fence in ("- ```\n  code\n  ```\n", "- ```\n  never closed\n", "> ```\n> never closed\n",
                      "1. item\n\n    ```\n    code\n    ```\n"):
            with self.subTest(fence=fence):
                self.assertEqual(without_guidance(fence + "\n<!-- note -->\n\nEnd\n", "page.md"), fence + "\nEnd\n")

    def test_only_article_metadata_is_kept_at_the_top(self) -> None:
        note, metadata = "<!-- PRIVATE -->\n# T\n", "<!--\ntitle: T\n-->\n# T\n"
        self.assertEqual(without_guidance(note, "profile.md"), "# T\n")
        self.assertEqual(without_guidance(note, "writing/a.md"), "# T\n")
        self.assertEqual(without_guidance(metadata, "writing/a.md"), metadata)
        self.assertEqual(without_guidance("<!--\ntitle: T\n--> <!-- a\nb -->\n\n# T\n", "writing/a.md"),
                         "<!--\ntitle: T\n--> \n# T\n")

    def test_the_page_renders_the_same_without_its_comments(self) -> None:
        for text in ("Text\n<!-- n -->\n---\n", "One\n<!-- n -->\nTwo\n", "One <!-- a\nb -->\nTwo\n",
                     "One\n\n<!-- n\n\nn -->\n\nTwo\n", "- a\n<!-- n -->\n- b\n", "<!-- n -->\n# T\n"):
            with self.subTest(text=text):
                published = without_guidance(text, "page.md")
                self.assertNotIn("<!--", published)
                self.assertEqual(md_to_html(published), md_to_html(text))

    def test_an_open_comment_stops_the_build(self) -> None:
        with self.assertRaisesRegex(ValueError, "not closed in products.md"):
            without_guidance("# T\n\n<!-- note ->\n\nThe rest.\n", "products.md")

    def test_a_name_that_ends_in_a_full_stop_ends_the_sentence_once(self) -> None:
        config = dict(self.config, EMPLOYER="Acme Inc.")
        self.assertEqual(fill("At {{EMPLOYER}}. Next.", config, plain_text=True), "At Acme Inc. Next.")
        self.assertEqual(fill("At {{EMPLOYER}}, now.", config, plain_text=True), "At Acme Inc., now.")
        self.assertEqual(fill("{{EMPLOYER}}...", config, plain_text=True), "Acme Inc....")
        self.assertEqual(fill("{{EMPLOYER}}.", dict(config, EMPLOYER="Acme"), plain_text=True), "Acme.")
        self.assertIn("at Acme Inc.", home_questions(config)[1][1])

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "site"
            self.build(ROOT / "template", out, EMPLOYER="Acme Inc.")
            for path in out.rglob("*"):
                if path.suffix in {".md", ".txt", ".html", ".json"}:
                    with self.subTest(path=path.relative_to(out).as_posix()):
                        self.assertNotIn("Acme Inc..", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
