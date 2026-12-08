"""The page shows no framework notice for a run refused for its framework version (docs/INTERFACES.md "v2.1z-dn"): the
report answer is None, and while the run is going the journal holds no `framework_project` event to read."""
from __future__ import annotations

from sbmig.web.runs import _framework_from_report

FW = {"patterns": ["example-fw-core"], "scope": "jdk-jakarta", "name": "Example",
      "evidence": [{"source": "direct", "artifact": "com.example.fw:example-fw-core", "version": "1.0.0",
                    "where": "pom.xml"}]}


def test_a_refused_report_has_no_framework_notice():
    assert _framework_from_report({"flags": ["aborted", "framework-version-unsupported"],
                                   "profile": {"framework": FW}}) is None
    assert _framework_from_report({"flags": ["framework-project"], "profile": {"framework": FW}}) is not None
    assert _framework_from_report({"flags": 3, "profile": {"framework": FW}}) is not None


def test_the_page_reads_the_jar_refusal_in_korean():
    from sbmig.web.runs import _abort_reason_ko
    reason = ("the project holds a jar of the Example framework 1.0.0 that no pom declares (web/WEB-INF/lib/example-fw-"
              "core-1.0.0.jar); Example framework projects are supported from version 2 — replace the jar with version 2 or "
              "later, or remove it when it is a leftover, and submit again (framework.min_supported_version)")
    assert _abort_reason_ko(reason) == ("이 프로젝트에 pom이 선언하지 않은 Example 프레임워크 jar(버전 1.0.0)가 있습니다: "
                                        "`web/WEB-INF/lib/example-fw-core-1.0.0.jar`. 2 버전부터 지원합니다. 이 jar를 2 "
                                        "버전 이상으로 바꾸거나, 쓰지 않는 jar라면 지운 뒤 다시 신청해 주세요.")
