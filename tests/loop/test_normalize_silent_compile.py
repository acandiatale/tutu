"""A run whose as-is build printed Maven's `Compiling N source files` line, no error, and left no class file: the
listing carries the fact as its compile error and the sources move by the compiler's folder; the refusals stay where
Maven never said it compiled the module, and where sbmig cannot read how the pom compiles the artifact's sources."""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

from .fakes import journal_events
from .test_normalize_layout import Packager, _layout, _run, _ws, _zip

FACT = "module `APP/WEB`: Maven compiled 1 Java source(s) and left no class file"
CHILD = "<compileSourceRoots><compileSourceRoot>${DIR_SRC}</compileSourceRoot></compileSourceRoots>"


class Silent(Packager):
    """Packages the WAR without classes; the legacy build's log is `log(tree)`, its class folder is empty."""

    def __init__(self, logged: str = "APP/WEB/target/dev-classes", aid: str = "bill-web", java: bool = True):
        super().__init__()
        self.logged, self.aid, self.java = logged, aid, java

    def __call__(self, tree: Path, timeout_s: float, defines: list[str]):
        out = super().__call__(tree, timeout_s, defines)
        if self.calls[-1] != "legacy":
            return out
        shutil.rmtree(tree / "APP/WEB/target/dev-classes")
        war = tree / "APP/WEB/target/bill.war"
        with zipfile.ZipFile(war) as z:
            entries = {n: z.read(n) for n in z.namelist() if not n.startswith("WEB-INF/lib/")}
        if self.java:                                            # the antrun copy of all of DEV/src
            src = "com/example/bill/Codes.java"
            entries[f"WEB-INF/classes/{src}"] = (tree / "DEV/src" / src).read_bytes()
        war.write_bytes(_zip(entries))
        log = (f"[INFO] --- compiler:3.8.1:compile (compile-dev) @ {self.aid} ---\n"
               f"[INFO] Compiling 1 source file to {tree}/{self.logged}\n") if self.logged else ""
        return True, "", log + "[INFO] BUILD SUCCESS\n"


def _listing(ws) -> dict:
    return json.loads((Path(ws.run_dir) / "logs/asis-artifacts.json").read_text(encoding="utf-8"))


def test_a_silent_compile_failure_takes_the_uncompiled_way(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, Silent())
    rec = report.layout_normalization
    assert rec is not None and rec.state == "normalized", rec
    assert (ws.root / "APP/WEB/src/main/java/com/example/bill/Codes.java").is_file()
    assert not (ws.root / "APP/WEB/src/main/resources/com").exists()
    ev = next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert (ev["uncompiled"], ev["compile_error"]) == (1, FACT)
    first = json.loads((Path(ws.run_dir) / "normalize/asis-artifacts-first.json").read_text(encoding="utf-8"))
    assert first["compile_error"] == FACT and first["compile_nothing"] == [["APP/WEB", 1]]
    line = next(x for x in report.manual_followups if "did not compile here" in x)
    assert line.startswith(f"layout normalized: the project as uploaded did not compile here ({FACT}), so its 1 source")
    assert "first error" not in line


def test_the_text_form_of_the_source_folder_goes_the_same_way(cfg, tmp_path):
    files = _layout()
    assert CHILD in files["APP/WEB/pom.xml"]
    files["APP/WEB/pom.xml"] = files["APP/WEB/pom.xml"].replace(CHILD, "<compileSourceRoots>${DIR_SRC}"
                                                                       "</compileSourceRoots>")
    ws = _ws(tmp_path, files)
    _orch, report, _calls = _run(cfg, ws, Silent())
    assert report.layout_normalization.state == "normalized", report.layout_normalization
    assert (ws.root / "APP/WEB/src/main/java/com/example/bill/Codes.java").is_file()


def test_the_setting_off_refuses_with_the_fact(cfg, tmp_path):
    cfg.normalize.uncompiled = False
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, Silent())
    assert report.layout_normalization.why == (
        "the original build did not compile 1 source file(s) on this JDK: `DEV/src/com/example/bill/Codes.java`; "
        f"{FACT}; sbmig cannot tell what the artifact holds, so make these sources compile on this JDK, then run again")


def test_without_a_compile_line_for_the_module_the_refusal_stays(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, Silent(logged=""))
    assert _listing(ws)["compile_error"] == "" and "compile_nothing" not in _listing(ws)
    assert report.layout_normalization.why.startswith("the original build produced no class from `DEV/src` (1 source")
    # Maven said so of another module only
    files = _layout()
    files["APP/pom.xml"] = files["APP/pom.xml"].replace("<module>WEB</module>", "<module>WEB</module><module>LIB</module>")
    files["APP/LIB/pom.xml"] = files["APP/pom.xml"].split("  <modules>")[0].replace("bill-all", "bill-lib").replace(
        "<packaging>pom", "<packaging>jar") + "</project>\n"
    ws = _ws(tmp_path / "two", files)
    _orch, report, _calls = _run(cfg, ws, Silent(logged="APP/LIB/target/classes", aid="bill-lib"))
    assert _listing(ws)["compile_nothing"] == [["APP/LIB", 1]]
    assert report.layout_normalization.why.startswith("the original build produced no class from `DEV/src` (1 source")


def test_sources_compiled_in_a_way_sbmig_does_not_read_refuse_the_step(cfg, tmp_path):
    # the pom's compile execution names its folder where sbmig does not look: a plugin-level setting
    files = _layout()
    pom = files["APP/WEB/pom.xml"].replace(CHILD, "")
    files["APP/WEB/pom.xml"] = pom.replace("<version>3.8.1</version>", "<version>3.8.1</version><configuration>"
                                           + CHILD + "</configuration>", 1)
    ws = _ws(tmp_path, files)
    _orch, report, _calls = _run(cfg, ws, Silent())
    rec = report.layout_normalization
    assert rec.state == "refused", rec
    assert rec.why == ("the original build did not compile here, and its artifact holds 1 `.java` file(s) from "
                       "`DEV/src` without their classes; sbmig does not read how `APP/WEB/pom.xml` compiles them, so "
                       "it cannot tell sources from plain files; the module is left as it is")
    assert (ws.root / "DEV/src/com/example/bill/Codes.java").is_file()
    assert "normalize:" not in ws._git("log", "--format=%s").stdout
