"""The console result line of `sbmig run` (`console_summary`) names an upgraded framework run the way the report's head
table does (`markdown.result_label`): UPGRADED AND CONVERTED when the conversion is done and the build does not pass.
Every other run keeps its line."""
from __future__ import annotations

import pytest

from sbmig.report.markdown import result_label

from .test_framework_upgrade_report import info, report
from .test_v21zck_conversion_complete import _console, converted


def test_an_upgraded_run_whose_build_fails_reads_upgraded_and_converted():
    r = report(built=False, fix_loop=False, attempts=False)
    line = _console(r)
    assert "UPGRADED AND CONVERTED (the build does not pass)" in line
    assert "NOT BUILDING" not in line and "NOT CONVERTED" not in line
    # the same name as the report's head table
    assert result_label(r).endswith("UPGRADED AND CONVERTED (the build does not pass)")


@pytest.mark.parametrize("fix_loop", [True, False])
def test_the_same_with_the_fix_loop_on(fix_loop):
    assert "UPGRADED AND CONVERTED" in _console(report(built=False, fix_loop=fix_loop, attempts=fix_loop))


def test_an_upgraded_run_that_builds_is_build_success():
    line = _console(report(built=True))
    assert "BUILD SUCCESS" in line and "CONVERTED" not in line


def test_a_skipped_upgrade_reads_as_a_plain_conversion():
    r = report(built=False, up=info(upgraded=False), fix_loop=False, attempts=False)
    line = _console(r)
    assert "CONVERTED (the build does not pass)" in line and "UPGRADED" not in line


def test_runs_that_are_not_upgraded_keep_their_line():
    assert " - CONVERTED (the build does not pass)   run " in _console(converted())
    assert " - BUILD SUCCESS   run " in _console(converted(built=True))


# ---------------------------------------------------------------- the writer settles the planned line once
def _planned(r):
    from sbmig.analyze.framework import framework_followup
    line = framework_followup(r.profile.framework)
    r.manual_followups = [line, *list(r.manual_followups or [])]
    return line


@pytest.mark.parametrize("applied", [True, False], ids=["applied", "not-applied"])
def test_report_json_and_console_get_the_settled_line(tmp_path, applied):
    import json
    from types import SimpleNamespace

    from sbmig.analyze.framework import is_planned_upgrade_line
    from sbmig.report.markdown import render_markdown
    from sbmig.report.writer import settle_report, write_report
    r = report(built=False, up=info(upgraded=applied), fix_loop=False, attempts=False)
    r.profile.framework.way = "upgrade"
    planned = _planned(r)
    write_report(r, SimpleNamespace(run_dir=tmp_path))
    stored = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["manual_followups"]
    assert planned not in stored and not any(is_planned_upgrade_line(x) for x in stored)
    assert stored == r.manual_followups                          # the object the CLI prints from is the same
    settled = list(r.manual_followups)
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert settle_report(r).manual_followups == settled          # idempotent
    assert render_markdown(r, "en") == md                       # the renderer's own settling is a no-op on it
    from .test_v21zck_conversion_complete import _console
    assert planned not in _console(r)


def test_a_run_not_in_the_upgrade_way_writes_the_same_bytes(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from sbmig.report import writer
    from sbmig.report.writer import write_report
    r1 = converted()
    r2 = r1.model_copy(deep=True)
    a, b = tmp_path / "a", tmp_path / "b"
    write_report(r1, SimpleNamespace(run_dir=a))
    monkeypatch.setattr(writer, "settle_report", lambda rep: rep)
    write_report(r2, SimpleNamespace(run_dir=b))
    for name in ("report.json", "report.md"):
        x = (a / name).read_text(encoding="utf-8").replace(str(a), "<dir>")
        y = (b / name).read_text(encoding="utf-8").replace(str(b), "<dir>")
        assert x == y, name


@pytest.mark.parametrize("applied", [True, False], ids=["applied", "not-applied"])
def test_report_json_console_and_report_md_carry_the_same_sentence(tmp_path, applied):
    import json
    from types import SimpleNamespace

    from sbmig.report.writer import write_report
    r = report(built=False, up=info(upgraded=applied), fix_loop=True, attempts=True)
    r.profile.framework.way = "upgrade"
    _planned(r)
    write_report(r, SimpleNamespace(run_dir=tmp_path))
    stored = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["manual_followups"]
    [line] = sorted({x for x in stored if "프레임워크 프로젝트입니다(" in x})
    assert "upgrade.fix_loop" not in line and "다른 항목" not in line
    assert line.endswith("빌드 오류는 자동으로 고치도록 했습니다.")
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert line in md
    from .test_v21zck_conversion_complete import _console
    _console(r)
    assert line in r.manual_followups


@pytest.mark.parametrize("removed, versions, words", [
    (["src/main/webapp/WEB-INF/web.xml"], ("1.0.0", "2.0.0"), ("버전으로 올리고 프로젝트를 Spring Boot 애플리케이션으로 바꿨습니다",)),
    ([], ("1.0.0", "2.0.0"), ("버전으로 올리고 pom과 설정을", "프로젝트 구조는 바꾸지 않았습니다")),
    ([], ("2.0.0", "2.0.0"), ("이미 그 버전이라 버전을 바꾸지 않았습니다", "프로젝트 구조는 바꾸지 않았습니다")),
    (["src/main/webapp/WEB-INF/web.xml"], ("2.0.0", "2.0.0"), ("이미 Spring Boot를 지원하는 버전이라",
                                                               "Spring Boot 애플리케이션으로 바꿨습니다")),
], ids=["application-raised", "versions-raised", "versions-kept", "application-kept"])
def test_the_settled_line_follows_kind_and_version(tmp_path, removed, versions, words):
    import json
    from types import SimpleNamespace

    from sbmig.report.writer import write_report
    # one module: the whole project became an application when its web.xml was removed
    r = report(built=False, up=info(upgraded=True, removed=removed, from_version=versions[0], to_version=versions[1],
                                    modules=[{"path": ".", "web": "true", "packaging": "war"}]),
               fix_loop=False, attempts=False)
    r.profile.framework.way = "upgrade"
    _planned(r)
    write_report(r, SimpleNamespace(run_dir=tmp_path))
    stored = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["manual_followups"]
    [line] = sorted({x for x in stored if "프레임워크 프로젝트입니다(" in x})
    for w in words:
        assert w in line, (w, line)
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert line in md
    from .test_v21zck_conversion_complete import _console
    _console(r)
    assert line in r.manual_followups


def test_a_reactor_with_one_application_module_out_of_three(tmp_path):
    import json
    from types import SimpleNamespace

    from sbmig.report.markdown import made_applications, settled_upgrade_report, whole_project_made
    from sbmig.report.writer import write_report
    up = info(upgraded=True, removed=["shop-web/src/main/webapp/WEB-INF/web.xml"],
              modules=[{"path": "shop-web", "web": "true", "packaging": "war"},
                       {"path": "shop-batch", "web": "false", "packaging": "jar"},
                       {"path": "shop-core", "web": "false", "packaging": "jar"}])
    assert made_applications(up) == ["shop-web"] and not whole_project_made(up)
    r = report(built=True, up=up, fix_loop=False, attempts=False)
    r.profile.framework.way = "upgrade"
    _planned(r)
    fresh = r.model_copy(deep=True)
    write_report(r, SimpleNamespace(run_dir=tmp_path))
    stored = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["manual_followups"]
    [line] = sorted({x for x in stored if "프레임워크 프로젝트입니다(" in x})
    assert "프로젝트의 웹 모듈을 Spring Boot 애플리케이션으로 바꿨습니다" in line and "shop-web" not in line
    assert line in (tmp_path / "report.md").read_text(encoding="utf-8")
    from .test_v21zck_conversion_complete import _console
    _console(r)
    assert line in r.manual_followups
    # rendering without the writer: the report's own settling gives the same line once it passes `whole`
    without = {x for x in settled_upgrade_report(fresh).manual_followups if "프레임워크 프로젝트입니다(" in x}
    assert without == {line} or without == {line.replace("프로젝트의 웹 모듈을", "프로젝트를")}
