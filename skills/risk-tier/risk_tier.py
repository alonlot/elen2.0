#!/usr/bin/env python3
"""Risk tier of a change, from path rules. Deterministic: the model does not decide.

Usage:
  risk_tier.py [--rules FILE] [--base REF] [FILE ...]

With FILE arguments: the tier of these files (for example the planned files).
Without: the files that changed against --base (default: the merge base with origin/HEAD,
else HEAD), plus the changes that are not committed.

Rules file (default: <repo>/.claude/risk-tiers): one rule on each line, "<tier> <glob>".
Tiers: high, medium, low. "**" matches folders too, "*" matches in one folder only.
The highest tier of all files wins. A file that no rule matches is low.

Output: JSON {"tier", "rules_file", "files": [{"path", "tier", "rule"}]}.
tier is "unknown" when there is no rules file. Exit code 0, or 2 on a bad rules file.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

TIERS = {"low": 0, "medium": 1, "high": 2}


def glob_regex(glob: str) -> re.Pattern:
    out, i = [], 0
    while i < len(glob):
        c = glob[i]
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if glob.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        out.append("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c))
        i += 1
    return re.compile("".join(out) + r"\Z")


def read_rules(path: Path) -> list[tuple[str, str, re.Pattern]]:
    rules = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2 or parts[0] not in TIERS:
            raise ValueError(f"{path}:{n}: write '<high|medium|low> <glob>', not {line!r}")
        rules.append((parts[0], parts[1], glob_regex(parts[1].lstrip("/"))))
    return rules


def tier_of(path: str, rules) -> tuple[str, str]:
    best, rule = "low", ""
    for tier, glob, rx in rules:
        if rx.match(path) and TIERS[tier] > TIERS[best]:
            best, rule = tier, f"{tier} {glob}"
    return best, rule


def git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 else ""


def changed_files(root: Path, base: str | None) -> list[str]:
    if not base:
        base = git(root, "merge-base", "HEAD", "origin/HEAD").strip() or "HEAD"
    names = git(root, "diff", "--name-only", base).splitlines()
    names += git(root, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted(set(n for n in names if n))


def main(argv: list[str]) -> int:
    rules_file, base, files = None, None, []
    it = iter(argv)
    for a in it:
        if a == "--rules":
            rules_file = Path(next(it))
        elif a == "--base":
            base = next(it)
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            files.append(a)
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip() or Path.cwd())
    rules_file = rules_file or root / ".claude" / "risk-tiers"
    if not files:
        files = changed_files(root, base)
    files = [Path(f).resolve().relative_to(root.resolve()).as_posix() if Path(f).is_absolute() else f
             for f in files]
    if not rules_file.is_file():
        print(json.dumps({"tier": "unknown", "rules_file": str(rules_file),
                          "files": [{"path": f, "tier": "unknown", "rule": ""} for f in files],
                          "message": "No rules file. Ask the human for the tier, and to add the rules file."}))
        return 0
    try:
        rules = read_rules(rules_file)
    except ValueError as e:
        print(json.dumps({"tier": "unknown", "rules_file": str(rules_file), "error": str(e)}))
        return 2
    rows = []
    for f in files:
        tier, rule = tier_of(f, rules)
        rows.append({"path": f, "tier": tier, "rule": rule})
    top = max((r["tier"] for r in rows), key=TIERS.get, default="low")
    print(json.dumps({"tier": top, "rules_file": str(rules_file), "files": rows}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
