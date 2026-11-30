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
