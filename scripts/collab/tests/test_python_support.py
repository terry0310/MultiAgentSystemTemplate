"""The README promises Python 3.8. This finds newer syntax and the newer calls that have slipped in before."""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

SCRIPTS = Path(__file__).resolve().parents[2]
NEWER = {"removeprefix", "removesuffix", "is_relative_to", "with_stem", "hardlink_to", "BooleanOptionalAction", "pairwise",
         "bit_count", "randbytes"}


def newer_calls(text: str, name="<text>") -> list:
    out = []
    for node in ast.walk(ast.parse(text, name, feature_version=(3, 8))):
        if isinstance(node, ast.Attribute) and node.attr in NEWER:
            out.append(f"{name}:{node.lineno}: {node.attr}")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "write_text"
                and any(k.arg == "newline" for k in node.keywords)):
            out.append(f"{name}:{node.lineno}: write_text(newline=)")
    return out


class PythonSupportTests(unittest.TestCase):
    def test_the_check_itself(self):
        self.assertEqual(len(newer_calls('"a".removeprefix("b")\np.write_text("x", newline="")\np.write_text("x")\n')), 2)

    def test_scripts_stay_on_python_3_8(self):
        files = sorted(SCRIPTS.rglob("*.py"))
        self.assertGreater(len(files), 10)
        found = [x for f in files for x in newer_calls(f.read_text(encoding="utf-8-sig"), f.relative_to(SCRIPTS).as_posix())]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
