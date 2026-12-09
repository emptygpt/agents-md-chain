import argparse
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import agents_md_chain as chain


CLI = Path(__file__).with_name("agents_md_chain.py")


class ChainTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name).resolve()
        self.home = self.workspace / "global"
        self.root = self.workspace / "demo"
        self.module = self.root / "modules" / "parser"
        self.home.mkdir()
        self.module.mkdir(parents=True)
        # A linked Git worktree uses a file as the .git marker.
        (self.root / ".git").touch()

    def write(self, directory, name, text):
        path = directory / name
        path.write_bytes(text.encode("utf-8"))
        return str(path)

    def inspect(self, directory, *options):
        arguments = [str(CLI), str(directory), "--codex-home", str(self.home), "--json", *options]
        with mock.patch.object(sys, "argv", arguments), contextlib.redirect_stdout(io.StringIO()) as stdout:
            chain.main()
        response = json.loads(stdout.getvalue())
        self.rows = {row["path"]: row for row in response["rows"]}
        return response

    def test_load_order_and_override(self):
        global_doc = self.write(self.home, "AGENTS.md", "global\n")
        root_doc = self.write(self.root, "AGENTS.md", "root\n")
        base = self.write(self.module, "AGENTS.md", "base\n")
        override = self.write(self.module, "AGENTS.override.md", "override\n")
        self.write(self.workspace, "AGENTS.md", "outside\n")
        result = self.inspect(self.module)
        self.assertEqual(result["load_order"], [global_doc, root_doc, override])
        self.assertEqual(result["project_root"], str(self.root))
        self.assertEqual(self.rows[base]["shadowed_by"], override)
        self.assertEqual(self.rows[str(self.module.parent)]["status"], "missing")
        self.assertEqual(result["remaining_project_bytes"], 32754)

    def test_root_start_does_not_visit_descendant(self):
        root_doc = self.write(self.root, "AGENTS.md", "root\n")
        nested_doc = self.write(self.module, "AGENTS.md", "nested\n")
        self.assertEqual(self.inspect(self.root)["load_order"], [root_doc])
        self.assertNotIn(nested_doc, self.rows)

    def test_empty_global_override_falls_back_but_project_override_shadows(self):
        global_doc = self.write(self.home, "AGENTS.md", "global")
        global_override = self.write(self.home, "AGENTS.override.md", " \t\n")
        base = self.write(self.module, "AGENTS.md", "base")
        override = self.write(self.module, "AGENTS.override.md", "")
        result = self.inspect(self.module)
        self.assertEqual(result["load_order"], [global_doc])
        self.assertEqual(self.rows[global_override]["status"], "blank")
        self.assertEqual(self.rows[override]["status"], "blank")
        self.assertEqual(self.rows[base]["status"], "shadowed")

    def test_project_budget_counts_raw_utf8_and_keeps_partial_file(self):
        self.write(self.home, "AGENTS.override.md", "global is outside the project budget")
        root_doc = self.write(self.root, "AGENTS.md", "界\n")
        middle_doc = self.write(self.module.parent, "AGENTS.md", "éé")
        nested_doc = self.write(self.module, "AGENTS.md", "nested")
        result = self.inspect(self.module, "--max-bytes", "5")
        self.assertEqual(result["load_order"][1:], [root_doc, middle_doc])
        self.assertEqual(self.rows[root_doc]["remaining_project_bytes"], 1)
        self.assertEqual(self.rows[middle_doc]["file_bytes"], 4)
        self.assertEqual(self.rows[middle_doc]["loaded_bytes"], 1)
        self.assertEqual(self.rows[middle_doc]["status"], "truncated")
        self.assertEqual(self.rows[nested_doc]["status"], "budget-exhausted")
        self.assertEqual(result["remaining_project_bytes"], 0)

    def test_whitespace_prefix_does_not_spend_budget(self):
        top = self.write(self.root, "AGENTS.md", "   text")
        leaf = self.write(self.module, "AGENTS.md", "ok")
        result = self.inspect(self.module, "--max-bytes", "2")
        self.assertEqual(self.rows[top]["status"], "blank-prefix")
        self.assertEqual(self.rows[leaf]["status"], "loaded")
        self.assertEqual(result["load_order"], [leaf])
        self.assertEqual(result["remaining_project_bytes"], 0)

    def test_fallback_order_and_nearest_custom_marker(self):
        (self.root / ".workspace").touch()
        (self.module.parent / ".workspace").touch()
        self.write(self.root, "AGENTS.md", "outside")
        first = self.write(self.module, "FIRST.md", "first")
        second = self.write(self.module, "SECOND.md", "second")
        result = self.inspect(self.module, "--root-marker", ".workspace", "--fallback",
                              "FIRST.md", "--fallback", "SECOND.md")
        self.assertEqual(result["project_root"], str(self.module.parent))
        self.assertEqual(result["load_order"], [first])
        self.assertEqual(self.rows[second]["status"], "shadowed")

    def test_no_root_and_explicit_cwd_only(self):
        parent = self.write(self.module.parent, "AGENTS.md", "parent")
        leaf = self.write(self.module, "AGENTS.md", "nested")
        explicit = self.inspect(self.module, "--cwd-only")
        self.assertIsNone(explicit["project_root"])
        self.assertNotIn(parent, self.rows)
        (self.root / ".git").unlink()
        self.assertEqual(self.inspect(self.module, "--root-marker", ".absent"), explicit)
        self.assertEqual(explicit["load_order"], [leaf])

    def test_project_disabled_or_untrusted_leaves_global(self):
        global_doc = self.write(self.home, "AGENTS.md", "global")
        leaf = self.write(self.module, "AGENTS.md", "nested")
        for options, status in [(('--max-bytes', '0'), 'disabled'), (('--untrusted',), 'untrusted')]:
            with self.subTest(status=status):
                self.assertEqual(self.inspect(self.module, *options)["load_order"], [global_doc])
                self.assertEqual(self.rows[leaf]["status"], status)

    def test_invalid_directory_and_negative_budget_are_cli_errors(self):
        for args, text in [([str(self.module / "missing")], "directory not found"),
                           ([str(self.module), "--max-bytes", "-1"], "must be nonnegative")]:
            result = subprocess.run([sys.executable, str(CLI), *args],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn(text, result.stderr)


    def test_standard_names_precede_deduplicated_fallbacks(self):
        base = self.write(self.module, "AGENTS.md", "standard")
        fallback = self.write(self.module, "TEAM.md", "fallback")
        result = self.inspect(self.module, "--fallback", "AGENTS.md", "--fallback", "TEAM.md",
                              "--fallback", "TEAM.md")
        self.assertEqual(result["load_order"], [base])
        self.assertEqual(len([row for row in result["rows"] if row["path"] == fallback]), 1)
        self.assertEqual(self.rows[fallback]["shadowed_by"], base)

    def test_directories_and_dangling_links_are_not_instruction_files(self):
        (self.module / "AGENTS.override.md").mkdir()
        fallback = self.write(self.module, "TEAM.md", "fallback")
        (self.module / "AGENTS.md").symlink_to(self.module / "missing.md")
        self.assertEqual(self.inspect(self.module, "--fallback", "TEAM.md")["load_order"],
                         [fallback])

    def test_instruction_file_symlinks_are_followed(self):
        target = self.write(self.workspace, "shared.md", "shared")
        link = self.module / "AGENTS.md"
        link.symlink_to(target)
        result = self.inspect(self.module)
        self.assertEqual(result["load_order"], [str(link)])
        self.assertEqual(self.rows[str(link)]["loaded_bytes"], 6)

    def test_blank_global_files_leave_no_selection(self):
        override = self.write(self.home, "AGENTS.override.md", "")
        base = self.write(self.home, "AGENTS.md", "\u3000\n")
        result = self.inspect(self.module)
        self.assertEqual(result["load_order"], [])
        self.assertEqual(self.rows[override]["status"], "blank")
        self.assertEqual(self.rows[base]["status"], "blank")

    def test_global_override_shadows_base_without_using_project_budget(self):
        override = self.write(self.home, "AGENTS.override.md", "global override")
        base = self.write(self.home, "AGENTS.md", "base")
        result = self.inspect(self.module, "--max-bytes", "0")
        self.assertEqual(result["load_order"], [override])
        self.assertEqual(self.rows[base]["status"], "shadowed")
        self.assertEqual(result["remaining_project_bytes"], 0)

    def test_multiple_markers_choose_nearest_regardless_of_flag_order(self):
        (self.module.parent / ".workspace").touch()
        root = self.write(self.root, "AGENTS.md", "outer")
        leaf = self.write(self.module, "AGENTS.md", "leaf")
        for markers in ((".git", ".workspace"), (".workspace", ".git")):
            args = [item for marker in markers for item in ("--root-marker", marker)]
            result = self.inspect(self.module, *args)
            self.assertEqual(result["project_root"], str(self.module.parent))
            self.assertEqual(result["load_order"], [leaf])
            self.assertNotIn(root, self.rows)

    def test_cli_text_and_json_are_consistent(self):
        self.write(self.module, "AGENTS.override.md", "override")
        self.write(self.module, "AGENTS.md", "base")
        arguments = [str(CLI), str(self.module), "--codex-home", str(self.home)]
        for options in ([], ["--json"]):
            stdout = io.StringIO()
            with mock.patch.object(sys, "argv", arguments + options), contextlib.redirect_stdout(stdout):
                chain.main()
            if options:
                self.assertEqual(json.loads(stdout.getvalue())["load_order"],
                                 [str(self.module / "AGENTS.override.md")])
            else:
                self.assertIn("shadowed", stdout.getvalue())
                self.assertIn("(by AGENTS.override.md)", stdout.getvalue())
                self.assertIn("Project budget: 32760/32768 B left", stdout.getvalue())

    def test_cli_cwd_default_and_environment_home(self):
        global_doc = self.write(self.home, "AGENTS.md", "global")
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)}), \
                mock.patch.object(Path, "cwd", return_value=self.module), \
                mock.patch.object(sys, "argv", [str(CLI), "--json"]), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            chain.main()
        self.assertEqual(json.loads(stdout.getvalue())["load_order"], [global_doc])

    def test_file_as_directory_is_reported_without_traceback(self):
        path = self.module / "file"
        path.touch()
        result = subprocess.run([sys.executable, str(CLI), str(path)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a directory", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_fallback_and_conflicting_root_flags(self):
        for args in (["--fallback", "../AGENTS.md"], ["--fallback", ""],
                     ["--cwd-only", "--root-marker", ".git"]):
            result = subprocess.run([sys.executable, str(CLI), str(self.module), *args],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)

    def test_symlink_loop_is_skipped_not_fatal(self):
        (self.module / "AGENTS.override.md").symlink_to("AGENTS.override.md")
        base = self.write(self.module, "AGENTS.md", "base")
        self.assertEqual(self.inspect(self.module)["load_order"], [base])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores file modes")
    def test_unreadable_file_is_reported_and_chain_continues(self):
        locked = Path(self.write(self.module, "AGENTS.md", "secret"))
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o644)
        parent = self.write(self.root, "AGENTS.md", "root")
        result = self.inspect(self.module)
        self.assertEqual(self.rows[str(locked)]["status"], "unreadable")
        self.assertEqual(result["load_order"], [parent])

    def test_truncation_inside_multibyte_character_still_counts_as_text(self):
        path = self.write(self.module, "AGENTS.md", "ab\u4e2d")
        result = self.inspect(self.module, "--max-bytes", "4")
        self.assertEqual(self.rows[path]["status"], "truncated")
        self.assertEqual(result["remaining_project_bytes"], 0)

    def test_negative_budget_is_rejected(self):
        result = subprocess.run([sys.executable, str(CLI), str(self.module), "--max-bytes", "-1"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("nonnegative", result.stderr)


class HelperTests(unittest.TestCase):
    def test_unicode_whitespace_matches_rust_trim_not_python_control_separators(self):
        for text in ("", " \t\n", "\u3000\u0085\u202f"):
            self.assertFalse(chain.has_text(text.encode()))
        for data in (b"x", b"\xff", b"\x1c", "\u200b".encode()):
            self.assertTrue(chain.has_text(data))

    def test_filename_validation_is_platform_specific(self):
        for name in ("", ".", "..", "dir/file", "bad\x00name"):
            with self.assertRaises(argparse.ArgumentTypeError):
                chain.filename(name)
        self.assertEqual(chain.filename("TEAM.md"), "TEAM.md")
        with mock.patch.object(os, "name", "nt"):
            for name in ("dir\\file", "C:file"):
                with self.assertRaises(argparse.ArgumentTypeError):
                    chain.filename(name)

    def test_file_size_missing_parent_directory_and_permission_errors(self):
        for exception in (FileNotFoundError, NotADirectoryError):
            with mock.patch.object(Path, "stat", side_effect=exception):
                self.assertIsNone(chain.file_size(Path("absent")))
        loop = OSError(errno.ELOOP, "loop")
        with mock.patch.object(Path, "stat", side_effect=loop):
            self.assertIsNone(chain.file_size(Path("loop")))
        with mock.patch.object(Path, "stat", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                chain.file_size(Path("denied"))

    def test_io_error_is_reported_as_cli_error(self):
        with mock.patch.object(chain, "inspect_chain", side_effect=OSError("read failed")), \
                mock.patch.object(sys, "argv", [str(CLI)]), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as raised:
                chain.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("read failed", stderr.getvalue())

    def test_missing_root_label(self):
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            chain.print_chain({"project_root": None, "rows": [],
                               "remaining_project_bytes": 1, "max_project_bytes": 1})
        self.assertIn("none (working directory only)", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
