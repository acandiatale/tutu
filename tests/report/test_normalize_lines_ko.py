"""The hand-over lines of a layout normalisation read in Korean in the requester's guide, both flags have help in
both languages, and the normalisation's own section lists every removed execution with all its tasks, uncut, in
the English report and in the Korean guide."""
from __future__ import annotations

import ast
import inspect
import re

import pytest

from sbmig.core.models import CaseType, LayoutNormalization, RunReport, utcnow
from sbmig.report.guide_ko import check_items, special_lines
from sbmig.loop import normalize_step
from sbmig.loop.normalize_step import rebuild_failed_why
from sbmig.report.i18n import tr, tr_line
from sbmig.report.markdown import FLAG_HELP, flag_help, normalization_lines
from sbmig.restructure import normalize as nz

TASKS = [f"copy `DEV/part{i}` to `APP/WEB/target/w/d{i}`" for i in range(12)]
GONE = [f"mkdir `DEV/p{i}/x`" for i in range(8)]
PROPS = [f"`P{i}`" for i in range(8)]


def record(n_tasks: int = 2) -> LayoutNormalization:
    removals = [
        {"what": "", "kind": "execution", "label": "`maven-compiler-plugin` execution `compile-dev` (phase compile)",
         "taken": ["compiled `DEV/src` into `APP/WEB/target/c`"], "gone": [], "carried": ["parameters", "debug"],
         "dropped": ["excludes"]},
        {"what": "", "kind": "execution", "label": "`maven-antrun-plugin` execution `asm` (phase prepare-package)",
         "taken": TASKS[:n_tasks], "gone": GONE if n_tasks > 2 else GONE[:1], "carried": []},
        {"what": "", "kind": "execution", "label": "`build-helper-maven-plugin` execution `gen` (phase generate-sources)",
         "taken": ["add-source `DEV/gen`"], "gone": [], "carried": []},
        {"what": "", "kind": "element", "label": "`maven-war-plugin` `<webResource>` `DEV/conf` `<targetPath>` `WEB-INF/classes`",
         "taken": [], "gone": [], "carried": []},
        {"what": "", "kind": "switch", "label": "`maven-compiler-plugin` execution `default-compile` (phase none)",
         "taken": [], "gone": [], "carried": []},
        {"what": "", "kind": "plugin", "label": "the `maven-antrun-plugin` entry, empty now", "taken": [], "gone": [],
         "carried": []},
        {"what": "", "kind": "property", "label": "properties", "taken": [], "gone": PROPS, "carried": []}]
    return LayoutNormalization(
        state="normalized", module="APP/WEB", artifact="billing.war", pom="APP/WEB/pom.xml", tops=["DEV"],
        moved=[{"source": "DEV/src/a/C.java", "target": "APP/WEB/src/main/java/a/C.java", "source_root": "DEV/src",
                "tail": "a/C.java"},
               {"source": "DEV/conf/x.xml", "target": "APP/WEB/src/main/resources/x.xml", "source_root": "DEV/conf",
                "tail": "x.xml"}],
        copied=[{"source": "DEV/conf/x.xml", "target": "APP/WEB/src/main/resources/y.xml", "source_root": "DEV/conf",
                 "tail": "x.xml"}],
        replaced=[{"target": "APP/WEB/src/main/webapp/WEB-INF/web.xml", "source": "DEV/conf/web.xml",
                   "saved": "normalize/replaced/APP/WEB/src/main/webapp/WEB-INF/web.xml"}],
        removals=removals, left={"DEV": [f"DEV/f{i}" for i in range(8)]}, ant_files={"DEV/build.xml": ["DEV/src"]},
        proof={"class": {"asis": 1, "found": 1}, "resource": {"asis": 2, "found": 2}})


def kept_record(n: int = 1) -> LayoutNormalization:
    """A move kept although ``n`` pages were lost."""
    diffs = [{"what": "lost", "kind": "page", "path": f"p{i}.jsp", "module": "APP/WEB"} for i in range(n)]
    return record().model_copy(update={
        "proof": {"class": {"asis": 1, "found": 1}, "page": {"asis": 200, "found": 200 - n}},
        "why": nz.proof_why(diffs), "differences": [nz.diff_text(d) for d in diffs[:10]],
        "difference_counts": nz.difference_counts(diffs)})


def normalize_lines() -> list[str]:
    """Real English lines of a layout normalisation from `sbmig.restructure.normalize` (every pattern at least once)."""
    rec = record()
    origins = {"app-back/src/main/java/a/C.java": "DEV/src/a/C.java", "app-back/src/main/resources/x.xml": "DEV/conf/x.xml"}
    lines = nz.record_lines(rec, nz.final_places(rec.moved, origins))
    lines.append(nz.summary_line(rec, None))
    lines.append(nz.summary_line(rec, ({"app-back/src/main/java": 1}, 0), 0, 1))      # v2.1z-ex: jar files removed
    lines.append(nz.summary_line(rec, ({"app-back/src/main/java": 1}, 1)))
    diffs = [{"what": "lost", "kind": "deliverable", "path": "x.jar", "module": "APP/WEB"},
             {"what": "changed", "kind": "class", "path": "a/C.class", "module": "APP/WEB"},
             {"what": "changed", "kind": "page", "path": "i.jsp", "module": "APP/WEB"},
             {"what": "added", "kind": "class", "path": "a/Old.class", "module": "APP/WEB"}]
    lines += [nz.undone_line("APP/WEB", nz.proof_why(diffs)),
              nz.undone_line("APP/WEB", rebuild_failed_why("the as-is build failed: [ERROR] Failed to execute goal "
                                                           "org.example:x-maven-plugin:1.0:run (a) on project b: y")),
              nz.undone_line("APP/WEB", rebuild_failed_why("the as-is build failed: x")),
              nz.undone_line("APP/WEB", rebuild_failed_why("the as-is artifacts could not be read: x")),
              nz.undone_line("APP/WEB", rebuild_failed_why("the run's time budget left no time for the as-is build")),
              nz.undone_line("APP/WEB", rebuild_failed_why("RuntimeError: x")),
              nz.undone_line("APP/WEB", "no time was left to rebuild the as-is artifact"),
              nz.undone_line("APP/WEB", "the run was interrupted"),
              nz.refused_line("APP/WEB", "two modules build from folders outside themselves (`A`, `B`); one module at "
                                         "a time is normalised"),
              nz.refused_line("APP/WEB", "`DEV/src/a/C.java` declares package `b`, but the artifact holds its class at "
                                         "`a/C.class`"),
              nz.refused_line("APP/WEB", "the class `a/C.class` matches several source files and not exactly one of "
                                         "them is under a source folder the module's original build compiles: "
                                         "`DEV/backup/a/C.java`, `DEV/src/a/C.java`"),
              nz.refused_line("APP/WEB", "the removed execution `dev` sets the compiler setting `<parameters>` to "
                                         "`true`, the compiler plugin's own configuration sets `false`"),
              nz.refused_line("APP/WEB", "`DEV/l.xml` is a symbolic link"),
              nz.refused_line("APP/WEB", "`APP/WEB/src/main/webapp/a.jsp` and `APP/WEB/src/main/webapp/A.jsp` differ "
                                         "only in letter case"),
              nz.refused_line("APP/WEB", "`DEV/src/module-info.java` is a module descriptor (`module-info.java`)"),
              nz.refused_line("APP/WEB", nz.uncompiled_why(["DEV/src/a/C.java"], "Source option 6 is no longer "
                                                                                 "supported. Use 8 or later.")),
              nz.refused_line("APP/WEB", nz.uncompiled_why([f"DEV/src/a/C{i}.java" for i in range(7)],
                                                           "DEV/src/a/C1.java:[15,47] cannot find symbol")),
              nz.refused_line("APP/WEB", nz.unaccounted_why(["DEV/src/a/Helpers.java"], ["DEV/src"],
                                                            {"entries": [{"kind": "class", "module": "APP/WEB",
                                                                          "source": "DEV/src/a/C.java"}]}, "APP/WEB")),
              nz.refused_line("APP/WEB", nz.unaccounted_why(["DEV/gen/B.java"], ["DEV/gen"], {"entries": []},
                                                            "APP/WEB")),
              nz.undone_line("APP/WEB", nz.proof_why([{"what": "changed", "kind": "resource", "path": "b.properties",
                                                       "module": "APP/WEB", "source": "APP/WEB/b.properties"}]))]
    # v2.1z-es part B: the resource copy switched back on, a plugin-level compiler value overridden, files fed to
    # another module's folder, source copies not carried
    lines += nz.removal_lines("APP/WEB/pom.xml", [
        {"what": "", "kind": "switch-resources",
         "label": "`maven-resources-plugin` execution `default-resources` (phase none)"},
        {"what": "", "kind": "execution", "label": "`maven-compiler-plugin` execution `c` (phase compile)",
         "taken": ["compiled `DEV/src`"], "gone": [], "carried": [], "overridden": ["source", "target"]}])
    lines.append(nz.fed_line({"label": "`maven-antrun-plugin` execution `p` (phase initialize)", "module": "APP/EAR",
                              "folder": "APP/WEB/target/ear",
                              "entries": [{"entry": "META-INF/a.xml", "source": "DEV/src/a.xml"}]}))
    lines.append(nz.source_copies_line({"count": 9, "files": ["DEV/src/a/C.java"], "artifact": "billing.war"}))
    # v2.1z-eu: the upload did not compile here; its sources moved by the compiler's source folder
    lines.append(nz.uncompiled_line(nz.uncompiled_record(
        [f"DEV/src/a/C{i}.java" for i in range(9)], "DEV/src/a/C1.java:[15,47] package com.example.x does not exist")))
    lines.append(nz.uncompiled_line(dict(nz.uncompiled_record(["DEV/src/a/C.java"], "x"), copies=1)))
    # v2.1z-eu: a listing whose newer war plugin removed files is never normalised
    lines.append(nz.refused_line("APP/WEB", nz.outdated_why(
        {"outdated_deleted": {"count": 7, "names": ["WEB-INF/lib/a.jar", "WEB-INF/lib/b.jar"]},
         "adjustments": [{"kind": "unpinned", "plugin": "org.apache.maven.plugins:maven-war-plugin", "version": "2.2"},
                         {"kind": "skipped", "plugin": "org.example:x-maven-plugin", "version": "1"}]}, "JDK 21")))
    # v2.1z-ew: Maven compiled and left no class file, without an error; sources whose compiler setting was not read
    for more in (0, 2):
        fact = nz.compiled_nothing_sentence("APP/WEB", 156, more)
        lines.append(nz.uncompiled_line(dict(nz.uncompiled_record(["DEV/src/a/C.java"], fact), copies=1)))
        lines.append(nz.refused_line("APP/WEB", nz.uncompiled_why(["DEV/src/a/C.java"], fact, "JDK 21")))
    lines.append(nz.uncompiled_line(nz.uncompiled_record(["src/a/C.java"], nz.compiled_nothing_sentence("", 3))))
    lines.append(nz.refused_line("APP/WEB", nz.unread_compile_why("APP/WEB/pom.xml", ["DEV/src", "DEV/gen"], 156)))
    # v2.1z-fc: the abort reason of a run that stops there carries the same reasons
    lines += [nz.stop_reason("APP/WEB", nz.proof_why(diffs)),
              nz.stop_reason("APP/WEB", rebuild_failed_why("the as-is build failed: x")),
              nz.stop_reason("APP/WEB", "`DEV/l.xml` is a symbolic link")]
    # v2.1z-ge: a <systemPath> follows the moved file; a file another pom names is copied
    lib = ["APP/WEB/src/main/webapp/WEB-INF/lib"]
    for count, copied in ((37, []), (36, ["DEV/lib/a.jar"]), (0, ["DEV/lib/a.jar"])):
        lines.append(nz.system_path_line("APP/WEB/pom.xml", {
            "kind": nz.SYSTEM_PATHS, "count": count, "kept": copied, "folders": lib if count else [],
            "kept_folders": lib if copied else []}))
    # v2.1z-gg: the EAR the module wrapped around its WAR is not assembled any more
    for folders in (["DEV/config/application"], []):
        lines.append(nz.ear_line("APP/WEB/pom.xml", {"kind": nz.EAR_WRAP, "count": 1, "artifact": "billing.war",
                                                     "folders": folders}))
    lines.append(nz.undone_line("APP/WEB", f"{rebuild_failed_why('the as-is build failed: x')}; {nz.EAR_TRIED}"))
    # v2.1z-fb: the move is kept although the rebuilt artifact differs in a few entries
    kept = kept_record()
    lines.append(nz.hidden_line("APP/WEB", ["DEV/help/a.zip", "DEV/help/b.zip"]))
    lines.append(nz.differs_line("APP/WEB", nz.proof_why(diffs)))
    lines.append(nz.differs_line("APP/WEB", nz.proof_why(diffs[:1])))
    lines.append(nz.summary_line(kept, ({"app-back/src/main/java": 1}, 0)))
    lines.append(nz.uncompiled_line(dict(nz.uncompiled_record(["DEV/src/a/C.java"], "x"), copies=1, differs=True)))
    return lines


# One sample of every reason with which the normalisation refuses a project or puts the files back, apart from the ones
# `normalize_lines` builds with a function of `normalize`
REASONS = [
    "`APP/WEB/pom.xml` names no folder outside the module that sbmig knows how to remove",
    "the class `a/B.class` matches several source files and not exactly one of them is under a source folder the "
    "module's original build compiles: `x/a/B.java`, `y/a/B.java`",
    "the listing names `x/a/B.java` as the source of `a/B.class`, but the module's original build compiles "
    "`y/a/B.java`",
    "two modules build from folders outside themselves (`A`, `B`); one module at a time is normalised",
    "`DEV/a.xml` is also packaged by `APP/B`",
    "`DEV/a.xml` is also packaged by ``",                                         # the root module
    "the artifact entry `../a.xml` has a path that cannot be placed",
    "`DEV/a.java` has a path that cannot be placed",
    "`DEV/l.xml` is a symbolic link",
    "the class `a/B.class` comes from `DEV/B.kt`, which is not a .java source",
    "`DEV/src/module-info.java` is a module descriptor (`module-info.java`)",
    "`DEV/src/a/B.java` could not be read",
    "`APP/WEB/pom.xml` could not be read (XMLSyntaxError)",
    "`DEV/src/a/B.java` declares package `b`, but the artifact holds its class at `a/B.class`",
    "`A/x.txt` and `B/x.txt` would both go to `APP/WEB/src/main/resources/x.txt`",
    "`APP/a.jsp` and `APP/A.jsp` differ only in letter case",
    "`APP/WEB/src/main/resources/x` is not a plain file",
    "`APP/WEB/src/main/resources/x.txt` is itself the source of another artifact entry",
    "`DEV/a.xml` is not tracked by git in the run's copy",
    "`APP/WEB/src/main/resources/x.txt` is a path the project's ignore rules hide",
    "a pom is too large to read",
    "`APP/WEB/pom.xml` is too large to read",
    "`APP/WEB/pom.xml` has a DOCTYPE and is not edited",
    "two removed compiler executions set `<source>` differently (`a` and `b`)",
    "the removed execution `dev` sets the compiler setting `<source>` to `8`, the compiler plugin's own configuration "
    "sets `11`, and the compiler execution(s) `default-compile` stay and compile with that value",
    "the removed `maven-antrun-plugin` execution `asm` (phase package) writes into `APP/WEB/target/ear`, which the "
    "build of `APP/EAR` packages, with a task whose files sbmig cannot name (copy `DEV/a` to `APP/WEB/target/ear`), so it "
    "is not removed",
    "the removed `maven-antrun-plugin` execution `asm` (phase package) has a task that writes to a path sbmig cannot "
    "resolve (copy `DEV/a` to `${out}`) while another module packages a folder of this module, so it is not removed",
    "`APP/WEB/pom.xml` would still reach outside the module (`<sourceDirectory>` `DEV/src`)",
    "the working tree has changes that are not committed",
    "the plan could not be made (KeyError)",
    "the step failed (OSError: [Errno 28] No space left on device: '/srv/runs/r1/x')",
    "the step failed (RuntimeError: git commit: a; b\nfatal: c)",
]


def _refusals() -> list[tuple[str, str]]:
    """Every text a `Refused(...)` or a failed step carries in the source, as (place, regular expression)."""
    out = []
    for mod in (nz, normalize_step):
        for node in ast.walk(ast.parse(inspect.getsource(mod))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            arg = {"Refused": 0, "_refused": 3, "_undone": 3}.get(name)
            text = node.args[arg] if arg is not None and len(node.args) > arg else None
            if isinstance(text, ast.Constant):
                out.append((f"{mod.__name__}:{node.lineno}", re.escape(text.value)))
            elif isinstance(text, ast.JoinedStr):
                out.append((f"{mod.__name__}:{node.lineno}", "".join(
                    re.escape(v.value) if isinstance(v, ast.Constant) else ".*" for v in text.values)))
    return out


def test_every_refusal_of_the_source_has_a_sample():
    samples = REASONS + ["no time was left to rebuild the as-is artifact", "the run was interrupted"]
    found = _refusals()
    assert len(found) >= 30
    missing = [x for x in found if not any(re.fullmatch(x[1], s, re.S) for s in samples)]
    assert missing == [], "add a sample to REASONS and its Korean to i18n._NORM_REASONS"


@pytest.mark.parametrize("why", REASONS)
def test_every_reason_reads_in_korean_wherever_it_is_told(why):
    for line in (nz.refused_line("APP/WEB", why), nz.undone_line("APP/WEB", why), nz.stop_reason("APP/WEB", why),
                 "run aborted: " + nz.stop_reason("APP/WEB", why)):
        ko = tr_line("ko", line)
        assert ko != line and _english_left(ko.replace("``", "")) == [], ko
        assert "/srv/" not in ko and ".." not in re.sub(r"`[^`]*`", "", ko), ko


def test_a_reason_names_its_files_in_korean():
    def ko(why: str) -> str:
        return tr_line("ko", nz.refused_line("APP/WEB", why)).split("옮기지 않았습니다. ", 1)[1]

    assert ko(REASONS[0]) == ("`APP/WEB/pom.xml` 파일에서 모듈 밖 폴더를 쓰는 설정 가운데 sbmig가 지울 수 있는 것을 찾지 "
                              "못했습니다.")
    assert ko("`A/x.txt` and `B/x.txt` would both go to `W/x.txt`") == (
        "서로 다른 두 파일(`A/x.txt`, `B/x.txt`)을 옮길 위치가 같습니다(`W/x.txt`).")
    assert ko("the step failed (OSError: [Errno 2] x: '/srv/a')") == (
        "파일을 옮기는 중에 오류가 났습니다(오류 종류: `OSError`).")


def _english_left(ko: str) -> list[str]:
    # 코드 표기 밖에 남은 영어 낱말(플러그인, Ant 작업, Maven 단계 이름은 뺀다)
    bare = re.sub(r"`[^`]*`", "", ko)
    words = re.findall(r"[A-Za-z][A-Za-z-]{2,}", bare)
    allowed = {"Maven", "Ant", "java", "package", "copy", "jar", "mkdir", "compile", "none", "prepare-package", "web",
               "xml", "pom", "add-source", "generate-sources", "initialize", "sbmig", "source", "target", "JDK", "git",
               "DOCTYPE", "EAR"}
    return [w for w in words if w not in allowed]


def test_every_line_has_a_korean_form():
    lines = normalize_lines()
    assert len(lines) >= 20
    for line in lines:
        ko = tr_line("ko", line)
        assert ko != line, line
        assert not ko.startswith("layout"), ko
        assert _english_left(ko) == [], (ko, _english_left(ko))
    first = tr_line("ko", lines[0])
    assert "결과에서는 그중 2개가 폴더 2곳에 있습니다(「모듈 밖 폴더 정리」 절에 적었습니다)." in first
    antrun = next(x for x in lines if "took from outside the module now comes" in x)
    assert "Maven 표준 빌드가 모듈의 표준 폴더에서" in tr_line("ko", antrun)            # the antrun line, its first half
    dropped = next(x for x in lines if "were not kept" in x)
    assert "파일 거르기 설정(`<excludes>`)은 컴파일러 플러그인 설정으로 옮기지 않았습니다" in tr_line("ko", dropped)


def test_files_the_ignore_rules_hide_are_told_once_in_both_languages():
    # copied, not moved: counted by their own line, not as "copied under another name"
    zips = [f"DEV/help/양식{i}.zip" for i in range(2)]
    copies = [{"source": z, "target": z.replace("DEV", "APP/WEB/src/main/webapp"), "source_root": "DEV",
               "tail": z[4:]} for z in zips]
    rec = record()
    before = nz.record_lines(rec, None)
    rec.copied, rec.hidden = rec.copied + copies, zips
    lines = nz.record_lines(rec, None)
    line = ("layout normalized: 2 file(s) were copied into `APP/WEB`, not moved, because the project's git ignore rules "
            "hide them; the originals stay where they were: `DEV/help/양식0.zip`, `DEV/help/양식1.zip`")
    assert [x for x in lines if x not in before] == [line] and lines.count(line) == 1
    assert tr_line("ko", line) == (
        "`APP/WEB` 모듈로 옮기면서 파일 2개는 복사했습니다. 프로젝트의 `.gitignore` 규칙에 걸려 git에 올라가지 않은 파일이라 "
        "원래 위치에도 그대로 있습니다: `DEV/help/양식0.zip`, `DEV/help/양식1.zip`.")
    many = nz.hidden_line("APP/WEB", [f"DEV/{i}.zip" for i in range(9)])
    assert many.endswith(" (+3 more)") and "9개는 복사했습니다" in tr_line("ko", many)
    assert tr_line("ko", many).endswith("`DEV/5.zip` 외 3개.")
    # nothing but hidden files came from outside: the first line still reads, in both languages
    rec.moved, rec.copied = [], copies
    first = nz.record_lines(rec, ({}, 0))[0]
    assert "2 file(s) were taken from them into the module (2 from `DEV`)" in first and "another name" not in first
    assert "파일 2개를 모듈로 가져왔습니다" in tr_line("ko", first)


def test_a_record_without_hidden_files_is_written_as_before():
    rec = record()
    assert "hidden" not in rec.model_dump() and "hidden" not in rec.model_dump_json()
    rec.hidden = ["DEV/a.zip"]
    assert LayoutNormalization.model_validate_json(rec.model_dump_json()).hidden == ["DEV/a.zip"]


def test_no_intermediate_folder_is_named_in_the_lines():
    for line in normalize_lines():
        for folder in ("APP/WEB/src/main/java", "APP/WEB/src/main/resources", "APP/WEB/src/main/webapp`"):
            assert folder not in line or "was replaced by" in line, line


def test_both_flags_have_help_in_both_languages():
    for flag in (nz.NORMALIZED_FLAG, nz.NOT_NORMALIZED_FLAG, nz.DIFFERS_FLAG):
        en = FLAG_HELP[flag]
        ko = tr("ko", en)
        assert ko != en and "안내 항목" in ko


def _report(rec: LayoutNormalization) -> RunReport:
    return RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(),
                     layout_normalization=rec)


def test_a_kept_move_with_differences_reads_true_in_both_languages():
    line = nz.differs_line("APP/WEB", nz.proof_why([{"what": "lost", "kind": "page", "path": "p.jsp",
                                                     "module": "APP/WEB"}]))
    assert line == ("`APP/WEB` builds from its own folders now, but the artifact rebuilt from them is not the same as "
                    "the original: the rebuilt artifacts lack 1 entry(ies) the original held (`p.jsp`). Check these "
                    "files in the result.")
    assert tr_line("ko", line) == (
        "`APP/WEB`의 파일을 모듈 안으로 옮겼습니다. 옮긴 뒤 원래 방식으로 다시 만든 산출물이 처음 것과 다릅니다: 다시 만든 산출물에 "
        "원래 있던 항목 1개가 없습니다(`p.jsp`). 결과에 이 파일들이 맞게 들어 있는지 확인해 주세요.")
    r = _report(kept_record(12))
    en, ko = "\n".join(normalization_lines(r, "en")), "\n".join(normalization_lines(r, "ko"))
    assert "held the same 189 of 201 entries." in en and "nothing added" not in en
    assert "- lost: page `p0.jsp` of `APP/WEB`" in en and "- 2 more" in en
    assert "항목 201개 중 189개가 같았습니다." in ko and "새로 들어간 파일은 없습니다" not in ko
    assert "- 다시 만든 산출물에 없음: 웹 파일 `p0.jsp`(모듈 `APP/WEB`)" in ko and "- 그 밖에 2개" in ko
    assert "found it the same" not in flag_help(nz.NORMALIZED_FLAG, "en", r)
    assert "똑같음" not in flag_help(nz.NORMALIZED_FLAG, "ko", r)


def test_a_clean_normalisation_reads_as_before():
    r = _report(record())
    en, ko = "\n".join(normalization_lines(r, "en")), "\n".join(normalization_lines(r, "ko"))
    assert "held the same 3 entries (classes compared by their bytes, nothing added)." in en and "differ" not in en
    assert "항목 3개가 같음을 확인했습니다(클래스는 내용까지 비교했고, 새로 들어간 파일은 없습니다)." in ko and "다른 항목" not in ko
    assert flag_help(nz.NORMALIZED_FLAG, "en", r) == FLAG_HELP[nz.NORMALIZED_FLAG]


def test_the_section_lists_every_task_uncut_in_both_languages():
    rec = record(n_tasks=12)
    lines = nz.removal_lines(rec.pom, rec.removals)
    assert all(len(x) <= nz.LINE_LIMIT for x in lines)
    report = RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(),
                       layout_normalization=rec)
    en = "\n".join(normalization_lines(report, "en"))
    for task in TASKS + GONE:
        assert task in en, task
    assert all(p in en for p in PROPS) and "`<parameters>`" in en
    ko = "\n".join(special_lines(report))
    assert "## 모듈 밖 폴더 정리" in ko
    for i in range(12):
        assert f"copy(`DEV/part{i}`, 대상 `APP/WEB/target/w/d{i}`)" in ko
    for i in range(8):
        assert f"mkdir(`DEV/p{i}/x`)" in ko and f"`P{i}`" in ko
    for i in range(8):
        assert f"`DEV/f{i}`" in en and f"`DEV/f{i}`" in ko
    assert "Replaced files:" in en and "바꾼 파일:" in ko and "normalize/replaced/APP/WEB/src/main/webapp/WEB-INF/web.xml" in ko
    assert "Ant files whose paths no longer exist" in en and "- `DEV/build.xml`: `DEV/src`" in ko
    report.manual_followups = lines
    items = "\n".join(check_items(report))
    assert "…" not in items.split("Ant")[0] or "작업 12개(앞의" in items          # the long line names the count


def test_every_line_fits_the_english_handover_list():
    rec = record(n_tasks=12)
    long = "DEV/a-very-long-folder-name-of-the-company/sub-folder-with-a-long-name"
    rec.moved = [{"source": f"{long}/{i}/x{i}.xml", "target": f"APP/WEB/src/main/resources/x{i}.xml",
                  "source_root": f"{long}/{i}", "tail": f"x{i}.xml"} for i in range(9)]
    rec.left = {"DEV": [f"{long}/left/file-{i}.txt" for i in range(9)]}
    rec.ant_files = {"DEV/build.xml": [f"{long}/{i}" for i in range(9)]}
    places = ({f"app-back/src/main/resources/very/long/result/folder/{i}": 1 for i in range(9)}, 0)
    lines = nz.record_lines(rec, places)
    assert all(len(x) <= nz.LINE_LIMIT for x in lines), [len(x) for x in lines]
    assert "from 9 upload folders, listed in the section \"Layout normalisation\"" in lines[0]
    assert "폴더 9곳에서" in tr_line("ko", lines[0])


ODD = "DEV/odd`name.txt"
PIPE = "DEV/pipe|name.txt"


def _spans(text: str) -> list[str]:
    """CommonMark의 코드 표기를 읽는다. 같은 길이의 백틱 묶음이 닫고, 양끝 빈칸 하나는 떼어 낸다."""
    out, i = [], 0
    while True:
        m = re.compile(r"`+").search(text, i)
        if not m:
            return out
        fence = m.group(0)
        close = re.compile(rf"(?<!`){fence}(?!`)").search(text, m.end())
        if not close:
            i = m.end()
            continue
        body = text[m.end():close.start()]
        if len(body) > 2 and body.startswith(" ") and body.endswith(" "):
            body = body[1:-1]
        out.append(body)
        i = close.end()


def test_the_fence_is_longer_than_any_backtick_run_of_the_name():
    assert nz.cs("a/b") == "`a/b`"
    assert nz.cs(ODD) == "``DEV/odd`name.txt``"
    assert nz.cs("a``b") == "```a``b```"
    assert nz.cs("`x") == "`` `x ``" and nz.cs("x`") == "`` x` ``"
    for name in (ODD, PIPE, "a``b", "`x", "x`", "plain"):
        assert _spans(nz.cs(name)) == [name]


def test_a_name_with_a_backtick_keeps_its_code_span_in_both_languages():
    rec = record()
    rec.tops = ["DEV", "odd`top"]
    rec.moved = rec.moved + [{"source": "odd`top/pipe|name.txt", "target": "APP/WEB/src/main/resources/pipe|name.txt",
                              "source_root": "odd`top", "tail": "pipe|name.txt"}]
    rec.left = {"DEV": [ODD, PIPE]}
    moved = nz.summary_line(rec, None)
    left = next(x for x in nz.record_lines(rec, None) if "stay where they were" in x)
    refused = nz.refused_line("APP/WEB", f"{nz.cs(ODD)} is a symbolic link")
    assert "``odd`top``" in moved and "1 from ``odd`top``" in moved
    assert nz.cs(ODD) in left and nz.cs(PIPE) in left and nz.cs(ODD) in refused
    for line in (moved, left, refused):
        ko = tr_line("ko", line)
        assert ko != line and not ko.startswith("layout"), line
        assert _english_left(re.sub(r"``.*?``", "", ko)) == [], ko
        assert set(_spans(line)) - {"src/main/java"} <= set(_spans(ko)) | set(_spans(line)), ko
    assert "``odd`top``에서 1개" in tr_line("ko", moved)
    assert nz.cs(ODD) in tr_line("ko", left) and nz.cs(PIPE) in tr_line("ko", left)
    assert tr_line("ko", refused).count(nz.cs(ODD)) == 1
    assert ODD in _spans(left) and PIPE in _spans(left) and "odd`top" in _spans(moved)
    report = RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(),
                       layout_normalization=rec)
    for text in ("\n".join(normalization_lines(report, "en")), "\n".join(special_lines(report))):
        spans = _spans(text)
        assert ODD in spans and PIPE in spans and "odd`top" in spans, text
        assert "odd`top/pipe|name.txt" in spans or "pipe|name.txt" in text


def test_the_section_says_once_that_the_classes_were_not_compared_in_both_languages():
    # v2.1z-eu: one sentence after the opening paragraph; a run outside the case keeps its section byte for byte
    plain = RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(),
                      layout_normalization=record())
    en_before, ko_before = normalization_lines(plain, "en"), special_lines(plain)
    rec = record()
    rec.removals = rec.removals + [nz.uncompiled_record(["DEV/src/a/C.java"], "DEV/src/a/C.java:[3,8] cannot find "
                                                                               "symbol")]
    report = RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(),
                       layout_normalization=rec)
    en = normalization_lines(report, "en")
    sentence = ("The project as uploaded did not compile here (first error: `DEV/src/a/C.java:[3,8] cannot find "
                "symbol`), so its 1 source file(s) were moved by the compiler's source folder and its classes were not "
                "compared; every other file of the artifact is the same.")
    assert en[4:6] == [sentence, ""] and en.count(sentence) == 1
    # the opening paragraph claims no class comparison in this case; every other line is the one of before
    assert en[2] == en_before[2].replace("(classes compared by their bytes, nothing added).", "(nothing added).")
    assert "classes compared" not in en[2] and "classes compared" in en_before[2]
    assert en[:2] + en[3:4] + en[6:] == en_before[:2] + en_before[3:]
    ko = special_lines(report)
    ko_sentence = ("올린 프로젝트가 여기서 컴파일되지 않았습니다(첫 오류: `DEV/src/a/C.java:[3,8] cannot find symbol`). "
                   "그래서 소스 파일 1개는 컴파일러의 소스 폴더 기준으로 옮겼고, 그 클래스는 비교하지 않았습니다. 산출물의 "
                   "다른 파일은 모두 같습니다.")
    assert ko.count(ko_sentence) == 1
    at = ko.index(ko_sentence)
    assert ko[at + 1] == ""
    rest, rest_before = ko[:at] + ko[at + 2:], list(ko_before)
    opening = next(i for i, x in enumerate(rest_before) if "클래스는 내용까지 비교했고" in x)
    assert rest[opening] == rest_before[opening].replace("(클래스는 내용까지 비교했고, 새로 들어간 파일은 없습니다).",
                                                         "(새로 들어간 파일은 없습니다).")
    assert not [x for x in rest if "클래스는 내용까지 비교했고" in x]
    assert rest[:opening] + rest[opening + 1:] == rest_before[:opening] + rest_before[opening + 1:]


def test_a_compile_that_left_no_class_is_told_as_a_fact_in_both_languages():
    fact = nz.compiled_nothing_sentence("APP/WEB", 156)
    rec = record()
    rec.removals = rec.removals + [nz.uncompiled_record(["DEV/src/a/C.java"], fact)]
    report = RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(),
                       layout_normalization=rec)
    en = next(x for x in normalization_lines(report, "en") if "did not compile here" in x)
    assert en.startswith("The project as uploaded did not compile here (module `APP/WEB`: Maven compiled 156 Java "
                         "source(s) and left no class file), so its 1 source file(s) were moved")
    ko = next(x for x in special_lines(report) if "여기서 컴파일되지 않았습니다" in x)
    assert ko.startswith("올린 프로젝트가 여기서 컴파일되지 않았습니다(모듈 `APP/WEB`: Maven이 java 소스 156개를 "
                         "컴파일한다고 기록했지만 `.class` 파일이 하나도 만들어지지 않았습니다). 그래서 소스 파일 1개는")
    assert "first error" not in en and "첫 오류" not in ko
    refused = tr_line("ko", nz.refused_line("APP/WEB", nz.unread_compile_why("APP/WEB/pom.xml", ["DEV/src"], 156)))
    assert refused == ("`APP/WEB` 모듈은 모듈 밖 폴더의 파일로 산출물을 만듭니다. 그 파일들은 옮기지 않았습니다. 원래 "
                       "빌드가 여기서 컴파일되지 않아 산출물에 폴더(`DEV/src`)의 `.java` 파일 156개가 클래스 없이 들어 "
                       "있습니다. sbmig는 `APP/WEB/pom.xml` 파일이 이 소스를 어떻게 컴파일하는지 읽지 못합니다. 그래서 "
                       "컴파일할 소스인지 그대로 넣는 파일인지 알 수 없습니다. 모듈은 올린 구조 그대로 두었습니다.")
