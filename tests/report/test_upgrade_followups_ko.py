"""The Korean words of an upgraded run that do not come from the section's own tables: the reason codes the
`sbmig/fwupgrade` modules write into items (`*_REASONS`), the flag help, the framework block's sentences, the
engine's abort reasons and hand-over lines, and the web.xml follow-ups. Each is read the way a requester reads it:
합니다체 or a short noun phrase, no code vocabulary."""
from __future__ import annotations

import pytest

from sbmig.report.guide_ko import UPGRADE_REASONS_KO, _upgrade_item_ko
from sbmig.report.i18n import STRINGS, tr
from sbmig.report.markdown import FLAG_HELP, UPGRADE_REASONS_EN, upgrade_item, upgrade_item_parts

from .test_report_i18n import _wording_problems

KO = STRINGS["ko"]


def _reason_codes() -> set[str]:
    """Every reason code the upgrade modules export (the producers' own tuples)."""
    from sbmig.fwupgrade import contextxml, datasource, dispatcher, modules, pipeline, webplan, xmlns
    out: set[str] = set()
    for t in (webplan.WEB_REASONS, dispatcher.DISPATCHER_REASONS, dispatcher.DISPATCHER_CARRIED_REASONS,
              contextxml.UNREADABLE_REASONS, contextxml.CORE_KEPT_REASONS, contextxml.PLACEHOLDER_REASONS,
              datasource.DATASOURCE_KEPT_REASONS, datasource.DATASOURCE_OPTION_REASONS, modules.UNREADABLE_REASONS,
              xmlns.XMLNS_REASONS, pipeline.PIPELINE_REASONS):
        out |= set(t)
    return out


def test_every_reason_code_has_words_in_both_languages():
    codes = _reason_codes()
    assert {"password-literal", "welcome-file", "not-resolved", "order-set"} <= codes
    assert not sorted(codes - set(UPGRADE_REASONS_KO)), sorted(codes - set(UPGRADE_REASONS_KO))
    assert not sorted(codes - set(UPGRADE_REASONS_EN)), sorted(codes - set(UPGRADE_REASONS_EN))
    assert set(UPGRADE_REASONS_KO) == set(UPGRADE_REASONS_EN)


@pytest.mark.parametrize("code", sorted(UPGRADE_REASONS_KO))
def test_reason_words_read_as_korean(code):
    ko = UPGRADE_REASONS_KO[code]
    assert not _wording_problems(ko), (code, _wording_problems(ko))
    assert code not in ko or "(" + code + ")" in ko          # a schema word may follow in brackets


@pytest.mark.parametrize("what, parts", [
    ("password-literal: dataSource", [("password-literal", "dataSource")]),
    ("welcome-file", [("welcome-file", "")]),
    ("adminController, localeInterceptor; order-set: urlMapping; several-mappings",
     [("", "adminController, localeInterceptor"), ("order-set", "urlMapping"), ("several-mappings", "")]),
    ("mainDs: password-literal", [("?", "")]),            # a reason is read only before the first ": "
    ("example.properties", [("", "example.properties")]),
    ("query: 1, service: 2", [("?", "")]),                 # XMLNS counts are read by the item renderer
    ("doctype: 2", [("doctype", "2")]),
    ("never-seen-before: x", [("?", "")]),
])
def test_item_parts(what, parts):
    assert upgrade_item_parts(what) == parts


def test_item_lines_in_both_languages():
    it = {"code": "DATASOURCE_KEPT", "file": "src/main/resources/applicationContext.xml",
          "what": "password-literal: mainDs"}
    assert _upgrade_item_ko(it, "DATASOURCE_KEPT") == ("- `src/main/resources/applicationContext.xml`: 비밀번호가 값으로 "
                                                        "적혀 있음 — `mainDs`")
    assert upgrade_item(it) == "`src/main/resources/applicationContext.xml`: literal password — `mainDs`"
    it = {"code": "DISPATCHER_CARRIED", "file": "src/main/resources/admin-servlet.xml",
          "what": "adminController; order-set: urlMapping"}
    assert _upgrade_item_ko(it, "DISPATCHER_CARRIED") == ("- `src/main/resources/admin-servlet.xml`: 옮긴 Bean `adminController`; "
                                                           "순서(order)를 정해 준 주소 매핑 Bean — `urlMapping`")
    assert _upgrade_item_ko({"code": "UNREADABLE", "file": "a.xml", "what": ""}, "UNREADABLE") == "- `a.xml`"
    assert _upgrade_item_ko({"code": "UNREADABLE", "file": "", "what": "entry-limit"}, "UNREADABLE") == (
        "- 항목이 너무 많아 보지 않은 나머지 파일")
    # neither a known reason nor names this code allows: a neutral phrase, never the raw text
    assert _upgrade_item_ko({"code": "X", "file": "", "what": "+200000 more"}, "(other)") == ("- `X` 내용은 파일에서 확인해 "
                                                                                             "주세요")


UPGRADE_KEYS = [k for k in KO if "upgrade" in k.lower() and "remediation" not in k.lower()]


def test_the_upgrade_sentences_have_korean():
    assert len(UPGRADE_KEYS) >= 7
    assert FLAG_HELP["framework-upgraded"] in KO


@pytest.mark.parametrize("key", UPGRADE_KEYS)
def test_upgrade_sentences_are_polite_and_never_say_kept_or_failed(key):
    ko = KO[key]
    assert not _wording_problems(ko), (key, _wording_problems(ko))
    # the chosen-but-not-applied line keeps the framework version on purpose
    kept_ok = "framework version stay as they are" in key
    for bad in ("Jakarta만 적용", "jakarta만 적용", "실패했", "미완료") + (() if kept_ok else ("프레임워크 버전은 그대로",)):
        assert bad not in ko, (key, bad)


def test_flag_help_in_korean():
    # true for every kind of upgrade: what it changed is the section's business
    assert tr("ko", FLAG_HELP["framework-upgraded"]) == (
        "자동 변환(OpenRewrite) 다음 단계에서 사내 프레임워크 업그레이드를 적용했습니다. 바꾼 내용은 보고서 맨 위의 "
        "업그레이드 안내에 있습니다.")


# ------------------------------------------------------------------------------------------- abort reasons, skip line
from sbmig.loop import upgrade as up  # noqa: E402
from sbmig.report.i18n import tr_line  # noqa: E402

KEY = "com.example.fw:example-fw-core"
SYS_KEY = "com.example.sys:example-fw-core"
UNAVAILABLE = [
    ("upgrade.enabled is false — choose the way 'reduced' or switch upgrade.enabled on",
     "프레임워크 업그레이드가 꺼져 있습니다(upgrade.enabled). 다른 처리 방법으로 다시 신청하거나 설정을 켜 주세요."),
    ("the framework has no name (framework.name and framework.artifacts are empty) — set framework.name or "
     "framework.artifacts",
     "프레임워크 업그레이드에 쓸 프레임워크 이름이 없습니다. framework.name이나 framework.artifacts를 설정해 주세요."),
    ("the upgrade rules could not be loaded (RulesError) — check knowledge/fwupgrade/rules.yml and upgrade.rules",
     "프레임워크 업그레이드 규칙을 읽지 못했습니다(RulesError). knowledge/fwupgrade/rules.yml과 upgrade.rules를 확인해 "
     "주세요."),
    (f"no release of {KEY} was found in the repository set and upgrade.version is empty — set upgrade.version to the "
     "framework's first Spring Boot version",
     f"저장소에서 {KEY}의 릴리스를 찾지 못했고 upgrade.version도 비어 있습니다. upgrade.version에 프레임워크의 첫 Spring "
     "Boot 버전을 지정해 주세요."),
    (f"{KEY} 1.5.0 (upgrade.version) is below upgrade.min_version 2.0.0 — publish {KEY} 2.0.0 or later, or set "
     "upgrade.version / upgrade.min_version",
     f"올릴 버전 1.5.0(upgrade.version에 지정한 값)이 upgrade.min_version 2.0.0보다 낮습니다({KEY}). {KEY} 2.0.0 이상을 "
     "저장소에 배포하거나 upgrade.version, upgrade.min_version을 맞춰 주세요."),
    (f"{KEY} 1.5.0 (the newest release in the repository set) is below upgrade.min_version 2.0.0 — publish {KEY} 2.0.0 "
     "or later, or set upgrade.version / upgrade.min_version",
     f"올릴 버전 1.5.0(저장소의 최신 릴리스)이 upgrade.min_version 2.0.0보다 낮습니다({KEY}). {KEY} 2.0.0 이상을 "
     "저장소에 배포하거나 upgrade.version, upgrade.min_version을 맞춰 주세요."),
    # upgrade.group_id empty: the sentence says how the project declares the framework and names the setting
    (f"{SYS_KEY} 1.5.0 (the newest release in the repository set) is below upgrade.min_version 2.0.0 — the project "
     f"declares the framework as {SYS_KEY}; publish {SYS_KEY} 2.0.0 or later, set upgrade.version / "
     "upgrade.min_version, or set upgrade.group_id when the framework is published under another group id",
     f"프로젝트가 프레임워크를 `{SYS_KEY}` 이름으로 선언하고 있고, 올릴 버전으로 찾은 값은 1.5.0(저장소의 최신 릴리스)입니다. "
     "Spring Boot를 지원하는 첫 버전(upgrade.min_version 2.0.0)보다 낮아 올릴 수 없습니다. 프레임워크가 다른 groupId로 "
     f"배포된다면 upgrade.group_id에 그 groupId를 지정해 주세요. 아니면 `{SYS_KEY}` 2.0.0 이상을 저장소에 배포하거나 "
     "upgrade.version, upgrade.min_version을 맞춰 주세요."),
    (f"{SYS_KEY} 1.5.0 (upgrade.version) is below upgrade.min_version 2.0.0 — the project declares the framework as "
     f"{SYS_KEY}; publish {SYS_KEY} 2.0.0 or later, set upgrade.version / upgrade.min_version, or set "
     "upgrade.group_id when the framework is published under another group id",
     f"프로젝트가 프레임워크를 `{SYS_KEY}` 이름으로 선언하고 있고, 올릴 버전으로 찾은 값은 1.5.0(upgrade.version에 지정한 값)입니다. "
     "Spring Boot를 지원하는 첫 버전(upgrade.min_version 2.0.0)보다 낮아 올릴 수 없습니다. 프레임워크가 다른 groupId로 "
     f"배포된다면 upgrade.group_id에 그 groupId를 지정해 주세요. 아니면 `{SYS_KEY}` 2.0.0 이상을 저장소에 배포하거나 "
     "upgrade.version, upgrade.min_version을 맞춰 주세요."),
    (f"{KEY} has no release 2.0.0 in the repository set or the local repository — publish it or set upgrade.version to "
     "a published version",
     f"{KEY} 2.0.0 릴리스가 저장소에도 로컬 저장소에도 없습니다. 이 버전을 저장소에 배포하거나 upgrade.version을 저장소에 "
     "있는 버전으로 지정해 주세요."),
    ("upgrade.min_version is empty — set upgrade.min_version to the first version of the framework's Spring Boot "
     "line",
     "프레임워크 업그레이드에 쓸 첫 Spring Boot 버전이 설정되어 있지 않습니다(upgrade.min_version). upgrade.min_version에 "
     "Spring Boot를 지원하는 첫 프레임워크 버전을 지정해 주세요."),
    ("no repository facts", "프레임워크 업그레이드를 진행할 수 없어 멈췄습니다(no repository facts)."),
]
FAILED = [
    # the older stored form still reads with the one instruction
    ("the upgrade would change existing files that the project's git ignore rules hide and the as-is snapshot does "
     "not hold, so a later roll-back could not restore them: 2 files; take these paths out of the ignore rules "
     "(.gitignore or .git/info/exclude) or leave the files out of the upload — the project was left as the recipes "
     "left it",
     "프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다. 업그레이드가 고쳐야 할 기존 파일이 프로젝트의 git 무시 "
     "규칙(.gitignore, .git/info/exclude)에 가려져 있어, 나중에 되돌릴 때 그 파일을 원래대로 돌려놓을 수 "
     "없습니다(파일 2개). 이 경로를 .gitignore 등 무시 규칙에서 빼고 다시 올려 주세요. 프로젝트는 자동 "
     "변환(OpenRewrite)을 마친 상태 그대로입니다."),
    (up.hidden_reason(["src/main/resources/application.properties", "a.xml", "b.xml", "c.xml"]) + " — "
     + up.failed_tail("kept", True),
     "프레임워크 업그레이드는 파일을 쓰기 전에 멈췄습니다. 업그레이드가 고쳐야 할 기존 파일이 프로젝트의 git 무시 "
     "규칙(.gitignore, .git/info/exclude)에 가려져 있어, 나중에 되돌릴 때 그 파일을 원래대로 돌려놓을 수 "
     "없습니다(src/main/resources/application.properties, a.xml, b.xml 외 1개). 이 경로를 .gitignore 등 무시 "
     "규칙에서 빼고 다시 올려 주세요. 프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다."),
    ("RuntimeError: broke — the project was left as uploaded",
     "프레임워크 업그레이드 중 오류가 나서 멈췄습니다(RuntimeError: broke). 프로젝트는 업로드한 그대로입니다."),
    ("OSError: disk full — the project was put back as uploaded",
     "프레임워크 업그레이드 중 오류가 나서 멈췄습니다(OSError: disk full). 바꾸던 파일은 업로드한 상태로 모두 되돌렸습니다."),
    ("the planned changes edit src/main/resources/application.properties 2 times (+1 more) — the project was left as "
     "the recipes left it",
     "업그레이드 계획이 한 파일을 2번 고치게 되어 업그레이드하지 않고 멈췄습니다(src/main/resources/application.properties). "
     "그 밖에 문제가 1건 더 있습니다. 프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다."),
    ("the planned changes write src/main/webapp/WEB-INF/web.xml and remove it at the same time — the project was "
     "left as the recipes left it",
     "업그레이드 계획이 한 파일을 쓰면서 지우게 되어 업그레이드하지 않고 멈췄습니다(src/main/webapp/WEB-INF/web.xml). "
     "프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다."),
    ("the generated OrderWebApplication.java would import classpath:spring/ctx.xml, which does not exist after the "
     "upgrade — the project was left as the recipes left it",
     "새로 만들 파일(OrderWebApplication.java)이 업그레이드 뒤에 없는 파일(classpath:spring/ctx.xml)을 불러오게 되어 업그레이드하지 "
     "않고 멈췄습니다. 프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다."),
    ("OSError: disk full — the files could not all be put back; the copies are in /data/out/r1/upgrade/asis "
     "(pom.xml, src/main/webapp/WEB-INF/web.xml)",
     "프레임워크 업그레이드 중 오류가 나서 멈췄습니다(OSError: disk full). 바꾸던 파일을 모두 되돌리지 못했습니다. "
     "되돌리지 못한 파일(pom.xml, src/main/webapp/WEB-INF/web.xml)의 복사본은 /data/out/r1/upgrade/asis에 있습니다."),
    ("RuntimeError: broke — the project was left as the recipes left it",
     "프레임워크 업그레이드 중 오류가 나서 멈췄습니다(RuntimeError: broke). 프로젝트는 자동 변환(OpenRewrite)을 마친 상태 "
     "그대로입니다."),
    ("the dispatcher file src/main/webapp/WEB-INF/action-servlet.xml could not be read (not-well-formed); its "
     "addresses cannot be kept, so the framework was not upgraded — the project was left as the recipes left it",
     "dispatcher 설정 파일을 읽지 못해(src/main/webapp/WEB-INF/action-servlet.xml, XML 형식 오류) 그 주소를 그대로 지킬 수 "
     "없으므로 프레임워크를 업그레이드하지 않고 멈췄습니다. 프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다. "
     "이 파일을 올바른 XML로 고친 뒤 다시 업로드해 주세요."),
    ("src/main/webapp/WEB-INF/web.xml: web.xml could not be read (not-well-formed); the web module was not upgraded — "
     "the project was left as the recipes left it",
     "web.xml을 읽지 못해(src/main/webapp/WEB-INF/web.xml, XML 형식 오류) 프레임워크를 업그레이드하지 않고 멈췄습니다. "
     "프로젝트는 자동 변환(OpenRewrite)을 마친 상태 그대로입니다. 이 파일을 올바른 XML로 고친 뒤 다시 업로드해 주세요."),
    ("OSError: disk full — the project was put back as the recipes left it",
     "프레임워크 업그레이드 중 오류가 나서 멈췄습니다(OSError: disk full). 바꾸던 파일은 자동 변환(OpenRewrite)을 마친 "
     "상태로 모두 되돌렸습니다."),
]
# a stop the requester cannot act on leads with who acts (the page shows it in full)
LEAD = ("이 서버의 설정으로는 이 프로젝트의 프레임워크 업그레이드를 진행할 수 없습니다. 업로드한 프로젝트는 바꾸지 않았습니다. "
        "다음 내용을 운영 담당자에게 전달해 주세요. ")
CASES = [(up.UNAVAILABLE_PREFIX + en, LEAD + ko) for en, ko in UNAVAILABLE] + [(up.FAILED_PREFIX + en, ko) for en, ko in FAILED]
SKIP_KO = {
    "SKIPPED_LINE": "프레임워크 업그레이드는 하지 않았습니다. 이 프로젝트는 이미 Spring Boot를 지원하는 프레임워크 버전을 쓰고 "
                    "있어서 프레임워크 버전을 바꾸지 않습니다. 그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다.",
    "NOTHING_TO_CHANGE_LINE": "프레임워크 업그레이드는 하지 않았습니다. Spring Boot를 지원하는 프레임워크 버전에 맞춰 바꿀 파일이 "
                              "없어서 프레임워크 버전은 그대로 두었고 구조도 바꾸지 않았습니다.",
    "NO_ROOT_POM_LINE": "프레임워크 업그레이드는 하지 않았습니다. 루트 pom.xml이 없어 올릴 프레임워크 선언을 찾지 못했습니다. "
                        "그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다.",
    "NOT_DECLARED_LINE": "프레임워크 업그레이드는 하지 않았습니다. 프로젝트의 어느 pom도 프레임워크를 선언하지 않아(포함된 "
                         "jar, 프로젝트 밖의 부모 pom, 다른 라이브러리의 의존성으로 들어 있습니다) 올릴 프레임워크 버전이 "
                         "없습니다. 그래서 JDK 21, Jakarta만 적용하는 방법으로 진행하는 실행입니다.",
    "NO_RECIPES_LINE": "프레임워크 업그레이드는 하지 않았습니다. 자동 변환(OpenRewrite)의 JDK 21, Jakarta 레시피가 프로젝트에 "
                       "적용되지 않았는데, Spring Boot를 지원하는 프레임워크 버전은 소스가 jakarta로 바뀌어 있어야 합니다. 그래서 "
                       "프레임워크 버전은 그대로 두었고 구조도 바꾸지 않았습니다.",
}


def lines() -> list[str]:
    """The engine's abort reasons, its hand-over line and the item sentences of web.xml follow-ups (also fed to
    tests/report/test_report_i18n.py)."""
    older = [x for forms in up.OLDER_SKIP_LINES.values() for x in forms]     # stored reports of earlier rounds
    # v2.1z-es: a run that normalised its layout ends the step-skip lines with up.NOTHING_CHANGED
    tails = [up.skipped_line(c, r, n) for c in (up.SKIP_NOTHING, up.SKIP_NO_RECIPES)
             for r in ([], ["org.openrewrite.java.migrate.UpgradeToJava21"]) for n in (False, True)]
    return [en for en, _ in CASES] + [getattr(up, k) for k in SKIP_KO] + older + tails + \
        [en for en, _ in web_cases()]


# ------------------------------------------------------------------------------------------- web.xml item sentences
def _registration_followups() -> list[str]:
    """Real follow-ups of `plan_registrations` for a web.xml with a session timeout, a JSP welcome file, a mime mapping
    and a security constraint (a WAR, as the upgrade calls it)."""
    from sbmig.core.models import WebXmlModel
    from sbmig.restructure.webxml_registrations import plan_registrations
    model = WebXmlModel(path="src/main/webapp/WEB-INF/web.xml", session_timeout_minutes=30,
                        welcome_files=["index.jsp"], mime_mappings={"xlsx": "application/vnd.ms-excel"},
                        security_constraints=1, login_config="BASIC")
    plan = plan_registrations(model, rules={}, lookup=lambda _c: None, component_scan=False, war=True)
    return list(plan.followups)


REGISTRATIONS_KO = {
    "session-timeout": "web.xml의 세션 시간 30분은 server.servlet.session.timeout으로 옮겼습니다. 이 값은 WAR를 java -jar로 "
                       "실행할 때(내장 Tomcat)만 적용되니, 외부 Tomcat에 배포한다면 그 Tomcat의 conf/web.xml "
                       "<session-config>에도 설정해 주세요(기본 30분).",
    "web.xml welcome-file-list": "web.xml의 시작 페이지 목록(index.jsp)은 옮기지 않았습니다. Spring Boot는 정적 index.html만 "
                                 "시작 페이지로 보여 주니, JSP 시작 페이지가 필요하면 / 주소에 view controller나 "
                                 "redirect를 추가해 주세요.",
    "web.xml mime-mapping": "web.xml의 MIME 매핑(xlsx → application/vnd.ms-excel)은 Spring Boot가 적용하지 않습니다. java "
                            "-jar(내장 Tomcat)로 실행한다면 MimeMappings에 추가하는 "
                            "WebServerFactoryCustomizer<ConfigurableServletWebServerFactory>를 만들어 주세요. 외부 Tomcat은 "
                            "conf/web.xml에서 읽습니다.",
    "web.xml 1 security": "web.xml의 보안 설정(1 security-constraint(s) and login-config auth-method BASIC)은 Spring Boot가 "
                          "적용하지 않습니다. Spring Security(SecurityFilterChain)나 컨테이너 설정으로 다시 만들어 주세요.",
}


def web_cases() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for line in _registration_followups():
        ko = next(v for k, v in REGISTRATIONS_KO.items() if line.startswith(k))
        out.append((line, ko))
    return out


def test_the_registration_follow_ups_are_the_ones_translated():
    got = _registration_followups()
    assert len(got) == len(REGISTRATIONS_KO), got
    assert all(any(x.startswith(k) for x in got) for k in REGISTRATIONS_KO)


@pytest.mark.parametrize("line,korean", web_cases(), ids=[c[0][:50] for c in web_cases()])
def test_web_item_sentence_has_korean(line, korean):
    assert tr_line("ko", line) == korean
    assert not _wording_problems(korean), _wording_problems(korean)


@pytest.mark.parametrize("reason,korean", CASES, ids=[c[0][18:70] for c in CASES])
def test_upgrade_abort_reason_has_korean_in_both_forms(reason, korean):
    assert tr_line("ko", reason) == korean
    assert tr_line("ko", f"run aborted: {reason}") == f"실행 중단: {korean}"
    assert tr_line("en", reason) == reason
    assert not _wording_problems(korean), _wording_problems(korean)


@pytest.mark.parametrize("name", sorted(SKIP_KO))
def test_skip_lines(name):
    line = getattr(up, name)
    assert tr_line("ko", line) == SKIP_KO[name]
    assert not _wording_problems(SKIP_KO[name])


def test_skip_line_per_reason():
    assert up.skipped_line(up.SKIP_BOOT_LINE) == up.SKIPPED_LINE
    # a skip at the step names what ran
    assert up.skipped_line(up.SKIP_NOTHING).startswith(up.NOTHING_TO_CHANGE_LINE)
    assert up.skipped_line(up.SKIP_NO_ROOT_POM) == up.NO_ROOT_POM_LINE
    assert up.skipped_line(up.SKIP_NOT_DECLARED) == up.NOT_DECLARED_LINE
    assert up.skipped_line(up.SKIP_NO_RECIPES).startswith(up.NO_RECIPES_LINE)
    assert up.skipped_line("dry_run") == ""


def test_every_skip_reason_with_a_line_has_korean():
    for reason in up.SKIP_REASONS:
        line = up.skipped_line(reason)
        if line:
            assert tr_line("ko", line) != line, reason


@pytest.mark.parametrize("code", ["DATASOURCE_KEPT", "CORE_BEAN_KEPT", "PLACEHOLDER_KEPT", "WEB_INIT_PARAM",
                                  "UNREADABLE", "DATASOURCE_OPTIONS"])
def test_several_parts_render_for_every_item_code(code):
    it = {"code": code, "file": "ctx.xml",
          "what": "password-literal: mainDs; url-credentials: mainDs; value-form: mainDs, maxWait"}
    ko = _upgrade_item_ko(it, code)
    # more than two parts: the file on one line, one sub-bullet per part
    assert ko == ("- `ctx.xml`:\n  - 비밀번호가 값으로 적혀 있음 — `mainDs`\n  - DB 주소에 계정 정보가 포함될 수 있음 — "
                  "`mainDs`\n  - 값의 형태를 옮길 수 없음 — `mainDs, maxWait`")
    en = upgrade_item(it)
    assert en.count("\n  - ") == 3 and en.startswith("`ctx.xml`:\n")


def test_a_configurer_named_by_its_class():
    it = {"code": "PLACEHOLDER_KEPT", "file": "ctx.xml", "what": "legacy-class: PropertySourcesPlaceholderConfigurer"}
    assert _upgrade_item_ko(it, "PLACEHOLDER_KEPT") == ("- `ctx.xml`: 예전 방식 클래스(PropertySourcesPlaceholderConfigurer로 "
                                                         "바꿈) — `PropertySourcesPlaceholderConfigurer`")


@pytest.mark.parametrize("reason", ["SKIP_NOTHING", "SKIP_NO_RECIPES"])
def test_a_skip_at_the_step_says_which_recipes_ran(reason):
    code = getattr(up, reason)
    ran = tr_line("ko", up.skipped_line(code, ["org.openrewrite.java.migrate.UpgradeToJava21",
                                                  "org.openrewrite.java.migrate.jakarta.JavaxMigrationToJakarta"]))
    assert ran.endswith(" 이번 실행에서 적용한 자동 변환 레시피: UpgradeToJava21, JavaxMigrationToJakarta.")
    assert "Jakarta만 적용하는 방법" not in ran
    none = tr_line("ko", up.skipped_line(code, []))
    assert none.endswith(" 이번 실행에서는 자동 변환(OpenRewrite)이 실행되지 않았거나 실패해 JDK 21, Jakarta 변환도 하지 "
                         "않았습니다.")
    for line in (ran, none):
        assert not _wording_problems(line), line
