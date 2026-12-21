"""Offline build audit: byte inventory, local HTML links, fragments, and metadata."""
import argparse
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

from build_inventory import inventory
from console_output import configure
from version import __version__


class LinkContext:
    """Document-wide URL base and named anchors shared by both offline readers."""

    def __init__(self):
        self.base = None
        self.anchors = set()

    def observe(self, tag, values):
        if tag == "base" and self.base is None and "href" in values:
            self.base = values["href"] or ""
        if tag == "a" and values.get("name"):
            self.anchors.add(values["name"])

    def page_url(self, site, name):
        page = urljoin(site, quote(name, safe="/"))
        if self.base is None:
            return page
        resolved = urljoin(page, self.base)
        origin(urlsplit(resolved))
        return resolved

    def has_fragment(self, fragment, ids):
        # Text directives are separate from an optional element target.
        # Split first so an escaped delimiter remains part of a literal ID.
        target = unquote(fragment.partition(":~:")[0])
        return not target or target.lower() == "top" or target in ids or target in self.anchors


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids, self.links, self.errors = set(), [], []
        self.context = LinkContext()
        self.json_text = None

    def handle_starttag(self, tag, attrs):
        values = {key.lower(): value or "" for key, value in attrs}
        self.context.observe(tag, values)
        if any(key.startswith("on") for key in values):
            self.errors.append("inline event-handler attribute")
        identifier = values.get("id")
        if identifier:
            if identifier in self.ids:
                self.errors.append("duplicate id: " + identifier)
            self.ids.add(identifier)
        # rel is a token list in any case: "icon", "ICON" and "shortcut icon"
        # all name a favicon.
        favicon = tag == "link" and "icon" in values.get("rel", "").casefold().split()
        for key in ("href", "src"):
            if values.get(key):
                if not (tag == "base" and key == "href"):
                    self.links.append(values[key])
                if values[key].lower().startswith("data:") and not (favicon and values[key].lower().startswith("data:image/")):
                    self.errors.append("data URL is permitted only for an image favicon")
        # The same normalization as the quality gate: a media-type parameter or
        # different case still declares JSON-LD, so its body is still parsed.
        media = values.get("type", "").split(";", 1)[0].strip().casefold()
        if tag == "script" and media == "application/ld+json":
            self.json_text = ""

    def handle_data(self, data):
        if self.json_text is not None:
            self.json_text += data

    def handle_endtag(self, tag):
        if tag == "script" and self.json_text is not None:
            try:
                json.loads(self.json_text)
            except ValueError:
                self.errors.append("invalid JSON-LD")
            self.json_text = None

    def close(self):
        super().close()
        if self.json_text is not None:
            self.errors.append("unterminated JSON-LD script block")
            self.json_text = None


def origin(parsed):
    """Normalize hostname case and implicit ports before classifying links."""
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("invalid HTTP(S) origin")
    port = parsed.port
    return parsed.scheme, parsed.hostname.lower(), port if port is not None else {"http": 80, "https": 443}[parsed.scheme]


def audit(site_dir):
    root = Path(site_dir).resolve()
    manifest = json.loads((root / "content-manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        return ["content manifest must be an object"]
    errors = []
    if manifest.get("version") != 1 or manifest.get("files") != inventory(root):
        errors.append("content inventory differs from current output bytes")
    base = manifest.get("site", "")
    try:
        parts = urlsplit(base)
        site_origin = origin(parts)
    except (ValueError, TypeError):
        return errors + ["invalid manifest site URL"]
    if site_origin[0] != "https" or parts.path not in ("", "/") or parts.query or parts.fragment:
        return errors + ["invalid manifest site URL"]
    documents = {}
    for path in sorted(root.rglob("*.html")):
        document = Document()
        document.feed(path.read_text(encoding="utf-8"))
        document.close()
        documents[path] = document
        errors.extend("%s: %s" % (path.relative_to(root), error) for error in document.errors)
    for path, document in documents.items():
        try:
            page_url = document.context.page_url(base, path.relative_to(root).as_posix())
        except ValueError as exc:
            errors.append("%s: invalid document base (%s)" % (path.relative_to(root), exc))
            continue
        for link in document.links:
            if re.search(r"[.,;:!]$", link):
                # A greedy autolinker once published https://host/path. as the
                # destination, so every sentence-ending link resolved nowhere.
                errors.append(
                    "%s: link target %r ends in sentence punctuation"
                    % (path.relative_to(root), link)
                )
            try:
                parsed = urlsplit(urljoin(page_url, link))
                if parsed.scheme in {"mailto", "data"}:
                    continue
                if parsed.scheme not in {"http", "https"} or "\\" in link:
                    raise ValueError("unsafe link")
                if origin(parsed) != site_origin:
                    continue
                decoded = unquote(parsed.path)
                if "\\" in decoded or ":" in decoded or "\x00" in decoded:
                    raise ValueError("unsafe local path")
                target = (root / decoded.lstrip("/")).resolve()
                if not target.is_relative_to(root):
                    raise ValueError("local path escapes output")
                if target.is_dir():
                    target /= "index.html"
                if not target.is_file():
                    raise ValueError("missing local target")
                if parsed.fragment and target in documents:
                    destination = documents[target]
                    if not destination.context.has_fragment(parsed.fragment, destination.ids):
                        raise ValueError("missing local fragment")
            except (ValueError, OSError) as exc:
                errors.append("%s: %s (%s)" % (path.relative_to(root), link, exc))
    return errors


def main():
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("site", nargs="?", default=str(Path(__file__).resolve().parents[1] / "site"))
    args = parser.parse_args()
    try:
        errors = audit(args.site)
    except (ValueError, OSError, TypeError) as exc:
        errors = [str(exc)]
    for error in errors:
        print("FAIL " + error)
    print("Artifact audit: %d failure(s)" % len(errors))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
