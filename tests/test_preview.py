"""The local preview and the fictional demo site it can show."""
from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from preview import Preview, Source, header_rules


def make_repo(directory: str, *names: str) -> Path:
    repo = Path(directory)
    for name in names:
        shutil.copytree(ROOT / name, repo / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(ROOT / "site.config.example.json", repo / "site.config.example.json")
    return repo


class ResponseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.preview = Preview(Source(demo=True))
        assert cls.preview.rebuild(), cls.preview.error

    def get(self, target: str, accept: str = ""):
        status, headers, body = self.preview.respond(target, accept)
        return status, dict(headers), body.decode("utf-8")

    def test_pages_carry_the_shipped_security_headers(self) -> None:
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("Strict-Transport-Security", headers)
        self.assertIn("Ines Varga", body)

    def test_markdown_is_returned_on_request(self) -> None:
        status, headers, body = self.get("/contact.html", "text/markdown, text/html;q=0.9")
        self.assertEqual((status, headers["Content-Type"], headers["Vary"]),
                         (200, "text/markdown; charset=utf-8", "Accept"))
        self.assertTrue(body.lstrip().startswith(("#", "<!--")), body[:80])
        self.assertIn("# Ines Varga", self.get("/", "text/markdown")[2])
        # The error page has no Markdown copy, so it stays HTML.
        self.assertIn("text/html", self.get("/nope.html", "text/markdown")[1]["Content-Type"])

    def test_unknown_and_private_paths_return_the_404_page(self) -> None:
        for target in ("/nope.html", "/_headers", "/.htaccess", "/vercel.json", "/../site.config.json",
                       "/%2e%2e/site.config.json", "/writing/"):
            with self.subTest(target=target):
                status, _, body = self.get(target)
                self.assertEqual(status, 404)
                self.assertIn("<!doctype html>", body.lower())
        self.assertEqual(self.get("/%ff")[0], 400)

    def test_the_reload_script_is_external_so_the_policy_allows_it(self) -> None:
        build = json.loads(self.get("/__preview/state")[2])["build"]
        self.assertIn('<script src="/__preview/reload.js" data-build="%s" defer></script></body>' % build,
                      self.get("/")[2])
        self.assertIn("currentScript.dataset.build", self.get("/__preview/reload.js")[2])
        self.assertEqual(self.get("/__preview/reload.js")[1]["Content-Type"], "text/javascript; charset=utf-8")
        quiet = Preview(self.preview.source, reload=False)
        self.assertTrue(quiet.rebuild())
        self.assertNotIn("__preview", quiet.respond("/")[2].decode("utf-8"))

    def test_header_rules_read_the_hosting_file(self) -> None:
        self.assertEqual(header_rules("# note\n/*\n  A: b: c\n\n/x\n  D: e\n"),
                         [("/*", [("A", "b: c")]), ("/x", [("D", "e")])])

    def test_the_server_refuses_another_host_name(self) -> None:
        server = self.preview.server(0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for host, expected in ((None, 200), ("localhost:%d" % server.server_port, 200),
                                   ("attacker.example", 403), ("127.0.0.1", 403)):
                with self.subTest(host=host):
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                    connection.request("GET", "/", headers={"Host": host} if host else {})
                    response = connection.getresponse()
                    response.read()
                    connection.close()
                    self.assertEqual(response.status, expected)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class RebuildTests(unittest.TestCase):
    def test_a_new_fork_previews_the_sample_and_then_its_own_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = make_repo(directory, "template")
            source = Source(repo)
            self.assertTrue(source.sample)
            self.assertIn(b"Your Full Name", source.build()["index.html"])
            config = json.loads((repo / "site.config.example.json").read_text(encoding="utf-8"))
            (repo / "site.config.json").write_text(json.dumps(dict(config, FULL_NAME="Ada Example")), encoding="utf-8")
            self.assertIn(b"Ada Example", Source(repo).build()["index.html"])
            self.assertFalse((repo / "site").exists())

    def test_a_folder_that_goes_away_during_a_poll_does_not_stop_the_preview(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Source(make_repo(directory, "template"))
            with patch.object(Path, "rglob", side_effect=FileNotFoundError("template/writing")):
                self.assertEqual([name for name, _, _ in source.snapshot()], [str(source.config)])

    def test_a_port_in_use_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            preview = Preview(Source(make_repo(directory, "template")))
            with preview.server(0) as first:
                with self.assertRaises(OSError):
                    preview.server(first.server_port).server_close()

    def test_a_failed_rebuild_keeps_the_last_good_version_and_says_why(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = make_repo(directory, "template")
            preview = Preview(Source(repo))
            self.assertTrue(preview.rebuild())
            good, seen = preview.respond("/now.html"), preview.source.snapshot()
            page = repo / "template" / "now.md"
            text = page.read_text(encoding="utf-8")

            page.write_text(text + "\n{{NOT_A_TOKEN}}\n", encoding="utf-8")
            self.assertNotEqual(preview.source.snapshot(), seen)
            self.assertFalse(preview.rebuild())
            self.assertEqual(preview.respond("/now.html"), good)
            state = json.loads(preview.respond("/__preview/state")[2])
            self.assertIn('data-build="%s"' % state["build"], good[2].decode("utf-8"))
            self.assertIn("NOT_A_TOKEN", state["error"])

            (repo / "site.config.example.json").write_text("{", encoding="utf-8")
            self.assertFalse(preview.rebuild())
            self.assertIn("not valid JSON", preview.error)

            shutil.copyfile(ROOT / "site.config.example.json", repo / "site.config.example.json")
            page.write_text(text + "\nA new line.\n", encoding="utf-8")
            self.assertTrue(preview.rebuild())
            rebuilt = json.loads(preview.respond("/__preview/state")[2])
            self.assertNotEqual(rebuilt["build"], state["build"])
            self.assertEqual(rebuilt["error"], "")
            # A restarted preview must not reuse a build name, or an open tab keeps the old page.
            restarted = Preview(preview.source)
            self.assertTrue(restarted.rebuild())
            self.assertNotEqual(restarted.build, preview.build)
            self.assertIn(b"A new line.", preview.respond("/now.html")[2])


class DemoTests(unittest.TestCase):
    def test_the_demo_passes_every_check_a_real_site_must_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = make_repo(directory, "template", "scripts")
            for page in list((repo / "template").rglob("*.md")):
                page.unlink()
            shutil.copytree(ROOT / "demo" / "pages", repo / "template", dirs_exist_ok=True)
            shutil.copyfile(ROOT / "demo" / "config.json", repo / "site.config.json")
            for command in (["build.py"], ["quality_check.py"], ["check_artifacts.py"], ["article.py", "review", "--strict"]):
                with self.subTest(command=command):
                    done = subprocess.run([sys.executable, str(repo / "scripts" / command[0]), *command[1:]], cwd=repo,
                                          capture_output=True, text=True, encoding="utf-8", check=False)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertNotRegex(done.stdout, r"\bWARN\b")

    def test_the_demo_names_only_reserved_domains_and_says_it_is_fictional(self) -> None:
        for path in (ROOT / "demo").rglob("*"):
            if path.is_file():
                for host in re.findall(r"https?://([^/\s\"')>]+)", path.read_text(encoding="utf-8")):
                    with self.subTest(file=path.name, host=host):
                        self.assertTrue(host.endswith(".example") or "{{" in host)
        self.assertIn("fictional", (ROOT / "demo" / "pages" / "about.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
