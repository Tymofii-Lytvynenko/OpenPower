"""Unified cross-platform Python Quality Harness entry point."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_RUFF_SELECT = "E4,E9,F821,TID251,TID252"
CHANGED_RUFF_SELECT = "E7,I,B,C901,S,BLE,UP,SIM,C4,RET,PGH,PERF"


def _venv_env() -> dict[str, str]:
    env = os.environ.copy()
    scripts_dir = str(Path(sys.executable).resolve().parent)
    env["PATH"] = scripts_dir + os.pathsep + env.get("PATH", "")
    return env


def _run(cmd: list[str], *, check: bool = False) -> int:
    print(f"+ {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=ROOT, env=_venv_env(), check=False)  # noqa: S603 -- trusted argv list, shell=False
    if check and result.returncode != 0:
        raise SystemExit(result.returncode)
    return result.returncode


def _changed_python_files(base_ref: str = "HEAD") -> list[str]:
    files: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", base_ref],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ):
        proc = subprocess.run(  # noqa: S603 -- fixed git argv list, shell=False
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                path = line.strip()
                if path.endswith(".py") and (ROOT / path).is_file():
                    files.add(path)
    return sorted(files)


def _repowise_cmd(*args: str) -> list[str] | None:
    exe = shutil.which("repowise", path=_venv_env().get("PATH"))
    if not exe:
        return None
    return [exe, *args]


def cmd_fix(paths: list[str]) -> int:
    targets = paths or _changed_python_files()
    if not targets:
        print("No changed Python files to fix.")
        return 0
    rc = _run([sys.executable, "-m", "ruff", "check", "--fix", *targets])
    if rc != 0:
        return rc
    return _run([sys.executable, "-m", "ruff", "format", *targets])


def cmd_check_fast(paths: list[str]) -> int:
    targets = paths or _changed_python_files()
    if targets:
        rc = _run(
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--select",
                CHANGED_RUFF_SELECT,
                *targets,
            ]
        )
        if rc != 0:
            return rc
        rc = _run([sys.executable, "-m", "ruff", "format", "--check", *targets])
        if rc != 0:
            return rc
    rc = _run([sys.executable, "-m", "basedpyright"])
    if rc != 0:
        return rc
    impacted = _repowise_cmd("impacted-tests")
    if impacted:
        _run(impacted)
    return _run([sys.executable, "-m", "pytest", "tests/architecture", "-q"])


def cmd_check(paths: list[str]) -> int:
    rc = _run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            REPO_RUFF_SELECT,
            "src",
            "modules",
            "main.py",
        ]
    )
    if rc != 0:
        return rc
    targets = paths or _changed_python_files()
    if targets:
        rc = _run(
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--select",
                CHANGED_RUFF_SELECT,
                *targets,
            ]
        )
        if rc != 0:
            return rc
        rc = _run([sys.executable, "-m", "ruff", "format", "--check", *targets])
        if rc != 0:
            return rc
    rc = _run([sys.executable, "-m", "basedpyright"])
    if rc != 0:
        return rc
    rc = _run([sys.executable, "-m", "tools.architecture_check"])
    if rc != 0:
        return rc
    for gate in ("health", "security"):
        cmd = _repowise_cmd(gate, "check")
        if cmd:
            rc = _run(cmd)
            if rc != 0:
                return rc
    return 0


def cmd_test(extra: list[str]) -> int:
    return _run([sys.executable, "-m", "pytest", *extra])


def cmd_coverage(extra: list[str]) -> int:
    rc = _run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--cov",
            "--cov-branch",
            "--cov-context=test",
            "--cov-report=xml:coverage.xml",
            *extra,
        ]
    )
    if rc != 0:
        return rc
    add_cmd = _repowise_cmd("coverage", "add", "coverage.xml")
    if add_cmd:
        return _run(add_cmd)
    return 0


def cmd_security(_: list[str]) -> int:
    sec_cmd = _repowise_cmd("security", "check")
    if sec_cmd:
        rc = _run(sec_cmd)
        if rc != 0:
            return rc
    return _run([sys.executable, "-m", "pip_audit"])


def cmd_verify(paths: list[str]) -> int:
    rc = cmd_check(paths)
    if rc != 0:
        return rc
    return cmd_test([])


def cmd_audit(paths: list[str]) -> int:
    rc = cmd_verify(paths)
    if rc != 0:
        return rc
    rc = cmd_coverage([])
    if rc != 0:
        return rc
    rc = cmd_security([])
    if rc != 0:
        return rc
    drift_cmd = _repowise_cmd("doc-drift", "--check")
    if drift_cmd:
        return _run(drift_cmd)
    return 0


COMMANDS = {
    "fix": cmd_fix,
    "check-fast": cmd_check_fast,
    "check": cmd_check,
    "test": cmd_test,
    "coverage": cmd_coverage,
    "security": cmd_security,
    "verify": cmd_verify,
    "audit": cmd_audit,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenPower Python Quality Harness")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument(
        "args", nargs="*", help="Optional target paths or pytest arguments"
    )
    parsed = parser.parse_args(argv)
    return COMMANDS[parsed.command](parsed.args)


if __name__ == "__main__":
    raise SystemExit(main())
