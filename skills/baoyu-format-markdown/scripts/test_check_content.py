import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("check_content.py")


class CheckContentTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.original = self.root / "original.md"
        self.formatted = self.root / "formatted.md"

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_check(self, original=None, formatted=None):
        original_path = self.original if original is None else original
        formatted_path = self.formatted if formatted is None else formatted
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(original_path), str(formatted_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def write_pair(self, original, formatted):
        self.original.write_text(original, encoding="utf-8")
        self.formatted.write_text(formatted, encoding="utf-8")

    def test_passes_when_original_characters_remain_in_order(self):
        self.write_pair(
            "# 标题\n\nHello，世界！ＡＢＣ１２３\n",
            "## 标题\n\n**Hello，世界！** ABC123\n",
        )

        result = self.run_check()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("通过", result.stdout)

    def test_passes_with_added_frontmatter_heading_and_summary(self):
        self.write_pair(
            "第一段原文。\n\n第二段仍然保留。",
            "---\ntitle: 新标题\nsummary: 新摘要\n---\n\n# 新增标题\n\n第一段原文。\n\n"
            "> 新增导语\n\n第二段仍然保留。",
        )

        result = self.run_check()

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_fails_and_reports_first_missing_character(self):
        self.write_pair("第一段保留内容。", "第一段保留容。")

        result = self.run_check()

        self.assertEqual(result.returncode, 1)
        self.assertIn("规范化序列位置 6", result.stderr)
        self.assertIn("'内'", result.stderr)

    def test_fails_when_original_characters_are_reordered(self):
        self.write_pair("甲乙丙", "甲丙乙")

        result = self.run_check()

        self.assertEqual(result.returncode, 1)
        self.assertIn("规范化序列位置 3", result.stderr)
        self.assertIn("'丙'", result.stderr)

    def test_rejects_original_without_text_or_numbers(self):
        self.write_pair("# *-*\n\n---\n", "新增标题与正文")

        result = self.run_check()

        self.assertEqual(result.returncode, 2)
        self.assertIn("原始文件", result.stderr)
        self.assertIn("为空", result.stderr)

    def test_rejects_missing_files(self):
        self.original.write_text("正文", encoding="utf-8")

        result = self.run_check()

        self.assertEqual(result.returncode, 2)
        self.assertIn("文件不存在", result.stderr)

    def test_rejects_utf8_decode_errors(self):
        self.original.write_bytes(b"\xff")
        self.formatted.write_text("正文", encoding="utf-8")

        original_error = self.run_check()
        self.assertEqual(original_error.returncode, 2)
        self.assertIn("UTF-8", original_error.stderr)

        self.original.write_text("正文", encoding="utf-8")
        self.formatted.write_bytes(b"\xff")

        formatted_error = self.run_check()
        self.assertEqual(formatted_error.returncode, 2)
        self.assertIn("UTF-8", formatted_error.stderr)


if __name__ == "__main__":
    unittest.main()
