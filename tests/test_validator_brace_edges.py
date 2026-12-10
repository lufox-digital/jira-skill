# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

r"""validate-jira-syntax.sh reports an escaped brace next to a monospace delimiter.

Each case was rendered through Jira Server's ``POST /rest/api/1.0/render`` on
2026-12-10. The parser closes a ``{{...}}`` span at the first ``}}`` and does not
open one on ``{{\{``, so an escaped brace that touches either delimiter
renders outside the monospace text.
"""

import subprocess
from pathlib import Path

import pytest

VALIDATOR = Path(__file__).resolve().parents[1] / "skills/jira-syntax/scripts/validate-jira-syntax.sh"
MESSAGE = "escaped { directly after {{, or an escaped } directly before }}"


def _reported_lines(text: str, tmp_path: Path) -> list[str]:
    draft = tmp_path / "draft.txt"
    draft.write_text(text, encoding="utf-8")
    result = subprocess.run(["bash", str(VALIDATOR), str(draft)], capture_output=True, text=True, check=False)
    out = result.stdout.splitlines()
    for i, line in enumerate(out):
        if MESSAGE in line:
            assert "ERROR" in line, line
            assert result.returncode != 0, result.stdout
            hits = []
            for follow in out[i + 1 :]:
                if follow.startswith("   Lines with issue:"):
                    continue
                if not follow[:1].isdigit():
                    break
                hits.append(follow.split(":", 1)[0])
            return hits
    return []


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        # rendered: <tt>a</tt>}
        ("See {{a\\}}} here.\n", ["1"]),
        # rendered: <tt>backend "http" {</tt>}
        ('Write {{backend "http" \\{\\}}}.\n', ["1"]),
        # rendered: <tt>state/${var.environment</tt>}
        ("Path {{state/$\\{var.environment\\}}}\n", ["1"]),
        # rendered: <tt>a</tt> with a stray { before it
        ("x\nSee {{\\{a}} here.\n", ["2"]),
        # rendered: <tt>path/{a,b}.txt</tt>
        ("Path {{path/\\{a,b\\}.txt}}\n", []),
        # rendered: <tt>}a</tt>
        ("See {{\\}a}}\n", []),
        # rendered: <tt>a{</tt>
        ("See {{a\\{}}\n", []),
        # rendered: <tt>x } y</tt>
        ("See {{x \\} y}}\n", []),
        # verbatim: {code}/{noformat} content is not markup
        ("{noformat}\n{{a\\}}}\n{noformat}\n", []),
        ("{code}\n\\texttt{\\{a\\}}}\n{code}\n", []),
        # line numbers count the lines inside a verbatim block
        ("{code}\nx\n{code}\nSee {{a\\}}}\n", ["4"]),
        # rendered: <tt>code</tt>, a monospace word and no code macro
        ("Set {{code}} to 42.\nSee {{a\\}}} here.\n", ["2"]),
        ("Set {{noformat}} here.\nSee {{a\\}}} here.\n", ["2"]),
        # a nested other tag does not close the verbatim block
        ("{code}\n{noformat}\n{{a\\}}}\n{noformat}\n{code}\nSee {{a\\}}}\n", ["6"]),
        # the match does not cross the closing }} of a finished span
        ("See {{a}} and \\}}} later.\n", []),
        ("See {{x}} and {{y\\}}}\n", ["1"]),
        # prose about the rule, no monospace span on the line
        ("Close with \\}}} in the markup.\n", []),
    ],
)
def test_escaped_brace_at_a_delimiter(text, lines, tmp_path):
    assert _reported_lines(text, tmp_path) == lines
