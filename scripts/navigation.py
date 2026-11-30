"""Inspect the reader's link graph of a built site, without contacting any host."""
import argparse
from collections import defaultdict, deque
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

from build import is_link_like
from build_inventory import inventory
from check_artifacts import origin
from console_output import configure


class Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.ids, self.title_parts = [], set(), []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag in {"a", "area"} and attrs.get("href"):
            self.links.append(attrs["href"])
        if tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)

    @property
    def title(self):
        return " ".join("".join(self.title_parts).split())


def routes(edges, start):
    if start not in edges:
        raise ValueError("unknown HTML entry: " + start)
    parents, depth = {start: None}, {start: 0}
    pending = deque([start])
    while pending:
        page = pending.popleft()
        for target in sorted(edges[page]):
            if target not in parents:
                parents[target], depth[target] = page, depth[page] + 1
                pending.append(target)
    return parents, depth


def inspect(root, start="index.html", target=None):
    root = Path(root)
    if is_link_like(root) or not root.is_dir():
        raise ValueError("site must be a real build directory")
    files = {row["path"] for row in inventory(root)}
    path = root / "content-manifest.json"
    if path.stat().st_size > 10 * 1024 * 1024:
        raise ValueError("oversized content manifest")
    base = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(base, dict) or not isinstance(base.get("site"), str):
        raise ValueError("missing manifest site origin")
    base = base["site"]
    parts = urlsplit(base)
    own = origin(parts)
    if own[0] != "https" or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("expected HTTPS root site URL")
    files.add(path.name)
    docs = {}
    for name in sorted(files):
        if name.lower().endswith(".html"):
            doc = Reader()
            doc.feed((root / name).read_text(encoding="utf-8"))
            doc.close()
            docs[name] = doc
    edges = {name: set() for name in docs}
    backlinks = {name: set() for name in docs}
    sources, titles, broken = defaultdict(set), defaultdict(list), set()
    for name, doc in docs.items():
        if doc.title:
            titles[doc.title.casefold()].append(name)
        for href in doc.links:
            try:
                link = urlsplit(urljoin(urljoin(base, quote(name, safe="/")), href))
                if link.scheme in {"mailto", "tel"}:
                    continue
                host = origin(link)
                if host != own:
                    scheme, hostname, port = host
                    formatted = "[" + hostname + "]" if ":" in hostname else hostname
                    suffix = "" if port == {"https": 443, "http": 80}[scheme] else ":" + str(port)
                    sources[scheme + "://" + formatted + suffix].add(name)
                    continue
                dest = unquote(link.path.lstrip("/"))
                if not dest or dest.endswith("/"):
                    dest += "index.html"
                elif dest not in files and dest + "/index.html" in files:
                    dest += "/index.html"
                if dest not in files:
                    broken.add((name, href, "missing target"))
                    continue
                if dest in docs:
                    if dest != name:
                        edges[name].add(dest)
                        backlinks[dest].add(name)
                    if link.fragment and unquote(link.fragment) not in docs[dest].ids:
                        broken.add((name, href, "missing fragment"))
            except ValueError:
                broken.add((name, href, "invalid destination"))
    parents, depth = routes(edges, start)
    path_to = None
    if target is not None:
        if target not in edges:
            raise ValueError("unknown HTML destination: " + target)
        if target in parents:
            path_to, cursor = [], target
            while cursor is not None:
                path_to.append(cursor)
                cursor = parents[cursor]
            path_to.reverse()
    return {"entry": start, "target": target, "shortestPath": path_to,
            "pages": [{"path": n, "title": docs[n].title, "outbound": sorted(edges[n]),
                       "backlinks": sorted(backlinks[n]), "clickDepth": depth.get(n)} for n in docs],
            "unreachable": sorted(set(docs) - set(depth)),
            "orphans": [n for n in docs if n != start and not backlinks[n]],
            "deadEnds": [n for n in docs if not edges[n]],
            "missingTitles": [n for n in docs if not docs[n].title],
            "duplicateTitles": [v for _, v in sorted(titles.items()) if len(v) > 1],
            "broken": [{"from": n, "href": h, "reason": e} for n, h, e in sorted(broken)],
            "externalOrigins": {h: sorted(v) for h, v in sorted(sources.items())}}


def dot(report):
    lines = ["digraph navigation {"]
    for row in report["pages"]:
        name = json.dumps(row["path"])
        lines.append(f'  {name};')
        for destination in row["outbound"]:
            lines.append(f'  {name} -> {json.dumps(destination)};')
    return "\n".join([*lines, "}"])


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--from", dest="start", default="index.html")
    parser.add_argument("--to", dest="target")
    parser.add_argument("--format", choices=("json", "dot"), default="json")
    parser.add_argument("--fail-on", action="append", choices=("broken", "unreachable", "orphans", "deadEnds",
                        "duplicateTitles", "missingTitles"), default=[])
    args = parser.parse_args(argv)
    try:
        report = inspect(args.site, args.start, args.target)
    except (ValueError, OSError, TypeError) as exc:
        parser.exit(1, "Navigation audit failed: %s\n" % exc)
    print(dot(report) if args.format == "dot" else json.dumps(report, indent=2, ensure_ascii=True))
    return 2 if any(report[key] for key in args.fail_on) else 0


if __name__ == "__main__":
    raise SystemExit(main())
