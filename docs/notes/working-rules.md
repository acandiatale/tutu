# Working rules of the session

Long form of `CLAUDE.md` (see `docs/notes/README.md`); entries in their original order.

### Reading order and document rules
In-house **JDK 21 + Spring Boot 4.1.0 migration agent** for company Maven projects. Python 3.10+, CLI `sbmig`.
This branch (`flow-v2`) is **v2**: one OpenRewrite run, the company restructure, an LLM structure review, then
`mvn clean package`, and every build error fixed by an **LLM-written Python fix script** stored per error case and
reused on later projects. The v1 flow (deterministic handlers, KB recipes, SEARCH/REPLACE patches) is the git tag
**`company-v1`** on `main`; its code is deleted here (PLAN-v2 step 4).
Read in this order: `README.md` → `docs/v2/PLAN-v2.md` (the business request, the decisions, the step table) →
`docs/migration-agent/README.md` (the design in one place: Mermaid per flow / node, Korean; `migration-agent.pptx`
beside it, rebuilt by `scripts/handbook/build_migration_agent_deck.js`) → `docs/INTERFACES.md` (contracts of the deployed
system: a topic → section map on top, "Base contracts" = what v2 still runs from before, then one section per increment) → `docs/PLAN.md` (one "Status" table
per round, newest at the bottom) → the doc for the area you touch (`ARCHITECTURE`, `ERROR-HANDLING`, `FLEET`,
`ADAPTERS`, `RECIPES`, `ADVISORIES`, `RUNBOOK`).
**Docs describe the deployed flow-v2 system only (user, 2026-11-11: "v1 시절거는 문서 필요 없어! 현행 버전만 중요해!")**: the
v1-era handbook (`docs/handbook/`, its xlsx / pptx, scripts and test) and the dated review snapshots under `docs/v2/` were
deleted, every `docs/*.md` was cut to present behaviour (v1 history = git tag `company-v1`). State what the code does now;
no "round N / formerly" narratives, no dated change notes appended to a doc. `docs/PROGRESS.md` is the Korean checklist of
what is done (validation level per area, open items): keep it current when a larger piece of work lands.
`scripts/handbook/` builds only the flow deck and the KB map. The KB data map for the business
team is `docs/kb-map/` (`kb-map.html` source, `index.html` single file, `kb-map.md`; `scripts/handbook/build_kb_map.py`).
**`agent-doc/` (2026-11-04)** is the Korean document pack the company feeds to its in-house LLMs (Sonnet / Haiku / GPT
class) so other engineers can diagnose runs and change the code with them: README = index + rules for the LLM, 00…11 one
topic each, ≤ 350 lines / 30 KB per file, no version tags or dates except in 10; `tests/docs/test_agent_doc.py` checks
paths / config keys / CLI names / links / sizes. Update it with the code. The comments of `config/*.yml`
are Korean explanations for a human deciding a value (not technical notes, no version tags); keys / values are the contract.
Record operator-visible changes (CLI, config keys, report sections, log lines) in `docs/PLAN.md` / `docs/INTERFACES.md`
and keep `tests/docs` green.

### Working mode the user asked for
- **Working mode the user asked for**: Claude plans and acts as PM in the main session. Write shared contracts
  first (`sbmig/core/{models,config,interfaces}.py`, docs), then fan implementation out to parallel `model: opus`
  subagents on **disjoint directories** with explicit briefs. Subagents never commit. Integration, test runs and
  commits happen in the main session. Per round: append a "Status" table to `docs/PLAN.md`, update
  `docs/INTERFACES.md` on contract changes, add a fixture + `expected.json` (+ `replay/`) for every new scenario.

### Fast check (Python only)
- Fast check (Python only): `python -m pytest` → ≈ 6,230 passed, 62 deselected, **about 2 minutes** (2026-11-18). It runs
  in parallel by default (pytest-xdist: `addopts = "-n auto --dist load -m 'not integration'"`, at most 8 workers — the
  root `conftest.py` caps `auto`); `-n 0` is the serial run (≈ 10 min), `-m integration` replaces the marker filter. After
  pulling, `pip install -e ".[dev]"` once more: without pytest-xdist pytest refuses the `-n` option. Do NOT pass
  `-o addopts=""` any more (it switches the parallel run and the marker filter off). The serial run took 16 minutes
  until 2026-11-18; an audit found that the time was git, not slow tests: 26,000 git processes per run, and macOS's
  `/usr/bin/git` is the Xcode `xcrun` shim, three times slower per call than the binary behind it. The root conftest
  now puts a private folder holding only a symlink to the real git first on `PATH` (the header's `git:` line says
  which git is used), and a workspace's git calls switch automatic maintenance off (`maintenance.auto=false`,
  `gc.auto=0` in `Workspace.GIT_CONFIG`, also in production). The same audit removed 66 tests that another test
  covers or that checked code that no longer exists, and repaired tests that could not fail; a test that pins a bug
  from a company run or a review stays even when it looks redundant. Until 2026-11-12 `tests/build` (381 tests) was silently
  left out of every root-level run — pytest skips a directory named `build` by default; `norecursedirs` in pyproject now
  keeps it in. When a total does not grow by the number of tests added, compare per-file counts (`--collect-only -q`).
  `ruff check sbmig tests` has pre-existing style findings (mostly `UP045`); lint is not a gate here, so fix only what
  you touch and never run a repo-wide `ruff --fix` inside a feature round.

### The whole-code review (2026-11-18, v2.1z-av).
- **The whole-code review (2026-11-18, v2.1z-av).** The user asked for an inspection of everything ("문제될 사항들이
  보이는지 비어있는곳이 있는지"). Seven read-only reviewers by area plus one for what nobody had reached; 51 findings,
  each reproduced before it was reported, fixed test first on disjoint files (`docs/INTERFACES.md` "v2.1z-av" lists
  every changed behaviour). What to carry forward:
  - Rules that changed and are easy to get wrong again: at the end of the fix loop the last try that did not help
    (`no_change` / `inconclusive`) is rolled back, a partial one stays; a stop request is ignored once every planned
    final build has a result; a transfer failure is `repository_unreachable` (never "not found", never an LLM try);
    managed versions are judged per company parent (`ParentChainFacts.managed_for`), not on the merged set; the
    remediation planner never jumps to a major the scanner did not name, never bumps a version that already meets
    the hint, never changes a property several artifacts share unless the target exists for all of them.
  - Main and Worker: `sbmig_version()` carries a digest of the running code, and the configuration digests and the
    version are pinned when the Job is CREATED (not at upload). After pushing an image the web pod must be
    restarted; a run uploaded in between is refused with a sentence that says so.
  - Where the gaps were: borders between two people's code (a field written on one side and never read on the
    other, a flow or mode a change forgot, a report sentence naming a file nobody writes, a config key documented
    for a path that does not read it). When a feature spans parts, check both ends of each border before calling
    it done, and render what the reader will see.
  - Left to the user: a second web pod is not detected (`replicas: 1` + `Recreate` in 40 are the control, the user
    manages it by yaml); retention of old run folders ("회의 나눠보기로 해서 아직 안나왔구"); build leftovers outside
    `target/` in `result.zip`.

### Disk walls for test runs (2026-11-17)
- **Disk walls for test runs (2026-11-17)**: a review subagent's scratch test (a writer thread with no size or time
  limit) wrote one 118 GB file and filled the developer's disk. A rule in a brief is a promise; these are the walls.
  The root `conftest.py` gives every pytest run whose tests are under the repository a per-file size cap
  (`RLIMIT_FSIZE`, 1024 MiB: the writer gets `OSError: File too large`), a free-space floor (5120 MiB) and a cap on
  the run's own basetemp (4096 MiB); the last two end the run with exit 125 and `bounded: STOPPED: <reason>`. Env
  `BOUNDED_FILE_MB` / `BOUNDED_FLOOR_MB` / `BOUNDED_GROWTH_MB`, `0` = off. The run's header prints a `bounded:` line;
  **a pytest run without that line has no wall** (its tests are outside the repository), so scratch tests live under
  `out/scratch/<topic>/` (ignored by git), never in a session scratchpad or `/tmp`. Everything else (a scratch
  script, a demo run, a test that must live outside) runs through
  `.venv/bin/python scripts/bounded.py [--file-mb N] [--seconds N] [--tmp-mb N] -- <command>`: the same caps plus a
  wall-clock cap (default 1800 s), the whole process group is killed, the command's `TMPDIR` is a folder the wrapper
  measures and removes; exit 124 = time, 125 = disk, 126 = refused to start. The walls bound the amount, not the
  judgment: a scratch run that timed out or was stopped is never started again before looking at what it wrote, and
  every brief still says so.

### Korean handover comments (2026-10-28, the business team's request; rewritten 2026-11-12 after the same team said the Korean "너무 ai티 난다"; tightened 2026-11-25 after reviewers called the comments 지저분하다; polished 2026-11-27, the user: "보자마자 알기 쉽게 … 파일 최상단에 붙이는 주석은 그냥 어떤 일을 하는지만 간략하게")
- **Korean handover comments (2026-10-28, the business team's request; rewritten 2026-11-12 after the same team said
  the Korean "너무 ai티 난다"; tightened 2026-11-25 after reviewers called the comments 지저분하다; polished 2026-11-27,
  the user: "보자마자 알기 쉽게 … 파일 최상단에 붙이는 주석은 그냥 어떤 일을 하는지만 간략하게")**: every module
  under `sbmig/` starts its docstring with a Korean block and every public top-level class / function has Korean first in
  its docstring; a blank line; then, only where it helps, an English part. **A module's Korean block is one or two
  lines that say what the file does**: no list, no callers, no rules (those live in the English note; the one
  exception is the package map in `sbmig/__init__.py`). **Every Korean line reads at a glance** (section 3.1 of the
  convention): one fact per sentence, the case first and then what happens ("pom이 있으면 Maven으로 본다."), the
  meaning instead of the mechanism ("NaN과 무한대", not "유한하지 않은 float"), the core only. **The reviewers read only the Korean** (the
  user: "한글만 읽으실거라"), so the Korean is what must be clean: written like a Korean developer's own comment, the
  first line says what the function does, then the few short lines a reader needs (what comes back when something is
  missing, what is raised, the condition that changes the behaviour; "1줄 고집 안해도 돼 … 알아야 할 정보는 들어있어야지"),
  never a long-winded paragraph; "~한다." endings, particles attached (`KB에`), identifiers verbatim, and never an em
  dash, arrow, bold, version tag (`v2.1…`), date, review / round label or the story of how a bug was found. Inline
  comments are Korean, one line, which case this is and what is done about it (the reason as a second short sentence
  when the code does not show it); no English twin of a Korean comment; section banners carry a short Korean title. **The English part is the working note for whoever changes the code** ("영어는 너가 작업에 유리한 방향으로"):
  rules, invariants, failure behaviour, couplings, measured tool facts and the contract pointer
  (`docs/INTERFACES.md "v2.1z-…"`) stay there; history, dates and restatements of the Korean go (they belong to the
  commit message and `docs/INTERFACES.md`). Verbs 호출한다 / 실행한다 / 기록한다 / 예외를 던진다, not 부른다 / 돈다 /
  적는다 / 올린다. Convention, glossary and examples: `docs/v2/CODE-COMMENTS-KO.md`;
  `tests/docs/test_korean_comments.py` fails for a new module or public definition without Korean, for a module
  header with more than two Korean lines and for a Korean comment line with one of those tells (English lines are not
  checked). A comment-only change is proved by comparing
  the syntax tree without docstrings with HEAD's. The page's comments and `config/*.yml` comments follow the same
  wording; `deploy/` comments were left as they are (the company keeps hand-filled copies of the manifests). Prompt
  `.md` files, tests and `coding/` stay English.

### The hand-over document is one source in three forms (2026-12-28, v2.1z-fn).
- `docs/handover/HANDOVER.md` is written by hand in a small markdown subset. `docs/handover/handover.html` is generated
  from it (`scripts/handbook/build_handover.py`; `tests/docs/test_handover.py` checks that the page is current and
  that links and paths exist). `docs/handover/handover.pptx` is built by its own script and holds its facts a second
  time.
- After an edit of the md: rebuild the page, run `tests/docs`, and carry a changed fact into
  `scripts/handbook/build_handover_deck.js`.
- What the review of the first version found, worth remembering for any entry document. An order written from the
  documents was wrong in two places where the code was right (the report is written after the remediation; the
  remediation loop goes back to the library list). The exit-code table was wrong for the cases nobody types on
  purpose. Commands that worked for the writer depended on the writer's shell (`JAVA21_HOME`, the report language).
  A reviewer who types the commands in a fresh shell finds these; a reader of the text does not.
