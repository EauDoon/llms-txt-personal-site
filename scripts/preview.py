#!/usr/bin/env python3
"""Build the site in memory and serve it on this computer while you edit.

    python scripts/preview.py            preview site.config.json and template/
    python scripts/preview.py --demo     preview a finished site for a fictional person

Nothing is written to site/ and no confirmation is needed, so this works from
the first minute of a fork. Without site.config.json the sample config is
used. Save a file in template/ or the config and open pages reload.

The server answers as the shipped host configs do: it sends the headers in
template/_headers (including the Content-Security-Policy), serves 404.html
with status 404, and returns a page's Markdown copy for "Accept: text/markdown"
as .htaccess does. It leaves out HSTS, long caching and the public CORS header,
which do not belong on a local draft, and it listens on 127.0.0.1 only.

A page that looks right here has not passed the quality gate. Run
python scripts/fork.py for that.
"""
import argparse
import contextlib
import fnmatch
import io
import json
import mimetypes
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from build import build_site, json_block, load_config
from console_output import configure
from version import __version__

ROOT = Path(__file__).resolve().parents[1]
LOCAL_HOSTS = ("127.0.0.1", "localhost")
# Sent by a real host, wrong for a local draft.
SKIPPED_HEADERS = {"strict-transport-security", "access-control-allow-origin", "cache-control"}
PRIVATE_FILES = {"_headers", "vercel.json"}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".woff2": "font/woff2", ".xml": "application/xml; charset=utf-8",
         ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8"}
RELOAD_SCRIPT = b""""use strict";
(() => {
  // The build this page came from, so a restart or an early save is noticed.
  const build = document.currentScript.dataset.build;
  const note = document.createElement("p");
  note.setAttribute("role", "status");
  note.style.cssText = "position:fixed;inset:auto 1rem 1rem;margin:0;padding:1rem;background:#8a1c1c;color:#fff;z-index:9;border-radius:8px;white-space:pre-wrap";
  setInterval(async () => {
    try {
      const state = await (await fetch("/__preview/state", { cache: "no-store" })).json();
      if (state.build !== build) {
        location.reload();
        return;
      }
      note.textContent = state.error ? "Build failed, showing the last good version.\\n" + state.error : "";
      if (state.error) document.body.append(note);
      else note.remove();
    } catch {
      // The preview was stopped. Keep the page as it is.
    }
  }, 1000);
})();
"""


class Source:
    """The inputs of one preview: a config file, template/ and optional demo pages."""

    def __init__(self, repo=ROOT, demo=False):
        self.template = Path(repo) / "template"
        self.pages = Path(repo) / "demo" / "pages" if demo else None
        own = Path(repo) / "site.config.json"
        sample = Path(repo) / "site.config.example.json"
        self.config = Path(repo) / "demo" / "config.json" if demo else own if own.is_file() else sample
        self.sample = self.config == sample

    def snapshot(self):
        """Return a value that changes when any input file changes."""
        paths = [self.config]
        for root in [self.template] + ([self.pages] if self.pages else []):
            # A folder or file may go away while it is listed. The next poll
            # sees the settled state.
            with contextlib.suppress(OSError):
                paths += sorted(root.rglob("*"))
        found = []
        for path in paths:
            with contextlib.suppress(OSError):
                status = path.stat()
                found.append((str(path), status.st_mtime_ns, status.st_size))
        return found

    def build(self):
        """Return {path: bytes} for a complete build, or raise ValueError or OSError."""
        try:
            cfg = load_config(str(self.config))
        except SystemExit as exc:
            raise ValueError(str(exc)) from exc
        with tempfile.TemporaryDirectory(prefix="site-preview-") as directory:
            template = self.template
            if self.pages:
                # The demo keeps the shared files and replaces every Markdown page.
                template = Path(directory) / "template"
                shutil.copytree(self.template, template, ignore=shutil.ignore_patterns("*.md"))
                shutil.copytree(self.pages, template, dirs_exist_ok=True)
            output = Path(directory) / "site"
            with contextlib.redirect_stdout(io.StringIO()):
                build_site(str(template), str(output), dict(cfg, **json_block(cfg)))
            return {path.relative_to(output).as_posix(): path.read_bytes()
                    for path in output.rglob("*") if path.is_file()}


def header_rules(text):
    """Parse a Cloudflare Pages _headers file into [(pattern, [(name, value)])]."""
    rules = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            rules.append((line.strip(), []))
        elif rules and ":" in line:
            name, _, value = line.strip().partition(":")
            rules[-1][1].append((name.strip(), value.strip()))
    return rules


class LocalServer(ThreadingHTTPServer):
    # On Windows this option lets a second preview take a port that is in use,
    # and the browser may then show either site.
    allow_reuse_address = os.name != "nt"


class Preview:
    """The latest good build and the server that answers from it."""

    def __init__(self, source, reload=True):
        self.source, self.reload = source, reload
        self.files, self.rules, self.build, self.error = {}, [], "", ""

    def rebuild(self):
        """Build once. A failure keeps the last good version and sets error."""
        try:
            files = self.source.build()
        except (ValueError, OSError) as exc:
            self.error = str(exc)
            return False
        self.rules = header_rules(files.get("_headers", b"").decode("utf-8"))
        self.files, self.error = files, ""
        self.build = secrets.token_hex(8)  # after files: a page never claims a newer build than it is
        return True

    def respond(self, target, accept=""):
        """Return (status, [(header, value)], body) for one request target."""
        try:
            path = unquote(urlsplit(target).path, errors="strict")
        except ValueError:
            return 400, [("Content-Type", TYPES[".txt"])], b"Bad request\n"
        if path == "/__preview/state":
            state = json.dumps({"build": self.build, "error": self.error}).encode("utf-8")
            return 200, [("Content-Type", TYPES[".json"])], state
        if path == "/__preview/reload.js":
            return 200, [("Content-Type", TYPES[".js"])], RELOAD_SCRIPT
        build, files, status = self.build, self.files, 200
        name = path.removeprefix("/")
        if not name or name.endswith("/"):
            name += "index.html"
        if "text/markdown" in accept.lower() and name.endswith(".html"):
            twin = "profile.md" if name == "index.html" else name[:-5] + ".md"
            name = twin if twin in files else name
        hidden = name.startswith(".") and not name.startswith(".well-known/")
        if name not in files or name in PRIVATE_FILES or hidden:
            name, status = "404.html", 404
        body = files.get(name, b"Not found\n")
        suffix = Path(name).suffix.lower() if name in files else ".txt"
        headers = {"Content-Type": TYPES.get(suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"}
        for pattern, values in self.rules:
            if fnmatch.fnmatchcase("/" + name, pattern):
                headers.update((key, value) for key, value in values if key.lower() not in SKIPPED_HEADERS)
        if suffix in (".html", ".md"):
            headers["Vary"] = "Accept"
        if suffix == ".html" and self.reload:
            body = body.replace(b"</body>", b'<script src="/__preview/reload.js" data-build="%s" defer></script></body>'
                                % build.encode("ascii"), 1)
        return status, list(headers.items()), body

    def server(self, port):
        preview = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def answer(self, send_body):
                # Refuse other host names, so a web page that points its own
                # domain at this computer cannot read the draft.
                host = self.headers.get("Host", "")
                port = self.server.server_port
                allowed = {"%s:%d" % (name, port) for name in LOCAL_HOSTS}
                if port == 80:  # browsers leave the default port out
                    allowed |= set(LOCAL_HOSTS)
                if host not in allowed:
                    self.send_error(403)
                    return
                status, headers, body = preview.respond(self.path, self.headers.get("Accept", ""))
                self.send_response(status)
                for name, value in headers + [("Cache-Control", "no-store"), ("Content-Length", str(len(body)))]:
                    self.send_header(name, value)
                self.end_headers()
                if send_body:
                    self.wfile.write(body)

            def do_GET(self):
                self.answer(True)

            def do_HEAD(self):
                self.answer(False)

        return LocalServer(("127.0.0.1", port), Handler)


def describe(source, demo):
    """Say what is being previewed and what is still missing from it."""
    if demo:
        return "Previewing demo/, a fictional person's finished site."
    if source.sample:
        return ("Previewing the sample config. Run python scripts/fork.py --init to create "
                "site.config.json, then start the preview again.")
    from fork import readiness_issues
    count = len(readiness_issues())
    return "Previewing site.config.json. " + (
        "%d item%s to finish before publishing; python scripts/fork.py lists them."
        % (count, "" if count == 1 else "s") if count else "No starter text is left; run python scripts/fork.py next.")


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("--demo", action="store_true", help="show the finished demo site instead of your own")
    parser.add_argument("--port", type=int, default=8000, help="local port (default: 8000; 0 picks a free one)")
    parser.add_argument("--open", action="store_true", help="open the preview in your browser")
    parser.add_argument("--no-reload", action="store_true", help="serve the exact built bytes, without the reload script")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    source = Source(demo=args.demo)
    preview = Preview(source, reload=not args.no_reload)
    seen = source.snapshot()
    if not preview.rebuild():
        print("build failed: %s" % preview.error, file=sys.stderr)
        return 1
    try:
        server = preview.server(args.port)
    except OSError as exc:
        print("port %d is not available (%s); try --port 0" % (args.port, exc.strerror or exc), file=sys.stderr)
        return 1
    with server:
        address = "http://127.0.0.1:%d/" % server.server_port
        print(describe(source, args.demo))
        print("%s  (stop with Ctrl+C)" % address, flush=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if args.open:
            webbrowser.open(address)
        try:
            while True:
                time.sleep(0.7)
                current = source.snapshot()
                if current != seen:
                    seen = current
                    if preview.rebuild():
                        print("rebuilt", flush=True)
                    else:
                        print("build failed, still serving the last good version: %s" % preview.error, flush=True)
        except KeyboardInterrupt:
            print("stopped")
            server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
