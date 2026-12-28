"""The normalisation of a module whose as-is build made the artifact but did not compile (v2.1z-eu): the sources
the removed compile execution did not compile move by their place under the compiler's source folder and pass every
check other moves pass; their `.java` copies in the artifact are no resources and are told by the uncompiled record;
the proof leaves every class of the module out in both directions and nothing else; the record kind
`uncompiled-sources` and its lines."""
from __future__ import annotations

from pathlib import Path

import pytest

from sbmig.core.models import LayoutNormalization
from sbmig.report.i18n import tr_line, uncompiled_text_ko
from sbmig.restructure import normalize as nz


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


ENTRIES = [{"kind": "page", "path": "index.jsp", "artifact": "w.war", "module": "APP/WEB", "sha256": "p",
            "source": "DEV/web/index.jsp"}]
JAVA = [{"kind": "java", "path": "a/B.java", "artifact": "w.war", "module": "APP/WEB", "sha256": "j1",
         "source": "DEV/src/a/B.java"},
        {"kind": "java", "path": "old/Old.java", "artifact": "w.war", "module": "APP/WEB", "sha256": "j2",
         "source": "DEV/other/old/Old.java"}]


def _tree(tmp_path: Path) -> Path:
    _write(tmp_path, {"DEV/web/index.jsp": "<html/>", "DEV/src/a/B.java": "package a;\nclass B {}\n",
                      "DEV/src/a/C.java": "package wrong.pkg;\nclass C {}\n", "DEV/other/old/Old.java": "x",
                      "APP/WEB/pom.xml": "<project/>"})
    return tmp_path


def test_the_plan_places_uncompiled_sources_by_their_source_folder(tmp_path):
    root = _tree(tmp_path)
    listing = nz.proof_listing({"entries": ENTRIES, "java_sources": JAVA}, ["DEV/src/a/B.java", "DEV/src/a/C.java"])
    plan = nz.plan_normalization(root, listing, {"APP/WEB"},
                                 uncompiled=[("DEV/src/a/B.java", "DEV/src"), ("DEV/src/a/C.java", "DEV/src")])
    got = {m.source: (m.op, m.kind, m.target, m.source_root, m.tail) for m in plan.moves}
    assert got == {
        "DEV/web/index.jsp": ("move", "page", "APP/WEB/src/main/webapp/index.jsp", "DEV/web", "index.jsp"),
        # the package declaration is not read: the place under the compiler's folder decides
        "DEV/src/a/B.java": ("move", "class", "APP/WEB/src/main/java/a/B.java", "DEV/src", "a/B.java"),
        "DEV/src/a/C.java": ("move", "class", "APP/WEB/src/main/java/a/C.java", "DEV/src", "a/C.java"),
        # a classpath .java that is no uncompiled source stays an ordinary resource
        "DEV/other/old/Old.java": ("move", "resource", "APP/WEB/src/main/resources/old/Old.java", "DEV/other",
                                   "old/Old.java")}
    assert plan.tops == ["DEV"]


def test_without_uncompiled_sources_the_plan_is_the_one_of_before(tmp_path):
    root = _tree(tmp_path)
    listing = {"entries": ENTRIES, "java_sources": JAVA}
    before = nz.plan_normalization(root, nz.proof_listing(listing), {"APP/WEB"})
    again = nz.plan_normalization(root, nz.proof_listing(listing, ()), {"APP/WEB"}, uncompiled=[])
    assert before == again
    assert {m.target for m in before.moves} == {"APP/WEB/src/main/webapp/index.jsp",
                                                "APP/WEB/src/main/resources/a/B.java",
                                                "APP/WEB/src/main/resources/old/Old.java"}


def test_uncompiled_sources_pass_the_checks_of_every_move(tmp_path):
    root = _tree(tmp_path)
    listing = {"entries": ENTRIES}
    # an existing target with other bytes is replaced (saved by the step), the same bytes are already there
    _write(root, {"APP/WEB/src/main/java/a/B.java": "package a;\nclass B { int x; }\n"})
    plan = nz.plan_normalization(root, listing, {"APP/WEB"}, uncompiled=[("DEV/src/a/B.java", "DEV/src")])
    assert plan.replaced == ["APP/WEB/src/main/java/a/B.java"]
    # two sources for one target
    _write(root, {"DEV/gen/a/B.java": "package a;\n"})
    with pytest.raises(nz.Refused, match=r"`DEV/gen/a/B.java` and `DEV/src/a/B.java` would both go to "
                                         r"`APP/WEB/src/main/java/a/B.java`"):
        nz.plan_normalization(root, listing, {"APP/WEB"},
                              uncompiled=[("DEV/src/a/B.java", "DEV/src"), ("DEV/gen/a/B.java", "DEV/gen")])
    # not tracked: copied, never moved; a target the ignore rules hide changes nothing
    plan = nz.plan_normalization(root, listing, {"APP/WEB"}, uncompiled=[("DEV/src/a/B.java", "DEV/src")],
                                 tracked=lambda paths: {p for p in paths if p != "DEV/src/a/B.java"})
    assert plan.hidden == ["DEV/src/a/B.java"] and [m.source for m in plan.copied] == plan.hidden
    plan = nz.plan_normalization(root, listing, {"APP/WEB"}, uncompiled=[("DEV/src/a/B.java", "DEV/src")],
                                 ignored=lambda paths: {p for p in paths if p.endswith("/a/B.java")})
    assert plan.hidden == [] and "DEV/src/a/B.java" in {m.source for m in plan.moved}
    # git lists nothing, not even the module's pom: no answer from git, so nothing is planned
    with pytest.raises(nz.Refused, match="`APP/WEB/pom.xml` is not tracked by git"):
        nz.plan_normalization(root, listing, {"APP/WEB"}, tracked=lambda paths: set())


def test_an_uncompiled_symlink_is_refused(tmp_path):
    root = _tree(tmp_path)
    (root / "DEV/src/a/L.java").symlink_to(root / "DEV/src/a/B.java")
    with pytest.raises(nz.Refused, match="`DEV/src/a/L.java` is a symbolic link"):
        nz.plan_normalization(root, {"entries": ENTRIES}, {"APP/WEB"}, uncompiled=[("DEV/src/a/L.java", "DEV/src")])


def test_the_java_copies_of_uncompiled_sources_are_source_copies():
    listing = {"entries": ENTRIES, "java_sources": JAVA}
    copies, plain = nz.java_split(listing, ["DEV/src/a/B.java"])
    assert [r["path"] for r in copies] == ["a/B.java"] and [r["path"] for r in plain] == ["old/Old.java"]
    assert nz.java_split(listing) == ([], JAVA)                           # without them: the split of before
    assert [e["path"] for e in nz.with_java(listing, ["DEV/src/a/B.java"])["entries"] if e.get("java")] == [
        "old/Old.java"]
    # the source-copies record names only copies of compiled classes; these are counted by the uncompiled record
    assert nz.source_copies(listing, "APP/WEB") is None
    rec = nz.uncompiled_record(["DEV/src/a/B.java"], "e", listing=listing, module="APP/WEB")
    assert rec["copies"] == 1
    assert "copies" not in nz.uncompiled_record(["DEV/src/a/B.java"], "e", listing=listing, module="OTHER")


def _cls(path: str, source: str, sha: str = "c") -> dict:
    return {"kind": "class", "path": path, "artifact": "w.war", "module": "APP/WEB", "sha256": sha, "source": source}


def test_the_proof_leaves_every_class_of_the_module_out_both_ways():
    first = {"entries": ENTRIES + [_cls("k/K.class", "DEV/src/k/K.java", "k1"),
                                   _cls("o/O.class", "OTHER/O.java", "o1") | {"module": "OTHER"}]}
    # javac with errors wrote another partial set the second time: lost, added and changed classes of the module
    second = {"entries": ENTRIES + [_cls("a/B.class", "APP/WEB/src/main/java/a/B.java"),
                                    _cls("o/O.class", "OTHER/O.java", "o1") | {"module": "OTHER"}]}
    ok, counts, diffs = nz.proof_compare(first, second, ["APP/WEB"])
    assert ok and counts == {"page": {"asis": 1, "found": 1}, "class": {"asis": 1, "found": 1}}, diffs
    # without the module the class differences fail it, as before
    ok, _c, diffs = nz.proof_compare(first, second)
    assert not ok and {d["path"] for d in diffs} == {"k/K.class", "a/B.class"}
    # another module's classes are still compared
    lost_other = {"entries": ENTRIES + [_cls("a/B.class", "x")]}
    ok, _c, diffs = nz.proof_compare(first, lost_other, ["APP/WEB"])
    assert not ok and diffs == [{"what": "lost", "kind": "class", "path": "o/O.class", "module": "OTHER",
                                 "source": "OTHER/O.java"}]
    # every entry that is no class is compared as before
    changed = {"entries": [dict(ENTRIES[0], sha256="other")] + [_cls("o/O.class", "OTHER/O.java", "o1")
                                                                | {"module": "OTHER"}]}
    ok, _c, diffs = nz.proof_compare(first, changed, ["APP/WEB"])
    assert not ok and diffs == [{"what": "changed", "kind": "page", "path": "index.jsp", "module": "APP/WEB",
                                 "source": "DEV/web/index.jsp"}]


ERR = "DEV/src/a/B.java:[3,8] package com.example.stamp does not exist"


def test_the_record_its_sentence_and_its_line():
    rec = nz.uncompiled_record(["DEV/src/a/C.java", "DEV/src/a/B.java", "DEV/src/a/B.java"], ERR)
    assert rec == {"kind": "uncompiled-sources", "label": "uncompiled sources", "what": "2 uncompiled sources",
                   "count": 2, "error": ERR, "files": ["DEV/src/a/B.java", "DEV/src/a/C.java"]}
    assert nz.uncompiled_text(rec) == (
        "The project as uploaded did not compile here (first error: `DEV/src/a/B.java:[3,8] package com.example.stamp "
        "does not exist`), so its 2 source file(s) were moved by the compiler's source folder and its classes were "
        "not compared; every other file of the artifact is the same.")
    assert nz.uncompiled_line(rec) == (
        "layout normalized: the project as uploaded did not compile here (first error: `DEV/src/a/B.java:[3,8] package "
        "com.example.stamp does not exist`), so its 2 source file(s) were moved by the compiler's source folder and "
        "its classes were not compared; every other file of the artifact is the same; moved: `DEV/src/a/B.java`, "
        "`DEV/src/a/C.java`")
    many = nz.uncompiled_record([f"DEV/src/p{i:03}/Some{i}LongName.java" for i in range(400)], "e" * 300)
    line = nz.uncompiled_line(many)
    assert len(line) <= nz.LINE_LIMIT and line.endswith(" more)") and "400 source file(s)" in line
    assert "e" * 157 + "..." in line
    assert nz.uncompiled_record([], "")["files"] == []
    # the java copies the artifact held of them are told in the same sentence, never as copies beside classes
    with_copies = dict(rec, copies=2)
    assert nz.uncompiled_text(with_copies).endswith(
        "its classes were not compared; the 2 `.java` file(s) the as-is artifact held as copies of them are not "
        "packaged any more; every other file of the artifact is the same.")
    assert "classes compiled from them" not in nz.uncompiled_line(with_copies)
    ko = tr_line("ko", nz.uncompiled_line(with_copies))
    assert "원래 산출물에 이 소스의 사본으로 들어 있던 `.java` 파일 2개는 이제 산출물에 넣지 않습니다." in ko
    assert ko == uncompiled_text_ko(with_copies) + " 옮긴 소스: `DEV/src/a/B.java`, `DEV/src/a/C.java`."


def test_the_korean_forms_name_no_particle_after_a_value():
    rec = nz.uncompiled_record(["DEV/src/a/B.java"], ERR)
    ko = uncompiled_text_ko(rec)
    assert ko == ("올린 프로젝트가 여기서 컴파일되지 않았습니다(첫 오류: `DEV/src/a/B.java:[3,8] package com.example.stamp "
                  "does not exist`). 그래서 소스 파일 1개는 컴파일러의 소스 폴더 기준으로 옮겼고, 그 클래스는 비교하지 "
                  "않았습니다. 산출물의 다른 파일은 모두 같습니다.")
    many = nz.uncompiled_record([f"DEV/src/F{i}.java" for i in range(9)], ERR)
    line_ko = tr_line("ko", nz.uncompiled_line(many))
    assert line_ko.startswith("올린 프로젝트가 여기서 컴파일되지 않았습니다(첫 오류: `")
    assert line_ko.endswith(" 외 3개.") and "옮긴 소스: `DEV/src/F0.java`" in line_ko


def test_the_record_is_told_once_right_after_the_summary_and_never_as_a_pom_removal():
    uc = nz.uncompiled_record(["DEV/src/a/B.java"], ERR)
    assert nz.removal_lines("APP/WEB/pom.xml", [uc]) == []
    rec = LayoutNormalization(state="normalized", module="APP/WEB", artifact="w.war", pom="APP/WEB/pom.xml",
                              tops=["DEV"], moved=[{"source": "DEV/src/a/B.java",
                                                    "target": "APP/WEB/src/main/java/a/B.java",
                                                    "source_root": "DEV/src", "tail": "a/B.java"}],
                              removals=[uc], proof={"page": {"asis": 1, "found": 1}})
    lines = nz.record_lines(rec, None)
    assert lines[1] == nz.uncompiled_line(uc) and len(lines) == 2


def test_the_outdated_files_line_reads_the_log_whole_and_the_reason(tmp_path):
    from sbmig.loop.normalize_step import outdated_deleted_in
    log = tmp_path / "build.log"
    log.write_text("[INFO] x\n" + "y" * 200_000 + "\n" * 1000 + "[INFO] deleting outdated resource WEB-INF/lib/a.jar\n"
                   "[INFO] deleting outdated resource WEB-INF/lib/a.jar\n"
                   "  [INFO] deleting outdated resource WEB-INF/lib/b c.jar  \n[INFO] deleting other\n",
                   encoding="utf-8")
    assert outdated_deleted_in(log) == ["WEB-INF/lib/a.jar", "WEB-INF/lib/b c.jar"]
    assert outdated_deleted_in(None, "[INFO] deleting outdated resource x.jar") == ["x.jar"]
    assert outdated_deleted_in(tmp_path / "missing.log") == []
    many = {"outdated_deleted": {"count": 40, "names": [f"WEB-INF/lib/vendor-library-number-{i}.jar"
                                                        for i in range(20)]},
            "adjustments": [{"kind": "unpinned", "plugin": "org.apache.maven.plugins:maven-war-plugin"},
                            {"kind": "skipped", "plugin": "org.apache.maven.plugins:maven-antrun-plugin"}]}
    why = nz.outdated_why(many, "JDK 21")
    assert why.startswith("the upload was rebuilt here after its own build did not run on JDK 21 (another version of "
                          "`maven-war-plugin`, `maven-antrun-plugin` skipped); that build removed 40 file(s)")
    assert ", +39 more)" in why and len(nz.refused_line("APP/WEB", why)) <= nz.LINE_LIMIT
    ko = tr_line("ko", nz.refused_line("APP/WEB", why))
    assert "JDK(버전 21)에서 실행되지 않아" in ko and "건너뛴 플러그인: `maven-antrun-plugin`" in ko and " 외 " in ko
    plain = nz.outdated_why({"outdated_deleted": {"count": 1, "names": ["WEB-INF/lib/a.jar"]}})
    assert " (another" not in plain and tr_line("ko", nz.refused_line("W", plain)) != nz.refused_line("W", plain)
