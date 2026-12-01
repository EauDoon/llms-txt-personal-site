"""Verify, inspect, or restore an offline publication ZIP. No network or extraction hooks."""
import argparse
import hashlib
import json
import os
import re
import stat
import struct
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path

from build import is_link_like
from build_inventory import MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES, descendants
from version import __version__

MANIFEST = "content-manifest.json"
# The site budget excludes its generated manifest. ZIP headers also have a limit.
MAX_ARCHIVE = MAX_TOTAL_BYTES + MAX_FILE_BYTES + 16 * 1024 * 1024
MAX_DIRECTORY = 8 * 1024 * 1024
VCS_NAMES = {".git", ".hg", ".svn"}
DOS_VCS_ALIAS = re.compile(r"(?:git|hg|svn)~[1-9][0-9]*")
DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$)(?:\.|$)", re.I)


def check_names(names):
    """Reject names that could overwrite another member on a supported filesystem."""
    entries = {}
    for name in names:
        parts = name.split("/")
        if len(name.encode("utf-8")) > 1024 or len(parts) > 32:
            raise ValueError("bundle path exceeds length or depth limit")
        for i, part in enumerate(parts, 1):
            if (not part or part in (".", "..") or part.endswith((" ", ".")) or DEVICE.fullmatch(part.partition(".")[0].rstrip(" "))
                    or any(c in '<>:"\\|?*' or ord(c) < 32 or ord(c) == 127 for c in part)):
                raise ValueError("unsafe bundle member name")
            # HFS ignores format controls in certain names; Windows may resolve
            # a DOS alias to the same directory. Check each path component.
            folded = "".join(c for c in part.casefold() if unicodedata.category(c) != "Cf")
            if folded in VCS_NAMES or DOS_VCS_ALIAS.fullmatch(folded):
                raise ValueError("version-control metadata is not a publication asset")
            prefix = "/".join(parts[:i])
            key = unicodedata.normalize("NFC", prefix).casefold()
            entry = (prefix, i == len(parts))
            if key in entries and (entry != entries[key] or entry[1]):
                raise ValueError("colliding bundle member: " + name)
            entries[key] = entry


def check_manifest(manifest_bytes, records, expected_id, *, include_site=False):
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    if expected_id is not None and expected_id != digest:
        raise ValueError("bundle differs from the expected candidate ID")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid content manifest") from exc
    if (not isinstance(manifest, dict) or type(manifest.get("version")) is not int
            or manifest["version"] != 1 or not isinstance(manifest.get("files"), list)):
        raise ValueError("unsupported content manifest")
    declared = {}
    for item in manifest["files"]:
        if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                or type(item.get("bytes")) is not int or not isinstance(item.get("sha256"), str)
                or item["path"] in declared):
            raise ValueError("invalid or repeated manifest record")
        declared[item["path"]] = (item["bytes"], item["sha256"])
    if declared != {name: record for name, record in records.items() if name != MANIFEST}:
        raise ValueError("content manifest does not match the bundle files")
    result = {"version": 1, "candidate_id": digest, "files": {p: r[1] for p, r in sorted(records.items())}}
    if include_site:
        result["site"] = manifest.get("site")
    return result


def check_location(path):
    path = Path(path).absolute()
    if ".." in path.parts or any(os.path.lexists(part) and is_link_like(part) for part in (path, *path.parents)):
        raise ValueError("refusing traversal or link-like filesystem path")
    # Compare physical locations only after checking the caller's original spelling.
    # Resolving the existing parent expands Windows 8.3 aliases for new outputs.
    if not path.exists() and path.parent.is_dir():
        return path.parent.resolve(strict=True) / path.name
    return path.resolve(strict=False)


def create_bundle(site, target, candidate_id):
    """Bind every packed byte to the approved candidate. Create the target exclusively."""
    site, target = check_location(site), check_location(target)
    if not site.is_dir() or target.is_relative_to(site):
        raise ValueError("choose a candidate directory and an archive outside it")
    if not isinstance(candidate_id, str) or not re.fullmatch("[0-9a-f]{64}", candidate_id):
        raise ValueError("an approved SHA-256 candidate ID is required")
    if os.path.lexists(target):
        raise FileExistsError(target)
    sources = []
    for path in descendants(site):
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("bundle source must be a regular file")
        sources.append((path.relative_to(site).as_posix(), path))
    if len(sources) > MAX_FILES + 1:
        raise ValueError("bundle has too many files")
    check_names(name for name, _ in sources)
    with tempfile.TemporaryDirectory(prefix=".bundle-", dir=target.parent) as tmp:
        packed = Path(tmp) / "publication.zip"
        total = 0
        with zipfile.ZipFile(packed, "x", allowZip64=False) as archive:
            for name, path in sorted(sources):
                with path.open("rb") as source:
                    content = source.read(MAX_FILE_BYTES + 1)
                if name != MANIFEST:
                    total += len(content)
                if len(content) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                    raise ValueError("bundle exceeds site byte limits")
                # ZIP_STORED avoids compressor-version differences. Normalize metadata
                # across platforms, source modification times, owners and umasks.
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(info, content)
        receipt = verify_bundle(packed, candidate_id)
        os.link(packed, target)  # expose a completed file only, never overwrite
    return receipt


def check_directory_bounds(stream):
    # Preflight the small fixed ZIP end record before ZipFile allocates its member
    # list. The publication format uses a single disk, no ZIP64 and no ZIP comment.
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    if size < 22 or size > MAX_ARCHIVE:
        raise ValueError("invalid publication ZIP size")
    stream.seek(-22, os.SEEK_END)
    sig, disk, start, count, total, length, offset, comment = struct.unpack("<4s4H2IH", stream.read(22))
    if (sig != b"PK\x05\x06" or disk or start or count != total or not 1 <= total <= MAX_FILES + 1
            or length > MAX_DIRECTORY or offset + length + 22 != size or comment):
        raise ValueError("unsupported or oversized publication ZIP directory")
    # Count real directory entries before letting ZipFile instantiate them. A
    # forged end record can understate the count even within a small ZIP.
    stream.seek(offset)
    end = offset + length
    for _ in range(total):
        header = stream.read(46)
        if len(header) != 46 or header[:4] != b"PK\x01\x02":
            raise ValueError("invalid publication ZIP member directory")
        name, extra, note = struct.unpack_from("<3H", header, 28)
        if not 1 <= name <= 1024 or stream.seek(name + extra + note, os.SEEK_CUR) > end:
            raise ValueError("invalid publication ZIP member directory")
    if stream.tell() != end:
        raise ValueError("ZIP file count mismatch")
    return total


def inspect_bundle(path, expected_id, destination=None, *, include_site=False):
    path = check_location(path)
    if not path.is_file():
        raise ValueError("bundle must be a regular file")
    records = {}
    total = 0
    manifest = None
    try:
        with path.open("rb") as stream:
            count = check_directory_bounds(stream)
            with zipfile.ZipFile(stream) as archive:
                infos = archive.infolist()
                if len(infos) != count:
                    raise ValueError("ZIP file count mismatch")
                check_names(info.orig_filename for info in infos)
                for info in infos:
                    name = info.orig_filename
                    mode = info.external_attr >> 16
                    if (name != info.filename or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                            or info.external_attr & 0x10 or info.flag_bits & ~0x800
                            or info.compress_type != zipfile.ZIP_STORED or info.compress_size != info.file_size):
                        raise ValueError("unsupported publication ZIP member")
                    if name != MANIFEST:
                        total += info.file_size
                    if info.file_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                        raise ValueError("bundle exceeds site byte limits")
                    content = archive.read(info)
                    records[name] = (len(content), hashlib.sha256(content).hexdigest())
                    if name == MANIFEST:
                        manifest = content
                    if destination is not None:
                        member = destination / name
                        member.parent.mkdir(parents=True, exist_ok=True)
                        with member.open("xb") as output:
                            output.write(content)
    except (zipfile.BadZipFile, NotImplementedError, UnicodeError) as exc:
        raise ValueError("invalid publication ZIP") from exc
    if manifest is None:
        raise ValueError("missing content manifest")
    return check_manifest(manifest, records, expected_id, include_site=include_site)


def verify_bundle(path, expected_id=None):
    """Return the complete verified path/hash inventory including the manifest."""
    return inspect_bundle(path, expected_id)


def restore_bundle(path, target, expected_id=None):
    """Stage and verify the whole archive before installing into a fresh directory."""
    target = check_location(target)
    if os.path.lexists(target):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=target.parent) as tmp:
        staged = Path(tmp) / "site"
        staged.mkdir()
        receipt = inspect_bundle(path, expected_id, staged)
        if os.path.lexists(target):
            raise FileExistsError(target)
        staged.rename(target)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog="For rollback planning and local tree readback, use publication_rollback.py.")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("verify", "list", "restore"):
        action = commands.add_parser(command)
        action.add_argument("bundle", type=Path)
        action.add_argument("--expected-id", help="compare with a separately obtained approval digest")
        if command == "restore":
            action.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "restore":
            result = restore_bundle(args.bundle, args.destination, args.expected_id)
        else:
            result = verify_bundle(args.bundle, args.expected_id)
    except (OSError, ValueError) as exc:
        print("Bundle failed: %s" % exc, file=sys.stderr)
        return 1
    if args.command == "list":
        print(json.dumps(result, sort_keys=True))
    else:
        print("%s  %d verified files" % (result["candidate_id"], len(result["files"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
