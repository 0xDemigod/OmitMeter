# OmitMeter: staged import checks

These are historical results from the public rc6 revision and earlier builds, not a new evaluation of 1.2.0rc7. Use the evaluated executables and fixtures from the original revisions to reproduce them; do not substitute the current standalone file. New rc7 test results, when available, are separate.

The comparison is against OmitMeter 1.2.0rc5, not another tool. Both builds
ran on macOS with CPython 3.15.2 before packaging.

The [scorer](tools/compare_missing.py) runs four modes. A file counts as
**automatic** if any mode warns about it, and **manual** if it only appears
in a requested list. These are not default-command scores.

## Four blind sets

Each row shows the first run, before anyone reviewed the failures or
tuned the checker. The agents that built the fixtures used Python, Node
and TypeScript rules without seeing OmitMeter’s source.

| Set | Build | Automatic | Manual | Missed | Wrong file named | False alarms on quiet commits |
|---|---|---:|---:|---:|---:|---:|
| 1 | rc5 | 6/49 | 14 | 29 | 3 | 1/42 |
| 1 | new, first run | 42/49 | 1 | 6 | 3 | 1/42 |
| 2 | rc5 | 2/43 | 22 | 19 | 1 | 1/38 |
| 2 | new, first run | 32/43 | 3 | 8 | 4 | 2/38 |
| 3 | rc5 | 4/53 | 19 | 30 | 4 | 2/52 |
| 3 | new, first run | 40/53 | 4 | 9 | 3 | 3/52 |
| 4 | rc5 | 2/25 | 9 | 14 | 1 | 1/25 |
| 4 | new, first run | 20/25 | 1 | 4 | 1 | 1/25 |

In set 1 the original scorer counted `src/utils/date.ts` in
`js-rename-unchanged-caller` twice, once as automatic and once as manual.
The table counts it once, as automatic. That leaves one manual-only result.

The build changed between sets. Set 4 is closest to the final build.
After it, one `--content` condition changed, and a review led to four
fixes: deleted sources in packages with ignored build output, speed with many
importers, malformed `workspaces`, and negated workspace globs. Set 4 leans
towards monorepos and dependency files.

The final build, on cases it has now been fixed against: 47/49, 39/43, 43/53
and 20/25, with no wrong file or false alarm recorded. Across 170 expected
paths, 149 were flagged automatically, 5 appeared only on a manual list and
16 were missed. Warnings cleared after
staging in every case where staging was the fix, and no checked repository
was modified. Four runs in set 3 are `--content` refusing more than 12
staged paths, in both builds. They are not counted as quiet.

Most JavaScript and TypeScript cases were not executed, since Node was not
installed. Their labels rest on documented behaviour. The Python labels in
sets 3 and 4 were checked by running the staged files.

## Real commits

Four sphinx commits broke an import and were repaired later. The missing
files were put back as untracked. The new build reports all four, and every
missing file. rc5 reports one, partly, with `--content`. In the other three
the files appear only with `--worktree --include-new`.

| Commit | What was missing |
|---|---|
| `846ab3a74` | `sphinx/websupport/errors.py`, fixed by "Somehow I always forget to add files..." |
| `a08651e6d` | the four files of `sphinx/websupport/storage/` |
| `8a06a42c3` | `sphinx/util/typing.py` |
| `d277a0124` | two callers of the renamed `sphinx/cmdline.py` |

Commits replayed unchanged, default options: 0 false alarms in 300 sphinx
commits and 25 each from two small projects, for both builds.

## Deliberately hidden files

For each replay, the checker saw a real commit with one file left out.
The omissions were deliberate, not mistakes by the original authors.

| Hidden file, default mode | rc5 | New |
|---|---:|---:|
| Added file that some import seems to name | 0/32 | 28/32 |
| Added file that no import names | 0/55 | 0/55 |
| Modified file left unstaged | 0/85 | 7/85 |

rc5 lists 19 of those 32 when run with `--worktree --include-new`. The four
the new build leaves out are sphinx test fixtures. Three are loaded by name
from a string and one is an `__init__.py` its folder works without. A
modified file is reported only when the commit would break without it. In
`--content` mode both builds named one unrelated file, `doc/intro.rst`.

## Still missed

- `sys.path` changes, templates, subprocess scripts, computed imports
- entry points, `bin` scripts, worker URLs, test setup files, data files
- methods, enum members and keyword arguments: manual suggestions only
- other branches of conditional exports, and an unstaged `imports` entry
- a namespace package split across several projects

## Repeat it

```sh
python3 tools/compare_missing.py tools/blind_cases/set4.py old=/path/to/rc5.py new=/path/to/evaluated-build.py -v
python3 tools/replay_missing.py /path/to/sphinx new=/path/to/evaluated-build.py -n=300 --seed=11 --intact-only
python3 tools/replay_missing.py /path/to/sphinx new=/path/to/evaluated-build.py --mistake=846ab3a74:bc155cac92
```

The macOS replay did not cover Windows, Git 2.35 or `pip install .`.

## Release candidate 1.2.0rc6

On Linux with Python 3.12.16 and Git 2.56.1, 302 tests passed. The bundled
CLI was checked separately in 12 temporary Git scenarios across Python,
JavaScript and TypeScript. With the import staged and its file untracked,
`--check` exited 1. Staging the file cleared the warning. An import added
only to the working copy did not trigger it. The dashboard test used 100
synthetic replay events.

The sections below describe older builds, not the current release candidate.

# Earlier rc5 checks

## Staged import, untracked module

A new file has no history. This version looks at what the staged code imports
and whether an untracked path matches. Run it explicitly with
`--worktree --include-new`. The suggestion itself never makes a commit fail.

| Synthetic Git fixtures | RC4 | Short-name patch | RC5 |
|---|---:|---:|---:|
| Missing modules correctly identified | 0/12 | 0/12 | 12/12 |
| Quiet after staging the module | 12/12 | 12/12 | 12/12 |
| Quiet on controls | 15/15 | 15/15 | 15/15 |
| Ordinary test companion still shown | 1/1 | 1/1 | 1/1 |

The raw output has one row per build and scenario.
The script checks normal and JSON output against each other and checks the
index bytes after each pair of commands. An omission counts only if both
the exact path and staged consumer match, without extra suggestions. Test
cases include relative and absolute imports, aliases, a source root, and a
working-tree edit made after staging. Controls include ignored files, invalid
syntax, shadowed modules, names inside strings, and ambiguous package roots.

To repeat this earlier rc5 check with a saved rc5 executable, use Python
3.10+ and Git:

```sh
python3 tools/bench_new.py /path/to/rc5.py > new-imports.csv
```

The script scores the optional worktree suggestions, not the current
release candidate's separate automatic commit-check warnings. The CSV
records the digest of each supplied executable. These are constructed
cases, not an estimate of performance on a random repository. No other
product was benchmarked.

## Historical predictions

A commit snapshot cannot tell us which files were untracked on its author's
computer. We therefore cannot score this new check on the historical set.

The previous RC4 replay includes 40 suspected
omissions and 200 nearby comparison commits across 16 repositories. RC4
ranked the target first in 10/40 and in its top three in 16/40. Automatic
warnings correctly named 2/40; 4/200 comparison commits also triggered
warnings. No claim that these controls are all clean. The 22 size refusals
remain in the denominators. These figures are for RC4, not a rerun of RC5.

A shorter list didn't earn its keep: limiting single-file changes to one
suggestion cut comparison paths from 346 to 284 but lost a correct third
choice. We left that change out. We also kept the size refusal explicit:
switching to a path-only list on refused cases would add 57 comparison paths
to recover two more suspected omissions, both in the same repository.

## Verification

Tested locally on Linux, CPython 3.12.16 and Git 2.56.1. All 152 tests passed. The source suite,
portable CLI, demo and offline dashboard were checked. No Windows or macOS
test run.

A separate 20-case CLI review exposed two misses: hyphens in a script
name and in an enclosing directory. Both are now regression tests. The
other 18 cases kept the same output. After staging all files, each of the
20 cases was quiet. This is a compatibility check, not a second accuracy
benchmark. Eight new-import tests also passed on Linux with Python 3.13.5.
