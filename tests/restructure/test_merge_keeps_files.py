"""The merge removes only what it accounts for: a file leaves its place only when the restructure moved it, merged its
content into a file it writes (the module poms, identical duplicates, unioned registries), the file lost a first-wins
collision (saved under `<run dir>/merge-conflicts/`), or it is a build / IDE by-product at the root of a merged module
(`.classpath`, `.project`, `.factorypath`, `*.iml`, `target/`, and inside `.settings/` only the files an IDE writes).
Everything else under a merged module's folder is kept where it is, outside the migrated build, and is named: one
hand-over line per top folder, the attention flag `files-left-in-place`, the journal event `restructure_files`, the
workspace's list `Workspace.outside_build`. A folder with a pom that no aggregator lists is not part of the merge and
stays whole, also inside an EAR module. A file removed without a reason is put back by git from the start commit."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from sbmig.core.config import Config
from sbmig.core.models import CaseType
from sbmig.core.workspace import OUTSIDE_BUILD_FILE, Workspace
from sbmig.restructure import Restructurer
from sbmig.restructure.file_accounting import is_byproduct

from .helpers import HEAD, dep, java, make_ws, profile
from .test_restructurer import kept_boot_files, multi_files, multi_profile

COMP = "module/comp-jar"
FLAG = "files-left-in-place"
LEFT = "files kept in "
OUTSIDE = ", outside the migrated build: "


def _events(ws, name: str) -> list[dict]:
    return [e for line in ws.journal_path.read_text(encoding="utf-8").splitlines() if line.strip()
            for e in [json.loads(line)] if e.get("event") == name]


def _apply(ws, cfg: Config, prof=None):
    res = Restructurer().apply(ws, prof or multi_profile(ws), cfg, mode="layout")
    assert res.ok, res.error
    return res


def _unlisted_pom(aid: str = "suite-batch") -> str:
    return (HEAD + f"    <groupId>com.acme</groupId>\n    <artifactId>{aid}</artifactId>\n"
            "    <version>5.0</version>\n    <dependencies>\n" + dep("com.google.guava", "guava", "31.0-jre")
            + "    </dependencies>\n</project>\n")


def _add(ws, files: dict[str, str], message: str = "test: files the intake copy leaves out") -> None:
    for rel, text in files.items():
        p = ws.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    ws.commit(message)


def _main(pkg: str, name: str) -> str:
    return java(pkg, name, body="    public static void main(String[] args) { }")


def _ear_files() -> dict[str, str]:
    files = multi_files()
    files["pom.xml"] = files["pom.xml"].replace("<module>web</module>", "<module>web</module>\n"
                                                "        <module>ear</module>")
    files["ear/pom.xml"] = (HEAD + "    <parent>\n        <groupId>com.acme</groupId>\n"
                            "        <artifactId>suite</artifactId>\n        <version>5.0</version>\n    </parent>\n"
                            "    <artifactId>suite-ear</artifactId>\n    <packaging>ear</packaging>\n"
                            "    <dependencies>\n" + dep("com.acme", "suite-web", "5.0", extra="            <type>war</type>\n")
                            + "    </dependencies>\n</project>\n")
    files["ear/src/main/application/META-INF/application.xml"] = "<application/>\n"
    return files


# -------------------------------------------------------------------------------------------------- by-products
def test_ide_and_build_byproducts_of_a_merged_module_go_and_are_journaled(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files.update({"core/.classpath": "<classpath/>\n", "core/.project": "<projectDescription/>\n",
                  "core/.settings/org.eclipse.jdt.core.prefs": "eclipse.preferences.version=1\n",
                  "core/README.txt": "how to build the core\n", "core/docs/notes.md": "# notes\n"})
    ws = make_ws(tmp_path, files, "byproducts")
    # the intake copy drops *.iml and build output; the as-is capture build and a later step can still leave them
    _add(ws, {"core/suite-core.iml": "<module/>\n", "core/target/classes/Repo.class": "cafebabe"})
    res = _apply(ws, cfg)
    root = ws.root
    for gone in (".classpath", ".project", ".settings", "suite-core.iml", "target", "pom.xml", "src"):
        assert not (root / "core" / gone).exists(), gone
    assert (root / "core/README.txt").read_text() == "how to build the core\n"
    assert (root / "core/docs/notes.md").read_text() == "# notes\n"
    assert (root / COMP / "src/main/java/com/acme/suite/core/Repo.java").is_file()
    [ev] = _events(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["byproducts"] == 5
    assert ev["byproduct_paths"] == ["core/.classpath", "core/.project", "core/.settings/org.eclipse.jdt.core.prefs",
                                     "core/suite-core.iml", "core/target/classes/Repo.class"]
    assert "core/pom.xml -> module/comp-jar/pom.xml" in ev["merged_paths"]
    assert ev["left_paths"] == ["core/README.txt", "core/docs/notes.md"]
    assert FLAG in res.flags
    assert f"{LEFT}core{OUTSIDE}2 files, e.g. core/README.txt, core/docs/notes.md" in res.manual_followups
    assert "merged module core into module/comp-jar (2 files left in its folder)" in res.notes
    assert "merged module web into module/comp-jar (module directory removed)" in res.notes
    assert res.left_in_place == ["core/README.txt", "core/docs/notes.md"]


def test_byproduct_names_count_only_at_the_module_root() -> None:
    assert is_byproduct(".classpath") and is_byproduct("x.iml") and is_byproduct("target/a/b.class")
    assert is_byproduct(".settings/org.eclipse.wst.common.component") and is_byproduct(".settings/a.prefs")
    assert is_byproduct(".settings/.jsdtscope") and is_byproduct(".settings/org.springframework.ide.eclipse.prefs")
    assert not is_byproduct(".settings/deploy-targets.json") and not is_byproduct(".settings/sub/a.prefs")
    assert not is_byproduct("batch/.classpath") and not is_byproduct("src/target/x") and not is_byproduct("README")
    assert not is_byproduct(".gitignore") and not is_byproduct("bin/App.class")


def test_a_project_file_in_settings_and_an_ide_output_folder_stay(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["core/.settings/org.eclipse.core.resources.prefs"] = "encoding/<project>=UTF-8\n"
    files["core/.settings/deploy-targets.json"] = '{"prod": "host-a"}\n'
    files["core/bin/applicationContext.xml"] = "<beans/>\n"
    ws = make_ws(tmp_path, files, "settings")
    res = _apply(ws, cfg)
    assert not (ws.root / "core/.settings/org.eclipse.core.resources.prefs").exists()
    assert (ws.root / "core/.settings/deploy-targets.json").read_text() == '{"prod": "host-a"}\n'
    assert (ws.root / "core/bin/applicationContext.xml").read_text() == "<beans/>\n"
    [ev] = _events(ws, "restructure_files")
    assert ev["byproduct_paths"] == ["core/.settings/org.eclipse.core.resources.prefs"]
    assert ev["left_paths"] == ["core/.settings/deploy-targets.json", "core/bin/applicationContext.xml"]
    assert any(f.startswith(f"{LEFT}core{OUTSIDE}2 files") for f in res.manual_followups)


# ------------------------------------------------------------------------------------- unlisted folder with a pom
def test_a_folder_with_an_unlisted_pom_under_a_merged_module_stays_whole(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    batch = {"core/batch/pom.xml": _unlisted_pom(),
             "core/batch/src/main/java/com/acme/batch/CloseDay.java": _main("com.acme.batch", "CloseDay"),
             "core/batch/.classpath": "<classpath/>\n"}
    files.update(batch)
    ws = make_ws(tmp_path, files, "unlisted")
    prof = multi_profile(ws)
    prof.source.psvm_classes = ["com.acme.batch.CloseDay"]
    res = _apply(ws, cfg, prof)
    for rel, text in batch.items():
        assert (ws.root / rel).read_text(encoding="utf-8") == text, rel        # the pass over the poms skipped it
    assert not (ws.root / COMP / "src/main/java/com/acme/batch/CloseDay.java").exists()
    fu = res.manual_followups
    assert (f"{LEFT}core{OUTSIDE}3 files, e.g. core/batch/pom.xml, "
            "core/batch/src/main/java/com/acme/batch/CloseDay.java, core/batch/.classpath") in fu
    assert not any(f.startswith("existing main class(es)") and "CloseDay" in f for f in fu)
    assert ("main class com.acme.batch.CloseDay is kept at core/batch/src/main/java/com/acme/batch/CloseDay.java, "
            "outside the migrated build: the migrated build does not include it") in fu
    [ev] = _events(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["byproducts"] == 0


def test_the_left_line_counts_files_the_automatic_conversion_had_changed(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["core/batch/pom.xml"] = _unlisted_pom()
    files["core/batch/src/main/java/com/acme/batch/Job.java"] = java("com.acme.batch", "Job")
    ws = make_ws(tmp_path, files, "rewritten")
    _add(ws, {"core/batch/src/main/java/com/acme/batch/Job.java": java("com.acme.batch", "Job", body="// jakarta")},
         "rewrite: transform.rewrite")
    res = _apply(ws, cfg)
    assert (f"{LEFT}core{OUTSIDE}2 files, e.g. core/batch/pom.xml, core/batch/src/main/java/com/acme/batch/Job.java; "
            "the automatic conversion had already changed 1 of them") in res.manual_followups


def test_a_folder_without_a_pom_inside_a_merged_module_stays(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["web/WebRoot/WEB-INF/web.xml"] = "<web-app/>\n"
    files["web/sql/init.sql"] = "select 1;\n"
    ws = make_ws(tmp_path, files, "nopom")
    res = _apply(ws, cfg)
    assert (ws.root / "web/WebRoot/WEB-INF/web.xml").read_text() == "<web-app/>\n"
    assert (ws.root / "web/sql/init.sql").read_text() == "select 1;\n"
    assert not (ws.root / "web/pom.xml").exists() and not (ws.root / "web/src").exists()
    assert f"{LEFT}web{OUTSIDE}2 files, e.g. web/WebRoot/WEB-INF/web.xml, web/sql/init.sql" in res.manual_followups
    assert res.flags.count(FLAG) == 1


def test_nothing_left_means_no_line_and_no_flag(tmp_path: Path, cfg: Config) -> None:
    ws = make_ws(tmp_path, multi_files(), "clean")
    res = _apply(ws, cfg)
    assert FLAG not in res.flags and not any(f.startswith(LEFT) for f in res.manual_followups)
    assert not (ws.root / "core").exists() and not (ws.root / "web").exists()
    [ev] = _events(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["left"] == 0 and ev["moved"] >= 4
    assert not ws.outside_build and not (ws.run_dir / OUTSIDE_BUILD_FILE).exists()


# --------------------------------------------------------------------------------------- outside the build
def test_the_workspace_knows_the_files_kept_outside_the_build(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["core/batch/pom.xml"] = _unlisted_pom()
    files["core/batch/src/main/java/com/acme/batch/Job.java"] = java("com.acme.batch", "Job")
    files["core/batch/src/main/resources/app.properties"] = "a=b\n"
    ws = make_ws(tmp_path, files, "outside")
    _apply(ws, cfg)
    assert ws.is_outside_build("core/batch/pom.xml") and not ws.is_outside_build(f"{COMP}/pom.xml")
    assert "core/batch/pom.xml" not in ws.pom_files()
    assert not any(f.startswith("core/batch/") for f in ws.java_files())
    assert not any(f.startswith("core/batch/") for f in ws.glob("*.properties"))
    assert (ws.root / "core/batch/pom.xml").is_file()                        # still on disk, only not listed
    names = [n for _d, _dirs, fs in ws.walk() for n in fs]
    assert "Job.java" in names                                               # the walk (result.zip) keeps them
    # a workspace reopened on the run folder (a later step, a resumed run) reads the same list
    again = Workspace(ws.root, ws.run_dir, ws.run_id)
    assert again.is_outside_build("core/batch/src/main/java/com/acme/batch/Job.java")
    assert json.loads((ws.run_dir / OUTSIDE_BUILD_FILE).read_text(encoding="utf-8")) == sorted(ws.outside_build)


def test_a_bean_xml_kept_outside_the_build_is_not_imported(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["web/src/main/webapp/WEB-INF/web.xml"] = (
        '<web-app version="3.0"><context-param><param-name>contextConfigLocation</param-name>'
        "<param-value>classpath*:spring/context-*.xml</param-value></context-param>"
        "<listener><listener-class>org.springframework.web.context.ContextLoaderListener</listener-class></listener>"
        "</web-app>\n")
    beans = ('<beans xmlns="http://www.springframework.org/schema/beans"><bean id="{0}" class="com.acme.{0}"/>'
             "</beans>\n")
    files["web/src/main/resources/spring/context-app.xml"] = beans.format("App")
    files["web/batch/pom.xml"] = _unlisted_pom()
    files["web/batch/src/main/resources/spring/context-batch.xml"] = beans.format("Batch")
    ws = make_ws(tmp_path, files, "xml")
    prof = profile(ws, CaseType.SPRING_LEGACY, artifact_id="suite", version="5.0", packaging="pom",
                   base_package="com.acme.suite", has_web_xml=True,
                   web_xml_paths=["web/src/main/webapp/WEB-INF/web.xml"],
                   xml_bean_configs=["web/src/main/resources/spring/context-app.xml",
                                     "web/batch/src/main/resources/spring/context-batch.xml"])
    prof.is_multi_module = True
    res = _apply(ws, cfg, prof)
    legacy = ws.root / "module/boot-jar/src/main/resources/legacy-config"
    assert (legacy / "context-app.xml").is_file() and not (legacy / "context-batch.xml").exists()
    assert res.xml_imports == ["classpath:legacy-config/context-app.xml"]
    assert "web/batch/src/main/resources/spring/context-batch.xml (kept outside the migrated build)" in res.xml_skipped
    assert any("not imported: " in n and "context-batch.xml (kept outside the migrated build)" in n for n in res.notes)


# --------------------------------------------------------------------------------------------- merge collisions
def test_a_copy_that_lost_a_collision_is_saved_and_removed(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["core/src/main/resources/messages.properties"] = "greeting=core\n"
    files["web/src/main/resources/messages.properties"] = "greeting=web\n"
    files["core/src/main/resources/same.txt"] = "same\n"
    files["web/src/main/resources/same.txt"] = "same\n"
    ws = make_ws(tmp_path, files, "collision")
    res = _apply(ws, cfg)
    assert not (ws.root / "web").exists() and FLAG not in res.flags
    assert (ws.run_dir / "merge-conflicts/web/src/main/resources/messages.properties").read_text() == "greeting=web\n"
    [ev] = _events(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["left"] == 0 and ev["collisions"] == 1
    saved = "merge-conflicts/web/src/main/resources/messages.properties"
    assert ev["collision_paths"] == [f"web/src/main/resources/messages.properties -> {saved}"]
    assert ("web/src/main/resources/same.txt -> module/comp-jar/src/main/resources/same.txt"
            in ev["merged_paths"])
    fu = [f for f in res.manual_followups if f.startswith("merge conflicts:")]
    assert len(fu) == 1 and "left in place" not in fu[0]


# ---------------------------------------------------------------------------------------------- pom-packaging
def test_the_src_of_a_pom_packaging_module_stays_in_place(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["pom.xml"] = files["pom.xml"].replace("<module>core</module>", "<module>parts</module>")
    files["parts/pom.xml"] = (HEAD + "    <parent>\n        <groupId>com.acme</groupId>\n"
                              "        <artifactId>suite</artifactId>\n        <version>5.0</version>\n    </parent>\n"
                              "    <artifactId>suite-parts</artifactId>\n    <packaging>pom</packaging>\n"
                              "    <modules>\n        <module>../core</module>\n    </modules>\n</project>\n")
    files["parts/src/main/java/com/acme/Old.java"] = java("com.acme", "Old")
    ws = make_ws(tmp_path, files, "pommod")
    res = _apply(ws, cfg)
    assert (ws.root / "parts/src/main/java/com/acme/Old.java").read_text() == java("com.acme", "Old")
    assert not (ws.root / "parts/pom.xml").exists()
    assert ("pom-packaging module parts has a src/ directory Maven never compiled; not merged — left in place at "
            "parts/src/") in res.manual_followups
    assert not (ws.run_dir / "merge-conflicts/parts/src").exists()


# ---------------------------------------------------------------------------------------------------- EAR drop
def test_the_ear_drop_accounts_for_every_file(tmp_path: Path, cfg: Config) -> None:
    files = _ear_files()
    files["ear/.project"] = "<projectDescription/>\n"
    ws = make_ws(tmp_path, files, "ear")
    _add(ws, {"ear/target/suite.ear": "PK"})
    res = _apply(ws, cfg)
    assert "ear-module-dropped" in res.flags
    assert not (ws.root / "ear").exists()
    [ev] = _events(ws, "restructure_files")
    assert ev["unaccounted"] == 0 and ev["left"] == 0
    assert sorted(ev["byproduct_paths"]) == ["ear/.project", "ear/target/suite.ear"]
    assert "ear/pom.xml -> module/comp-jar/pom.xml" in ev["merged_paths"]
    assert FLAG not in res.flags
    stash = ws.root / "module/boot-jar/src/main/resources/asis-ear/ear"
    assert (stash / "src/main/application/META-INF/application.xml").is_file()
    assert not (stash / ".project").exists()                                # a by-product is not a descriptor


def test_an_unlisted_pom_folder_inside_an_ear_module_stays(tmp_path: Path, cfg: Config) -> None:
    files = _ear_files()
    tools = {"ear/tools/pom.xml": _unlisted_pom("ear-tools"),
             "ear/tools/src/main/java/com/acme/tools/Fix.java": _main("com.acme.tools", "Fix")}
    files.update(tools)
    ws = make_ws(tmp_path, files, "ear-tools")
    prof = multi_profile(ws)
    prof.source.psvm_classes = ["com.acme.tools.Fix"]
    res = _apply(ws, cfg, prof)
    for rel, text in tools.items():
        assert (ws.root / rel).read_text(encoding="utf-8") == text, rel
    stash = ws.root / "module/boot-jar/src/main/resources/asis-ear/ear"
    assert (stash / "src/main/application/META-INF/application.xml").is_file() and not (stash / "tools").exists()
    assert any(f.startswith(f"{LEFT}ear{OUTSIDE}2 files, e.g. ear/tools/pom.xml") for f in res.manual_followups)
    assert any(f.startswith("main class com.acme.tools.Fix is kept at ear/tools/") for f in res.manual_followups)


# ------------------------------------------------------------------------------------------------ safety net
def test_a_file_removed_without_a_reason_is_put_back(tmp_path: Path, cfg: Config, monkeypatch) -> None:
    files = multi_files()
    files["DB/schema.sql"] = "create table t (id int);\n"
    files["tools/run.sh"] = "#!/bin/sh\necho hi\n"
    ws = make_ws(tmp_path, files, "putback")
    os.symlink("schema.sql", ws.root / "DB/current.sql")
    os.chmod(ws.root / "tools/run.sh", 0o755)
    ws.commit("test: a symlink and an executable")
    real = Restructurer._large_media_note

    def careless(self, c):
        for rel in ("DB/current.sql", "DB/schema.sql", "tools/run.sh"):
            c.ws.delete(rel)
        return real(self, c)

    monkeypatch.setattr(Restructurer, "_large_media_note", careless)
    res = _apply(ws, cfg)
    assert (ws.root / "DB/schema.sql").read_text() == "create table t (id int);\n"
    link = ws.root / "DB/current.sql"
    assert link.is_symlink() and os.readlink(link) == "schema.sql"
    assert stat.S_IMODE((ws.root / "tools/run.sh").stat().st_mode) & 0o111
    assert not ws.is_dirty()
    [ev] = _events(ws, "restructure_files")
    assert ev["unaccounted"] == 3 and ev["put_back"] == 3
    assert ev["unaccounted_paths"] == ["DB/current.sql", "DB/schema.sql", "tools/run.sh"]
    assert any(n.startswith("restructure put back 3 file(s) it had removed without a reason: ") for n in res.notes)


# --------------------------------------------------------------------------------------------- main classes
def test_a_main_class_that_moved_is_kept_in_comp(tmp_path: Path, cfg: Config) -> None:
    files = {"pom.xml": HEAD + "    <groupId>com.acme</groupId>\n    <artifactId>tool</artifactId>\n"
                              "    <version>1.0</version>\n</project>\n",
             "src/main/java/com/acme/tool/Cli.java": _main("com.acme.tool", "Cli")}
    ws = make_ws(tmp_path, files, "single-main")
    prof = profile(ws, CaseType.PURE_JAVA, artifact_id="tool", version="1.0", base_package="com.acme.tool",
                   psvm_classes=["com.acme.tool.Cli"])
    res = _apply(ws, cfg, prof)
    assert any(f.startswith("existing main class(es) com.acme.tool.Cli kept in comp-jar") for f in res.manual_followups)


def test_a_left_main_class_is_named_when_a_boot_module_is_kept(tmp_path: Path, cfg: Config) -> None:
    files = kept_boot_files()
    files["core/batch/pom.xml"] = _unlisted_pom()
    files["core/batch/src/main/java/com/acme/batch/CloseDay.java"] = _main("com.acme.batch", "CloseDay")
    ws = make_ws(tmp_path, files, "kept-boot")
    prof = multi_profile(ws)
    prof.source.psvm_classes = ["com.acme.batch.CloseDay"]
    res = _apply(ws, cfg, prof)
    assert res.kept_boot_module == "module/boot-jar"
    assert ("main class com.acme.batch.CloseDay is kept at core/batch/src/main/java/com/acme/batch/CloseDay.java, "
            "outside the migrated build: the migrated build does not include it") in res.manual_followups


# ------------------------------------------------------------------------------------------- Korean hand-over
def test_the_new_handover_lines_read_as_korean() -> None:
    from sbmig.report.i18n import tr_line

    lines = {
        f"{LEFT}APP{OUTSIDE}2 files, e.g. APP/BATCH/pom.xml, APP/BATCH/src/main/java/com/example/batch/CloseMonth.java":
            "APP 폴더에 있던 파일 2개는 이관한 빌드 밖에 원래 위치 그대로 두었습니다(예: APP/BATCH/pom.xml, "
            "APP/BATCH/src/main/java/com/example/batch/CloseMonth.java). 필요한 파일이면 모듈로 옮겨 주세요.",
        f"{LEFT}old app{OUTSIDE}1 file, e.g. old app/web/web.xml; the automatic conversion had already changed 1 of "
        "them":
            "old app 폴더에 있던 파일 1개는 이관한 빌드 밖에 원래 위치 그대로 두었습니다(예: old app/web/web.xml). 이 중 "
            "1개는 자동 변환이 이미 바꾼 파일입니다. 필요한 파일이면 모듈로 옮겨 주세요.",
        "main class com.acme.batch.CloseDay is kept at old app/batch/CloseDay.java, outside the migrated build: the "
        "migrated build does not include it":
            "old app/batch/CloseDay.java 파일은 이관한 빌드 밖에 그대로 둔 main 클래스(`com.acme.batch.CloseDay`)입니다. "
            "이관한 빌드에는 들어가지 않습니다.",
        "main class com.acme.Tool is at DEV/src/com/acme/Tool.java, outside the modules of the migrated build: the "
        "migrated build does not include it":
            "DEV/src/com/acme/Tool.java 파일은 모듈 밖에 있는 main 클래스(`com.acme.Tool`)라 이관한 빌드에 들어가지 "
            "않습니다.",
        "pom-packaging module bom has a src/ directory Maven never compiled; not merged — left in place at bom/src/":
            "pom 패키징 모듈 bom의 src/ 폴더는 Maven이 컴파일한 적이 없어 합치지 않고 bom/src/에 그대로 두었습니다.",
    }
    for en, ko in lines.items():
        assert tr_line("ko", en) == ko
        assert tr_line("en", en) == en


def left_in_place_lines(tmp_path: Path, cfg: Config) -> list[str]:
    """The real hand-over lines of this rule, from one merge (the Korean-pattern tests of tests/report use them)."""
    files = multi_files()
    files["pom.xml"] = files["pom.xml"].replace("<module>core</module>", "<module>parts</module>")
    files["parts/pom.xml"] = (HEAD + "    <parent>\n        <groupId>com.acme</groupId>\n"
                              "        <artifactId>suite</artifactId>\n        <version>5.0</version>\n    </parent>\n"
                              "    <artifactId>suite-parts</artifactId>\n    <packaging>pom</packaging>\n"
                              "    <modules>\n        <module>../core</module>\n    </modules>\n</project>\n")
    files["parts/src/main/java/com/acme/Old.java"] = java("com.acme", "Old")
    files["core/batch/pom.xml"] = _unlisted_pom()
    files["core/batch/src/main/java/com/acme/batch/CloseDay.java"] = _main("com.acme.batch", "CloseDay")
    files["tools/src/com/acme/tools/Tool.java"] = _main("com.acme.tools", "Tool")
    ws = make_ws(tmp_path, files, "lines")
    _add(ws, {"core/batch/src/main/java/com/acme/batch/CloseDay.java": _main("com.acme.batch", "CloseDay") + "\n"},
         "rewrite: transform.rewrite")
    prof = multi_profile(ws)
    prof.source.psvm_classes = ["com.acme.batch.CloseDay", "com.acme.tools.Tool"]
    res = _apply(ws, cfg, prof)
    out = [f for f in res.manual_followups if f.startswith((LEFT, "main class ", "pom-packaging module "))]
    assert len(out) == 5, res.manual_followups
    return out


def test_every_line_of_the_rule_is_produced(tmp_path: Path, cfg: Config) -> None:
    lines = left_in_place_lines(tmp_path, cfg)
    assert ("main class com.acme.tools.Tool is at tools/src/com/acme/tools/Tool.java, outside the modules of the "
            "migrated build: the migrated build does not include it") in lines
    assert f"{LEFT}parts{OUTSIDE}1 file, e.g. parts/src/main/java/com/acme/Old.java" in lines
    assert any(x.startswith(f"{LEFT}core{OUTSIDE}") and x.endswith("already changed 1 of them") for x in lines)


# ------------------------------------------------------------------------- the predicate answers for the file
def test_the_predicate_answers_for_the_file_not_the_spelling(tmp_path: Path, cfg: Config) -> None:
    files = multi_files()
    files["core/batch/pom.xml"] = _unlisted_pom()
    ws = make_ws(tmp_path, files, "spelling")
    _apply(ws, cfg)
    kept = "core/batch/pom.xml"
    for spelling in (kept, "core//batch/pom.xml", "core/batch/../batch/pom.xml", "./core/batch/pom.xml",
                     str(ws.root / kept), "core\\batch\\pom.xml"):
        assert ws.is_outside_build(spelling), spelling
    assert not ws.is_outside_build("../core/batch/pom.xml") and not ws.is_outside_build("/etc/passwd")
    assert not ws.is_outside_build(f"{COMP}/pom.xml")
    other_case = "Core/Batch/pom.xml"
    insensitive = (ws.root / other_case).exists()                   # what this file system does with case
    assert ws.is_outside_build(other_case) is insensitive
    # on a case-sensitive file system a folder that differs only in case is another folder
    if not insensitive:
        (ws.root / "Core/Batch").mkdir(parents=True)
        (ws.root / other_case).write_text("<project/>\n", encoding="utf-8")
        assert not ws.is_outside_build(other_case)


def test_a_failed_step_on_a_dirty_tree_keeps_describing_the_tree(tmp_path: Path, cfg: Config, monkeypatch) -> None:
    from sbmig.restructure.restructurer import RestructureError

    files = multi_files()
    files["core/batch/pom.xml"] = _unlisted_pom()
    ws = make_ws(tmp_path, files, "dirty")
    (ws.root / "README.txt").write_text("uncommitted\n", encoding="utf-8")      # dirty before the step

    def boom(self, c):
        raise RestructureError("late failure")

    monkeypatch.setattr(Restructurer, "_large_media_note", boom)
    res = Restructurer().apply(ws, multi_profile(ws), cfg, mode="layout")
    assert not res.ok and any(n.startswith("restructure not undone") for n in res.notes)
    assert (ws.root / "core/batch/pom.xml").is_file() and not (ws.root / "core/pom.xml").exists()   # half moved
    assert ws.is_outside_build("core/batch/pom.xml") and (ws.run_dir / OUTSIDE_BUILD_FILE).is_file()
    assert "core/batch/pom.xml" not in ws.pom_files()


def test_a_failed_step_that_was_reset_clears_the_list(tmp_path: Path, cfg: Config, monkeypatch) -> None:
    from sbmig.restructure.restructurer import RestructureError

    files = multi_files()
    files["core/batch/pom.xml"] = _unlisted_pom()
    ws = make_ws(tmp_path, files, "reset")

    def boom(self, c):
        raise RestructureError("late failure")

    monkeypatch.setattr(Restructurer, "_large_media_note", boom)
    res = Restructurer().apply(ws, multi_profile(ws), cfg, mode="layout")
    assert not res.ok and res.notes[0].startswith("restructure undone")
    assert (ws.root / "core/pom.xml").is_file()                              # back to the start
    assert not ws.outside_build and not (ws.run_dir / OUTSIDE_BUILD_FILE).exists()
    assert "core/batch/pom.xml" in ws.pom_files()
