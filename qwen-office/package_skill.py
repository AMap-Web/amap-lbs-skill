#!/usr/bin/env python3
"""Package the standalone Skill with the outer directory required by QwenWork."""
import json
import hashlib
from pathlib import Path
import re
import stat
import struct
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ICON = "assets/icon.png"
ALLOWED = {".md", ".py", ".json", ".html", ".txt", ".tsv", ".geojson", ".csv", ".svg"}


def collect(root):
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {relative}")
        if path.is_file():
            if path.suffix not in ALLOWED and relative.as_posix() != ICON:
                raise ValueError(f"Unexpected file type: {relative}")
            yield relative.as_posix(), path.read_bytes()


def validate_icon(data):
    if (len(data) < 33 or len(data) > 2_000_000
            or not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            or struct.unpack_from(">II", data, 16) != (240, 240)):
        raise ValueError("Skill icon must be a 240 × 240 PNG of at most 2 MB")


def write_archive(files, name, dest):
    members = {f"{name}/{path}": data for path, data in files.items()}
    with ZipFile(dest, "w") as archive:
        for path, data in sorted(members.items()):
            info = ZipInfo(path, date_time=(2026, 11, 18, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, data)
    with ZipFile(dest) as archive:
        if (archive.testzip() or archive.namelist() != sorted(members)
                or any(archive.read(path) != data for path, data in members.items())):
            raise ValueError("Skill archive failed readback")


def main():
    root = Path(__file__).resolve().parent
    source = root / "qianyu-spatial-analysis"
    files = dict(collect(source))
    text = files["SKILL.md"].decode()
    frontmatter = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if frontmatter is None:
        raise ValueError("SKILL.md must start with a metadata block")
    fields = dict(re.findall(r"^([\w-]+):[ \t]+(.+)$", frontmatter.group(1), re.M))
    name = fields.get("name", "")
    version = fields.get("version", "").strip('"')
    if name != source.name or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64:
        raise ValueError("SKILL.md.name must match the lowercase Skill directory name")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Missing or invalid Skill version")
    if any(not fields.get(field) for field in ("displayName", "name_zh", "description", "description_en")):
        raise ValueError("Skill requires a Chinese name and both localized descriptions")
    if fields["displayName"] != fields["name_zh"] or len(fields["displayName"]) > 255:
        raise ValueError("Inconsistent Skill display names")
    if len(text[frontmatter.end():].encode()) > 64 * 1024:
        raise ValueError("SKILL.md body exceeds the market preview limit")
    if len(files) >= 1000:
        raise ValueError("Standalone Skill ZIP requires fewer than 1000 entries")
    validate_icon(files[ICON])

    display_name = fields["displayName"]
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', display_name) or display_name.endswith((".", " ")):
        raise ValueError("Skill display name contains characters that are not valid in a ZIP filename")
    archive = source.parent / f"{display_name}.zip"
    with tempfile.TemporaryDirectory(prefix=".qianyu-skill-", dir=archive.parent) as scratch:
        package = Path(scratch) / archive.name
        write_archive(files, name, package)
        if package.stat().st_size > 10_000_000:
            raise ValueError("Standalone Skill ZIP exceeds 10 MB")
        package.replace(archive)
    print(json.dumps({"archive": str(archive), "entries": len(files),
                      "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}))


if __name__ == "__main__":
    main()
