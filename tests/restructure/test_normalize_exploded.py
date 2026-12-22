"""The normalisation of an exploded-WAR module (v2.1z-es part B): Maven's resource copy switched off by
`<phase>none</phase>` comes back only when the plan places a file under `src/main/resources`; the `.java` copies an
antrun put beside their classes are not carried while a `.java` without a class is an ordinary resource; a removed
task that fed a folder another module packages is named, not counted as done by the standard build; the edit keeps
processing instructions, comments and other plugins byte for byte."""
from __future__ import annotations

from pathlib import Path

from sbmig.restructure import normalize as nz

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _pom(aid: str, packaging: str, body: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project {NS}>\n  <modelVersion>4.0.0</modelVersion>\n'
            f"  <groupId>g</groupId><artifactId>{aid}</artifactId><version>1</version><packaging>{packaging}</packaging>\n"
            f"{body}</project>\n")


WEB = """  <properties><DEV>${basedir}/../../DEV</DEV><WORK>${project.build.directory}/exploded</WORK>
    <EAR>${project.build.directory}/ear</EAR></properties>
  <build>
    <plugins>
      <plugin><artifactId>maven-antrun-plugin</artifactId>
        <executions>
          <execution>
            <?m2e execute onConfiguration,onIncremental?>
            <id>prep</id><phase>initialize</phase><goals><goal>run</goal></goals>
            <configuration><target>
              <copy todir="${WORK}/WEB-INF/classes"><fileset dir="${DEV}/src/"><include name="**"/></fileset></copy>
              <copy todir="${EAR}/META-INF"><fileset dir="${DEV}/src/"><include name="ctx.xml"/></fileset></copy>
              <copy todir="${EAR}/META-INF"><fileset dir="${DEV}/web/WEB-INF"><include name="jboss-*.xml"/></fileset></copy>
            </target></configuration>
          </execution>
        </executions>
      </plugin>
      <!-- signing is set up per site -->
      <plugin><artifactId>maven-jarsigner-plugin</artifactId><version>3.0.0</version><executions>
        </executions></plugin>
      <plugin><artifactId>maven-war-plugin</artifactId><version>2.2</version>
        <executions>
          <execution><id>default-war</id><phase>none</phase></execution>
          <execution>
            <?m2e ignore?>
            <id>pack</id><phase>package</phase><goals><goal>war</goal></goals>
            <configuration><warName>shop</warName><outputDirectory>${EAR}</outputDirectory>
              <webappDirectory>${WORK}</webappDirectory></configuration>
          </execution>
        </executions>
      </plugin>
      <plugin><artifactId>maven-resources-plugin</artifactId><version>2.6</version>
        <executions>
          <execution><id>default-resources</id><phase>none</phase></execution>
          <execution><id>default-testResources</id><phase>none</phase></execution>
        </executions>
      </plugin>
    </plugins>
  </build>
"""
EAR = """  <build><plugins><plugin><artifactId>maven-ear-plugin</artifactId>
    <configuration><earSourceDirectory>${basedir}/../WEB/target/ear</earSourceDirectory></configuration>
  </plugin></plugins></build>
"""
FILES = {"APP/WEB/pom.xml": _pom("web", "war", WEB), "APP/EAR/pom.xml": _pom("ear", "ear", EAR),
         "DEV/src/ctx.xml": "<beans/>", "DEV/src/a/B.java": "package a; class B {}",
         "DEV/web/WEB-INF/jboss-deployment-structure.xml": "<j/>", "DEV/web/WEB-INF/web.xml": "<web-app/>"}
TRACKED = sorted(FILES)


def test_the_resource_copy_comes_back_only_when_a_file_goes_to_src_main_resources(tmp_path):
    _write(tmp_path, FILES)
    off = nz.edit_pom(tmp_path, "APP/WEB").data.decode()
    assert "<id>default-resources</id>" in off                   # nothing placed there: left as written
    edit = nz.edit_pom(tmp_path, "APP/WEB", resources_placed=True)
    text = edit.data.decode()
    assert "<id>default-resources</id>" not in text
    assert "<execution><id>default-testResources</id><phase>none</phase></execution>" in text
    rm = next(r for r in edit.removals if r.kind == "switch-resources")
    assert rm.label == "`maven-resources-plugin` execution `default-resources` (phase none)"
    assert nz.removal_lines("APP/WEB/pom.xml", [rm.as_dict()]) == [(
        "layout normalized: removed from the upload's `APP/WEB/pom.xml`: `maven-resources-plugin` execution "
        "`default-resources` (phase none), which had switched Maven's standard copy of `src/main/resources` off; "
        "the files placed there are packaged by it now")]


def test_processing_instructions_comments_and_other_plugins_survive_byte_for_byte(tmp_path):
    _write(tmp_path, FILES)
    text = nz.edit_pom(tmp_path, "APP/WEB", resources_placed=True).data.decode()
    assert "maven-antrun-plugin" not in text and "<?m2e execute" not in text      # inside the removed execution
    for kept in (("      <!-- signing is set up per site -->\n      <plugin><artifactId>maven-jarsigner-plugin"
                  "</artifactId><version>3.0.0</version><executions>\n        </executions></plugin>\n"),
                 "          <execution>\n            <?m2e ignore?>\n            <id>pack</id>",
                 "<execution><id>default-war</id><phase>none</phase></execution>",
                 "<webappDirectory>${WORK}</webappDirectory>"):
        assert kept in text, kept
    assert "<EAR>${project.build.directory}/ear</EAR>" in text and "<DEV>" not in text


def test_a_removed_task_that_fed_another_modules_folder_is_named_and_not_taken(tmp_path):
    _write(tmp_path, FILES)
    inputs = nz.other_module_inputs(tmp_path, "APP/WEB", ["APP/WEB", "APP/EAR", "APP"])
    assert inputs == [("APP/EAR", "APP/WEB/target/ear")]
    edit = nz.edit_pom(tmp_path, "APP/WEB", other_inputs=inputs, files=TRACKED)
    ant = edit.removals[0]
    assert ant.taken == ["copy `DEV/src` to `APP/WEB/target/exploded/WEB-INF/classes`"]
    assert ant.gone == ["copy `DEV/src` to `APP/WEB/target/ear/META-INF`",
                        "copy `DEV/web/WEB-INF` to `APP/WEB/target/ear/META-INF`"]
    assert [(x["module"], x["entry"], x["source"]) for x in edit.fed] == [
        ("APP/EAR", "META-INF/ctx.xml", "DEV/src/ctx.xml"),
        ("APP/EAR", "META-INF/jboss-deployment-structure.xml", "DEV/web/WEB-INF/jboss-deployment-structure.xml")]
    recs = nz.fed_record(edit.fed)
    assert len(recs) == 1 and recs[0]["kind"] == nz.FED_ELSEWHERE and len(recs[0]["entries"]) == 2
    assert recs[0]["count"] == 2
    line = nz.fed_line(recs[0])
    assert line == ("layout normalized: the removed `maven-antrun-plugin` execution `prep` (phase initialize) also "
                    "copied 2 upload file(s) into `APP/WEB/target/ear`, which the module `APP/EAR` packages; the "
                    "normalised build does not, so add them to that module where it is still built (entry, upload "
                    "file): `META-INF/ctx.xml (DEV/src/ctx.xml)`, `META-INF/jboss-deployment-structure.xml "
                    "(DEV/web/WEB-INF/jboss-deployment-structure.xml)`")
    many = nz.fed_record([dict(edit.fed[0], entry=f"META-INF/f{i}.xml", label="L") for i in range(30)])[0]
    assert many["count"] == 30 and len(many["entries"]) == 30
    long_line = nz.fed_line(many)
    assert len(long_line) <= nz.LINE_LIMIT and long_line.count("more)") == 1
    assert long_line.endswith("more); the full list is in the section \"Layout normalisation\"")
    many = nz.fed_record([dict(edit.fed[0], entry=f"META-INF/f{i}.xml", label="L") for i in range(300)])[0]
    assert many["count"] == 300 and len(many["entries"]) == 300            # the record carries every entry
    assert nz.removal_lines("APP/WEB/pom.xml", recs) == []     # not something removed from the pom


def test_without_another_module_reading_there_every_reading_task_is_taken(tmp_path):
    _write(tmp_path, {**FILES, "APP/EAR/pom.xml": _pom("ear", "ear", "")})
    assert nz.other_module_inputs(tmp_path, "APP/WEB", ["APP/WEB", "APP/EAR"]) == []
    edit = nz.edit_pom(tmp_path, "APP/WEB", other_inputs=[], files=TRACKED)
    assert len(edit.removals[0].taken) == 3 and edit.fed == []


def _listing() -> dict:
    cls = {"kind": "class", "path": "a/B.class", "artifact": "w.war", "module": "W", "sha256": "c",
           "source": "DEV/src/a/B.java"}
    java = [{"kind": "java", "path": "a/B.java", "artifact": "w.war", "module": "W", "sha256": "j1",
             "source": "DEV/src/a/B.java"},
            {"kind": "java", "path": "old/Old.java", "artifact": "w.war", "module": "W", "sha256": "j2",
             "source": "DEV/src/old/Old.java"},
            {"kind": "java", "path": "x/C.java", "artifact": "other.war", "module": "W", "sha256": "j3",
             "source": "DEV/src/a/B.java"}]
    return {"entries": [cls], "java_sources": java}


def test_source_copies_are_split_from_java_files_without_a_class():
    listing = _listing()
    copies, plain = nz.java_split(listing)
    assert [r["path"] for r in copies] == ["a/B.java"]
    assert [r["path"] for r in plain] == ["old/Old.java", "x/C.java"]   # another artifact's copy is no source copy
    j = nz.with_java(listing)
    assert listing["entries"] == [listing["entries"][0]]                 # the original listing is not changed
    added = [e for e in j["entries"] if e.get("java")]
    assert [(e["kind"], e["path"]) for e in added] == [("resource", "old/Old.java"), ("resource", "x/C.java")]
    assert nz.with_java({"entries": []}) == {"entries": []}


def test_the_proof_ignores_source_copies_and_covers_a_java_file_without_a_class():
    first = _listing()
    second = {"entries": [dict(first["entries"][0], source="W/src/main/java/a/B.java")],
              "java_sources": [dict(r, source=f"W/src/main/resources/{r['path']}") for r in first["java_sources"][1:]]}
    ok, counts, diffs = nz.proof_compare(nz.with_java(first), nz.with_java(second))
    assert ok and counts["resource"] == {"asis": 2, "found": 2}, diffs
    second["java_sources"] = second["java_sources"][:1]                  # the uncompiled file not packaged any more
    ok, _c, diffs = nz.proof_compare(nz.with_java(first), nz.with_java(second))
    assert not ok and diffs[0]["what"] == "lost" and diffs[0]["path"] == "x/C.java"


def test_the_source_copies_record_and_its_line():
    rec = nz.source_copies(_listing(), "W")
    assert rec == {"kind": nz.SOURCE_COPIES, "label": "source copies", "what": "1 source copies", "count": 1,
                   "files": ["DEV/src/a/B.java"], "artifact": "w.war"}
    assert nz.source_copies(_listing(), "OTHER") is None
    assert nz.source_copies_line(rec) == (
        "layout normalized: 1 `.java` file(s) that the as-is `w.war` held beside the classes compiled from them are "
        "not packaged any more (their classes are, and the files are the module's sources now): `DEV/src/a/B.java`")
    many = dict(rec, count=30, files=[f"DEV/src/p/F{i}.java" for i in range(20)])
    line = nz.source_copies_line(many)
    shown = line.count("`DEV/src/p/F")
    assert len(line) <= nz.LINE_LIMIT and line.endswith(f"(+{30 - shown} more)") and line.count("more)") == 1


def test_the_new_lines_read_in_korean():
    from sbmig.report.i18n import tr_line
    lines = {
        "layout normalized: removed from the upload's `W/pom.xml`: `maven-resources-plugin` execution "
        "`default-resources` (phase none), which had switched Maven's standard copy of `src/main/resources` off; "
        "the files placed there are packaged by it now": "Maven 기본 리소스 복사(`src/main/resources`)를 끄던 실행을",
        "layout normalized: in the upload's `W/pom.xml` the compiler plugin's own `<source>`, `<target>` now hold the "
        "values of the removed `maven-compiler-plugin` execution `c` (phase compile), which was the only execution "
        "that compiled; the values they replaced applied to no compile step": "컴파일러 플러그인 설정(`<source>`, "
                                                                            "`<target>`)을 지운 실행 `c`",
        nz.fed_line({"label": "`maven-antrun-plugin` execution `p` (phase initialize)", "module": "E", "folder": "W/t",
                     "entries": [{"entry": f"META-INF/a{i}.xml", "source": f"DEV/a{i}.xml"} for i in range(40)]}):
            "`E` 모듈이 산출물로 묶는 폴더(`W/t`)에도 복사했습니다",
        nz.fed_line({"label": "`maven-antrun-plugin` execution `q` (phase initialize)", "module": "E", "folder": "W/t",
                     "entries": [{"entry": f"META-INF/b{i}.xml", "source": f"DEV/b{i}.xml"} for i in range(40)]})
        + "": "전체 목록은 「모듈 밖 폴더 정리」 절에 있습니다",
        nz.source_copies_line({"count": 9, "files": ["DEV/A.java"], "artifact": "w.war"}):
            "`.java` 파일 9개는 이제 산출물에 넣지 않습니다",
    }
    for en, want in lines.items():
        ko = tr_line("ko", en)
        assert want in ko and "layout normalized" not in ko, ko
    assert tr_line("ko", nz.source_copies_line({"count": 9, "files": ["DEV/A.java"], "artifact": "w.war"})).endswith(
        "(`DEV/A.java` 외 8개).")


def test_a_task_that_feeds_another_modules_folder_with_files_it_cannot_name_refuses(tmp_path):
    from sbmig.report.i18n import tr_line
    jar = WEB.replace('<copy todir="${EAR}/META-INF"><fileset dir="${DEV}/src/"><include name="ctx.xml"/></fileset></copy>',
                      '<jar destfile="${EAR}/lib/x.jar" basedir="${DEV}/src"/>')
    unres = WEB.replace('<copy todir="${EAR}/META-INF"><fileset dir="${DEV}/src/"><include name="ctx.xml"/></fileset></copy>',
                        '<copy todir="${NOT_SET}/META-INF"><fileset dir="${DEV}/src/"/></copy>')
    built = WEB.replace('<copy todir="${EAR}/META-INF"><fileset dir="${DEV}/src/"><include name="ctx.xml"/></fileset></copy>',
                        '<copy todir="${EAR}/lib"><fileset dir="${project.build.directory}/jars"/></copy>')
    for name, body, want in (
            ("J", jar, ("the removed `maven-antrun-plugin` execution `prep` (phase initialize) writes into "
                        "`APP/WEB/target/ear`, which the build of `APP/EAR` packages, with a task whose files sbmig "
                        "cannot name (jar `DEV/src` to `APP/WEB/target/ear/lib/x.jar`), so it is not removed")),
            ("U", unres, "has a task that writes to a path sbmig cannot resolve"),
            ("B", built, "with a task whose files sbmig cannot name (copy `APP/WEB/target/jars` to")):
        root = tmp_path / name
        _write(root, {**FILES, "APP/WEB/pom.xml": _pom("web", "war", body)})
        inputs = nz.other_module_inputs(root, "APP/WEB", ["APP/WEB", "APP/EAR"])
        try:
            nz.edit_pom(root, "APP/WEB", other_inputs=inputs, files=TRACKED)
        except nz.Refused as e:
            assert want in str(e), str(e)
            ko = tr_line("ko", nz.refused_line("APP/WEB", str(e)))
            assert "그래서 이 실행을 지우지 않았습니다" in ko and "the removed" not in ko, ko
        else:
            raise AssertionError(f"{name}: not refused")
    # with no other module reading in this module, the same tasks are judged as before (nothing refuses)
    root = tmp_path / "N"
    _write(root, {**FILES, "APP/WEB/pom.xml": _pom("web", "war", jar), "APP/EAR/pom.xml": _pom("ear", "ear", "")})
    assert nz.edit_pom(root, "APP/WEB", other_inputs=nz.other_module_inputs(root, "APP/WEB", ["APP/WEB", "APP/EAR"]),
                       files=TRACKED).fed == []


def test_files_the_framework_upgrade_replaced_are_told_apart_from_files_not_found():
    from types import SimpleNamespace

    from sbmig.report.i18n import tr_line
    rec = SimpleNamespace(module="APP/WEB", artifact="w.war", tops=["DEV"], copied=[],
                          moved=[{"source": f"DEV/f{i}", "source_root": "DEV"} for i in range(4)],
                          proof={"page": {"asis": 4, "found": 4}})
    line = nz.summary_line(rec, ({"app-front/x": 2}, 0), replaced_n=2)
    assert line.endswith("; in the result 2 of them are in 1 folder(s), listed in the section \"Layout "
                         "normalisation\"; 2 of them were replaced by the framework upgrade (listed under \"Removed "
                         "files\" in the section \"Framework upgraded\")")
    ko = tr_line("ko", line)
    assert "그중 2개는 프레임워크 업그레이드가 대신할 Spring Boot 설정을 쓰고 지웠습니다" in ko and "Framework" not in ko
    assert "replaced by the framework upgrade" not in nz.summary_line(rec, ({"x": 4}, 0))


def test_a_compiler_level_given_by_a_property_is_written_with_its_resolved_value(tmp_path):
    # review D1: the recipe turns <source>${P}</source> into <release>${P}</release> and leaves P at 1.8; the plugin
    # level gets the resolved value instead (override and plain carry), an unresolved reference stays as written
    body = """  <properties><D>${basedir}/../DEV</D><JV>1.8</JV></properties>
  <build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration><source>1.7</source>
    </configuration><executions>
      <execution><id>default-compile</id><phase>none</phase></execution>
      <execution><id>dev</id><phase>compile</phase><goals><goal>compile</goal></goals><configuration>
        <compileSourceRoots><compileSourceRoot>${D}/src</compileSourceRoot></compileSourceRoots>
        <source>${JV}</source><target>${JV}</target><release>${NOPE}</release><encoding>${JV}</encoding>
      </configuration></execution>
    </executions></plugin></plugins></build>
"""
    _write(tmp_path, {"M/pom.xml": _pom("m", "war", body)})
    edit = nz.edit_pom(tmp_path, "M")
    text = edit.data.decode()
    assert "<source>1.8</source>" in text and "<target>1.8</target>" in text
    assert "<release>${NOPE}</release>" in text and "<encoding>${JV}</encoding>" in text     # not a level / unresolved
    rm = edit.removals[0]
    assert rm.overridden == ["source"] and rm.values == {"source": "1.8", "target": "1.8"}
    lines = nz.removal_lines("M/pom.xml", [rm.as_dict()])
    assert "its settings `<target>` (`1.8`), `<release>`, `<encoding>` now stand in" in lines[0]
    assert "the compiler plugin's own `<source>` (`1.8`) now hold the values" in lines[1]
    from sbmig.report.i18n import tr_line
    assert "`<source>` (`1.8`)" in tr_line("ko", lines[1]) and "layout" not in tr_line("ko", lines[1])


def test_another_modules_folder_outside_the_normalised_module_counts(tmp_path):
    # review D3: the exploded folders lie in APP/target, which the EAR reads
    web = WEB.replace("<WORK>${project.build.directory}/exploded</WORK>", "<WORK>${basedir}/../target/exploded</WORK>")
    web = web.replace("<EAR>${project.build.directory}/ear</EAR>", "<EAR>${basedir}/../target/ear</EAR>")
    ear = EAR.replace("${basedir}/../WEB/target/ear", "${basedir}/../target/ear")
    _write(tmp_path, {**FILES, "APP/WEB/pom.xml": _pom("web", "war", web), "APP/EAR/pom.xml": _pom("ear", "ear", ear),
                      "APP/pom.xml": _pom("all", "pom", "  <build><directory>${basedir}/target</directory></build>\n")})
    inputs = nz.other_module_inputs(tmp_path, "APP/WEB", ["APP/WEB", "APP/EAR", "APP"])
    assert inputs == [("APP", "APP/target"), ("APP/EAR", "APP/target/ear")] or ("APP/EAR", "APP/target/ear") in inputs
    edit = nz.edit_pom(tmp_path, "APP/WEB", other_inputs=inputs, files=TRACKED)
    assert {x["entry"] for x in edit.fed} == {"META-INF/ctx.xml", "META-INF/jboss-deployment-structure.xml"}
    assert {x["module"] for x in edit.fed} == {"APP/EAR"}
    # a folder that holds the normalised module is never an input
    assert all(not nz._inside("APP/WEB", f) for _m, f in inputs)


def test_the_conflict_refusal_names_the_execution_that_stays(tmp_path):
    from sbmig.report.i18n import tr_line
    body = """  <properties><D>${basedir}/../DEV</D></properties>
  <build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration><source>1.7</source>
    </configuration><executions>
      <execution><id>default-compile</id><phase>none</phase></execution>
      <execution><id>extra</id><phase>compile</phase><goals><goal>compile</goal></goals></execution>
      <execution><id>dev</id><phase>compile</phase><goals><goal>compile</goal></goals><configuration>
        <compileSourceRoots><compileSourceRoot>${D}/src</compileSourceRoot></compileSourceRoots>
        <source>1.8</source></configuration></execution>
    </executions></plugin></plugins></build>
"""
    _write(tmp_path, {"M/pom.xml": _pom("m", "war", body)})
    try:
        nz.edit_pom(tmp_path, "M")
    except nz.Refused as e:
        why = str(e)
    else:
        raise AssertionError("not refused")
    assert why == ("the removed execution `dev` sets the compiler setting `<source>` to `1.8`, the compiler plugin's own "
                   "configuration sets `1.7`, and the compiler execution(s) `extra` stay and compile with that value")
    ko = tr_line("ko", nz.refused_line("M", why))
    assert "남는 컴파일 실행(`extra`)이 플러그인 설정의 값으로 컴파일하므로" in ko and "stay" not in ko


def test_an_entry_the_first_listing_could_not_read_is_named_as_unread_not_as_lacking():
    from sbmig.report.i18n import tr_line
    first = {"entries": [{"kind": "page", "path": "huge.html", "module": "W", "sha256": "", "source": "",
                          "unread": "the ratio cap"},
                         {"kind": "page", "path": "a.html", "module": "W", "sha256": "s", "source": "DEV/a.html"}]}
    ok, _c, diffs = nz.proof_compare(first, {"entries": []})
    why = nz.proof_why(diffs)
    assert not ok and why.startswith("the original artifacts held 1 entry(ies) sbmig could not read within its size "
                                     "limits (`huge.html`), so it could not tell which upload file each came from and "
                                     "did not move them; the rebuilt artifacts lack 1 entry(ies) the original held "
                                     "(`a.html`)")
    ko = tr_line("ko", nz.undone_line("W", why))
    assert "크기 상한 때문에 읽지 못해서" in ko and "could not" not in ko


def test_a_jar_the_copy_carried_is_planned_and_proved_as_a_page():
    first = {"entries": [], "lib_files": [{"kind": "lib", "path": "WEB-INF/lib/v.jar", "artifact": "w.war",
                                          "module": "W", "sha256": "j", "size": 3, "source": "DEV/web/WEB-INF/lib/v.jar"}]}
    p = nz.proof_listing(first)
    assert [(e["kind"], e["path"], e["source"]) for e in p["entries"]] == [("page", "WEB-INF/lib/v.jar",
                                                                            "DEV/web/WEB-INF/lib/v.jar")]
    second = {"entries": [], "lib_files": [dict(first["lib_files"][0], source="W/src/main/webapp/WEB-INF/lib/v.jar")]}
    assert nz.proof_compare(nz.proof_listing(first), nz.proof_listing(second))[0]
    second["lib_files"][0]["sha256"] = "other"
    ok, _c, diffs = nz.proof_compare(nz.proof_listing(first), nz.proof_listing(second))
    assert not ok and diffs[0]["what"] == "changed"
    ok, _c, diffs = nz.proof_compare(nz.proof_listing(first), {"entries": []})
    assert not ok and diffs[0]["what"] == "lost"


def test_many_includes_over_many_files_stay_fast(tmp_path):
    # review R1: 5,000 includes x 20,000 tracked files took more than 900 s; the patterns are compiled once
    import time
    incs = "".join(f'<include name="d{i % 200}/f{i % 100}.txt"/>' for i in range(5000))
    web = WEB.replace('<copy todir="${EAR}/META-INF"><fileset dir="${DEV}/src/"><include name="ctx.xml"/></fileset></copy>',
                      f'<copy todir="${{EAR}}/many"><fileset dir="${{DEV}}/many">{incs}</fileset></copy>')
    files = {f"DEV/many/d{i}/f{k}.txt": "x" for i in range(200) for k in range(100)}
    _write(tmp_path, {**FILES, "APP/WEB/pom.xml": _pom("web", "war", web)})
    t0 = time.monotonic()
    edit = nz.edit_pom(tmp_path, "APP/WEB", other_inputs=[("APP/EAR", "APP/WEB/target/ear")],
                       files=sorted(list(FILES) + list(files)))
    took = time.monotonic() - t0
    # 5,000 patterns name 200 distinct files (i % 200, i % 100); every one is found, in well under the old minutes
    assert len({x["entry"] for x in edit.fed if x["entry"].startswith("many/")}) == 200 and took < 30, took
