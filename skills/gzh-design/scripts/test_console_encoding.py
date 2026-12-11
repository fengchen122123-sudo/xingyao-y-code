import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS.parent


def run_cp936(args, stdin=None):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "cp936"
    env["PYTHONUTF8"] = "0"
    return subprocess.run(
        [sys.executable, *map(str, args)],
        input=stdin,
        capture_output=True,
        env=env,
        cwd=SKILL_ROOT,
    )


class ConsoleEncodingTest(unittest.TestCase):
    def assert_no_encoding_crash(self, result):
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        self.assertNotIn("UnicodeEncodeError", output)
        self.assertNotIn("gbk' codec", output)
        return output

    def test_component_lint_prints_emoji_under_cp936(self):
        result = run_cp936([SCRIPTS / "component_lint.py", SKILL_ROOT])
        output = self.assert_no_encoding_crash(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("ERROR×0", output)

    def test_html_validator_prints_emoji_under_cp936(self):
        html = '<section><p><span leaf="">中文正文。</span></p></section>'
        result = run_cp936(
            [SCRIPTS / "validate_gzh_html.py", "--stdin"],
            html.encode("utf-8"),
        )
        output = self.assert_no_encoding_crash(result)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("完全合规", output)

    def test_preview_wrapper_prints_emoji_under_cp936(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "正文.html"
            output_path = Path(directory) / "预览.html"
            source.write_text("<section><p>正文</p></section>", encoding="utf-8")
            result = run_cp936(
                [SCRIPTS / "wrap_preview.py", source, output_path]
            )
            output = self.assert_no_encoding_crash(result)
            self.assertEqual(result.returncode, 0, output)
            self.assertTrue(output_path.exists())

    def test_docx_error_prints_emoji_under_cp936(self):
        result = run_cp936([SCRIPTS / "extract_docx.py", "不存在的文件.docx"])
        output = self.assert_no_encoding_crash(result)
        self.assertEqual(result.returncode, 1, output)
        self.assertIn("文件不存在", output)


if __name__ == "__main__":
    unittest.main()
