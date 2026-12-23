"""Inspect the reader's link graph of a built site, without contacting any host."""
import argparse
from collections import defaultdict, deque
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from build import is_link_like
from build_inventory import inventory
from check_artifacts import LinkContext, origin
from console_output import configure


class Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.ids, self.title_parts = [], set(), []
        self.context = LinkContext()
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.context.observe(tag, attrs)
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


def _inspect(root, start, target):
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
        page_url = doc.context.page_url(base, name)
        for href in doc.links:
            try:
                link = urlsplit(urljoin(page_url, href))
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
                    if link.fragment and not docs[dest].context.has_fragment(link.fragment, docs[dest].ids):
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
    return own, {"entry": start, "target": target, "shortestPath": path_to,
            "pages": [{"path": n, "title": docs[n].title, "outbound": sorted(edges[n]),
                       "backlinks": sorted(backlinks[n]), "clickDepth": depth.get(n)} for n in docs],
            "unreachable": sorted(set(docs) - set(depth)),
            "orphans": [n for n in docs if n != start and not backlinks[n]],
            "deadEnds": [n for n in docs if not edges[n]],
            "missingTitles": [n for n in docs if not docs[n].title],
            "duplicateTitles": [v for _, v in sorted(titles.items()) if len(v) > 1],
            "broken": [{"from": n, "href": h, "reason": e} for n, h, e in sorted(broken)],
            "externalOrigins": {h: sorted(v) for h, v in sorted(sources.items())}}


def inspect(root, start="index.html", target=None):
    return _inspect(root, start, target)[1]


def link_impact(report, baseline=None, closed=()):
    """Contrast shortest reading paths, ignoring pre-existing unreachable pages."""
    def graph(data):
        return {page["path"]: set(page["outbound"]) for page in data["pages"]}

    def path(parents, name):
        chain = []
        while name is not None:
            chain.append(name)
            name = parents[name]
        return list(reversed(chain))

    start = report["entry"]
    old = graph(baseline or report)
    excluded = set(closed)
    if len(excluded) != len(closed) or start in excluded or not excluded <= old.keys():
        raise ValueError("close distinct, known HTML pages other than the entry")
    new = {name: dests - excluded for name, dests in graph(report).items() if name not in excluded}
    previous, before = routes(old, start)
    current, after = routes(new, start)
    impact = {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
              "stranded": [], "detours": [], "recovered": []}
    for name in sorted(old.keys() & new.keys()):
        if name not in before:
            if name in after:
                impact["recovered"].append(name)
        elif name not in after:
            impact["stranded"].append({"path": name, "before": path(previous, name)})
        elif after[name] > before[name]:
            impact["detours"].append({"path": name, "before": path(previous, name),
                                      "after": path(current, name)})
    return impact


def repair_islands(report):
    """One entry link per source component of the unreachable graph is necessary and sufficient."""
    missing = set(report["unreachable"])
    edges = {row["path"]: [p for p in row["outbound"] if p in missing]
             for row in report["pages"] if row["path"] in missing}
    reverse = defaultdict(list)
    for source, targets in edges.items():
        for target in targets:
            reverse[target].append(source)

    # Iterative finishing order also handles chains longer than the Python recursion limit.
    seen, order = set(), []
    for root in edges:
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(edges[root]))]
        while stack:
            page, children = stack[-1]
            child = next(children, None)
            if child is None:
                order.append(page)
                stack.pop()
            elif child not in seen:
                seen.add(child)
                stack.append((child, iter(edges[child])))

    groups = []
    while order:
        root = order.pop()
        if root not in seen:
            continue
        seen.remove(root)
        group, pending = {root}, [root]
        incoming = False
        while pending:
            for source in reverse[pending.pop()]:
                if source in seen:
                    seen.remove(source)
                    group.add(source)
                    pending.append(source)
                elif source not in group:
                    incoming = True
        if not incoming:
            groups.append(sorted(group))
    return {"minimumLinks": len(groups), "chooseOneFromEach": sorted(groups)}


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
    parser.add_argument("--baseline", type=Path, action="append", help="compare navigation with an earlier local build")
    parser.add_argument("--close", action="append", help="model temporary removal of this HTML path")
    parser.add_argument("--repair-islands", action="store_true", help="find the fewest links needed to reach all HTML pages")
    parser.add_argument("--format", choices=("json", "dot"), default="json")
    parser.add_argument("--fail-on", action="append", choices=("broken", "unreachable", "orphans", "deadEnds",
                        "duplicateTitles", "missingTitles", "regressions", "newBroken"), default=[])
    args = parser.parse_args(argv)
    try:
        if "newBroken" in args.fail_on and not args.baseline:
            raise ValueError("choose --baseline to check for new broken links")
        if args.repair_islands and (args.format != "json" or args.close):
            raise ValueError("repair planning requires JSON and the current build without closures")
        if args.baseline and len(args.baseline) != 1:
            raise ValueError("choose one baseline")
        if args.baseline and args.close:
            raise ValueError("choose either --baseline or --close")
        own, report = _inspect(args.site, args.start, args.target)
        if args.repair_islands:
            report["repair"] = repair_islands(report)
        if args.baseline or args.close:
            if args.format != "json":
                raise ValueError("navigation comparisons require JSON output")
            prior = None
            if args.baseline:
                other, prior = _inspect(args.baseline[0], args.start, None)
                if other != own:
                    raise ValueError("baseline and site must share the same origin")
                known = {(row["from"], row["href"]) for row in prior["broken"]}
                report["newBroken"] = [row for row in report["broken"] if (row["from"], row["href"]) not in known]
            report["impact"] = link_impact(report, prior, args.close or [])
        elif "regressions" in args.fail_on:
            raise ValueError("choose --baseline or --close to check for regressions")
    except (ValueError, OSError, TypeError) as exc:
        parser.exit(1, "Navigation audit failed: %s\n" % exc)
    print(dot(report) if args.format == "dot" else json.dumps(report, indent=2, ensure_ascii=True))
    for key in args.fail_on:
        if key == "regressions":
            if report["impact"]["stranded"] or report["impact"]["detours"]:
                return 2
        elif report[key]:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
