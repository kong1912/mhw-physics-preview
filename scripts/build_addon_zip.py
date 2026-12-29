#!/usr/bin/env python3
"""Build a deterministic legacy-layout Blender add-on zip.

Source: ``blender_addon/mhw_physics_preview/``
Output: ``dist/mhw_physics_preview-<version>.zip`` (or ``<--out DIR>/...``)

The version comes from ``bl_info["version"]`` (tuple -> ``MAJOR.MINOR.PATCH``)
in the package ``__init__.py``; if that is missing, a ``__version__`` string is
used instead. The zip has a single top-level folder ``mhw_physics_preview/``
holding all package files (including ``blender_manifest.toml`` if present),
sorted relative paths, fixed timestamp 2020-01-01 00:00:00, fixed permissions,
and excludes ``__pycache__``, ``*.pyc``, ``*.pyo`` and ``.DS_Store``.

Prints two lines to stdout:
  OUTPUT: <path>
  SHA256: <hex digest of the zip>
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import os
import pathlib
import sys
import zipfile

__version__ = "1.0.0"

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = "mhw_physics_preview"
SOURCE_DIR = ROOT / "blender_addon" / PACKAGE
DEFAULT_OUT_DIR = ROOT / "dist"
FIXED_DATE = (2020, 1, 1, 0, 0, 0)
EXCLUDED_DIRS = {"__pycache__"}
EXCLUDED_NAMES = {".DS_Store"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo")


def read_version(init_path: pathlib.Path) -> str:
    tree = ast.parse(init_path.read_text(encoding="utf-8"), filename=str(init_path))
    bl_info_version: tuple | list | None = None
    dunder_version: str | None = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
            value = node.value
        else:
            continue
        if value is None:
            continue
        if "bl_info" in targets and isinstance(value, ast.Dict):
            for k, v in zip(value.keys, value.values):
                if isinstance(k, ast.Constant) and k.value == "version":
                    try:
                        parsed = ast.literal_eval(v)
                    except (ValueError, SyntaxError):
                        parsed = None
                    if isinstance(parsed, (tuple, list)) and parsed:
                        bl_info_version = parsed
        elif "__version__" in targets and isinstance(value, ast.Constant) and isinstance(value.value, str):
            dunder_version = value.value

    if bl_info_version is not None:
        nums = [int(x) for x in bl_info_version]
        while len(nums) < 3:
            nums.append(0)
        return ".".join(str(x) for x in nums[:3])
    if dunder_version:
        return dunder_version.strip()
    raise ValueError(f"no bl_info['version'] or __version__ found in {init_path}")


def collect_files(source_dir: pathlib.Path) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in source_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(source_dir)
        if any(part in EXCLUDED_DIRS for part in rel.parts[:-1]):
            continue
        if rel.name in EXCLUDED_NAMES or rel.name.endswith(EXCLUDED_SUFFIXES):
            continue
        files.append(rel)
    files.sort(key=lambda p: p.as_posix())
    return files


def build_zip(source_dir: pathlib.Path, out_path: pathlib.Path) -> str:
    files = collect_files(source_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for rel in files:
                data = (source_dir / rel).read_bytes()
                arcname = f"{PACKAGE}/{rel.as_posix()}"
                zi = zipfile.ZipInfo(arcname, date_time=FIXED_DATE)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.create_system = 3
                zi.external_attr = 0o100644 << 16
                zf.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        os.replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return hashlib.sha256(out_path.read_bytes()).hexdigest()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="build_addon_zip.py",
        description="Build a deterministic legacy-layout zip of the mhw_physics_preview Blender add-on.",
    )
    p.add_argument(
        "--out",
        type=pathlib.Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory (default: <repo>/dist).",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not SOURCE_DIR.is_dir():
        print(f"ERROR: source directory not found: {SOURCE_DIR}", file=sys.stderr)
        return 1
    init_path = SOURCE_DIR / "__init__.py"
    if not init_path.is_file():
        print(f"ERROR: package __init__.py not found: {init_path}", file=sys.stderr)
        return 1
    try:
        version = read_version(init_path)
    except (OSError, SyntaxError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    out_dir = args.out if args.out.is_absolute() else (pathlib.Path.cwd() / args.out)
    out_path = out_dir / f"{PACKAGE}-{version}.zip"
    try:
        digest = build_zip(SOURCE_DIR, out_path)
    except OSError as exc:
        print(f"ERROR: cannot build zip: {exc}", file=sys.stderr)
        return 1
    print(f"OUTPUT: {out_path}")
    print(f"SHA256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
