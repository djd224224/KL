"""Escape the dollar amounts in skill files, so a load with arguments keeps them (2026-12-05).

When a skill is loaded with arguments, Claude Code replaces every unescaped dollar sign
followed by a number with the argument at that position (test_skill_dollar_escape.py has
the rule and the 12/05 evidence). The loader reads `\\$5` as a literal `$5` and drops the
backslash, so this writes a backslash before every dollar sign that precedes a digit:
- in the skill body, never the frontmatter (the loader does not fill it; a backslash would
  show in the skill list);
- inside a fenced code block only within a shell comment (after a `#` at the start of the
  line or after a space); elsewhere in a fence a backslash would be copied into code or JSON.
It adds a one-line HTML comment after the frontmatter, once, telling the next editor why
(only to a file that has an escaped amount).
Line endings are kept byte for byte.

    python skill_dollar_escape.py                  # every .claude/skills/*/SKILL.md here
    python skill_dollar_escape.py --check [FILE..] # list what it would change; exit 1 if any
"""
import argparse
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NOTE = ("<!-- Dollar amounts in this file are escaped: a backslash before each dollar sign that "
        "precedes a digit. When a skill is loaded with arguments, Claude Code replaces every "
        "unescaped dollar sign followed by a number with one of the arguments (on 12/05 the "
        "daily review's five-dollar bar read as words of the arguments). The loader drops the "
        "backslash, so the amount survives. Keep the backslash on any amount you add here; "
        "write amounts plainly in what you produce. -->")
FRONT = re.compile(r"---\r?\n.*?\r?\n---[ \t]*\r?\n", re.S)
DOLLAR = re.compile(r"(?<!\\)\$(?=\d)")
COMMENT = re.compile(r"(^|\s)#")


def escape_body(body):
    """(new body, number escaped, [(line, text) of fenced amounts left as written])."""
    out, fence, n, left = [], False, 0, []
    for i, line in enumerate(body.splitlines(keepends=True), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
        elif not fence:
            line, k = DOLLAR.subn(r"\\$", line)
            n += k
        else:
            m = COMMENT.search(line)
            head, tail = (line[:m.end()], line[m.end():]) if m else (line, "")
            tail, k = DOLLAR.subn(r"\\$", tail)
            n += k
            if DOLLAR.search(head):
                left.append((i, line.strip()))
            line = head + tail
        out.append(line)
    return "".join(out), n, left


def escape_text(text):
    m = FRONT.match(text)
    if not m:
        raise ValueError("no frontmatter")
    body, n, left = escape_body(text[m.end():])
    eol = "\r\n" if "\r\n" in text else "\n"
    # the note only where there is an escaped amount to explain
    note = NOTE + eol if (NOTE not in body and re.search(r"\\\$\d", body)) else ""
    return text[:m.end()] + note + body, n, left


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="change nothing; exit 1 if a file would change")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args(argv)
    files = a.files or sorted(glob.glob(os.path.join(HERE, ".claude", "skills", "*", "SKILL.md")))
    changed = 0
    for path in files:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
        new, n, left = escape_text(text)
        for i, s in left:
            print(f"{path}: fenced line {i} left as written (not a shell comment): {s[:120]}")
        if new == text:
            continue
        changed += 1
        print(f"{path}: {n} amount(s) escaped{'' if NOTE in text else ', note added'}")
        if not a.check:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
    return 1 if (a.check and changed) else 0


if __name__ == "__main__":
    sys.exit(main())
