"""The fix prompt of a remediation-only run (scope `remediation`, docs/INTERFACES.md "v2.1z-df").

The run keeps the project as uploaded and only raised library versions: the system prompt has no migration target,
the user prompt has the "Scope of this run" section (level, JDK, raised versions), no `| target:` part and no
migration note. The other scopes render as before: the full prompt by its pinned hash (tests/fix/test_prompt_scope.py),
and here every scope but `remediation` by the template with the `remediation` branches cut out."""
from __future__ import annotations

import re

import jinja2

from sbmig.fix import ContextPacker, FakeLLMClient, LLMFixer
from sbmig.fix.context import SCOPE_FACTS_TITLE, TARGET_MARK, target_text
from sbmig.fix.fixer import PROMPTS_DIR, load_script_prompts
from sbmig.remediations.jdk import remediation_scope_facts
from sbmig.remediations.models import BuildJdk, Proposal

from .test_fix_script_context import big_java, case, errs_for, sctx

F = "app/src/main/java/a/D0.java"
BUMP = Proposal(id="p-1-1", round=1, ga="com.google.guava:guava", from_version="20.0", to_version="32.1.3-jre",
                kind="direct")
MIGRATION_TEXTS = ("being migrated automatically", "Spring Boot 4", "Target stack", "JDK 21 compile issues",
                   "<release>21</release>", "Lombok >= 1.18.30", "Lombok ≥ 1.18.30", "Migration note: ", "| target:",
                   "Project after the restructure", "the company restructure")


def facts(level, major, tmp_path):
    jdk = BuildJdk(major=major, home="/opt/jdk" if major == 8 else "", source="asis" if major == 8 else "server",
                   level=level, server_major=21, asis_major=8)
    return remediation_scope_facts(None, jdk, tmp_path, [BUMP])


def test_scope_facts_name_the_level_the_jdk_and_the_raised_versions(tmp_path):
    lines = facts(8, 8, tmp_path)
    assert lines[0].startswith("this run: no migration; the project stays as uploaded (Java level 8, built with JDK 8)")
    assert "com.google.guava:guava 20.0 -> 32.1.3-jre" in lines[1]
    assert not any("/opt/jdk" in x or "asis_java_home" in x for x in lines)
    assert "no Java level declared" in facts(None, 8, tmp_path)[0]


def test_remediation_system_prompt_has_no_migration_target(cfg):
    system, _ = load_script_prompts("v1", (), None, target_text(cfg), "remediation")
    flat = " ".join(system.split())
    assert "{{" not in system and "{%" not in system
    assert flat.startswith("You are a senior Java engineer. This run does NOT migrate the project")
    assert ("never comment code out. Never edit a pom (the orchestrator refuses it in this run), never create, delete "
            "or move a file, never change any `<parent>`, the Java level") in flat
    assert "8. The project keeps its own libraries, frameworks and Java level: `javax.*` imports stay" in flat
    assert "14. Dependency versions: the versions this run raised fix vulnerabilities and stay as they are." in flat
    assert "| `write` | `path`, `content` | the complete new text of an existing small file" in system
    assert "org.example.textkit.util.StrUtil" in system and "it is not kept for other projects" in flat
    for m in ("being migrated automatically", "8. Target stack", target_text(cfg), "the company restructure",
              "`new parent chain: manages g:a at v`", "SecurityFilterChain", "Edit a pom only when",
              "the newest jakarta release") + REFUSED_IN_REMEDIATION:
        assert m not in flat, m


# What the remediation-only loop refuses or does not have: the prompt never offers or mentions it.
REFUSED_IN_REMEDIATION = (
    "knowledge base", "<verify>", "jakarta", "Jakarta", "target stack", "Target stack", "| `create`", "| `delete`",
    "| `move`", "| `pom`", "op: pom", "`op: write` for new files", "`pom` for the dependency", "p.pom(", "p.create(",
    "p.delete(", "p.move(", "a class to create once", "a new file: UTF-8", "no jakarta build", "OTHER projects",
    "Migration note", "Spring Boot", "only after a major version upgrade")


# sha256 of the jdk-jakarta system prompts as the template rendered them before the `remediation` scope was added
# (no extra imports, Java 21; the second one with an upgrade to 2.0.0 on Boot 3.5.0). The full one is pinned in
# tests/fix/test_prompt_scope.py. Re-pinned when the helper API rules sentence gained the `.mvn/` write refusal.
REDUCED_SHA256 = {None: "ff8ff92f55365a70615ff98fb32f8b960f56a035793329aec14e952c99d0a2fb",
                  ("2.0.0", "3.5.0"): "32446f5123240d5bb809cb71e297a469416f66a426d521db7efa4539597cd99f"}


def test_the_reduced_system_prompts_are_byte_identical():
    import hashlib
    for upgrade, sha in REDUCED_SHA256.items():
        text, _ = load_script_prompts("v1", (), None, "", "jdk-jakarta", "21", upgrade)
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == sha, upgrade


def test_remediation_user_prompt_neither_stores_the_script_nor_asks_for_verify():
    from sbmig.fix.fixer import REMEDIATION_USER_EDITS
    source = (PROMPTS_DIR / "script_user_v1.md.j2").read_text(encoding="utf-8")
    assert all(old in source for old, _new in REMEDIATION_USER_EDITS)        # every edit still finds its text
    _, user_t = load_script_prompts("v1", (), None, "", "remediation")
    _, full_t = load_script_prompts("v1", (), None, "", "full")
    for mode, kept in (("new", False), ("augment", False), ("augment", True)):
        kw = dict(sections=[("Case", "x")], truncated=[], mode=mode, base_label="version 1", base_kept=kept,
                  desc_language="Korean (한국어)")
        text = user_t.render(**kw)
        for m in ("other projects", "stored for reuse", "later projects", "and stores it", "<verify>"):
            assert m not in text, (mode, m)
        assert "<verify>" in full_t.render(**kw)


def _cut_remediation(text: str) -> str:
    """The template with every `elif scope == "remediation"` branch removed (it ends at the next else)."""
    out = re.sub(r'\{%-? elif scope == "remediation" -?%\}.*?(?=\{%-? else)', "", text, flags=re.S)
    assert 'scope == "remediation"' not in out
    return out


def test_every_other_scope_renders_as_without_the_remediation_branches(cfg):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True, autoescape=False)
    raw = (PROMPTS_DIR / "script_system_v1.md").read_text(encoding="utf-8")
    now, cut = env.from_string(raw), env.from_string(_cut_remediation(raw))
    for scope, upgrade in (("full", None), ("jdk-jakarta", None), ("jdk-jakarta", ("2.0.0", "3.5.0"))):
        kw = dict(helper_api="", allowed_imports="`re`", target=target_text(cfg), java="21", scope=scope,
                  upgrade=upgrade)
        assert now.render(**kw) == cut.render(**kw), scope


def _first_request(cfg, ws, put, ctx):
    put(F, big_java("D0", n=20))
    client = FakeLLMClient()
    fx = LLMFixer(cfg, client)
    errors = errs_for(F, [5])
    # 이관 노트(JDK 21)가 고를 만한 오류 글이다
    for e in errors:
        e.message = ("Fatal error compiling: java.lang.IllegalAccessError: class lombok.javac.apt.LombokProcessor "
                     "cannot access class com.sun.tools.javac.processing.JavacProcessingEnvironment")
    fx.propose_script(ws, case(errors), ctx)
    return client.calls[0]["messages"][0].content, client.calls[0]["messages"][1].content


def test_first_request_of_a_java8_remediation_only_loop(cfg, ws, put, tmp_path):
    summary = "case=pure_java java=1.8" + TARGET_MARK + target_text(cfg)
    system, user = _first_request(cfg, ws, put, sctx(scope="remediation", scope_facts=facts(8, 8, tmp_path),
                                                     profile_summary=summary))
    for m in MIGRATION_TEXTS:
        assert m not in system and m not in user, m
    assert f"## {SCOPE_FACTS_TITLE}\n- this run: no migration; the project stays as uploaded (Java level 8, built with " \
           "JDK 8)" in user


def test_first_request_of_a_java21_remediation_only_loop(cfg, ws, put, tmp_path):
    summary = "case=spring_boot java=21" + TARGET_MARK + target_text(cfg)
    system, user = _first_request(cfg, ws, put, sctx(scope="remediation", scope_facts=facts(21, 21, tmp_path),
                                                     profile_summary=summary))
    for m in MIGRATION_TEXTS:
        assert m not in system and m not in user, m
    assert "(Java level 21, built with JDK 21)" in user


def test_the_full_scope_request_keeps_the_migration_texts(cfg, ws, put):
    summary = "case=pure_java java=1.8" + TARGET_MARK + target_text(cfg)
    system, user = _first_request(cfg, ws, put, sctx(profile_summary=summary))
    assert "being migrated automatically" in system and TARGET_MARK.strip() in user
    assert "Migration note: JDK 8/11/17 -> JDK 21 compile issues" in user


def test_the_packer_drops_the_target_and_the_notes_for_remediation(cfg, ws, put, tmp_path):
    put(F, big_java("D0", n=20))
    summary = "case=pure_java java=1.8" + TARGET_MARK + target_text(cfg)
    packed = ContextPacker(cfg).pack_script(ws, case(errs_for(F, [5])), sctx(
        scope="remediation", scope_facts=facts(8, 8, tmp_path), profile_summary=summary))
    keys = list(packed.keys)
    assert "notes" not in keys and keys[:2] == ["header", "scope_facts"]
    assert TARGET_MARK not in dict(packed.sections)["Case"]
