import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_inventory
import publication_bundle as bundle


class PublicationBundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        (self.site / ".well-known").mkdir()
        (self.site / ".well-known" / "sample.json").write_bytes(b'{"ok":true}\n')
        (self.site / "index.html").write_bytes(b"published example")
        (self.site / "picture.png").write_bytes(bytes(range(256)))
        build_inventory.run(self.site, {"DOMAIN": "example.test", "LAST_UPDATED": "2026-01-01"})
        self.candidate = hashlib.sha256((self.site / bundle.MANIFEST).read_bytes()).hexdigest()
        self.archive = self.root / "publication.zip"

    def create(self):
        return bundle.create_bundle(self.site, self.archive, self.candidate)

    def test_reproducible_across_source_mtime_mode_and_order(self):
        receipt = self.create()
        page = self.site / "index.html"
        content = page.read_bytes()
        page.unlink()
        page.write_bytes(content)
        os.utime(page, (1234567890, 1234567890))
        second = self.root / "second.zip"
        if os.name != "nt":
            page.chmod(0o700)
        self.assertEqual(receipt, bundle.create_bundle(self.site, second, self.candidate))
        self.assertEqual(self.archive.read_bytes(), second.read_bytes())
        self.assertEqual(receipt["candidate_id"], self.candidate)
        self.assertEqual(len(receipt["files"]), 4)

    def test_independent_cli_verify_list_and_restore(self):
        receipt = self.create()
        target = self.root / "recovered"
        for command, args in (("verify", []), ("list", []), ("restore", [str(target)])):
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/publication_bundle.py"), command,
                 str(self.archive), "--expected-id", self.candidate, *args],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            if command == "list":
                self.assertEqual(json.loads(result.stdout), receipt)
        rebuilt = self.root / "rebuilt.zip"
        bundle.create_bundle(target, rebuilt, self.candidate)
        self.assertEqual(self.archive.read_bytes(), rebuilt.read_bytes())
        with self.assertRaises(FileExistsError):
            bundle.restore_bundle(self.archive, target)

    def test_tampered_and_extra_site_files_refused_before_publication(self):
        first = self.create()
        with self.assertRaises(FileExistsError):
            self.create()
        self.archive.unlink()
        (self.site / "index.html").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.create()
        self.assertFalse(self.archive.exists())
        (self.site / "index.html").write_bytes(b"published example")
        (self.site / "notes").write_bytes(b"working notes")
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.create()
        (self.site / "notes").unlink()
        self.assertEqual(self.create(), first)

    def test_recovery_rejects_corruption_preserves_existing_data_and_cleans_up(self):
        self.create()
        data = self.archive.read_bytes()
        self.archive.write_bytes(data.replace(b"published example", b"corrupted example", 1))
        target = self.root / "new"
        with self.assertRaises(ValueError):
            bundle.restore_bundle(self.archive, target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob(".restore-*")))
        self.archive.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "expected candidate"):
            bundle.restore_bundle(self.archive, target, "0" * 64)
        self.assertFalse(target.exists())
        (self.root / "kept").write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            bundle.restore_bundle(self.archive, self.root / "kept")
        self.assertEqual((self.root / "kept").read_bytes(), b"existing")

    def test_reject_unsafe_names_path_aliases_and_inconsistent_directory(self):
        for names in (("../escaped",), ("dir/file", "DIR/other"), ("dir", "dir/a"),
                      ("aux.md",), ("NUL .txt",), ("bad.",), ("C:/outside",), ("a\\b",),
                      ("café.html", "cafe\u0301.html")):
            with self.subTest(names=names):
                with zipfile.ZipFile(self.archive, "w") as zf:
                    for name in names:
                        zf.writestr(name, b"x")
                with self.assertRaises(ValueError):
                    bundle.restore_bundle(self.archive, self.root / "new")
        self.create_after_removal()
        data = bytearray(self.archive.read_bytes())
        data[-12:-10] = (1).to_bytes(2, "little")
        self.archive.write_bytes(data)
        with self.assertRaises(ValueError):
            bundle.verify_bundle(self.archive)
        self.assertFalse((self.root / "escaped").exists())
        self.assertFalse((self.root / "new").exists())

    def test_refuses_vcs_entries_at_any_depth_even_with_matching_inventory(self):
        for name in (".Git/config", "copy/.hG/state", "docs/.SvN", "copy/git~1/config",
                     ".g\u200cit/HEAD"):
            with self.subTest(name=name):
                with zipfile.ZipFile(self.archive, "w") as zf:
                    data = b"metadata"
                    manifest = {"version": 1, "files": [{
                        "path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    }]}
                    zf.writestr(name, data)
                    zf.writestr(bundle.MANIFEST, json.dumps(manifest))
                with self.assertRaisesRegex(ValueError, "version-control"):
                    bundle.restore_bundle(self.archive, self.root / "new")
                self.assertFalse((self.root / "new").exists())

    def test_underreported_member_count_fails_before_allocating_zip_members(self):
        self.create()
        data = bytearray(self.archive.read_bytes())
        data[-14:-10] = bytes([1, 0, 1, 0])
        self.archive.write_bytes(data)
        with patch.object(bundle.zipfile, "ZipFile", side_effect=AssertionError("allocated")), \
                self.assertRaisesRegex(ValueError, "count mismatch"):
            bundle.verify_bundle(self.archive)

    def create_after_removal(self):
        self.archive.unlink()
        self.create()

    def test_refuses_link_special_or_large_members(self):
        entry = zipfile.ZipInfo("linked")
        entry.create_system = 3
        entry.external_attr = 0o120777 << 16
        with zipfile.ZipFile(self.archive, "w") as zf:
            zf.writestr(entry, b"elsewhere")
        with self.assertRaisesRegex(ValueError, "unsupported"):
            bundle.verify_bundle(self.archive)
        self.create_after_removal()
        with patch.object(bundle, "MAX_FILE_BYTES", 10), self.assertRaisesRegex(ValueError, "byte limits"):
            bundle.verify_bundle(self.archive)

    def test_requires_trusted_id_and_separate_output(self):
        for candidate in ("", "3" * 64):
            with self.assertRaises(ValueError):
                bundle.create_bundle(self.site, self.archive, candidate)
        with self.assertRaises(ValueError):
            bundle.create_bundle(self.site, self.site / "self.zip", self.candidate)
        self.assertFalse(self.archive.exists())

    def test_source_and_destination_links_refused(self):
        try:
            alias = self.root / "alias"
            alias.symlink_to(self.site, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable for this account")
        with self.assertRaises(ValueError):
            bundle.create_bundle(alias, self.archive, self.candidate)
        self.create()
        with self.assertRaises(ValueError):
            bundle.restore_bundle(self.archive, alias / "restored")
        self.archive.unlink()
        (self.site / "copied").symlink_to(self.site / "index.html")
        with self.assertRaises(ValueError):
            self.create()


if __name__ == "__main__":
    unittest.main()
