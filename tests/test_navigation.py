import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from navigation import inspect, dot
from check_artifacts import audit


class NavigationTest(unittest.TestCase):
    def check_output(self, pages):
        from build_inventory import inventory
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, text in pages.items():
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(text, encoding="utf-8")
            manifest = dict(version=1, site="https://example.org/", files=inventory(root))
            (root / "content-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            return inspect(root), audit(root)

    def test_first_base_href_controls_navigation_and_resource_resolution(self):
        root = ('<base target="_self"><base href="./notes/"><base href="/other/">'
                '<a href="read.html">Read</a><img src="image.png">')
        report, errors = self.check_output({"index.html": root, "notes/read.html": "", "notes/image.png": "sample"})
        self.assertEqual(errors, [])
        self.assertEqual(report["unreachable"], [])
        self.assertEqual(report["broken"], [])
        external = '<base href="https://remote.example/"><a href="read.html">Read</a>'
        report, errors = self.check_output({"index.html": external, "read.html": ""})
        self.assertEqual(errors, [])
        self.assertEqual(report["externalOrigins"], {"https://remote.example": ["index.html"]})
        self.assertEqual(report["unreachable"], ["read.html"])

    def test_bookmarks_support_named_anchors_top_and_directives_without_masking_missing_ids(self):
        links = ["old%20name", "ToP", "intro:~:text=words", ":~:text=words", "abc%3A~%3Adef"]
        pages = {"other.html": '<a name="old name"></a><p id="intro">words</p><b id="abc:~:def"></b><div name="gone"></div>'}
        pages["index.html"] = "".join(f'<a href="other.html#{key}">read</a>' for key in links)
        report, errors = self.check_output(pages)
        self.assertEqual((report["broken"], errors), ([], []))
        pages["index.html"] += '<a href="other.html#gone">bad</a><a href="other.html#lost:~:text=words">bad</a>'
        report, errors = self.check_output(pages)
        self.assertEqual(len(report["broken"]), 2)
        self.assertEqual(len(errors), 2)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        pages = {"index.html": '<title>Home</title><a href="b.html">B</a><link href="orphan.html">',
                 "b.html": '<title>Same</title><a href="/sub/">More</a><a href="absent.md">no</a><a href="HTTPS://EXAMPLE.NET:443/path?private=1">External</a>',
                 "sub/index.html": '<title>SAME</title><a href="../b.html#missing">back</a>',
                 "orphan.html": '<a href="#local" id="local">top</a>'}
        for name, html in pages.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(html, encoding="utf-8")
        (self.root / "content-manifest.json").write_text('{"site":"https://example.org/"}')

    def test_graph(self):
        r = inspect(self.root, target="sub/index.html")
        self.assertEqual(r["shortestPath"], ["index.html", "b.html", "sub/index.html"])
        self.assertEqual(r["orphans"], ["orphan.html"])
        self.assertEqual(r["deadEnds"], r["unreachable"])
        self.assertEqual(r["missingTitles"], ["orphan.html"])
        self.assertEqual(r["duplicateTitles"], [["b.html", "sub/index.html"]])
        self.assertEqual(r["externalOrigins"], {"https://example.net": ["b.html"]})
        self.assertEqual([e["reason"] for e in r["broken"]], ["missing target", "missing fragment"])
        b = r["pages"][0]
        self.assertEqual((b["clickDepth"], b["backlinks"], b["outbound"]), (1, ["index.html", "sub/index.html"], ["sub/index.html"]))
        self.assertIn('"b.html" -> "sub/index.html"', dot(r))
        self.assertIsNone(inspect(self.root, target="orphan.html")["shortestPath"])
        with self.assertRaises(ValueError):
            inspect(self.root, target="no.html")

    def test_cli_and_audit(self):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/navigation.py"), str(self.root), "--fail-on", "broken"], capture_output=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(json.loads(r.stdout)["entry"], "index.html")
        (self.root / "content-manifest.json").write_text('{"site":"https://example.org/not-a-root/"}')
        self.assertIn("invalid manifest site URL", audit(self.root))
        with self.assertRaises(ValueError):
            inspect(self.root)

    def test_baseline_detects_only_new_route_loss(self):
        import shutil
        prior = self.root.parent / (self.root.name + "-prior")
        shutil.copytree(self.root, prior)
        self.addCleanup(shutil.rmtree, prior)
        cli = [sys.executable, str(ROOT / "scripts/navigation.py"), str(self.root),
               "--baseline", str(prior), "--fail-on", "regressions"]
        self.assertEqual(subprocess.run(cli, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(cli + ["--close", "b.html"], capture_output=True).returncode, 1)
        self.assertEqual(subprocess.run(cli + ["--baseline", str(prior)], capture_output=True).returncode, 1)
        (self.root / "b.html").write_text("<title>Changed</title>")
        result = subprocess.run(cli, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["impact"]["stranded"],
                         [{"path": "sub/index.html", "before": ["index.html", "b.html", "sub/index.html"]}])
        (prior / "content-manifest.json").write_text('{"site":"https://other.example/"}')
        self.assertEqual(subprocess.run(cli, capture_output=True).returncode, 1)

    def test_closure_reroutes_without_counting_the_closed_page(self):
        from navigation import link_impact
        (self.root / "index.html").write_text('<a href="b.html">b</a><a href="a.html">a</a>')
        (self.root / "a.html").write_text('<a href="b.html">b</a><a href="orphan.html">o</a>')
        (self.root / "orphan.html").write_text('<a href="sub/">sub</a>')
        report = inspect(self.root)
        impact = link_impact(report, closed=["b.html"])
        self.assertEqual(impact["detours"][0]["after"], ["index.html", "a.html", "orphan.html", "sub/index.html"])
        self.assertEqual(impact["stranded"], [])
        for invalid in [["b.html", "b.html"], ["none"], ["index.html"]]:
            with self.assertRaises(ValueError):
                link_impact(report, closed=invalid)

    def test_reject_only_new_broken_links(self):
        from shutil import copytree
        with tempfile.TemporaryDirectory() as work:
            old = copytree(self.root, Path(work) / "prior")
            cli = [sys.executable, str(ROOT / "scripts/navigation.py"), str(self.root), "--fail-on", "newBroken"]
            self.assertEqual(subprocess.run(cli, capture_output=True).returncode, 1)
            cli.extend(["--baseline", str(old)])
            self.assertEqual(subprocess.run(cli, capture_output=True).returncode, 0)
            path = self.root / "index.html"
            path.write_text(path.read_text() + '<a href="b.html#gone">old bookmark</a>')
            result = subprocess.run(cli, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["newBroken"],
                             [{"from": "index.html", "href": "b.html#gone", "reason": "missing fragment"}])

    def test_island_bridges_include_orphan_cycles_and_ignore_shared_descendants(self):
        from navigation import repair_islands
        for name, links in {"a": ["z"], "z": ["a", "shared"], "shared": [], "d": ["shared"]}.items():
            (self.root / (name + ".html")).write_text("".join(f'<a href="{p}.html">{p}</a>' for p in links))
        plan = repair_islands(inspect(self.root))
        self.assertEqual(plan, {"minimumLinks": 3, "chooseOneFromEach":
                                [["a.html", "z.html"], ["d.html"], ["orphan.html"]]})
        with (self.root / "index.html").open("a") as f:
            for group in plan["chooseOneFromEach"]:
                f.write(f'<a href="{group[-1]}">entry</a>')
        self.assertEqual(repair_islands(inspect(self.root))["minimumLinks"], 0)

    def test_long_island_chain(self):
        from navigation import repair_islands
        pages = [{"path": str(i), "outbound": [str(i + 1)]} for i in range(1500)]
        self.assertEqual(repair_islands({"pages": pages, "unreachable": [row["path"] for row in pages]})
                         ["chooseOneFromEach"], [["0"]])
