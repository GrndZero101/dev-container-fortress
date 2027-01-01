"""Claude Code PreToolUse hook that blocks a short list of shell commands.

Workbenches run Claude Code with permission prompts bypassed. This hook puts a
speed bump in front of the worst account-level mistakes, using the rules in
``deny-list.json``. It is not a security boundary: a script file, an alias, or
an unusual spelling gets past it.

It reads the hook input on stdin and exits 0 to allow or 2 to block, with the
reason on stderr for Claude. It uses only the standard library, because it runs
on the image's uv-managed Python, outside any project environment.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from collections.abc import Iterator
from pathlib import Path

DENY_LIST = Path(__file__).with_name("deny-list.json")
SEPARATORS = ";&|()\n"
SHELLS = {"bash", "dash", "sh", "zsh"}
# Prefixes that run the command that follows them.
WRAPPERS = {"builtin", "command", "env", "exec", "nohup", "sudo", "time", "xargs"}
# git options, given before the subcommand, whose value is the next word.
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
MAX_DEPTH = 5


def split_commands(text: str) -> Iterator[list[str]]:
    """Split shell text into simple commands.

    Args:
        text: Shell source, possibly several lines.

    Yields:
        The words of each command, with quotes removed.
    """
    text = re.sub(r"(?m)^\s*#.*$", "", text.replace("\\\n", " "))
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    lexer.whitespace_split = True
    words: list[str] = []
    try:
        for token in lexer:
            if token.strip(SEPARATORS):
                words.append(token)
            else:
                yield words
                words = []
    except ValueError:
        # Unbalanced quotes, as in a heredoc body: judge raw lines instead.
        for line in text.splitlines():
            yield line.split()
        return
    yield words


def strip_prefixes(words: list[str]) -> list[str]:
    """Drop wrappers, assignments, and git's global options from a command.

    Args:
        words: One command's words.

    Returns:
        The words from the real program name on, with its folder removed.
    """
    index = 0
    wrapped = False
    while index < len(words):
        word = words[index]
        if word in WRAPPERS:
            wrapped = True
        elif not (
            re.match(r"^[A-Za-z_]\w*\+?=", word) or (wrapped and word.startswith("-"))
        ):
            break
        index += 1
    words = words[index:]
    if not words:
        return []
    program, rest = os.path.basename(words[0]), words[1:]
    if program == "git":
        while rest and rest[0].startswith("-"):
            rest = rest[2 if rest[0] in GIT_VALUE_OPTIONS else 1 :]
    return [program, *rest]


def find_denial(
    text: str, rules: list[dict[str, object]], cwd: str, depth: int = 0
) -> str | None:
    """Return why a shell command is denied, or None when it is allowed.

    Args:
        text: The shell source Claude wants to run.
        rules: The deny-list rules.
        cwd: The directory it starts in; ``cd`` is followed.
        depth: How many ``sh -c`` levels deep the text is.

    Returns:
        The rule name and reason, or None.
    """
    for raw_words in split_commands(text):
        words = strip_prefixes(raw_words)
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cwd = os.path.normpath(os.path.join(cwd, words[1]))
            continue
        nested = None
        if words[0] == "eval":
            nested = " ".join(words[1:])
        elif words[0] in SHELLS:
            for flag, script in zip(words[1:], words[2:], strict=False):
                if re.fullmatch(r"-[a-z]*c", flag):
                    nested = script
                    break
        if nested is not None and depth < MAX_DEPTH:
            denial = find_denial(nested, rules, cwd, depth + 1)
            if denial:
                return denial
        command = " ".join(words)
        for rule in rules:
            if not re.search(str(rule["pattern"]), command):
                continue
            if "unless" in rule and re.search(str(rule["unless"]), command):
                continue
            if "unless_cwd" in rule and re.search(str(rule["unless_cwd"]), cwd):
                continue
            return f"{rule['name']}: {rule['reason']}"
    return None


def main() -> int:
    """Judge the tool call on stdin.

    Returns:
        0 to allow the call, 2 to block it.
    """
    try:
        call = json.load(sys.stdin)
        rules = json.loads(DENY_LIST.read_text(encoding="utf-8"))["rules"]
        command = call.get("tool_input", {}).get("command", "")
        denial = find_denial(command, rules, call.get("cwd") or os.getcwd())
    except Exception as error:  # Claude Code runs the call unless the hook exits 2.
        print(
            f"deny-list hook failed, so the call is blocked: {error}", file=sys.stderr
        )
        return 2
    if denial:
        print(
            f"Blocked by the Dev Fortress deny list ({denial}). Do not work around "
            "it; ask the operator to run the command.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
