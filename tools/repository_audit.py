"""Collect and verify a file ledger for a Repowise-assisted repository audit."""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import shutil
import subprocess
import tokenize
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

import rtoml

ROOT = Path(__file__).resolve().parents[1]
SHARDS = ("player", "simulation", "platform")
REVIEW_SCOPES = {
    "player": "Desktop entry point, client, rendering, input, UI actions and journeys.",
    "simulation": "Runtime modules, registered systems, game rules and gameplay specifications.",
    "platform": "Engine, IPC, persistence, CLI, tests, policies, distribution and remaining files.",
}
REPOWISE_TARGETS = {
    "player": ("main.py", "src/client", "tests/ui"),
    "simulation": (
        "modules/base/registration.py",
        "modules/base/systems",
        "modules/energy_crisis",
    ),
    "platform": (
        "src/engine",
        "src/server",
        "src/shared",
        "src/core",
        "src/simulation",
        "src/modding",
        "tools/quality.py",
        "pyproject.toml",
    ),
}
BINARY_SUFFIXES = frozenset(
    {
        ".7z",
        ".dll",
        ".exe",
        ".gif",
        ".gz",
        ".ico",
        ".jpeg",
        ".jpg",
        ".mp3",
        ".ogg",
        ".otf",
        ".parquet",
        ".pdf",
        ".png",
        ".tif",
        ".tiff",
        ".ttf",
        ".wav",
        ".webp",
        ".zip",
    }
)
DATA_SUFFIXES = frozenset({".csv", ".json", ".toml", ".tsv", ".txt"})
MARKER = re.compile(r"\b(?:TODO|FIXME|XXX|HACK)\b")
FEATURE = re.compile(r"specs/(\d+)-[^/]+/")
REQUIREMENT = re.compile(r"\b(?:FR|NFR|SC)-\d+\b")


def run_tool(
    name: str, root: Path, *arguments: str, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    executable = shutil.which(name)
    if executable is None:
        raise FileNotFoundError(f"{name} must be available on PATH.")
    # Callers supply fixed subcommands and separate path arguments, never shell text.
    return subprocess.run(  # noqa: S603
        [executable, *arguments], cwd=root, check=check, capture_output=True
    )


def repository_paths(root: Path) -> list[str]:
    raw = run_tool(
        "git", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    ).stdout
    return sorted(set(raw.decode("utf-8").split("\0")) - {""})


def shard_for(relative: str) -> str:
    if relative == "main.py" or relative.startswith(("src/client/", "tests/ui/")):
        return "player"
    feature = FEATURE.match(relative)
    if relative.startswith("modules/") or (
        feature and 101 <= int(feature[1]) <= 118 and int(feature[1]) != 102
    ):
        return "simulation"
    return "platform"


def inventory_reason(relative: str, suffix: str) -> str | None:
    parts = PurePosixPath(relative).parts
    if relative.startswith("user_data/"):
        return "player-data"
    if relative.startswith(".basedpyright/") or relative == "uv.lock":
        return "generated-baseline-or-lock"
    if suffix in BINARY_SUFFIXES:
        return "binary-asset-or-data"
    if parts[0] == "modules" and parts[2:3] == ("data",) and suffix in DATA_SUFFIXES:
        return "module-dataset"
    if suffix in {".csv", ".tsv"}:
        return "tabular-data"
    return None


def python_facts(content: str, relative: str) -> dict[str, Any]:
    tree = ast.parse(content, filename=relative)
    definitions = []
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            definitions.append(
                {"name": node.name, "line": node.lineno, "kind": type(node).__name__}
            )
        elif isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.add("." * node.level + (node.module or ""))
    return {
        "definitions": sorted(definitions, key=lambda item: item["line"]),
        "imports": sorted(imports),
    }


def inspect_file(root: Path, relative: str) -> dict[str, Any]:
    path = root / relative
    record: dict[str, Any] = {
        "path": relative,
        "shard": shard_for(relative),
        "suffix": path.suffix.lower(),
    }
    if not path.exists() and not path.is_symlink():
        return record | {"status": "missing", "reason": "listed-by-git-but-absent"}
    record["bytes"] = path.lstat().st_size
    reason = (
        "symlink-or-gitlink"
        if path.is_symlink() or not path.is_file()
        else inventory_reason(
            relative,
            record["suffix"],
        )
    )
    if reason:
        return record | {"status": "inventory-only", "reason": reason}

    try:
        raw = path.read_bytes()
        record["sha256"] = hashlib.sha256(raw).hexdigest()
        encoding = (
            tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
            if path.suffix == ".py"
            else "utf-8-sig"
        )
        content = raw.decode(encoding)
        lines = content.splitlines()
        record.update(
            lines=len(lines),
            marker_lines=[n for n, line in enumerate(lines, 1) if MARKER.search(line)],
        )
        if path.suffix == ".py":
            record.update(python_facts(content, relative))
        elif path.suffix == ".json":
            if relative.startswith(".vscode/"):
                # VS Code settings accept JSON with comments and trailing commas.
                record["format"] = "jsonc"
            else:
                record["json_kind"] = type(json.loads(content)).__name__
        elif path.suffix == ".toml":
            record["toml_sections"] = sorted(rtoml.loads(content))
        elif path.suffix == ".md":
            record["headings"] = [
                n for n, line in enumerate(lines, 1) if re.match(r"^#{1,6} ", line)
            ]
            if path.name == "spec.md" and FEATURE.match(relative):
                record["requirement_ids"] = sorted(set(REQUIREMENT.findall(content)))
    except (OSError, UnicodeError, SyntaxError, ValueError) as error:
        return record | {
            "status": "inspection-error",
            "reason": type(error).__name__,
            "error_line": getattr(error, "lineno", None),
        }
    return record | {"status": "inspected"}


def write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def capture_repowise(root: Path, output: Path) -> dict[str, int]:
    commands = {
        shard: (
            "context",
            "--no-workspace",
            "--format",
            "json",
            "--include",
            "health",
            *targets,
        )
        for shard, targets in REPOWISE_TARGETS.items()
    }
    commands["health"] = (
        "health",
        "--no-workspace",
        "--format",
        "json",
        "--scope",
        "all",
    )
    codes = {}
    for label, arguments in commands.items():
        result = run_tool("repowise", root, *arguments, check=False)
        (output / f"repowise-{label}.json").write_bytes(result.stdout)
        (output / f"repowise-{label}.stderr.log").write_bytes(result.stderr)
        codes[label] = result.returncode
    return codes


def collect(root: Path, output: Path) -> int:
    output.mkdir(parents=True, exist_ok=True)
    paths = repository_paths(root)
    records = [inspect_file(root, relative) for relative in paths]
    revision = run_tool("git", root, "rev-parse", "HEAD").stdout.decode().strip()
    with (output / "files.jsonl").open("w", encoding="utf-8", newline="\n") as ledger:
        for record in records:
            ledger.write(json.dumps(record, ensure_ascii=False) + "\n")

    for shard in SHARDS:
        shard_paths = [record["path"] for record in records if record["shard"] == shard]
        (output / f"files-{shard}.txt").write_text(
            "\n".join(shard_paths) + "\n", encoding="utf-8"
        )
        assignment = (
            f"# Audit assignment for {shard}\n\n"
            f"Revision `{revision}`. {REVIEW_SCOPES[shard]}\n\n"
            f"Use `files-{shard}.txt`, `files.jsonl`, `specifications.json` and `repowise-{shard}.json` "
            "in this directory. Use Repowise answer, context and search to locate implementation. "
            "Confirm critical behavior against source and tests. Cover every capability family in your shard. "
            "Distinguish direct source checks, test evidence, fixture-only coverage and remaining acceptance. "
            "Keep raw datasets inventory-only. Each finding needs an evidence path, priority and acceptance criterion. "
            f"Write the report as `{shard}.md` next to this assignment.\n"
        )
        (output / f"assignment-{shard}.md").write_text(assignment, encoding="utf-8")

    specifications = [
        {
            "path": record["path"],
            "shard": record["shard"],
            "requirement_ids": record["requirement_ids"],
        }
        for record in records
        if "requirement_ids" in record
    ]
    write_json(output / "specifications.json", specifications)
    summary = {
        "revision": revision,
        "file_count": len(records),
        "statuses": Counter(record["status"] for record in records),
        "shards": {
            shard: Counter(
                record["status"] for record in records if record["shard"] == shard
            )
            for shard in SHARDS
        },
        "inventory_reasons": Counter(
            record["reason"]
            for record in records
            if record["status"] == "inventory-only"
        ),
        "feature_directories": sorted(
            {"/".join(path.split("/")[:2]) for path in paths if FEATURE.match(path)}
        ),
        "repowise_exit_codes": capture_repowise(root, output),
    }
    write_json(output / "inventory.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    return int(any(summary["repowise_exit_codes"].values()))


def verify(root: Path, output: Path) -> int:
    summary = json.loads((output / "inventory.json").read_text(encoding="utf-8"))
    ledger = (output / "files.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in ledger]
    current = [inspect_file(root, relative) for relative in repository_paths(root)]
    revision = run_tool("git", root, "rev-parse", "HEAD").stdout.decode().strip()
    reports = [f"{shard}.md" for shard in SHARDS]
    missing_reports = [
        name
        for name in reports
        if not (output / name).is_file()
        or not (output / name).read_text(encoding="utf-8-sig").strip()
    ]
    valid = (
        records == current
        and summary["file_count"] == len(current)
        and summary["revision"] == revision
    )
    unresolved = [
        record["path"]
        for record in records
        if record["status"] in {"inspection-error", "missing"}
    ]
    repowise_passed = all(
        summary["repowise_exit_codes"].get(label) == 0 for label in (*SHARDS, "health")
    )
    passed = valid and repowise_passed and not missing_reports and not unresolved
    result = {
        "passed": passed,
        "ledger_matches_workspace": valid,
        "file_count": len(current),
        "unresolved_paths": unresolved,
        "missing_reports": missing_reports,
        "repowise_passed": repowise_passed,
    }
    write_json(output / "verification.json", result)
    print(json.dumps(result, ensure_ascii=False))
    return int(not passed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("collect", "verify"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/repository-audit")
    )
    arguments = parser.parse_args()
    root = arguments.root.resolve()
    output = (root / arguments.output).resolve()
    if output.is_relative_to(root):
        check = run_tool(
            "git",
            root,
            "check-ignore",
            "-q",
            "--",
            str(output.relative_to(root)),
            check=False,
        )
        if check.returncode:
            parser.error(
                "Use an ignored output directory or a directory outside the repository."
            )
    stage = collect if arguments.stage == "collect" else verify
    return stage(root, output)


if __name__ == "__main__":
    raise SystemExit(main())
