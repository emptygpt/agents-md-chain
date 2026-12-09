#!/usr/bin/env python3
"""Explain the Codex startup instruction chain for one local directory."""

import argparse
import errno
import json
import os
from pathlib import Path
import stat

STANDARD_NAMES = ("AGENTS.override.md", "AGENTS.md")
DEFAULT_BYTES = 32 * 1024


def filename(value):
    if value in {"", ".", ".."} or any(c in value for c in "/\x00"):
        raise argparse.ArgumentTypeError("expected a single filename")
    if os.name == "nt" and any(c in value for c in "\\:"):
        raise argparse.ArgumentTypeError("expected a single filename")
    return value


def file_size(path):
    try:
        meta = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:  # symlink loop: not a usable file
            return None
        raise
    return meta.st_size if stat.S_ISREG(meta.st_mode) else None


def has_text(data):
    # Match Rust str::trim (Unicode White_Space).
    whitespace = "\t\n\v\f\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004"
    whitespace += "\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    return bool(data.decode("utf-8", errors="replace").strip(whitespace))


def inspect_chain(cwd, codex_home, max_bytes, markers, fallbacks, untrusted):
    ancestors = [cwd, *cwd.parents]
    root = next((p for p in ancestors if any((p / m).exists() for m in markers)), None)
    project_dirs = ancestors[: ancestors.index(root) + 1] if root is not None else [cwd]
    project_names = tuple(dict.fromkeys((*STANDARD_NAMES, *fallbacks)))
    remaining = max_bytes
    loaded = []
    rows = []
    layers = [("global", codex_home, STANDARD_NAMES)]
    layers.extend(("project", directory, project_names) for directory in reversed(project_dirs))

    for scope, directory, names in layers:
        global_scope = scope == "global"
        selected = None
        found = False
        for name in names:
            path = directory / name
            size = file_size(path)
            if size is None:
                continue
            found = True
            included = 0
            if not global_scope and untrusted:
                status = "untrusted"
            elif selected is not None:
                status = "shadowed"
            else:
                if not global_scope:
                    selected = path
                if not global_scope and remaining == 0:
                    status = "disabled" if max_bytes == 0 else "budget-exhausted"
                else:
                    try:
                        with path.open("rb") as stream:
                            data = stream.read() if global_scope else stream.read(remaining)
                    except PermissionError:
                        rows.append(dict(scope=scope, path=str(path), status="unreadable",
                                         file_bytes=size, loaded_bytes=0,
                                         remaining_project_bytes=remaining, shadowed_by=None))
                        continue
                    if has_text(data):
                        selected = path
                        included = len(data)
                        status = "truncated" if included < size else "loaded"
                        if not global_scope:
                            remaining -= included
                        loaded.append(str(path))
                    else:
                        status = "blank-prefix" if len(data) < size else "blank"
            rows.append(dict(scope=scope, path=str(path), status=status, file_bytes=size,
                             loaded_bytes=included, remaining_project_bytes=remaining,
                             shadowed_by=str(selected) if status == "shadowed" else None))
        if not found:
            rows.append(dict(scope=scope, path=str(directory), status="missing",
                             file_bytes=None, loaded_bytes=0, remaining_project_bytes=remaining,
                             shadowed_by=None))

    return dict(cwd=str(cwd), project_root=str(root) if root is not None else None,
                max_project_bytes=max_bytes, remaining_project_bytes=remaining,
                load_order=loaded, rows=rows)


def print_chain(result):
    root = result["project_root"] or "none (working directory only)"
    print(f"Project root: {root}")
    print(f"{'Scope':8} {'Status':16} {'File B':>7} {'Loaded B':>8} {'Left B':>7}  Path")
    for row in result["rows"]:
        size = row["file_bytes"] if row["file_bytes"] is not None else "-"
        path = row["path"]
        if row["shadowed_by"]:
            path += f" (by {Path(row['shadowed_by']).name})"
        print(f"{row['scope']:8} {row['status']:16} {size:>7} {row['loaded_bytes']:8} "
              f"{row['remaining_project_bytes']:7}  {path}")
    print(f"Project budget: {result['remaining_project_bytes']}/{result['max_project_bytes']} B left")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--codex-home", type=Path,
                        default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
                        help="global instruction directory (default: CODEX_HOME or ~/.codex)")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_BYTES,
                        help="project_doc_max_bytes (default: 32768)")
    parser.add_argument("--fallback", type=filename, action="append", default=[],
                        help="project_doc_fallback_filenames, one name per flag in order")
    root_options = parser.add_mutually_exclusive_group()
    root_options.add_argument("--root-marker", type=filename, action="append",
                              help="replace the default .git project_root_markers; repeat as needed")
    root_options.add_argument("--cwd-only", action="store_true",
                              help="model project_root_markers = []")
    parser.add_argument("--untrusted", action="store_true", help="skip project instructions")
    parser.add_argument("--json", action="store_true", help="output structured JSON")
    args = parser.parse_args()
    if args.max_bytes < 0:
        parser.error("--max-bytes must be nonnegative")
    try:
        try:
            cwd = args.directory.expanduser().resolve(strict=True)
        except FileNotFoundError:
            parser.error(f"directory not found: {args.directory} "
                         "(pass the directory where you start Codex; "
                         "path/to/working-directory in the README is a placeholder)")
        if not cwd.is_dir():
            parser.error(f"not a directory: {cwd}")
        codex_home = args.codex_home.expanduser().absolute()
        markers = [] if args.cwd_only else args.root_marker or [".git"]
        result = inspect_chain(cwd, codex_home, args.max_bytes, markers, args.fallback,
                               args.untrusted)
    except (OSError, RuntimeError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_chain(result)


if __name__ == "__main__":
    main()
