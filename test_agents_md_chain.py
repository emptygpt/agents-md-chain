import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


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
        result = subprocess.run([sys.executable, str(CLI), str(directory), "--codex-home",
                                 str(self.home), "--json", *options],
                                capture_output=True, text=True, check=True)
        response = json.loads(result.stdout)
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
        for args, text in [([str(self.module / "missing")], "missing"),
                           ([str(self.module), "--max-bytes", "-1"], "must be nonnegative")]:
            result = subprocess.run([sys.executable, str(CLI), *args],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn(text, result.stderr)


if __name__ == "__main__":
    unittest.main()
