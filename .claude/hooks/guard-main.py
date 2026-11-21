#!/usr/bin/env python3
"""Claude Code PreToolUse hook: keep agents off main.

Blocks (exit 2, reason on stderr) Bash commands that would:
- commit while the working tree is on main,
- push to main (explicit refspec, or a bare push from main),
- force-push without --force-with-lease.
"""

import json
import re
import subprocess
import sys


def current_branch(cwd: str | None) -> str:
    try:
        out = subprocess.run(
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    if not re.search(r"\bgit\b", cmd):
        return 0
    branch = current_branch(payload.get("cwd"))

    for part in re.split(r"&&|\|\||;|\n", cmd):
        words = part.split()
        if "git" not in words:
            continue
        args = words[words.index("git") + 1 :]
        if not args:
            continue
        sub = args[0]
        if sub == "commit" and branch == "main":
            return block("目前在 main，不可 commit。請先 git switch -c <agent>/<主題>。")
        if sub == "push":
            rest = args[1:]
            if any(is_force(a) for a in rest):
                return block("禁止 --force / -f；改寫自己 branch 歷史時用 --force-with-lease。")
            if any(re.fullmatch(r"\+?(?:[^:\s]*:)?(?:refs/heads/)?main", a) for a in rest):
                return block("不可直接 push 到 main；請 push feature branch 並開 PR。")
            positional = [a for a in rest if not a.startswith("-")]
            if branch == "main" and len(positional) <= 1:
                return block("在 main 上不帶 refspec 的 push 會推到 main；請改用 feature branch。")
    return 0


def is_force(arg: str) -> bool:
    if arg == "--force":
        return True
    return arg.startswith("-") and not arg.startswith("--") and "f" in arg


def block(reason: str) -> int:
    print(f"guard-main: {reason}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
