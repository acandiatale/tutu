"""v2.1z-aj: every abort reason a person can hit at intake or at the start of the remediation flow has Korean
(`tr_line("ko", …)`) — the web status shows it. The bare reason (journal `abort`) and the stored follow-up form
`run aborted: <reason>` both translate; the Ant notice (already Korean, from the config) passes through unchanged."""
from __future__ import annotations

import re

import pytest

from sbmig.analyze.build_tool import GRADLE_REASON, NONE_REASON
from sbmig.core.workspace import STOP_REQUEST_REASON
from sbmig.report.i18n import tr_line

DETACHED = re.compile(r"[A-Za-z0-9`)\]] (은|는|이|가|을|를|과|와|로|으로|의|에|에서|도|만|이라|라)(?=[\s,.)]|$)")

# (reason as Orchestrator._abort receives it, the Korean it must become)
CASES = [
    ("vulnerability remediation not started (not ready): IVAS_BASE_URL is not set; JDK 21 not found",
     "취약점 조치를 시작하지 못했습니다. 실행 환경이 갖춰지지 않았습니다: IVAS_BASE_URL is not set; JDK 21 not found"),
    (GRADLE_REASON,
     "Gradle 빌드 파일(build.gradle / settings.gradle)만 있고 pom.xml은 없습니다. Maven 프로젝트만 받습니다. Maven으로 변환한 뒤 "
     "다시 신청해 주세요."),
    (NONE_REASON, "pom.xml이 없어 지원하는 빌드 도구를 찾지 못했습니다. Maven 프로젝트만 받습니다."),
    ("'mvn' is not runnable (install Maven or set build.mvn)",
     "Maven(mvn)을 실행할 수 없습니다. Maven을 설치하거나 build.mvn을 설정해 주세요."),
    ("'mvn' cannot start: The JAVA_HOME environment variable is not defined correctly — set build.java_home (or JAVA_HOME) "
     "to a JDK 21 home",
     "Maven(mvn)이 시작되지 않습니다(The JAVA_HOME environment variable is not defined correctly). build.java_home(또는 "
     "JAVA_HOME)을 JDK 21 경로로 설정해 주세요."),
    ("Maven runs on Java 17.0.9 (runtime /opt/jdk-17), not Java 21: set build.java_home (or JAVA_HOME) to a JDK 21 home "
     "and rerun",
     "Maven이 Java 17.0.9에서 실행됩니다(runtime /opt/jdk-17). Java 21 버전이 필요합니다. build.java_home(또는 JAVA_HOME)을 "
     "JDK 21 경로로 설정한 뒤 다시 실행해 주세요."),
    ("Maven settings file not found: /data/.m2/settings.xml (build.settings_file) — put the settings.xml there and rerun",
     "Maven settings.xml을 찾지 못했습니다(/data/.m2/settings.xml). 이 경로에 settings.xml을 넣은 뒤 다시 실행해 주세요."),
    ("Maven settings file is empty: /data/.m2/settings.xml (build.settings_file) — copy the settings.xml there and rerun",
     "Maven settings.xml이 비어 있습니다(/data/.m2/settings.xml). 이 경로에 settings.xml 내용을 넣은 뒤 다시 실행해 주세요."),
    ("build.setup_command failed (rc=1): connection refused",
     "실행 준비 명령(build.setup_command)이 실패했습니다(rc=1). connection refused"),
    (STOP_REQUEST_REASON, "사용자 요청으로 멈췄습니다. 최종 빌드(mvn clean package)는 실행하지 않았습니다."),
    ("ZIP refused: it unpacks to 5,120 MiB, over the limit of 4,096 MiB (intake.max_unpacked_mb) — nothing was unpacked",
     "올린 ZIP을 풀면 5,120 MiB가 되어 한도(4,096 MiB)를 넘습니다. 접수하지 않았습니다."),
    ("ZIP refused: the entry app/big.bin is compressed 1026:1, over the limit of 200:1 (intake.max_compression_ratio) — "
     "nothing was unpacked",
     "올린 ZIP 안의 파일 하나가 1026배로 압축되어 있어 한도(200배)를 넘습니다(app/big.bin). 접수하지 않았습니다."),
    ("ZIP refused while unpacking: more than 4,096 MiB written (intake.max_unpacked_mb) — the ZIP's directory understates "
     "its sizes",
     "올린 ZIP을 푸는 중에 전체 크기가 한도(4,096 MiB)를 넘어 멈췄습니다. ZIP에 적힌 크기가 실제와 다릅니다."),
    ("stopped by user (stop.request) — the fix loop was left early; the last build shows the tree as it was left",
     "사용자 요청으로 멈췄습니다. 오류 수정을 중간에 그만두었고, 마지막 빌드 결과가 지금 프로젝트의 상태입니다."),
    ("stopped by user (web UI) — the final `mvn clean package` did not run",
     "화면에서 멈춤을 요청해 멈췄습니다. 최종 빌드(mvn clean package)는 실행하지 않았습니다."),
    ("internal error: KeyError: 'x'", "내부 오류로 멈췄습니다: KeyError: 'x'"),
    ("missing component: sbmig.analyze is not installed", "필요한 구성 요소가 없어 멈췄습니다: sbmig.analyze is not installed"),
    ("pom.xml is an EAR (portal-ear, packaging ear) that packages modules which are not in this directory: portal-web "
     "(war). An EAR holds no code of its own — run sbmig on the directory that contains every module (e.g. the folder "
     "above APP/); with sibling poms and no root pom, sbmig generates the aggregator pom itself "
     "(layout.generate_aggregator)",
     "루트 pom.xml이 EAR(portal-ear)이고, EAR이 묶는 모듈(portal-web (war))이 이 폴더에 없습니다. EAR에는 코드가 없으니 모든 "
     "모듈이 들어 있는 상위 폴더로 다시 신청해 주세요."),
    ("Ant build.xml detected and no pom.xml: the pom synthesis (sbmig.analyze.ant) is not available in this installation "
     "(ModuleNotFoundError: x) — convert the build to Maven first",
     "Ant 프로젝트의 pom.xml을 만드는 기능을 이 설치본에서 쓸 수 없습니다(ModuleNotFoundError: x). Maven으로 변환한 뒤 신청해 주세요."),
    ("pom.xml could not be synthesized from build.xml: no source root (Ant project rejected: convert the build to Maven "
     "first)",
     "build.xml에서 pom.xml을 만들지 못했습니다(no source root). Maven으로 변환한 뒤 신청해 주세요."),
    # a framework project keeps its parent pom (scope jdk-jakarta): Orchestrator._reduced_parent_abort
    ("Maven cannot resolve the parent pom com.example.fw:example-fw-parent:1.2.0; a framework project keeps its own parent "
     "pom, so the repository must serve it (settings: default). Make the repository serve it and rerun",
     "부모 pom을 저장소에서 받지 못했습니다(com.example.fw:example-fw-parent:1.2.0). 프레임워크 프로젝트는 부모 pom을 바꾸지 "
     "않으므로 저장소에서 받을 수 있어야 합니다."),
    # a framework project below the supported framework version (sbmig.analyze.framework_floor.abort_reason); the
    # Korean names neither the setting nor where the version was read
    ("the project uses the Example framework 1.0.0 (direct: web/pom.xml); Example framework projects are supported from "
     "version 2 — raise the framework to 2 or later and submit again (framework.min_supported_version)",
     "이 프로젝트가 쓰는 Example 프레임워크 버전(1.0.0)은 지원하지 않습니다. 2 버전부터 지원합니다. 프레임워크를 2 버전 "
     "이상으로 올린 뒤 다시 신청해 주세요."),
    ("the project uses the in-house framework 3.9.9-RELEASE (parent of APP/WEB/pom.xml); in-house framework projects are "
     "supported from version 4.2 — raise the framework to 4.2 or later and submit again "
     "(framework.min_supported_version)",
     "이 프로젝트가 쓰는 사내 프레임워크 버전(3.9.9-RELEASE)은 지원하지 않습니다. 4.2 버전부터 지원합니다. 프레임워크를 "
     "4.2 버전 이상으로 올린 뒤 다시 신청해 주세요."),
    # the same artifact under another group id, or a declaration the upgrade would raise: the artifact is named
    ("the project uses com.example.team:example-fw-core 1.0 (direct: web/pom.xml), an artifact of the Example framework; "
     "Example framework projects are supported from version 4 — raise the framework to 4 or later and submit again "
     "(framework.min_supported_version)",
     "이 프로젝트가 쓰는 Example 프레임워크 버전은 지원하지 않습니다(`com.example.team:example-fw-core` 1.0, 직접 선언: "
     "web/pom.xml). 4 버전부터 지원합니다. 프레임워크를 4 버전 이상으로 올린 뒤 다시 신청해 주세요."),
    # a refusal that rests on a jar of the tree no pom declares: the jar is named, not the setting
    ("the project holds a jar of the Example framework 1.0.0 that no pom declares (web/src/main/webapp/WEB-INF/"
     "lib/example-fw-core-1.0.0.jar); Example framework projects are supported from version 2 — replace the jar with "
     "version 2 or later, or remove it when it is a leftover, and submit again (framework.min_supported_version)",
     "이 프로젝트에 pom이 선언하지 않은 Example 프레임워크 jar(버전 1.0.0)가 있습니다: "
     "`web/src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar`. 2 버전부터 지원합니다. 이 jar를 2 버전 이상으로 "
     "바꾸거나, 쓰지 않는 jar라면 지운 뒤 다시 신청해 주세요."),
    # files outside a module could not be moved into it (sbmig.restructure.normalize.stop_reason)
    ("`APP/WEB` builds its artifact from folders outside the module, and those files could not be moved into it: the "
     "rebuilt artifacts lack 1 entry(ies) the original held (`a.jar`)",
     "`APP/WEB` 모듈은 모듈 밖 폴더의 파일로 산출물을 만드는데, 그 파일을 모듈 안으로 옮기지 못해 이관을 진행하지 "
     "않았습니다: 다시 만든 산출물에 원래 있던 항목 1개가 없습니다(`a.jar`)."),
]
ANT_NOTICE = "Maven 변환 후 신청 부탁드립니다."


@pytest.mark.parametrize("reason,korean", CASES, ids=[c[0][:40] for c in CASES])
def test_abort_reason_has_korean_in_both_forms(reason, korean):
    assert tr_line("ko", reason) == korean
    assert tr_line("ko", f"run aborted: {reason}") == f"실행 중단: {korean}"
    assert tr_line("en", reason) == reason and tr_line("en", f"run aborted: {reason}") == f"run aborted: {reason}"
    assert not DETACHED.search(korean.replace("(war)", "")), korean


def test_the_ant_notice_passes_through():
    assert tr_line("ko", ANT_NOTICE) == ANT_NOTICE
    assert tr_line("ko", f"run aborted: {ANT_NOTICE}") == f"실행 중단: {ANT_NOTICE}"


def test_the_orchestrator_texts_are_the_ones_in_the_table(cfg, tmp_path):
    """The f-string reasons above are built the way the orchestrator builds them (guards against wording drift)."""
    import inspect

    from sbmig.loop import orchestrator
    src = inspect.getsource(orchestrator)
    for piece in ("is not runnable (install Maven or set build.mvn)", "cannot start: ", "— set ",
                  "build.setup_command failed (rc=", "vulnerability remediation not started (not ready): ",
                  "internal error: ", "missing component: ", "and rerun", "Maven settings file not found: ",
                  "(build.settings_file) — put the ",
                  "Maven settings file is empty: ", "(build.settings_file) — copy the "):
        assert piece in src, piece


def test_the_struts1_sentence_passes_through(cfg):
    """The Struts 1 refusal is the company's own sentence (`intake.struts1_message`, already Korean): the page shows it
    as it is, the bare reason and the stored follow-up alike."""
    from sbmig.analyze.struts1 import DEFAULT_MESSAGE, abort_reason

    message = cfg.intake.struts1_message
    assert message == DEFAULT_MESSAGE and abort_reason(message) == message and abort_reason("  ") == DEFAULT_MESSAGE
    assert tr_line("ko", message) == message
    assert tr_line("ko", f"run aborted: {message}") == f"실행 중단: {message}"


def test_the_framework_floor_sentence_is_built_by_the_module():
    """The table's framework-floor reasons are the module's own wording (guards against drift)."""
    from sbmig.analyze import framework_floor as ff
    res = ff.judge([ff.FloorItem("com.example.fw:example-fw-core", "1.0.0", "direct", "web/pom.xml")], "2", "analysis")
    assert ff.abort_reason(res, "Example") in [c[0] for c in CASES]
    res = ff.judge([ff.FloorItem("com.example.fw:example-fw-core", "3.9.9-RELEASE", "parent", "APP/WEB/pom.xml")],
                   "4.2", "analysis")
    assert ff.abort_reason(res, "") in [c[0] for c in CASES]
    for source in (ff.OTHER_GROUP, ff.UPGRADE_FAMILY):
        res = ff.judge([ff.FloorItem("com.example.team:example-fw-core", "1.0", source, "web/pom.xml")], "4", "analysis")
        assert ff.abort_reason(res, "Example") in [c[0] for c in CASES]
    jar = ff.FloorItem("com.example.fw:example-fw-core", "1.0.0", "bundled",
                       "web/src/main/webapp/WEB-INF/lib/example-fw-core-1.0.0.jar")
    assert ff.abort_reason(ff.judge([jar], "2", "analysis"), "Example") in [c[0] for c in CASES]
