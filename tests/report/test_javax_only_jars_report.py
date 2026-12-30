"""The hand-over lines of jars that do not support Jakarta, English and Korean, and where they stand (v2.1z-gl)."""
from __future__ import annotations

import json

import pytest

from sbmig.core.models import (BlockedItem, BuildError, BuildResult, ErrorKind, JavaxOnlyJar, Phase, RunReport)
from sbmig.report.guide_ko import check_items
from sbmig.report.handover import build_handover, javax_jar_lines
from sbmig.report.i18n import tr_line
from sbmig.report.markdown import render_markdown

from .test_handover import EFFECTIVE, as_is_profile, final_tree, make_report

LIB = "lib/example-lib.jar"
A = "src/main/java/com/example/A2.java"


def jar(path=LIB, strength="build_error", **kw) -> JavaxOnlyJar:
    base = dict(path=path, packages=["javax.servlet"], strength=strength)
    if strength == "build_error":
        base.update(places=[f"{A}:4"], all_errors=True)
    base.update(kw)
    return JavaxOnlyJar(**base)


def build(ok: bool) -> BuildResult:
    return BuildResult(ok=ok, goal="clean package", command=["mvn"], exit_code=0 if ok else 1, duration_s=1.0, log_path="")


def failed(*jars: JavaxOnlyJar, **kw) -> RunReport:
    e = BuildError(kind=ErrorKind.COMPILE, message="cannot access javax.servlet.http.HttpServlet", raw="x", file=A, line=4)
    base = dict(success=False, build_passed=False, final_build=build(False), unresolved=[e], javax_only_jars=list(jars),
                advisories=[])
    base.update(kw)
    return make_report(**base)


def passed(*jars: JavaxOnlyJar) -> RunReport:
    return make_report(success=True, build_passed=True, final_build=build(True), javax_only_jars=list(jars), advisories=[])


def all_lines() -> list[str]:
    """Every form of the lines (`handover_lines` of test_report_i18n takes them)."""
    many = [f"{A}:{i}" for i in range(1, 7)]
    reports = [failed(jar()), failed(jar(all_errors=False, places=many)), failed(jar(candidate=True)), passed(jar()),
               failed(jar(places=[], packages=["javax.mail", "javax.servlet"])), failed(jar(strength="loaded")),
               passed(jar(strength="loaded"))]
    return [x for r in reports for g in javax_jar_lines(r) for x in g]


def test_a_run_without_a_final_build_does_not_call_it_failed():
    (line,), _ = javax_jar_lines(failed(jar(), final_build=None))
    assert "errors left in this run come from it" in line and "final build" not in line


def with_handover(r: RunReport, tmp_path, cfg) -> RunReport:
    r.handover = build_handover(as_is_profile(), final_tree(tmp_path), r, effective=EFFECTIVE, cfg=cfg)
    return r


HEAD = "`lib/example-lib.jar` 파일은 Jakarta를 지원하지 않습니다. 이 jar의 클래스가 예전 `javax.servlet` API로 컴파일되어 있어"
TAIL = "jar를 제공한 곳에 Jakarta 지원 버전을 요청해 교체해 주세요."


def test_korean_sentences():
    ko = [tr_line("ko", x) for x in all_lines()]
    assert ko[0] == f"{HEAD} 최종 빌드가 실패했습니다(`A2.java` 4번째 줄). {TAIL}"
    assert ko[1] == (f"{HEAD}, 최종 빌드에 이 jar 때문에 생긴 오류가 있습니다(`A2.java` 1번째 줄, `A2.java` 2번째 줄, "
                     f"`A2.java` 3번째 줄 외 3곳). {TAIL}")
    assert ko[2] == f"{HEAD}, 남은 오류의 원인일 수 있습니다(`A2.java` 4번째 줄). {TAIL}"
    assert ko[3] == f"{HEAD}, 이 jar 때문에 생긴 오류가 남아 있습니다(`A2.java` 4번째 줄). {TAIL}"
    assert "예전 `javax.mail`, `javax.servlet` API로" in ko[4] and "최종 빌드가 실패했습니다. " in ko[4]
    assert ko[5] == ("`lib/example-lib.jar` 파일은 예전 `javax.servlet` API를 사용합니다. 이번 빌드 오류와 연결된 것은 찾지 "
                     "못했지만, 이 API를 쓰는 기능은 Jakarta 환경에서 동작하지 않을 수 있습니다. Jakarta 지원 버전이 있는지 "
                     "확인해 주세요.")
    assert ko[6] == ko[5].replace("이번 빌드 오류와 연결된 것은 찾지 못했지만, ", "")


def test_the_cause_stands_right_after_the_remaining_errors(tmp_path, cfg):
    blocked = BlockedItem(id="b", phase=Phase.VERIFY, cluster_id="c", reason="external_javax_api")
    r = with_handover(failed(jar(), jar("lib/b.jar"), jar("lib/c.jar", "loaded"), blocked=[blocked]), tmp_path, cfg)
    items = check_items(r)
    at = [i for i, x in enumerate(items) if x.startswith("**Jakarta를 지원하지 않는 jar** — ")]
    assert at == [2, 3] and "lib/example-lib.jar" in items[2] and "lib/b.jar" in items[3]
    assert next(i for i, x in enumerate(items) if "lib/c.jar" in x) > 3
    en = r.handover.from_here
    i = next(i for i, x in enumerate(en) if "unresolved error(s)" in x)
    assert "lib/example-lib.jar" in en[i + 1] and "lib/b.jar" in en[i + 2] and "lib/c.jar" in en[i + 3]


def test_the_cause_survives_the_line_cap(tmp_path, cfg):
    small = cfg.model_copy(deep=True)
    small.advisories.max_from_here = 3
    r = with_handover(failed(jar(), manual_followups=[f"todo {i}" for i in range(9)]), tmp_path, small)
    assert len(r.handover.from_here) == 3 and any(LIB in x for x in r.handover.from_here)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("make", [failed, passed])
def test_only_the_lines_are_added(tmp_path, cfg, lang, make):
    def text(*jars):
        r = with_handover(make(*jars), tmp_path, cfg)
        return render_markdown(r, language=lang, cfg=cfg)

    base = text()
    assert text(JavaxOnlyJar(path=LIB, unread="not a readable archive")) == base      # nothing is said about it
    row = jar() if make is failed else jar(strength="loaded")
    got = text(row)
    assert LIB in got and "example-lib" not in base

    def plain(t: str) -> list[str]:
        import re
        return [re.sub(r"^\d+\. ", "", ln) for ln in t.splitlines()]
    left = plain(got)
    for ln in plain(base):
        left.remove(ln)
    assert len(left) == 1 and LIB in left[0]


def test_the_record_is_left_out_of_the_json_when_empty():
    assert "javax_only_jars" not in json.loads(passed().model_dump_json())
    r = RunReport.model_validate_json(failed(jar()).model_dump_json())
    assert r.javax_only_jars == [jar()]
