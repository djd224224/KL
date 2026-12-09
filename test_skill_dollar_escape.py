"""Skills keep their dollar amounts when loaded with arguments (2026-12-05).

Claude Code fills a skill's arguments into its SKILL.md when the skill is loaded with
arguments (a Skill-tool call with args, or "/skill some words"). Every dollar sign followed
by a number that a letter, digit or underscore does not follow (`\\$(\\d+)(?!\\w)`) becomes the
argument at that position, counting from 0, when that many arguments exist.
- 12/05: imm-daily-review loaded with "what actions to take from today's review (12/05,
  covering 12/04)" read its five-dollar enrolment bar as "today's review (12/05, covering
  12/04)/day", and "is worth" two dollars as "is worth to".
- market-wave loaded with "KXFOO 2 500 0.5 1000" read 185 words differently: its one-dollar
  floor as 2, ~2.9k dollars as ~500.9k, -1.1k dollars as -2.1k.

A backslash keeps the amount: the loader reads `\\$5` as a literal `$5` and drops the
backslash. This was read from both installed builds (2.1.268 WinGet, 2.1.335 desktop), and
checked by loading the escaped skills on both: every amount came back as written.
So every dollar sign before a digit in a skill body is written `\\$`.

Exempt:
- the frontmatter: the loader never fills it, and a backslash would show in the skill list;
- fenced code blocks: a backslash there would be copied into code or JSON. The review's
  findings.json example amounts sit at positions 9-63, out of reach of a normal argument string.
"""
import imm_test_sandbox  # never the live run-logs (2026-12-01); this module only reads skill files
imm_test_sandbox.install()

import glob  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import unittest  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FRONT = re.compile(r"---\r?\n.*?\r?\n---[ \t]*\r?\n", re.S)
ESCAPED = re.compile(r"(?<!\\)\\\$(?=\d)")     # what the loader reads as a literal dollar sign
DOLLAR_DIGIT = re.compile(r"\$\d")
SKILL_GLOBS = (".claude/skills/*/SKILL.md", ".claude/commands/**/*.md")


def skill_files():
    out = set()
    for pat in SKILL_GLOBS:
        out.update(glob.glob(os.path.join(HERE, pat), recursive=True))
    return sorted(out)


def unescaped(text):
    """(line number, line) for every dollar sign before a digit that the loader would fill:
    outside the frontmatter and fenced code blocks, and not written with one backslash."""
    m = FRONT.match(text)
    head = text[:m.end()] if m else ""
    body = text[len(head):]
    out, fence = [], False
    for n, line in enumerate(body.splitlines(), head.count("\n") + 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if not fence and DOLLAR_DIGIT.search(ESCAPED.sub("", line)):
            out.append((n, line.strip()))
    return out


class SkillDollarAmounts(unittest.TestCase):
    def test_every_amount_in_a_skill_body_is_escaped(self):
        bad = []
        for path in skill_files():
            with open(path, encoding="utf-8") as fh:
                for n, line in unescaped(fh.read()):
                    bad.append(f"{os.path.relpath(path, HERE)}:{n}: {line[:140]}")
        self.assertEqual(bad, [], "write a backslash before the dollar sign (\\$5, not $5): a load with "
                                  "arguments replaces an unescaped dollar-and-number with an argument. "
                                  "python skill_dollar_escape.py fixes every skill file\n"
                                  + "\n".join(bad[:30]))

    def test_the_skills_are_found(self):
        names = {os.path.basename(os.path.dirname(p)) for p in skill_files()}
        for name in ("market-wave", "imm-daily-review", "market-live-trade"):
            self.assertIn(name, names)

    def test_the_check_catches_what_the_loader_fills(self):
        text = "---\r\nname: x\r\ndescription: the $1 floor\r\n---\r\n" + "\r\n".join([
            "x1 clears $5/day",          # 5: filled by a load with 6+ args
            "the \\$1 floor",            # 6: escaped: read as $1
            "-\\$1.1k and \\$0.75",      # 7: escaped
            "two backslashes \\\\$2",    # 8: the loader's escape needs exactly one: filled
            "~$2.9k",                    # 9: filled ($2 then '.')
            "a $5k cap",                 # 10: not filled ('k' follows), escaped by the rule anyway
            "$ARGUMENTS and $ 5",        # 11: no digit right after the dollar sign
            "```json",
            '{"value": "+$9 over 2 evenings"}',   # 13: fenced: exempt
            "```",
            "$10 at the end",            # 15: filled
        ])
        self.assertEqual([n for n, _ in unescaped(text)], [5, 8, 9, 10, 15])


if __name__ == "__main__":
    unittest.main()
