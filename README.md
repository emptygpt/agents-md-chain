# AGENTS.md Chain

Find why Codex skipped your nested `AGENTS.md` or stopped reading it partway through.
The CLI shows startup load order, each candidate's status, and the remaining project byte budget.

## Check your project

From this checkout, pass the directory in your project where you start Codex:

```sh
python3 agents_md_chain.py path/to/working-directory
```

`path/to/working-directory` is a placeholder: replace it with a real directory, for example `.` for the current directory. A path that does not exist exits with `directory not found`.

In the output, check `Path`, `Status`, `Loaded B`, and `Left B`.

Python 3.8+ standard library only. This is a static check of a fresh startup for one local directory.

## Reproduce a missing nested instruction

From this checkout, create a synthetic repository. The empty override beside the nested file is the bad input.

```sh
mkdir -p demo/services/parser demo/codex-home
git init -q demo
printf '# Root rules\n' > demo/AGENTS.md
printf '# Parser rules\n' > demo/services/parser/AGENTS.md
: > demo/services/parser/AGENTS.override.md
python3 agents_md_chain.py demo/services/parser --codex-home demo/codex-home --max-bytes 16
```

Example output from a checkout at `/tmp/example`.

```text
Project root: /tmp/example/demo
Scope    Status            File B Loaded B  Left B  Path
global   missing                -        0      16  /tmp/example/demo/codex-home
project  loaded                13       13       3  /tmp/example/demo/AGENTS.md
project  missing                -        0       3  /tmp/example/demo/services
project  blank                  0        0       3  /tmp/example/demo/services/parser/AGENTS.override.md
project  shadowed              15        0       3  /tmp/example/demo/services/parser/AGENTS.md (by AGENTS.override.md)
Project budget: 3/16 B left
```

Remove the empty override to let Codex select the nested file. With this budget the nested file will then be `truncated`, with 3 of its 15 bytes loaded. Starting Codex at `demo` limits startup discovery to the root, so neither nested file appears in that chain.

## Options and details

```sh
python3 agents_md_chain.py path/to/working-directory --max-bytes 65536 --fallback TEAM_GUIDE.md --json
python3 -B -m unittest -v
```

The CLI reads local instruction files and emits paths and sizes. `--json` includes an explicit `load_order` array. Treat the output as local diagnostic data because it contains absolute paths.

The default project budget is 32,768 raw bytes. Global instructions and separators sit outside that budget. The global search falls back past a blank override. For projects, Codex CLI 0.174.0 selects the highest-priority file in each directory before checking whether it is blank, so an empty project override still shadows the same-directory base file. `blank-prefix` means the available budget covered only whitespace and that prefix used no bytes of the budget.

Use `--max-bytes` and repeated `--fallback` flags to mirror effective `project_doc_max_bytes` and `project_doc_fallback_filenames`. Use repeated `--root-marker` flags to replace the `.git` default, `--cwd-only` to disable root detection, and `--untrusted` to model a project explicitly marked as untrusted. The global directory defaults to `CODEX_HOME` or `~/.codex` and can be set with `--codex-home`.

To inspect a native run, use `codex debug prompt-input` from that directory with the same config. The native debug command can display the contents of instruction files.

## References

- [Codex issue #12115](https://github.com/openai/codex/issues/12115)
- [Official AGENTS.md guide](https://developers.openai.com/codex/guides/agents-md)

MIT licensed.
