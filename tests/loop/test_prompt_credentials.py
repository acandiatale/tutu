"""Credentials of a project never reach the fix-loop prompt, and a masked value never reaches a project file.

Driven through the real orchestrator + fix loop with the real `LLMFixer`, the real script runner and a fake LLM that
records what it is sent (`FakeLLMClient`, with its replay recorder on): (a) a pom error puts the pom into the prompt,
(b) a settings error puts `application.yml` into it, (c) the error TEXT carries a repository URL with user info.
"Before" switches the masking off (identity) and shows the values in the prompt; "after" is the shipped code.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import sbmig.fix.context as context_mod
import sbmig.fix.fixer as fixer_mod
from sbmig.core.models import BuildError, ErrorKind
from sbmig.core.workspace import Workspace
from sbmig.fix.client import FakeLLMClient
from sbmig.fix.fixer import LLMFixer
from sbmig.fix.prompt_mask import MASK_TOKEN
from sbmig.kb.store import FileKnowledgeBase
from sbmig.loop.completion import CompletionLoop
from sbmig.loop.fixloop import BuildFixLoop
from sbmig.script import ScriptRunner

from .fakes import FakeBuildRunner, FakeKB, bad_build, case_of, make_profile, ok_build, v2_plan
from .test_orchestrator import make_orch

SECRETS = {
    "pom-url": "N3xus-Repo-Pass",
    "yml-oracle": "tiger",
    "yml-mysql": "My5ql-Pass",
    "yml-password": "S3cr3t-DB-Pass",
    "yml-secret-key": "S3cr3t-JWT-Key",
    "props-oracle": "Pr0psTiger",
    "props-mysql": "Pr0ps-My5ql",
    "props-password": "Pr0ps-DB-Pass",
    "props-secret-key": "Pr0ps-JWT-Key",
}
URL = "https://deploy:N3xus-Repo-Pass@nexus.example.invalid/repository/public/"
POM = f"""<project>
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.x</groupId><artifactId>demo</artifactId><version>1</version>
  <repositories>
    <repository><id>nexus</id><url>{URL}</url></repository>
  </repositories>
  <dependencies>
    <dependency><groupId>com.x</groupId><artifactId>lib</artifactId><version>1.0</version></dependency>
  </dependencies>
</project>
"""
YML = """spring:
  datasource:
    url: jdbc:oracle:thin:scott/tiger@db.example.invalid:1521/ORCL
    username: app
    password: S3cr3t-DB-Pass
  second:
    url: jdbc:mysql://appuser:My5ql-Pass@db.example.invalid/app
  zipkin:
    base-url: http://zipkin:9411/
jwt:
  secret-key: S3cr3t-JWT-Key
"""
PROPS = """spring.datasource.url=jdbc:oracle:thin:scott/Pr0psTiger@db.example.invalid:1521/ORCL
spring.datasource.password=Pr0ps-DB-Pass
second.url=jdbc:mysql://appuser:Pr0ps-My5ql@db.example.invalid/app
jwt.secret-key=Pr0ps-JWT-Key
"""
YML_PATH = "src/main/resources/application.yml"
PROPS_PATH = "src/main/resources/application.properties"
# what each case's fix changes (path, old, new); the fake build passes once `new` is in the file
MARK = {"pom": ("pom.xml", "</project>", "<!-- fixed --></project>"),
        "settings": (YML_PATH, "base-url: http://zipkin:9411/", "base-url: fixed"),
        "url": ("pom.xml", "</project>", "<!-- fixed --></project>")}
# the secrets each case's prompt held before the masking (measured)
EXPECTED_BEFORE = {"pom": {"pom-url"}, "settings": {"yml-oracle", "yml-mysql", "yml-password", "yml-secret-key"},
                   "url": {"pom-url"}}


def project(tmp: Path) -> Path:
    src = tmp / "src" / "demo"
    (src / "src/main/java/com/x").mkdir(parents=True)
    (src / "src/main/resources").mkdir(parents=True)
    (src / "pom.xml").write_text(POM)
    (src / YML_PATH).write_text(YML)
    (src / PROPS_PATH).write_text(PROPS)
    (src / "src/main/java/com/x/Foo.java").write_text("package com.x;\nclass Foo {}\n")
    return src


def error_for(case: str) -> BuildError:
    if case == "pom":
        return BuildError(kind=ErrorKind.DEPENDENCY_RESOLUTION, file="pom.xml", module="demo",
                          message="Could not resolve dependencies for project com.x:demo:jar:1: com.x:lib:jar:1.0 was "
                                  "not found", signature="dep|lib", signature_generic="dependency_resolution|lib")
    if case == "settings":
        return BuildError(kind=ErrorKind.UNKNOWN, file=YML_PATH, module="demo", line=9,
                          message="leftover of sleuth (setting): the key `spring.zipkin.base-url` is still set",
                          signature="set|zipkin", signature_generic="unknown|zipkin")
    msg = f"Failed to collect dependencies at com.x:lib:jar:1.0: Could not find artifact com.x:lib:jar:1.0 in nexus ({URL})"
    return BuildError(kind=ErrorKind.DEPENDENCY_RESOLUTION, module="demo", message=msg, raw="[ERROR] " + msg,
                      signature="dep|url", signature_generic="dependency_resolution|url")


def good_answer(case: str) -> str:
    path, old, new = MARK[case]
    return ("<analysis>a</analysis>\n<solution>s</solution>\n<script>\n"
            f"def fix(p):\n    p.replace({path!r}, {old!r}, {new!r}, 1)\n</script>\n")


def run_case(cfg, tmp: Path, case: str, answers: list[str] | None = None, *, max_iterations: int | None = None,
             kb=None):
    c = cfg.model_copy(deep=True)
    c.kb.dir = str(tmp / "kb")
    c.llm.record_dir = str(tmp / "rec-fixer")
    if max_iterations is not None:
        c.loop.phases["verify"].max_iterations = max_iterations
    ws = Workspace.from_input(project(tmp), tmp / "out", run_id="t-cred")
    path, _old, new = MARK[case]

    def build(w, call):
        return ok_build() if new in w.read(path) else bad_build(error_for(case))

    client = FakeLLMClient(answers or [good_answer(case)], record_dir=tmp / "rec-client")
    orch = make_orch(c, ws, plan=v2_plan(review=False), profile=make_profile(), build=FakeBuildRunner(ws, fn=build),
                     fixer=LLMFixer(c, client), kb=kb if kb is not None else FileKnowledgeBase(c),
                     runner=ScriptRunner(c))
    return client, ws, orch.run()


def prompt_text(client) -> str:
    return "\n".join(m.content for call in client.calls for m in call["messages"])


def held(text: str) -> set[str]:
    return {k for k, v in SECRETS.items() if v in text}


@pytest.fixture()
def unmasked(monkeypatch):
    """The code before the masking: every masking entry is the identity."""
    ident = lambda *a: a[-1] if len(a) > 1 else a[0]
    monkeypatch.setattr(context_mod, "mask_section", lambda t: t)
    monkeypatch.setattr(fixer_mod, "mask_text", lambda t: t)
    monkeypatch.setattr(fixer_mod, "mask_file_text", ident)
    monkeypatch.setattr(fixer_mod, "mask_diff", lambda t, path=None: t)


# ------------------------------------------------------------------ the three measured cases
@pytest.mark.parametrize("case", ["pom", "settings", "url"])
def test_before_the_prompt_held_the_values(cfg, tmp_path, case, unmasked):
    client, ws, report = run_case(cfg, tmp_path, case)
    assert client.calls and report.success
    assert held(prompt_text(client)) == EXPECTED_BEFORE[case]


@pytest.mark.parametrize("case", ["pom", "settings", "url"])
def test_after_no_value_reaches_the_prompt_or_the_llm_records(cfg, tmp_path, case):
    client, ws, report = run_case(cfg, tmp_path, case)
    assert client.calls and report.success                   # the fix still works on the real values
    text = prompt_text(client)
    assert held(text) == set() and MASK_TOKEN in text
    # the replay recorder of the client and the fixer's own records hold prompt text: read them back
    records = sorted((tmp_path / "rec-client").glob("llm-*.json")) + sorted((tmp_path / "rec-fixer").glob("*.json"))
    assert records
    for f in records:
        assert held(f.read_text()) == set(), f.name
    rec = json.loads(sorted((tmp_path / "rec-client").glob("llm-*.json"))[0].read_text())
    assert MASK_TOKEN in rec["messages"][-1]["content"]
    # the project keeps its own values: the fix ran on the real files
    assert ws.read("pom.xml").count("N3xus-Repo-Pass") == 1 and "S3cr3t-DB-Pass" in ws.read(YML_PATH)


def test_settings_case_prompt_masks_each_class_and_keeps_the_rest(cfg, tmp_path):
    client, ws, report = run_case(cfg, tmp_path, "settings")
    user = client.calls[0]["messages"][-1].content
    assert f"url: jdbc:oracle:thin:scott/{MASK_TOKEN}@db.example.invalid:1521/ORCL" in user
    assert f"url: jdbc:mysql://appuser:{MASK_TOKEN}@db.example.invalid/app" in user
    assert f"    password: {MASK_TOKEN}\n" in user and f"  secret-key: {MASK_TOKEN}\n" in user
    assert "    username: app\n" in user and "base-url: http://zipkin:9411/" in user


# ------------------------------------------------------------------ a masked value never reaches a project file
def test_a_script_that_rewrites_the_masked_line_is_rejected(cfg, tmp_path):
    # the LLM writes back the file as it saw it in the prompt (masked), with its fix: rejected, then a good answer
    masked = YML.replace("S3cr3t-DB-Pass", MASK_TOKEN).replace("base-url: http://zipkin:9411/", "base-url: fixed")
    bad = ("<analysis>a</analysis>\n<solution>s</solution>\n<script>\n"
           f"def fix(p):\n    p.write({YML_PATH!r}, {masked!r})\n</script>\n")
    client, ws, report = run_case(cfg, tmp_path, "settings", [bad, good_answer("settings")])
    atts = [a for pr in report.phases for a in pr.attempts]
    first = atts[0]
    assert first.outcome == "apply_failed"
    assert any("a masked value is left as it is in the file" in e and YML_PATH in e for e in first.apply_errors)
    # the second ask was told why; the run ends with the real values in place
    assert "a masked value is left as it is in the file" in client.calls[1]["messages"][-1].content
    assert report.success and ws.read(YML_PATH) == YML.replace("base-url: http://zipkin:9411/", "base-url: fixed")
    assert MASK_TOKEN not in ws._git("log", "-p", "--", YML_PATH).stdout
    events = [json.loads(ln) for ln in ws.journal_path.read_text().splitlines()]
    assert any(e.get("event") == "mask_token" and e.get("paths") == [YML_PATH] for e in events)


def test_edits_whose_replacement_holds_the_token_leave_the_file_byte_identical(cfg, tmp_path):
    edits = [{"op": "replace", "path": PROPS_PATH, "old": "jwt.secret-key=Pr0ps-JWT-Key",
              "new": f"jwt.secret-key={MASK_TOKEN}\nspring.zipkin.enabled=false", "desc": "d"},
             {"op": "replace", "path": YML_PATH, "old": "base-url: http://zipkin:9411/", "new": "base-url: fixed",
              "desc": "d"}]
    bad = ("<analysis>a</analysis>\n<solution>s</solution>\n<no_script>project specific</no_script>\n"
           f"<edits>{json.dumps(edits)}</edits>\n")
    client, ws, report = run_case(cfg, tmp_path, "settings", [bad], max_iterations=1)
    atts = [a for pr in report.phases for a in pr.attempts if a.source != "kb-script"]
    assert atts and atts[0].outcome == "apply_failed"
    assert any(PROPS_PATH in e and "mask token" in e for e in atts[0].apply_errors)
    assert ws.abs(PROPS_PATH).read_bytes() == PROPS.encode() and ws.abs(YML_PATH).read_bytes() == YML.encode()
    assert not report.success
    log = ws._git("log", "--format=%s").stdout
    assert "fix(edits:" not in log


def test_a_stored_script_that_writes_the_token_is_rejected(cfg, tmp_path):
    kb = FakeKB()
    stored = ("def fix(p):\n"
              f"    p.replace({PROPS_PATH!r}, 'Pr0ps-DB-Pass', {MASK_TOKEN!r}, 1)\n"
              f"    p.replace({YML_PATH!r}, 'base-url: http://zipkin:9411/', 'base-url: fixed', 1)\n")
    kb.cases.seed(case_of("unknown|zipkin"), stored)
    client, ws, report = run_case(cfg, tmp_path, "settings", kb=kb)
    atts = [a for pr in report.phases for a in pr.attempts]
    reuse = [a for a in atts if a.script_mode == "reuse"]
    assert reuse and reuse[0].outcome == "apply_failed"
    assert any("mask token" in e and PROPS_PATH in e for e in reuse[0].apply_errors)
    assert ws.abs(PROPS_PATH).read_bytes() == PROPS.encode()
    assert report.success and client.calls                    # the LLM's fix came after the rejected stored script


def test_the_completion_loop_inherits_the_check():
    # CompletionLoop runs `_run_script` / `_llm_try` of BuildFixLoop and overrides neither apply path nor the check
    for name in ("_run_script", "_apply_edits", "_mask_token_rejected", "_touched_since"):
        assert getattr(CompletionLoop, name) is getattr(BuildFixLoop, name), name


# ------------------------------------------------------------------ only what a try ADDS is rejected
def _with_token_already(tmp: Path, rel: str) -> None:
    p = tmp / "src" / "demo" / rel
    p.write_text(f"# sample written by the owners: {MASK_TOKEN}\n" + p.read_text())


def test_a_file_that_already_holds_the_token_can_still_be_fixed(cfg, tmp_path, monkeypatch):
    real_project = project

    def project_with_token(tmp):
        src = real_project(tmp)
        _with_token_already(tmp, YML_PATH)
        return src
    monkeypatch.setattr(__import__(__name__, fromlist=["project"]), "project", project_with_token)
    client, ws, report = run_case(cfg, tmp_path, "settings")
    assert report.success and "base-url: fixed" in ws.read(YML_PATH)
    assert ws.read(YML_PATH).count(MASK_TOKEN) == 1
    assert not any(e for pr in report.phases for a in pr.attempts for e in a.apply_errors if "mask token" in e)


def test_a_try_that_adds_a_second_token_to_such_a_file_is_rejected(cfg, tmp_path, monkeypatch):
    real_project = project

    def project_with_token(tmp):
        src = real_project(tmp)
        _with_token_already(tmp, YML_PATH)
        return src
    monkeypatch.setattr(__import__(__name__, fromlist=["project"]), "project", project_with_token)
    bad = ("<analysis>a</analysis>\n<solution>s</solution>\n<script>\ndef fix(p):\n"
           f"    p.replace({YML_PATH!r}, 'S3cr3t-DB-Pass', {MASK_TOKEN!r}, 1)\n"
           f"    p.replace({YML_PATH!r}, 'base-url: http://zipkin:9411/', 'base-url: fixed', 1)\n</script>\n")
    client, ws, report = run_case(cfg, tmp_path, "settings", [bad, good_answer("settings")])
    first = [a for pr in report.phases for a in pr.attempts][0]
    assert first.outcome == "apply_failed" and any("mask token" in e for e in first.apply_errors)
    assert report.success and "S3cr3t-DB-Pass" in ws.read(YML_PATH) and ws.read(YML_PATH).count(MASK_TOKEN) == 1


def test_a_new_file_with_the_token_is_rejected(cfg, tmp_path):
    bad = ("<analysis>a</analysis>\n<solution>s</solution>\n<script>\ndef fix(p):\n"
           f"    p.write('src/main/resources/extra.properties', 'db.password={MASK_TOKEN}\\n')\n"
           f"    p.replace({YML_PATH!r}, 'base-url: http://zipkin:9411/', 'base-url: fixed', 1)\n</script>\n")
    client, ws, report = run_case(cfg, tmp_path, "settings", [bad, good_answer("settings")])
    first = [a for pr in report.phases for a in pr.attempts][0]
    assert first.outcome == "apply_failed" and any("extra.properties" in e for e in first.apply_errors)
    assert report.success and not ws.exists("src/main/resources/extra.properties")


def test_before_counts_by_source(cfg, tmp_path):
    """Tracked at `pre` → git; ignored → the shield's bytes, else unknown (None = the strict rule); new → 0."""
    c = cfg.model_copy(deep=True)
    src = project(tmp_path)
    (src / ".gitignore").write_text("local.yml\n")
    (src / "local.yml").write_text(f"x: {MASK_TOKEN}\n")
    (src / YML_PATH).write_text(YML + f"# {MASK_TOKEN}\n")
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-count")
    ws.git_init()
    loop = BuildFixLoop(c, ws, FakeBuildRunner(ws), None, None, FakeKB(), make_profile())
    pre = ws.head()
    assert loop._token_count_before(pre, YML_PATH) == 1
    assert loop._token_count_before(pre, "src/main/resources/new.yml") == 0
    assert loop._token_count_before(pre, "local.yml") is None          # ignored, not shielded: unknown
    ws.shield_ignored()
    assert ws.shield_bytes("local.yml") is not None
    assert loop._token_count_before(pre, "local.yml") == 1             # ignored and shielded: its bytes
    assert loop._token_count_before("", YML_PATH) is None


# ------------------------------------------------------------------ the count is taken over the whole try
OLD_JAVA = "src/main/java/com/x/Old.java"
NEW_JAVA = "src/main/java/com/x/New.java"


def _project_with_token_in_old_java(monkeypatch):
    real_project = project

    def with_old(tmp):
        src = real_project(tmp)
        (src / OLD_JAVA).write_text(f"package com.x;\n// sample value: {MASK_TOKEN}\nclass Old {{}}\n")
        return src
    monkeypatch.setattr(__import__(__name__, fromlist=["project"]), "project", with_old)


def _script(*lines: str) -> str:
    return ("<analysis>a</analysis>\n<solution>s</solution>\n<script>\ndef fix(p):\n"
            + "".join(f"    {ln}\n" for ln in lines) + "</script>\n")


FIX_YML = f"p.replace({YML_PATH!r}, 'base-url: http://zipkin:9411/', 'base-url: fixed', 1)"
RENAME = (f"p.write({NEW_JAVA!r}, p.read({OLD_JAVA!r}).replace('class Old', 'class New'))", f"p.delete({OLD_JAVA!r})")


@pytest.mark.parametrize("name,lines", [
    ("rename", (*RENAME, FIX_YML)),
    ("rename-and-edit-elsewhere", (*RENAME, FIX_YML, f"p.replace({PROPS_PATH!r}, 'jwt.secret-key', 'app.jwt.secret-key', 1)")),
    ("delete-recreate", (f"t = p.read({OLD_JAVA!r})", f"p.delete({OLD_JAVA!r})", f"p.write({OLD_JAVA!r}, t)", FIX_YML)),
    ("crlf", (f"p.write({OLD_JAVA!r}, p.read({OLD_JAVA!r}).replace(chr(10), chr(13) + chr(10)))", FIX_YML)),
])
def test_moving_a_token_the_project_already_had_is_accepted(cfg, tmp_path, monkeypatch, name, lines):
    _project_with_token_in_old_java(monkeypatch)
    client, ws, report = run_case(cfg, tmp_path, "settings", [_script(*lines)], max_iterations=1)
    assert report.success, name
    assert not any(e for pr in report.phases for a in pr.attempts for e in a.apply_errors if "mask token" in e)
    if name.startswith("rename"):
        assert not ws.exists(OLD_JAVA) and ws.read(NEW_JAVA).count(MASK_TOKEN) == 1


def test_a_rename_that_also_adds_a_second_token_is_rejected(cfg, tmp_path, monkeypatch):
    _project_with_token_in_old_java(monkeypatch)
    lines = (f"p.write({NEW_JAVA!r}, p.read({OLD_JAVA!r}).replace('class Old', 'class New') + '// {MASK_TOKEN}\\n')",
             f"p.delete({OLD_JAVA!r})", FIX_YML)
    client, ws, report = run_case(cfg, tmp_path, "settings", [_script(*lines)], max_iterations=1)
    first = [a for pr in report.phases for a in pr.attempts][0]
    assert first.outcome == "apply_failed" and any("mask token" in e and NEW_JAVA in e for e in first.apply_errors)
    assert ws.exists(OLD_JAVA) and not ws.exists(NEW_JAVA) and not report.success
