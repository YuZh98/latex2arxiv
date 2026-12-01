"""Build a flat archive view without changing files in the project tree."""

import os
import re
from pathlib import Path
from typing import Iterable


def _candidate_names(root: Path, files: list[Path]) -> dict[Path, str]:
    """Map files to unique root-level names, preserving root-level names."""
    names = {path: path.name for path in files if path.parent == root}
    used = set(names.values())

    for path in sorted((p for p in files if p.parent != root), key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root)
        candidate = path.name
        if candidate in used:
            prefix = "_".join(rel.parts[:-1])
            candidate = f"{prefix}_{path.name}"
        base = candidate
        index = 2
        while candidate in used:
            candidate = f"{Path(base).stem}_{index}{Path(base).suffix}"
            index += 1
        names[path] = candidate
        used.add(candidate)
    return names


def _path_variants(path: str) -> set[str]:
    variants = {path}
    if path and not path.startswith("../") and not path.startswith("./"):
        variants.add(f"./{path}")
    suffix = Path(path).suffix
    if suffix:
        without_suffix = path[: -len(suffix)]
        variants.add(without_suffix)
        if without_suffix and not without_suffix.startswith("../") and not without_suffix.startswith("./"):
            variants.add(f"./{without_suffix}")
    return variants


def _rewrite_references(
    source: str,
    source_path: Path,
    root: Path,
    files: list[Path],
    names: dict[Path, str],
) -> str:
    replacements: dict[str, str] = {}
    ambiguous: set[str] = set()
    directories: set[Path] = set()

    for path in files:
        rel_path = path.relative_to(root)
        if path.parent != root:
            parent = rel_path.parent
            while parent != Path("."):
                directories.add(parent)
                parent = parent.parent

        old_paths = {
            rel_path.as_posix(),
            Path(os.path.relpath(path, source_path.parent)).as_posix(),
        }
        for old_path in old_paths:
            for variant in _path_variants(old_path):
                replacement = names[path]
                if path.suffix.lower() in {".cls", ".sty"} and Path(variant).suffix.lower() != path.suffix.lower():
                    replacement = Path(replacement).stem
                if variant == replacement:
                    continue
                if variant in ambiguous:
                    continue
                previous = replacements.get(variant)
                if previous is not None and previous != replacement:
                    replacements.pop(variant)
                    ambiguous.add(variant)
                elif variant not in replacements:
                    replacements[variant] = replacement

    for directory in directories:
        old_paths = {
            directory.as_posix().rstrip("/") + "/",
            Path(os.path.relpath(root / directory, source_path.parent)).as_posix().rstrip("/") + "/",
        }
        for old_path in old_paths:
            for variant in _path_variants(old_path):
                replacements.setdefault(variant, "./")

    for old_path, new_path in sorted(replacements.items(), key=lambda item: len(item[0]), reverse=True):
        pattern = re.compile(r"(?<![\w./-])" + re.escape(old_path) + r"(?![\w./-])")
        source = pattern.sub(lambda _match, replacement=new_path: replacement, source)
    return source


def collapse_subfolders(root: Path, files: Iterable[Path]) -> tuple[dict[str, bytes], dict[Path, str]]:
    """Return flat ZIP members and their source-path mapping without mutating files.

    Nested paths are renamed to unique root-level names. References in UTF-8
    text files are updated in the returned bytes; binary files are copied as-is.
    """
    file_list = sorted((path for path in files if path.is_file()), key=lambda p: p.relative_to(root).as_posix())
    names = _candidate_names(root, file_list)
    members: dict[str, bytes] = {}

    for path in file_list:
        content = path.read_bytes()
        if b"\0" not in content:
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                pass
            else:
                content = _rewrite_references(text, path, root, file_list, names).encode("utf-8")
        members[names[path]] = content

    return members, names
