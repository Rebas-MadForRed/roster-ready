#!/usr/bin/env python3
"""Claude Code PreToolUse hook: keep agents off main.

Blocks (exit 2, reason on stderr) Bash commands that would:
- commit while the working tree is on main,
- push to main (explicit refspec, a bare push from main, or --all/--branches/--mirror),
- force-push without --force-with-lease.
"""

import json
import re
import shlex
import subprocess
import sys


def current_branch(cwd: str | None, git_options: list[str]) -> str:
    try:
        out = subprocess.run(
            ["git", *git_options, "symbolic-ref", "--quiet", "--short", "HEAD"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def split_git_options(args: list[str]) -> tuple[list[str], list[str]]:
    """Keep global options (including their values) for the repository lookup."""
    takes_value = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
    index = 0
    while index < len(args) and args[index].startswith("-"):
        option = args[index]
        index += 1
        if option == "--":
            break
        if option in takes_value:
            index += 1
    return args[:index], args[index:]


HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")


def strip_heredocs(cmd: str) -> str:
    """Drop here-document bodies: they are data (commit messages, files), not commands."""
    kept: list[str] = []
    pending: list[tuple[bool, str]] = []
    quote = ""
    for line in cmd.split("\n"):
        if pending:
            strip_tabs, delimiter = pending[0]
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                pending.pop(0)
            continue
        kept.append(line)
        # Only unquoted, unescaped redirection operators start here-documents.
        # Keep quote state across lines so multiline strings remain ordinary data.
        index = 0
        while index < len(line):
            char = line[index]
            if char == "\\" and quote != "'":
                index += 2
                continue
            if quote:
                if char == quote:
                    quote = ""
            elif char in "'\"":
                quote = char
            elif char == "#" and (
                index == 0 or line[index - 1].isspace() or line[index - 1] in ";&|()<>"
            ):
                break
            elif match := HEREDOC.match(line, index):
                dash, _, word = match.groups()
                pending.append((dash == "-", word))
                index = match.end()
                continue
            index += 1
    return "\n".join(kept)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    if not re.search(r"\bgit\b", cmd):
        return 0
    cmd = strip_heredocs(cmd)
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        commands: list[list[str]] = [[]]
        for word in lexer:
            if word and all(char in ";&|\n" for char in word):
                commands.append([])
            else:
                commands[-1].append(word)
    except ValueError:
        return block("無法解析命令的引號；請拆成個別 Git 命令後重試。")

    for words in commands:
        if "git" not in words:
            continue
        git_options, args = split_git_options(words[words.index("git") + 1 :])
        if not args:
            continue
        sub = args[0]
        if sub not in {"commit", "push"}:
            continue
        branch = current_branch(payload.get("cwd"), git_options)
        if sub == "commit" and branch == "main":
            return block("目前在 main，不可 commit。請先 git switch -c <agent>/<主題>。")
        if sub == "push":
            rest = args[1:]
            if any(a in ("--all", "--branches", "--mirror") for a in rest):
                return block("--all / --branches / --mirror 會一併推送 main；請指定 branch。")
            if any(is_force(a) or a.startswith("+") for a in rest):
                return block(
                    "禁止 --force / -f / +refspec；改寫自己 branch 用 --force-with-lease。"
                )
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
