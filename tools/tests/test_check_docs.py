"""Regression tests for the repository's offline Markdown checks."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.check_docs import check


class NavigationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write("docs/README.md", "[안내](<사용 예.md#다시-열기-1>)")
        self.write("docs/사용 예.md", '## 다시 열기\n## 다시 열기\n<a id="stable"></a>')
        self.write(".agents/README.md", "[skill](skills/aios-one/SKILL.md)")
        self.write(".agents/skills/aios-one/SKILL.md", "---\nname: aios-one\n---\n")

    def write(self, name, text):
        target = self.root / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(text, encoding="utf-8")

    def test_headings_inline_code_and_fences(self):
        self.write("README.md", "[ID](docs/사용%20예.md#stable) [web](https://example.org)\n"
                   "\x60[code](missing)\x60\n~~~~\n[code](missing)\n~~~\n~~~~")
        self.assertEqual(check(self.root), ([], 5, 3))

    def test_bad_links_and_unclosed_fence(self):
        self.write("README.md", "[x](absent.md) [y](docs/README.md#absent)\n~~~python")
        errors, _, _ = check(self.root)
        self.assertEqual(len(errors), 3)
        for expected in ("unclosed fence", "missing heading", "missing target"):
            self.assertTrue(any(expected in e for e in errors), errors)

    def test_local_artifacts_and_outside_paths(self):
        self.write("build/existing.json", "{}")
        self.write("README.md", "[x](build/existing.json) [y](%2e%2e/other.txt) [z](file:///C:/data)")
        self.assertEqual(len(check(self.root)[0]), 3)

    def test_indexes_and_skill_identity(self):
        self.write("docs/README.md", "# Index")
        self.write(".agents/README.md", "# Skills")
        self.write(".agents/skills/aios-one/SKILL.md", "---\nname: different\n---")
        errors, _, _ = check(self.root)
        self.assertEqual(len(errors), 3)
        self.assertEqual(sum("missing entry" in issue for issue in errors), 2)
        self.assertTrue(any("expected front matter name" in e for e in errors))
