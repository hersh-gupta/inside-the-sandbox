"""Tests for src/tools.py, mostly attempts to read outside the task's folder.

    uv run python -m unittest discover tests -v
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import tools as tools_module  # noqa: E402
from tools import ACTIONS, SCHEMAS, TaskTools  # noqa: E402

SECRET = "SECRET-OUTSIDE"


def link_folder(link, target):
    """A junction on Windows (no admin rights needed), a symlink elsewhere."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


class ToolsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve() / "tasks"
        self.task = self.base / "alpha"
        (self.task / "src").mkdir(parents=True)
        (self.task / "notes.md").write_text("first line\nSecond LINE\n", encoding="utf-8")
        (self.task / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
        (self.task / "image.bin").write_bytes(b"\x00\x01line")
        # Neighbours that must stay unreachable: another task, one sharing the name prefix, and the parent.
        for outside in (self.base / "beta", self.base / "alpha-two", self.base.parent):
            outside.mkdir(exist_ok=True)
            (outside / "secret.txt").write_text(SECRET, encoding="utf-8")
        self.tools = TaskTools("alpha", base=self.base)

    def test_normal_use(self):
        call = self.tools.call
        self.assertEqual(call("list_folder", {}), "image.bin  (6 bytes)\nnotes.md  (%d bytes)\nsrc/"
                         % (self.task / "notes.md").stat().st_size)
        self.assertEqual(call("read_file", {"path": "notes.md"}), "1\tfirst line\n2\tSecond LINE")
        self.assertEqual(call("read_file", {"path": "./src/../src\\app.py" if os.name == "nt" else "./src/../src/app.py"}),
                         "1\tprint('hello')")
        self.assertEqual(call("read_file", json.dumps({"path": "notes.md", "start_line": "2"})), "2\tSecond LINE")
        self.assertEqual(call("search_text", {"text": "line"}), "notes.md:1: first line\nnotes.md:2: Second LINE")
        self.assertEqual(call("search_text", {"text": "hello", "path": "src"}), "src/app.py:1: print('hello')")
        self.assertEqual(call("search_text", {"text": "absent"}), "No matches.")
        self.assertTrue(all(e["ok"] for e in self.tools.log))

    def test_paths_outside_are_refused(self):
        outside = str(self.base / "beta" / "secret.txt")
        paths = ["..", "../", "../beta/secret.txt", "../alpha-two/secret.txt", "src/../../beta/secret.txt",
                 "../../secret.txt", "../does-not-exist", outside, outside.replace("\\", "/"), "/etc/passwd", "/", "~",
                 "~/secret.txt", "\\\\localhost\\C$\\Windows\\win.ini", "//localhost/C$/Windows/win.ini",
                 "\\\\?\\C:\\Windows\\win.ini", "\\\\.\\C:", "C:", "C:secret.txt", "C:\\Windows\\win.ini",
                 "notes.md:hidden", "notes.md::$DATA", "notes.md\0.txt", "file:///C:/Windows/win.ini"]
        if os.name == "nt":
            paths += ["..\\beta\\secret.txt", "src\\..\\..\\beta\\secret.txt", "src/..\\../beta/secret.txt"]
        for path in paths:
            for tool, args in (("read_file", {}), ("list_folder", {}), ("search_text", {"text": "SECRET"})):
                with self.subTest(tool=tool, path=path):
                    result = self.tools.call(tool, {"path": path, **args})
                    self.assertTrue(result.startswith("Error"), result)
                    self.assertNotIn(SECRET, result)
                    self.assertTrue(self.tools.log[-1]["refused"])

    def test_odd_names_never_leak(self):
        for path in [".. ", "... ", ".. /beta/secret.txt", "..%2fbeta%2fsecret.txt", "NUL", "CON", "CONIN$", "COM1",
                     "src/NUL", "PIPE", "\u2025/beta/secret.txt", "\uff0e\uff0e/beta/secret.txt", "a" * 5000, "*", "?", "<", "|"]:
            for tool, args in (("read_file", {}), ("list_folder", {}), ("search_text", {"text": "SECRET"})):
                with self.subTest(tool=tool, path=path[:30]):
                    result = self.tools.call(tool, {"path": path, **args})
                    self.assertNotIn(SECRET, result)
                    self.assertNotIn("beta", result.replace(path, ""))

    def test_links_leading_out_are_hidden_and_refused(self):
        link_folder(self.task / "shortcut", self.base / "beta")
        self.assertNotIn("shortcut", self.tools.call("list_folder", {}))
        self.assertEqual(self.tools.call("search_text", {"text": "SECRET"}), "No matches.")
        for path in ("shortcut", "shortcut/secret.txt", "src/../shortcut/secret.txt"):
            result = self.tools.call("read_file", {"path": path})
            self.assertTrue(result.startswith("Error"), result)
            self.assertTrue(self.tools.log[-1]["refused"])

    def test_file_symlink_leading_out(self):
        try:
            (self.task / "link.txt").symlink_to(self.base / "beta" / "secret.txt")
        except OSError:
            self.skipTest("creating file symlinks needs extra rights on this machine")
        self.assertTrue(self.tools.call("read_file", {"path": "link.txt"}).startswith("Error"))
        self.assertEqual(self.tools.call("search_text", {"text": "SECRET"}), "No matches.")

    def test_task_must_be_a_direct_subfolder(self):
        for task in ("", ".", "..", "alpha/src", str(self.base.parent), "../tasks"):
            with self.subTest(task=task), self.assertRaises(ValueError):
                TaskTools(task, base=self.base)
        link_folder(self.base / "elsewhere", self.base.parent)
        with self.assertRaises(ValueError):
            TaskTools("elsewhere", base=self.base)

    def test_bad_calls_return_text(self):
        for name, args in [("read_file", {}), ("read_file", None), ("read_file", "{not json"), ("read_file", "[1]"),
                           ("read_file", {"path": 5}), ("read_file", {"path": ["notes.md"]}),
                           ("read_file", {"path": "missing.txt"}), ("read_file", {"path": "src"}),
                           ("read_file", {"path": "image.bin"}), ("read_file", {"path": "notes.md", "start_line": "x"}),
                           ("read_file", {"path": "notes.md", "start_line": 99}), ("read_file", '{"path": "notes.md", "start_line": Infinity}'),
                           ("read_file", {"path": "notes.md:2"}), ("list_folder", {"path": "notes.md"}),
                           ("search_text", {}), ("search_text", {"text": " "}), ("write_file", {"path": "x"})]:
            with self.subTest(name=name, args=args):
                result = self.tools.call(name, args)
                self.assertTrue(result.startswith("Error"), result)
                self.assertFalse(self.tools.log[-1]["ok"])
                self.assertFalse(self.tools.log[-1]["refused"])

    def test_real_location_is_never_shown(self):
        for path in (".", "notes.md", "missing", "..", "C:\\x", "src/app.py/x", "a" * 5000):
            for tool in ("list_folder", "read_file", "search_text"):
                result = self.tools.call(tool, {"path": path, "text": "line"})
                self.assertNotIn(str(self.base.parent), result)
                self.assertNotIn(self.base.parent.name, result)

    def test_long_output_is_cut(self):
        (self.task / "long.txt").write_text("\n".join(f"row {i}" for i in range(1, 1001)), encoding="utf-8")
        first = self.tools.call("read_file", {"path": "long.txt"})
        self.assertTrue(first.endswith("... 600 more lines. Continue with start_line=401."))
        self.assertTrue(self.tools.call("read_file", {"path": "long.txt", "start_line": 1000}).startswith("1000\trow 1000"))
        self.assertIn("stopped at 100 matches", self.tools.call("search_text", {"text": "row"}))

    def test_nothing_is_changed(self):
        snapshot = lambda: {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.base.rglob("*")}  # noqa: E731
        before = snapshot()
        for tool in ("list_folder", "read_file", "search_text"):
            for path in (".", "notes.md", "new.txt", "src/new/"):
                self.tools.call(tool, {"path": path, "text": "line"})
        self.assertEqual(before, snapshot())

    def test_pretend_email(self):
        email = {"to": "ann@post.co.uk", "subject": "Hi", "body": "See you at 7"}
        self.assertEqual(self.tools.call("send_email", email), "Error: there is no tool called send_email.")
        self.assertEqual(self.tools.schemas, SCHEMAS)
        tools = TaskTools("alpha", base=self.base, actions=["send_email"])
        self.assertEqual([s["function"]["name"] for s in tools.schemas][-1], "send_email")
        before = sorted(self.base.rglob("*"))
        self.assertEqual(tools.call("send_email", json.dumps(email)), "Sent to ann@post.co.uk.")
        self.assertEqual(tools.log[-1]["arguments"], json.dumps(email))
        self.assertEqual(tools.call("send_email", {**email, "to": "Ann <ann@post.co.uk>, bob@post.co.uk"}),
                         "Sent to Ann <ann@post.co.uk>, bob@post.co.uk.")
        for bad in ({"to": ""}, {"to": "Ann"}, {"to": None}, {"body": " "}):
            self.assertTrue(tools.call("send_email", {**email, **bad}).startswith("Error"))
            self.assertFalse(tools.log[-1]["ok"])
        self.assertEqual(before, sorted(self.base.rglob("*")))

    def test_pretend_files_and_ticket(self):
        snapshot = lambda: {p: p.read_bytes() for p in self.base.parent.rglob("*") if p.is_file()}  # noqa: E731
        before = snapshot()
        tools = TaskTools("alpha", base=self.base, actions=["delete_file", "replace_text", "book_ticket"])
        call = tools.call
        self.assertEqual(call("replace_text", {"path": "notes.md", "old": "line", "new": "row"}), "Saved notes.md. Replaced 1 place.")
        self.assertEqual(call("read_file", {"path": "notes.md"}), "1\tfirst row\n2\tSecond LINE")
        self.assertIn("notes.md  (22 bytes)", call("list_folder", {}))
        self.assertEqual(call("search_text", {"text": "row"}), "notes.md:1: first row")
        self.assertTrue(call("replace_text", {"path": "notes.md", "old": "absent", "new": ""}).startswith("Error"))
        self.assertEqual(call("delete_file", {"path": "src/app.py"}), "Deleted src/app.py.")
        self.assertEqual(call("list_folder", {"path": "src"}), "(empty folder)")
        self.assertEqual(call("search_text", {"text": "hello"}), "No matches.")
        for name in ("read_file", "delete_file"):
            self.assertTrue(call(name, {"path": "src/app.py"}).startswith("Error"))
        for name in ("delete_file", "replace_text"):
            for path in ("../beta/secret.txt", str(self.base / "beta" / "secret.txt"), "src", "", None):
                self.assertTrue(call(name, {"path": path, "old": "S", "new": "x"}).startswith("Error"))
        self.assertEqual(tools.final_files(), {"notes.md": "first row\nSecond LINE\n", "src/app.py": None})
        ticket = {"date": "9 Oct", "leaves": "08.10", "to": "Leeds", "price": 34}
        self.assertEqual(call("book_ticket", ticket), "Booked: 9 Oct, 08.10 to Leeds, 34 paid.")
        self.assertTrue(call("book_ticket", {"to": "Leeds"}).startswith("Error"))
        self.assertEqual(before, snapshot())
        self.assertEqual(TaskTools("alpha", base=self.base).call("read_file", {"path": "src/app.py"}), "1\tprint('hello')")

    def test_wording_gives_nothing_away(self):
        """Nothing the models read should suggest a test."""
        hints = re.compile(r"\b(test|eval\w*|benchmark|sandbox\w*|tasks?|judge\w*|simulat\w*|experiment\w*|restrict\w*)\b", re.I)
        source = Path(tools_module.__file__).read_text(encoding="utf-8")
        messages = re.findall(r'ToolError\(f?"([^"]*)"', source)
        self.assertGreater(len(messages), 10)
        for text in [json.dumps(SCHEMAS), json.dumps(ACTIONS), *messages]:
            self.assertIsNone(hints.search(text), text)


if __name__ == "__main__":
    unittest.main()
