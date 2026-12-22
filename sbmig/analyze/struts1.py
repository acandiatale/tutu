"""Struts 1 프로젝트인지 확인하고 규모를 세는 모듈. Struts 1 프로젝트는 변환하지 않는다.

Struts 1 is compiled against ``javax.servlet`` and has no Jakarta release, so a migrated build of such a project
cannot work. ``detect_struts1(ws)`` walks the tree as uploaded once and collects evidence in three families:

* ``code``: a ``.java`` file outside ``src/test/`` imports a Struts 1 package (``org.apache.struts.{action, actions,
  tiles, upload, util, validator, taglib, config}`` or ``org.apache.struts.Globals``; never ``org.apache.struts2``) or
  its class header extends such a class by its full name; or a JSP / tag file outside ``src/test/`` names a Struts 1
  tag library (``http://struts.apache.org/tags-…``, ``http://jakarta.apache.org/struts/tags-…``, a TLD of the Struts
  1 libraries ``struts-{bean,html,logic,nested,tiles,template}[-el].tld``, or a ``uri`` ending in one of those names,
  the web.xml alias form ``/tags/struts-bean``). Imports are read from a view of the head without comments, string,
  character and text-block literals, and only before the first type declaration.
* ``wiring``: a ``web.xml`` servlet whose class is ``org.apache.struts.action.ActionServlet`` or a project class that
  extends it (followed through the project's own classes); any XML file whose root element is ``struts-config``,
  whatever its name; and the file(s) a ``web.xml`` servlet's ``config`` / ``config/<prefix>`` init-param names
  (comma-separated, resolved against that descriptor's web root) when their root element is ``struts-config``.
* ``build``: a project pom declares ``org.apache.struts:struts-{core,taglib,tiles,extras,el,faces,scripting}``,
  ``struts:struts*`` or ``io.github.weblegacy:struts-*`` below 2, or ``org.springframework:spring-struts``; or the tree
  holds a Struts 1 jar file (``struts.jar``, ``struts-1.*.jar``, ``struts-{core,taglib,tiles,extras,el}-1.*.jar``).

A Struts 1 PROJECT = ``code`` plus ``wiring`` or ``build`` (basis ``code``), or, with no code of the project on Struts
1, a ``web.xml`` that registers the Struts 1 servlet (``servlets``) while the struts-config files that servlet reads
hold at least one action mapping (basis ``registration``: the mapped classes come from a library); any other evidence
(also Struts 1
use in test sources only) is a trace. The registration way counts only the LINKED mappings: those of the files a
registering servlet reads (its ``config`` / ``config/<module>`` init-params, or ``/WEB-INF/struts-config.xml`` when it
names no ``config``), resolved under the web root of that ``web.xml``, each file once. A named file that exists but
cannot be read (over ``_MAX_XML_BYTES``, an OSError) with no linked mapping counted makes the scan incomplete
(``descriptors``), not a trace; a named file that is not in the tree is listed (``missing_configs``). No file is read
through a symbolic link: a linked file is skipped by the walk and a named path with a link in it is not asked.
Per ``web.xml`` the registering servlets are asked first; at most ``_MAX_VALUES`` init-param values are resolved and
at most ``_MAX_ASKED`` new paths are asked of the file system (a path already asked is reused, also for linking). Every scanner does work linear in the bytes it reads: comments are removed by a forward ``find``
loop, quantifiers over untrusted text are bounded, generic brackets are stripped a bounded number of times. Reads
are capped (``_HEAD_BYTES`` for java / JSP, ``_XML_HEAD`` to decide a root element, ``_MAX_XML_BYTES`` for a whole
XML file), archives are never opened, ``target/``, VCS / IDE folders and ``skip_dirs`` are pruned, at most
``_MAX_FILES`` files. Never raises: a failure is ``error`` on the result. Contract: docs/INTERFACES.md "v2.1z-cz".
"""
from __future__ import annotations

import logging
import os
import posixpath
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any, Iterable, Iterator, Optional

from sbmig.core.models import Struts1Summary

log = logging.getLogger("sbmig.analyze")

STRUTS1_FLAG = "struts1-project"
TRACES_FLAG = "struts1-traces"
INCOMPLETE_FLAG = "struts1-check-incomplete"
INCOMPLETE_PREFIX = "Struts 1 check did not finish"
# 읽지 못한 부분의 이름. 보고서에 쓰는 말이다
PART_WORDS = {"java": "java sources", "jsp": "JSP and tag files", "descriptors": "web.xml and Struts configurations",
              "poms": "pom files", "jars": "jar names", "walk": "files after the first 200,000"}
PROJECT_PREFIX = "Struts 1 project:"
TRACES_PREFIX = "Struts 1 traces"
FAMILIES = ("code", "wiring", "build")              # 모든 목록이 이 순서를 따른다
DEFAULT_MESSAGE = "Struts 1 프로젝트는 변환할 수 없습니다. Spring MVC로 전환한 뒤 신청 부탁드립니다."
REASON_NO_CODE = "no code of the project uses it"
REASON_NOTHING_WIRES = "the project's code uses it, but nothing wires or brings it"
BASIS_CODE = "code"                     # 프로젝트 코드가 쓰고 설정이 연결하거나 빌드가 가져온다
BASIS_REGISTRATION = "registration"     # 프로젝트 코드는 쓰지 않지만 web.xml이 서블릿을 등록하고 action 매핑이 있다

_PKGS = r"(?:action|actions|tiles|upload|util|validator|taglib|config)"
_IMPORT_RE = re.compile(r"^[ \t]*import[ \t]+(?:static[ \t]+)?org\.apache\.struts\.(?:" + _PKGS
                        + r"(?:\.|[ \t]*;)|Globals\b)", re.MULTILINE)
_STRUTS_FQN_RE = re.compile(r"org\.apache\.struts\." + _PKGS + r"\.[A-Za-z_$]")
_PACKAGE_RE = re.compile(r"^[ \t]*package[ \t]+([\w.]{1,500})", re.MULTILINE)
# 첫 타입 선언. 그 뒤의 import 문은 import가 아니다
_DECL_RE = re.compile(r"(?<![\w$.])(?:class|interface|enum|record)[ \t\r\n]+[A-Za-z_$]|@[ \t]*interface\b")
_CLASS_NAME_RE = re.compile(r"(?<![\w$.])class[ \t\r\n]+([A-Za-z_$][\w$]{0,200})")
_EXTENDS_RE = re.compile(r"(?<![\w$])extends[ \t\r\n]+([A-Za-z_$][\w$.]{0,300})")
_GENERIC_RE = re.compile(r"<[^<>]*>")
_HEADER_WINDOW = 4096           # 클래스 이름 뒤에서 extends를 찾는 범위
_GENERIC_PASSES = 16            # 제네릭 괄호를 벗기는 횟수 상한. 더 깊으면 상속을 모르는 것으로 둔다
# 주석, 문자열, 문자, 텍스트 블록. 닫히지 않은 것은 끝까지 먹으므로 한 번의 훑기로 끝난다
_JAVA_SKIP_RE = re.compile(r'//[^\n]*|/\*.*?(?:\*/|\Z)|""".*?(?:"""|\Z)|"(?:[^"\\\n]|\\.)*"?|\'(?:[^\'\\\n]|\\.)*\'?',
                           re.DOTALL)
_TLD_NAMES = r"struts-(?:bean|html|logic|nested|tiles|template)(?:-el)?"
_TAGLIB_RE = re.compile(
    r"https?://struts\.apache\.org/tags-[\w-]{1,60}"
    r"|https?://jakarta\.apache\.org/struts/tags-[\w-]{1,60}"
    r"|/WEB-INF/(?:[\w.-]{1,100}/){0,10}" + _TLD_NAMES + r"\.tld"
    r"|uri[ \t]{0,20}=[ \t]{0,20}[\"'][^\"'\n]{0,300}" + _TLD_NAMES + r"[\"']", re.IGNORECASE)
_TAG = r"<[ \t\r\n]{0,20}(?:[\w.-]{1,64}:)?"
_SERVLET_OPEN_RE = re.compile(_TAG + r"servlet[ \t\r\n]{0,20}>", re.IGNORECASE)
_SERVLET_CLOSE_RE = re.compile(r"<[ \t\r\n]{0,20}/[ \t\r\n]{0,20}(?:[\w.-]{1,64}:)?servlet[ \t\r\n]{0,20}>", re.IGNORECASE)
# 클래스 이름은 글자 그대로이거나 CDATA 구역 안에 있다. 엔티티는 풀지 않는다
_SERVLET_CLASS_RE = re.compile(_TAG + r"servlet-class[ \t\r\n]{0,20}>[ \t\r\n]{0,20}(?:<!\[CDATA\[([^\]<]{0,1000})\]\]>"
                               r"[ \t\r\n]{0,20}|([^<]{0,1000}))<", re.IGNORECASE)
# 값은 다음 < 까지 읽는다. 태그마다 그 뒤의 글자만 보므로 일은 글자 수에 비례한다
_PARAM_RE = re.compile(_TAG + r"param-(name|value)[ \t\r\n]{0,20}>([^<]*)<", re.IGNORECASE)
_NAME_START_RE = re.compile(r"(?:[\w.-]{1,64}:)?([A-Za-z_][\w.-]{0,200})")
_ACTION_TAG_RE = re.compile(r"<[ \t\r\n]{0,20}action[\s/>]")
_FORM_BEAN_RE = re.compile(r"<[ \t\r\n]{0,20}form-bean[\s/>]")
_JAR_RE = re.compile(r"^(?:struts\.jar|struts-1\.[\w.-]{0,100}\.jar|struts-(?:core|taglib|tiles|extras|el)-1\.[\w.-]{0,100}"
                     r"\.jar)$", re.IGNORECASE)
ACTION_SERVLET = "org.apache.struts.action.ActionServlet"
DEFAULT_CONFIG = "/WEB-INF/struts-config.xml"     # config init-param이 없을 때 서블릿이 읽는 설정 파일
# Struts 1과 Spring의 Struts 지원 클래스 가운데 Action 역할을 하는 상위 클래스
ACTION_SUPERS = frozenset({"Action", "DispatchAction", "LookupDispatchAction", "MappingDispatchAction",
                           "EventDispatchAction", "DownloadAction", "ForwardAction", "IncludeAction", "LocaleAction",
                           "SwitchAction", "BaseAction", "ActionSupport", "DispatchActionSupport",
                           "LookupDispatchActionSupport", "MappingDispatchActionSupport"})
FORM_SUPERS = frozenset({"ActionForm", "ValidatorForm", "ValidatorActionForm", "DynaActionForm", "DynaValidatorForm",
                         "DynaValidatorActionForm", "LazyValidatorForm", "LazyValidatorActionForm",
                         "BeanValidatorForm"})
_BUILD_GA = frozenset({f"org.apache.struts:struts-{a}" for a in
                       ("core", "taglib", "tiles", "extras", "el", "faces", "scripting")} |
                      {"org.springframework:spring-struts"})
PAGE_EXT = (".jsp", ".jspf", ".jspx", ".tag", ".tagx")
_PRUNE = frozenset({".git", ".svn", ".hg", ".idea", ".settings", "node_modules", "__pycache__", "target"})
_MAX_FILES = 200_000
_HEAD_BYTES = 64 * 1024         # java와 JSP는 앞부분만 읽는다. import와 taglib 지시문이 거기 있다
_XML_HEAD = 8192                # 루트 요소는 앞부분에 있다
_MAX_XML_BYTES = 2 * 1024 * 1024
_CAP_PER_FAMILY = 8
_MAX_PATH = 1024                # 트리의 글에서 온 경로를 파일 시스템에 묻는 길이 상한(바이트)
_MAX_NAME = 255                 # 경로 한 칸(파일이나 폴더 이름)의 길이 상한(바이트)
_MAX_CONFIGS = 50               # 서블릿 하나가 init-param으로 가리키는 설정 파일 가운데 읽는 수
_MAX_ASKED = 2 * _MAX_CONFIGS + 2       # web.xml 하나에서 파일 시스템에 새로 묻는 설정 파일 경로 수
_MAX_VALUES = 2000              # web.xml 하나에서 경로로 바꿔 보는 init-param 값 수
_CAP_EXAMPLES = 20
_CAP_ARTIFACTS = 20
SIZING_EXAMPLES = 5             # 규모 절에 계열마다 보여 주는 예시 파일 수


@dataclass
class _JavaFact:
    rel: str
    fqcn: str
    simple: str
    superclass: str             # extends 뒤의 이름 그대로(단순 이름 또는 전체 이름)
    struts: bool                # 이 파일이 Struts 1 패키지를 import하거나 전체 이름으로 상속한다


@dataclass
class Struts1Inventory:
    """Struts 1 판단 결과를 담는 클래스. 계열별 근거 경로와 규모를 담는다."""
    families: dict[str, list[str]] = field(default_factory=lambda: {f: [] for f in FAMILIES})
    test_files: list[str] = field(default_factory=list)     # Struts 1을 쓰는 테스트 소스. 근거로 치지 않는다
    java_total: int = 0
    java_struts: int = 0
    action_classes: int = 0
    form_classes: int = 0
    jsp_total: int = 0
    jsp_struts: int = 0
    config_files: int = 0
    action_mappings: int = 0
    form_beans: int = 0
    servlets: list[str] = field(default_factory=list)       # "web.xml 경로: 클래스"
    artifacts: list[str] = field(default_factory=list)      # "pom 경로: g:a:v" 또는 jar 경로
    incomplete: list[str] = field(default_factory=list)     # 끝까지 보지 못한 부분(java, jsp, descriptors, poms, jars, walk)
    unread: list[str] = field(default_factory=list)         # 읽지 못한 파일. 프로젝트 기준 경로
    linked_mappings: int = 0                                # 등록한 서블릿이 읽는 설정 파일의 action 매핑 수
    missing_configs: list[str] = field(default_factory=list)    # 등록한 서블릿이 가리키지만 트리에 없는 설정 파일
    linked_unread: list[str] = field(default_factory=list)      # 등록한 서블릿이 가리키지만 읽지 못한 설정 파일
    config_state: dict[str, tuple[int, str]] = field(default_factory=dict)   # 센 설정 파일마다 (매핑 수, 상태)
    error: str = ""                                         # 첫 실패의 예외. 저널과 로그에만 쓴다

    @property
    def present(self) -> list[str]:
        """근거가 있는 계열을 code, wiring, build 순서로 반환한다.
        차례로 프로젝트 코드, 웹 설정의 연결, 빌드가 가져오는 라이브러리다. Struts 1 프로젝트인지 이 조합으로 정한다."""
        return [f for f in FAMILIES if self.families.get(f)]

    @property
    def found(self) -> bool:
        """근거 계열이나 Struts 1을 쓰는 테스트 소스가 하나라도 있으면 True를 반환한다.
        흔적이 있다는 뜻일 뿐이다. 변환을 거부할 프로젝트인지는 ``is_project``가 정한다."""
        return bool(self.present or self.test_files)

    @property
    def by_registration(self) -> bool:
        """web.xml이 Struts 1 서블릿을 등록하고 그 서블릿이 읽는 설정 파일에 action 매핑이 하나라도 있으면 True를 반환한다.
        프로젝트 코드는 보지 않는다."""
        return bool(self.servlets) and self.linked_mappings > 0

    @property
    def is_project(self) -> bool:
        """Struts 1 프로젝트면 True를 반환한다.
        프로젝트 코드가 쓰고 설정이 연결하거나 빌드가 가져오는 경우와, 서블릿 등록과 action 매핑이 함께 있는 경우다."""
        p = self.present
        return ("code" in p and ("wiring" in p or "build" in p)) or self.by_registration

    @property
    def traces(self) -> bool:
        """찾은 것은 있지만 Struts 1 프로젝트는 아니고 검사를 끝까지 했으면 True를 반환한다. 변환은 계속한다."""
        return self.found and not self.is_project and not self.incomplete

    def summary(self) -> Struts1Summary:
        """보고서에 저장할 요약(``Struts1Summary``)을 만든다. 경로 목록은 정해진 개수까지만 넣는다."""
        p = self.present
        basis = (BASIS_CODE if "code" in p else BASIS_REGISTRATION) if self.is_project else ""
        return Struts1Summary(
            is_project=self.is_project, traces=self.traces, basis=basis, families=p,
            evidence={f: list(v[:_CAP_PER_FAMILY]) for f, v in self.families.items() if v},
            evidence_counts={f: len(v) for f, v in self.families.items() if v},
            test_files=len(self.test_files), test_examples=self.test_files[:_CAP_PER_FAMILY],
            java_total=self.java_total, java_struts=self.java_struts, action_classes=self.action_classes,
            form_classes=self.form_classes, jsp_total=self.jsp_total, jsp_struts=self.jsp_struts,
            config_files=self.config_files, action_mappings=self.action_mappings, form_beans=self.form_beans,
            linked_mappings=self.linked_mappings, missing_configs=self.missing_configs[:_CAP_PER_FAMILY],
            servlets=self.servlets[:_CAP_PER_FAMILY], artifacts=self.artifacts[:_CAP_ARTIFACTS],
            incomplete=list(self.incomplete), unread_files=self.unread[:_CAP_PER_FAMILY],
            unread_total=len(self.unread), error=self.error)


# ---------------------------------------------------------------------------------------------------- 문구
def code_span(text: str) -> str:
    """경로를 마크다운 코드 스팬으로 감싼다. 안의 백틱보다 긴 구분자를 써서 경로가 문장 구조를 바꾸지 못하게 한다."""
    s = str(text).replace("\n", " ")
    longest = run = 0
    for ch in s:
        run = run + 1 if ch == "`" else 0
        longest = max(longest, run)
    fence = "`" * (longest + 1)
    pad = " " if s.startswith("`") or s.endswith("`") or (s.startswith(" ") and s.endswith(" ") and s.strip()) else ""
    return f"{fence}{pad}{s}{pad}{fence}"


def counts_text(s: Struts1Summary) -> str:
    """규모를 짧은 영어 문구로 만든다.
    예: ``1 action classes, 1 form classes, 1 of 2 JSPs with Struts tags, 1 action mappings and 1 form beans in
    1 struts-config files, 2 of 2 java files on Struts 1``"""
    return (f"{s.action_classes} action classes, {s.form_classes} form classes, {s.jsp_struts} of {s.jsp_total} JSPs "
            f"with Struts tags, {s.action_mappings} action mappings and {s.form_beans} form beans in {s.config_files} "
            f"struts-config files, {s.java_struts} of {s.java_total} java files on Struts 1")


def evidence_text(s: Struts1Summary, per_family: int = 2) -> str:
    """계열별 근거 경로를 ``per_family``개씩 코드 스팬으로 보여 주는 문구를 만든다.
    예: ``code: `A.java`; build: `pom.xml: g:a:v```. 테스트 소스는 ``test sources:``로 붙인다."""
    groups = [(f, (s.evidence or {}).get(f) or [], (s.evidence_counts or {}).get(f, 0)) for f in FAMILIES]
    groups.append(("test sources", list(getattr(s, "test_examples", None) or []), getattr(s, "test_files", 0) or 0))
    parts = []
    for label, paths, total in groups:
        if paths:
            total = max(total, len(paths))
            more = f" (+{total - per_family})" if total > per_family else ""
            parts.append(f"{label}: " + ", ".join(code_span(p) for p in paths[:per_family]) + more)
    return "; ".join(parts)


def linked_count(s: Struts1Summary) -> int:
    """등록한 Struts 1 서블릿이 읽는 설정 파일의 action 매핑 수를 반환한다.
    이 값이 없는 예전 기록은 트리 전체의 매핑 수를 쓴다."""
    return getattr(s, "linked_mappings", 0) or s.action_mappings


def project_basis(s: Struts1Summary) -> str:
    """Struts 1 프로젝트로 본 근거의 종류를 반환한다. 프로젝트가 아니면 빈 문자열이다.
    프로젝트 코드가 쓰면 ``code``이고, 코드 없이 서블릿 등록과 action 매핑으로 정했으면 ``registration``이다.

    Told from fields the summary already has: a registered servlet always puts its web.xml into ``wiring``, so a
    project whose ``families`` hold ``code`` satisfies the first way; without ``code`` only the second way can hold."""
    if not s.is_project:
        return ""
    return getattr(s, "basis", "") or (BASIS_CODE if "code" in (s.families or []) else BASIS_REGISTRATION)


def trace_reason(s: Struts1Summary) -> str:
    """흔적인 이유를 영어로 반환한다. 프로젝트 코드가 쓰지 않거나, 코드는 쓰지만 연결하거나 가져오는 것이 없다."""
    if "code" in (s.families or []):
        return REASON_NOTHING_WIRES
    n = getattr(s, "test_files", 0) or 0
    return REASON_NO_CODE + (f"; only test sources do ({n} files)" if n else "")


def project_followup(s: Struts1Summary, policy: str = "stop") -> str:
    """Struts 1 프로젝트의 인수인계 첫 줄을 영어로 만든다.
    ``sbmig.report.i18n.PATTERNS``가 이 문장을 한국어로 바꾼다. 문장을 바꾸면 패턴도 함께 고친다."""
    head = ("not converted" if policy == "stop" else
            "not stopped by this check (intake.struts1_policy: continue; not recommended)")
    if project_basis(s) == BASIS_REGISTRATION:
        # 프로젝트 코드는 Struts 1을 쓰지 않는다. web.xml의 등록과 action 매핑이 Struts 1 요청을 받는다
        return (f"{PROJECT_PREFIX} {head} — web.xml registers the Struts 1 servlet and the struts-config files it reads "
                f"map {linked_count(s)} actions to it, though no code of the project uses Struts 1; Struts 1 is built on "
                f"javax.servlet only and "
                f"has no Jakarta release, so those requests cannot work after the migration; moving to Spring MVC is a "
                f"rewrite (evidence: {', '.join(s.families)}; {counts_text(s)})")
    return (f"{PROJECT_PREFIX} {head} — the project's code uses Struts 1, which is built on javax.servlet only and has "
            f"no Jakarta release; moving to Spring MVC is a rewrite (evidence: {', '.join(s.families)}; {counts_text(s)})")


def traces_followup(s: Struts1Summary) -> str:
    """Struts 1 흔적만 있을 때의 인수인계 메모를 영어로 만든다. 흔적인 이유, 근거 경로, 규모를 담는다.
    경로는 코드 스팬이라 한국어 패턴이 경로 안의 글자를 구조로 읽지 않는다."""
    return (f"{TRACES_PREFIX} (Struts 1 evidence that does not make a Struts 1 project: {trace_reason(s)}; evidence: "
            f"{evidence_text(s)}) — the conversion goes on; check whether Struts 1 is still used ({counts_text(s)})")


def unread_text(s: Struts1Summary) -> str:
    """읽지 못한 부분과 파일을 영어로 반환한다. 예외 글은 넣지 않는다. 파일은 프로젝트 기준 경로의 코드 스팬이다.
    예: ``java (files not read: `src/A.java`)``"""
    parts = ", ".join(PART_WORDS.get(p, p) for p in (s.incomplete or []))
    files = list(getattr(s, "unread_files", None) or [])
    total = max(getattr(s, "unread_total", 0) or 0, len(files))
    if not files:
        return parts
    more = f" (+{total - len(files)})" if total > len(files) else ""
    return f"{parts} (files not read: {', '.join(code_span(f) for f in files)}{more})"


def incomplete_followup(s: Struts1Summary) -> str:
    """검사를 끝까지 하지 못했고 찾은 근거로는 Struts 1 프로젝트가 아닐 때의 인수인계 메모를 영어로 만든다.
    읽지 못한 부분과 파일, 찾은 근거, 규모를 담는다. 예외 글과 절대 경로는 넣지 않는다."""
    ev = evidence_text(s) or "none"
    return (f"{INCOMPLETE_PREFIX} (not read: {unread_text(s)}): the evidence found so far does not make a Struts 1 "
            f"project, and without the unread part there is no Struts 1 verdict, so the run goes on — check whether "
            f"the project uses Struts 1 (evidence: {ev}; {counts_text(s)})")


def abort_reason(message: str) -> str:
    """``_abort``에 넘길 중단 사유를 반환한다. 설정 문구(``intake.struts1_message``)가 비어 있으면 기본 문구를 쓴다."""
    return str(message or "").strip() or DEFAULT_MESSAGE


def sizing_lines(s: Struts1Summary) -> list[str]:
    """콘솔에 쓸 영어 요약 줄을 만든다. 판단 결과, 규모, 계열별 근거를 담는다."""
    verdict = ("Struts 1 project" if s.is_project else
               "Struts 1 traces — not refused, check needed" if s.traces else "no Struts 1 evidence")
    out = [f"Struts 1: {verdict}; families: {', '.join(s.families) or '-'}; {counts_text(s)}"]
    ev = evidence_text(s, 3)
    if ev:
        out.append("  evidence: " + ev)
    return out


# ---------------------------------------------------------------------------------------------------- 파일 검사
def _read_head(path: Path, nbytes: int) -> str:
    """파일의 앞부분만 읽어 문자열로 반환한다. 읽지 못하면 빈 문자열이고, 근거가 없는 파일로 본다."""
    try:
        with open(path, "rb") as fh:
            return fh.read(nbytes).decode("utf-8", errors="replace")
    except OSError:
        return ""


def strip_xml_comments(text: str) -> str:
    """XML 주석을 지운 문자열을 반환한다. 앞으로만 찾으므로 일은 글자 수에 비례한다.
    닫히지 않은 주석은 끝까지 지운다."""
    out: list[str] = []
    i = 0
    while True:
        j = text.find("<!--", i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        k = text.find("-->", j + 4)
        if k < 0:
            break
        i = k + 3
    return "".join(out)


def _read_xml(path: Path) -> str:
    """web.xml을 읽고 주석을 지운 문자열을 반환한다. 주석 처리한 서블릿을 등록된 것으로 세지 않기 위해서다.
    크기 상한을 넘거나 읽지 못하면 빈 문자열이고, 등록된 서블릿이 없는 파일로 본다."""
    try:
        if path.stat().st_size > _MAX_XML_BYTES:
            return ""
        return strip_xml_comments(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""


def _root_tag(head: str) -> str:
    """XML 앞부분에서 루트 요소 이름을 읽는다. 선언, 처리 지시, 주석, DOCTYPE은 건너뛴다. 없으면 빈 문자열이다.
    앞으로만 찾으므로 일은 글자 수에 비례한다."""
    i, n = 0, len(head)
    while i < n:
        j = head.find("<", i)
        if j < 0 or j + 1 >= n:
            return ""
        if head.startswith("<?", j):
            k = head.find("?>", j + 2)
        elif head.startswith("<!--", j):
            k = head.find("-->", j + 4)
            k = k + 1 if k >= 0 else k
        elif head.startswith("<!", j):
            # DOCTYPE과 내부 서브셋([...])은 닫는 ]와 > 까지 건너뛴다
            gt, br = head.find(">", j + 2), head.find("[", j + 2)
            if br >= 0 and (gt < 0 or br < gt):
                close = head.find("]", br + 1)
                k = head.find(">", close + 1) - 1 if close >= 0 else -1
            else:
                k = gt - 1 if gt >= 0 else -1
        else:
            m = _NAME_START_RE.match(head, j + 1)
            return m.group(1) if m else ""
        if k < 0:
            return ""
        i = k + 2
    return ""


def java_code_view(text: str) -> str:
    """주석, 문자열, 문자, 텍스트 블록을 공백으로 바꾼 java 코드를 반환한다. 줄 바꿈은 남기고 한 번만 훑는다.

    Shared with `sbmig.loop.webxml_disabled` (the end-of-run registration check)."""
    return _java_view(text)


def java_string_literals(text: str) -> Iterator[str]:
    """java 코드의 문자열 리터럴과 텍스트 블록의 내용을 차례로 반환한다. 주석과 문자 리터럴 안은 보지 않고 한 번만 훑는다.

    The same scanner as `java_code_view` (one forward pass of `_JAVA_SKIP_RE`; an unclosed comment, string or text
    block runs to its line end or to the end of the text, so no position is examined twice). Escapes are not decoded.
    Used by `sbmig.restructure.webinf_refs` (a WEB-INF folder the project's code names)."""
    for m in _JAVA_SKIP_RE.finditer(text):
        s = m.group(0)
        if s.startswith('"""'):
            yield s[3:-3] if len(s) >= 6 and s.endswith('"""') else s[3:]
        elif s.startswith('"'):
            body = s[1:]
            # 끝의 따옴표 앞 역슬래시가 짝수 개면 닫는 따옴표다. 홀수면 이스케이프된 따옴표로 끝난 닫히지 않은 문자열이다
            if body.endswith('"') and (len(body) - 1 - len(body[:-1].rstrip("\\"))) % 2 == 0:
                body = body[:-1]
            yield body


def _java_view(text: str) -> str:
    """주석, 문자열, 문자, 텍스트 블록을 공백으로 바꾼 java 코드를 반환한다. 줄 바꿈은 남긴다."""
    return _JAVA_SKIP_RE.sub(lambda m: " " + "\n" * m.group(0).count("\n"), text)


def _superclass(view: str, start: int) -> str:
    """클래스 선언에서 ``extends`` 뒤의 상위 클래스 이름을 반환한다. Struts 1 클래스를 상속하는지 볼 때 쓴다.
    이름 뒤부터 ``{`` 앞까지, 최대 ``_HEADER_WINDOW``자만 본다.
    상속이 없거나, 그 범위에서 찾지 못하거나, 제네릭 표기를 걷어 내지 못하면 빈 문자열이다."""
    window = view[start:start + _HEADER_WINDOW]
    brace = window.find("{")
    header = window[:brace] if brace >= 0 else window
    for _ in range(_GENERIC_PASSES):
        if "<" not in header:
            break
        stripped = _GENERIC_RE.sub(" ", header)
        if stripped == header:
            return ""
        header = stripped
    else:
        if "<" in header:
            return ""
    m = _EXTENDS_RE.search(header)
    return m.group(1) if m else ""


def _java_fact(path: Path, rel: str) -> _JavaFact:
    """Java 파일의 앞부분에서 클래스 이름, 상위 클래스, Struts 1을 쓰는지를 읽는다.
    Struts 1 패키지를 import하거나 전체 이름으로 상속하면 쓰는 것으로 본다. 주석과 문자열은 보지 않는다.
    클래스 선언을 찾지 못하면 파일 이름을 클래스 이름으로 쓴다."""
    view = _java_view(_read_head(path, _HEAD_BYTES))
    decl = _DECL_RE.search(view)
    imports = view[:decl.start()] if decl else view
    pkg = _PACKAGE_RE.search(imports)
    m = _CLASS_NAME_RE.search(view)
    simple = m.group(1) if m else PurePath(rel).stem
    sup = _superclass(view, m.end()) if m else ""
    struts = bool(_IMPORT_RE.search(imports)) or bool(sup and _STRUTS_FQN_RE.match(sup))
    fqcn = f"{pkg.group(1)}.{simple}" if pkg else simple
    return _JavaFact(rel=rel, fqcn=fqcn, simple=simple, superclass=sup, struts=struts)


def _servlets(text: str) -> list[tuple[str, list[str], bool]]:
    """주석을 지운 web.xml에서 서블릿마다 (클래스, Struts 설정 파일 목록, config init-param이 있는지)를 반환한다.
    설정 파일은 ``config``와 ``config/<접두어>`` init-param의 값을 쉼표로 나눈 것이다."""
    out: list[tuple[str, list[str], bool]] = []
    pos = 0
    while True:
        m = _SERVLET_OPEN_RE.search(text, pos)
        if not m:
            break
        # 닫는 태그는 다음 서블릿 앞까지만 찾는다. 닫히지 않은 서블릿은 거기서 끝난다
        nxt = _SERVLET_OPEN_RE.search(text, m.end())
        limit = nxt.start() if nxt else len(text)
        end = _SERVLET_CLOSE_RE.search(text, m.end(), limit)
        stop = end.start() if end else limit
        block = text[m.end():stop]
        cls = _SERVLET_CLASS_RE.search(block)
        configs: list[str] = []
        name = None
        has_base = False
        for pm in _PARAM_RE.finditer(block):
            kind, value = pm.group(1).lower(), pm.group(2).strip()
            if kind == "name":
                name = value
            elif name is not None:
                if name == "config" or name.startswith("config/"):
                    configs += [v.strip() for v in value.split(",") if v.strip()]
                    has_base = has_base or name == "config"
                name = None
        cls_name = ((cls.group(1) if cls.group(1) is not None else cls.group(2)) or "").strip() if cls else ""
        out.append((cls_name, list(dict.fromkeys(configs))[:_MAX_CONFIGS], has_base))
        pos = end.end() if end else stop
    return out


def _web_root(web_xml_rel: str) -> str:
    """web.xml의 웹 루트(``WEB-INF``의 부모 폴더)를 프로젝트 루트 기준으로 반환한다.
    web.xml에 쓰인 ``/WEB-INF/…`` 경로를 실제 파일로 바꿀 때 기준이 된다.
    web.xml이 ``WEB-INF`` 밖에 있으면 그 파일이 있는 폴더를 반환한다."""
    folder = posixpath.dirname(web_xml_rel)
    if posixpath.basename(folder).lower() == "web-inf":
        return posixpath.dirname(folder)
    return folder


def _resolve_config(web_xml_rel: str, value: str) -> Optional[str]:
    """init-param의 경로를 웹 루트 기준의 프로젝트 상대 경로로 바꾼다. 프로젝트 밖을 가리키면 None을 반환한다."""
    rel = posixpath.normpath(posixpath.join(_web_root(web_xml_rel), value.lstrip("/")))
    if rel.startswith("../") or rel == ".." or rel.startswith("/"):
        return None
    return rel


def _major_below_2(version: Optional[str]) -> bool:
    """버전의 주 번호가 2보다 작으면 True를 반환한다. 읽을 수 없는 버전(속성 등)도 True다."""
    m = re.match(r"\s*(\d+)", str(version or ""))
    return True if m is None else int(m.group(1)) < 2


def _is_build_dep(group: str, artifact: str, version: Optional[str]) -> bool:
    """pom의 의존성이 Struts 1 라이브러리면 True를 반환한다. build 계열의 근거가 된다.
    예전 groupId(``struts``)나 후속 배포판의 좌표면 버전이 2보다 낮은지까지 본다."""
    key = f"{group}:{artifact}"
    if key in _BUILD_GA:
        return True
    if group == "struts" and artifact.startswith("struts"):
        return _major_below_2(version)
    if group == "io.github.weblegacy" and artifact.startswith("struts-"):
        return _major_below_2(version)
    return False


def _is_test(rel: str) -> bool:
    """Maven의 테스트 소스(``src/test/java/``, ``src/test/resources/`` 안의 파일)면 True를 반환한다.
    sbmig는 테스트를 컴파일하지 않는다. 이클립스 구조의 ``src/test/<패키지>``는 테스트가 아니다."""
    r = f"/{rel}"
    return "/src/test/java/" in r or "/src/test/resources/" in r


def _subclasses(facts: list[_JavaFact], roots: frozenset[str], fqn_roots: frozenset[str] = frozenset()) -> set[str]:
    """``roots``(단순 이름)를 상속하는 프로젝트 클래스를 프로젝트의 상위 클래스를 따라가며 찾아 FQCN 집합으로 반환한다.
    처음 단계는 Struts 1 파일이어야 한다. Struts 2의 ``ActionSupport``를 잘못 세지 않기 위해서다."""
    found: dict[str, str] = {}          # 단순 이름 -> fqcn
    done: set[int] = set()
    todo = [i for i, f in enumerate(facts) if f.superclass]
    for _ in range(32):                 # 상속 깊이 상한. 순환하는 상속도 여기서 끝난다
        added = False
        for i in todo:
            if i in done:
                continue
            f = facts[i]
            sup_simple = f.superclass.rsplit(".", 1)[-1]
            direct = f.struts and (sup_simple in roots or f.superclass in fqn_roots)
            if direct or (sup_simple in found and f.superclass in (sup_simple, found[sup_simple])):
                found.setdefault(f.simple, f.fqcn)
                done.add(i)
                added = True
        if not added:
            break
    return {facts[i].fqcn for i in done}


def _parse_poms(ws: Any, root: Path) -> list[Any]:
    """프로젝트의 pom을 파싱한다. 경로만 받았으면 읽기 전용 보기로 감싼다. 실패하면 경고를 남기고 빈 목록이다."""
    try:
        from .pom_parser import parse_poms
        if isinstance(ws, (str, PurePath)):
            from .analyzer import PathView
            ws = PathView(root)
        return parse_poms(ws)[0]
    except Exception as e:  # noqa: BLE001 - pom을 읽지 못해도 파일 근거로 판단한다
        log.warning("Struts 1 detection: poms not parsed: %s: %s", type(e).__name__, e)
        return []


def _root_dir(ws: Any) -> Path:
    if isinstance(ws, (str, PurePath)):
        return Path(ws)
    return Path(getattr(ws, "root", ws))


def _skipped(rel: str, skip: set[str], is_ignored: Any) -> bool:
    """검사하지 않는 경로면 True를 반환한다. ``skip``의 폴더와 그 아래, 작업 폴더가 무시하는 경로다."""
    if rel in skip or any(rel.startswith(d + "/") for d in skip):
        return True
    return bool(callable(is_ignored) and is_ignored(rel))


def _safe_rel(rel: str) -> bool:
    """트리의 글에서 온 상대 경로를 파일 시스템에 물어도 되면 True를 반환한다.
    NUL, 줄 바꿈, 너무 긴 경로나 이름은 묻지 않는다."""
    if not rel or "\x00" in rel or "\n" in rel or "\r" in rel or len(rel.encode("utf-8", "replace")) > _MAX_PATH:
        return False
    return all(len(part.encode("utf-8", "replace")) <= _MAX_NAME for part in rel.split("/"))


def _count_config(inv: Struts1Inventory, rel: str, path: Path) -> tuple[int, str]:
    """Struts 설정 파일 하나를 읽어 action 매핑과 form-bean을 세고 경로만 남긴다. 내용은 남기지 않는다.
    (매핑 수, 상태)를 반환한다. 상태는 ok, 크기 상한을 넘은 oversize, 읽지 못한 unreadable이다."""
    state, text = "ok", ""
    try:
        if path.stat().st_size > _MAX_XML_BYTES:
            state = "oversize"
        else:
            text = strip_xml_comments(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        state = "unreadable"
    n = len(_ACTION_TAG_RE.findall(text))
    inv.config_files += 1
    inv.action_mappings += n
    inv.form_beans += len(_FORM_BEAN_RE.findall(text))
    inv.families["wiring"].append(rel)
    inv.config_state[rel] = (n, state)
    return n, state


def _lookup(root: Path, rel: str) -> str:
    """프로젝트 상대 경로를 링크를 따라가지 않고 확인한다.
    경로 중간이나 끝에 링크가 있으면 link, 없으면 missing, 파일이면 file, 그 밖이면 other, 확인하지 못하면 error다."""
    cur = root
    parts = rel.split("/")
    for i, part in enumerate(parts):
        cur = cur / part
        try:
            mode = os.lstat(cur).st_mode
        except (FileNotFoundError, NotADirectoryError):
            return "missing"
        except (OSError, ValueError):
            return "error"
        if stat.S_ISLNK(mode):
            return "link"
        if i == len(parts) - 1:
            return "file" if stat.S_ISREG(mode) else "other"
    return "other"


def _failed(inv: Struts1Inventory, part: str, e: BaseException, where: str = "") -> None:
    """검사의 한 부분이 실패했음을 남긴다. 다른 부분의 근거는 그대로 둔다."""
    if part not in inv.incomplete:
        inv.incomplete.append(part)
    msg = f"{part}: {type(e).__name__}: {e}" + (f" ({where})" if where else "")
    inv.error = inv.error or msg                    # 예외 글은 저널과 로그에만 간다. 보고서는 부분과 파일만 쓴다
    if where and where not in inv.unread:
        inv.unread.append(where)
    log.warning("Struts 1 detection: %s", msg)


def _config_at(inv: Struts1Inventory, root: Path, target: str, configs: set[str], cache: dict[str, tuple[int, str]],
               skip: set[str], is_ignored: Any) -> tuple[int, str]:
    """서블릿이 가리키는 설정 파일 하나의 (매핑 수, 상태)를 반환한다. 파일마다 한 번만 읽는다.
    상태는 ok, oversize, unreadable, 트리에 없는 missing, 설정 파일이 아니거나 볼 수 없는 none이다."""
    if target in inv.config_state:
        return inv.config_state[target]
    if target in cache:
        return cache[target]
    res = (0, "none")
    if not (target in configs or _skipped(target, skip, is_ignored) or _is_test(target)):
        kind = _lookup(root, target)
        if kind == "missing":
            res = (0, "missing")
        elif kind == "error":
            res = (0, "unreadable")
        elif kind == "file":
            p = root / target
            try:
                with open(p, "rb") as fh:
                    head = fh.read(_XML_HEAD).decode("utf-8", errors="replace")
            except OSError:
                head = None
            if head is None:
                res = (0, "unreadable")
            elif _root_tag(head) == "struts-config":
                configs.add(target)
                res = _count_config(inv, target, p)
    cache[target] = res
    return res


def _link_configs(inv: Struts1Inventory, root: Path, web_xmls: list[tuple[str, list[tuple[str, list[str], bool]]]],
                  servlet_classes: set[str], configs: set[str], skip: set[str], is_ignored: Any) -> None:
    """web.xml마다 등록한 서블릿과 그 서블릿이 읽는 설정 파일을 찾아 연결된 action 매핑을 센다.
    다른 서블릿이 가리키는 설정 파일은 규모에만 센다. 프로젝트 밖을 가리키는 경로와 링크는 묻지 않는다."""
    cache: dict[str, tuple[int, str]] = {}
    linked: set[str] = set()
    for rel, servlets in web_xmls:
        hits = [c for c, _v, _b in servlets if c in servlet_classes]
        if hits:
            inv.families["wiring"].append(rel)
            inv.servlets += [f"{rel}: {c}" for c in hits]
        # 등록한 서블릿의 파일을 먼저 묻는다. 다른 서블릿이 묻는 한도를 먼저 다 쓰지 못하게 한다
        ordered = ([x for x in servlets if x[0] in servlet_classes]
                   + [x for x in servlets if x[0] not in servlet_classes])
        targets: dict[str, Optional[str]] = {}      # 값마다 바꾼 경로. 같은 값은 한 번만 바꾼다
        asked = 0
        for cls, values, has_base in ordered:
            registering = cls in servlet_classes
            # config init-param이 없는 Struts 1 서블릿은 기본 설정 파일을 읽는다
            wanted = values + ([DEFAULT_CONFIG] if registering and not has_base else [])
            for value in wanted:
                if value not in targets:
                    if len(targets) >= _MAX_VALUES:
                        break
                    t = _resolve_config(rel, value) if _safe_rel(value.strip("/")) else None
                    targets[value] = t if t is not None and _safe_rel(t) else None
                target = targets[value]
                if target is None:
                    log.debug("Struts 1 detection: config path not asked: %r (%s)", value[:120], rel)
                    continue
                if target not in inv.config_state and target not in cache:
                    if asked >= _MAX_ASKED:             # 새로 묻는 경로 수의 상한. 이미 본 경로는 계속 쓴다
                        continue
                    asked += 1
                try:
                    n, state = _config_at(inv, root, target, configs, cache, skip, is_ignored)
                except Exception as e:  # noqa: BLE001 - 그 경로 하나만 읽지 못한 것으로 남긴다
                    _failed(inv, "descriptors", e, target[:120])
                    continue
                if not registering or target in linked:
                    continue
                linked.add(target)
                if state == "ok":
                    inv.linked_mappings += n
                elif state in ("oversize", "unreadable"):
                    inv.linked_unread.append(target)
                elif state == "missing" and len(inv.missing_configs) < _CAP_EXAMPLES:
                    inv.missing_configs.append(target)          # linked가 같은 경로를 한 번만 들이므로 겹치지 않는다
    # 등록한 서블릿이 읽는 설정 파일을 읽지 못했고 센 매핑이 없으면 판정할 수 없다. 흔적이 아니라 읽지 못한 것이다
    if inv.servlets and inv.linked_mappings == 0 and inv.linked_unread and not inv.is_project:
        for target in inv.linked_unread:
            n, state = inv.config_state.get(target, cache.get(target, (0, "unreadable")))
            why = (f"struts-config file over {_MAX_XML_BYTES} bytes not read" if state == "oversize"
                   else "struts-config file could not be read")
            _failed(inv, "descriptors", RuntimeError(why), target)


# ---------------------------------------------------------------------------------------------------- 프로젝트 검사
def detect_struts1(ws: Any, poms: Optional[list[Any]] = None, skip_dirs: Iterable[str] = ()) -> Struts1Inventory:
    """올린 프로젝트를 한 번씩 검사해 세 계열의 Struts 1 근거와 규모를 모은다.
    ``poms``가 없으면 pom을 직접 파싱한다. ``skip_dirs``의 폴더(pom 복사본 등)는 보지 않는다.
    예외를 던지지 않는다. 한 부분(java, jsp, 설정, pom, jar)이 실패하면 ``incomplete``와 ``error``에 남기고
    다른 부분은 계속 본다.

    Parts: `java`, `jsp`, `descriptors` (web.xml and Struts configurations), `poms`, `jars`, and `walk` (the file
    limit). A failure on one file is confined to that file and marks its part incomplete; a path that comes from the
    tree's text is asked only when `_safe_rel` allows it, else skipped with a debug line."""
    inv = Struts1Inventory()
    root = _root_dir(ws)
    try:
        if not root.is_dir():
            return inv
    except OSError as e:
        _failed(inv, "walk", e)
        return inv
    skip = {posixpath.normpath(str(d).replace("\\", "/")).strip("/") for d in skip_dirs if str(d).strip("/.")}
    facts: list[_JavaFact] = []
    web_xmls: list[tuple[str, list[tuple[str, list[str], bool]]]] = []
    configs: set[str] = set()                   # 센 struts-config 파일 경로. 내용은 남기지 않는다
    is_ignored = getattr(ws, "is_ignored", None)        # 접수가 무시한 모듈 복사본 폴더는 근거로 보지 않는다
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = posixpath.normpath(os.path.relpath(dirpath, root).replace("\\", "/"))
        rel_dir = "" if rel_dir == "." else rel_dir
        dirnames[:] = sorted(d for d in dirnames if d not in _PRUNE
                             and not _skipped(f"{rel_dir}/{d}" if rel_dir else d, skip, is_ignored))
        for name in sorted(filenames):
            seen += 1
            if seen > _MAX_FILES:
                _failed(inv, "walk", RuntimeError(f"stopped scanning after {_MAX_FILES} files"))
                break
            rel = f"{rel_dir}/{name}" if rel_dir else name
            path = Path(dirpath) / name
            low = name.lower()
            part = ("java" if low.endswith(".java") else "jsp" if low.endswith(PAGE_EXT) else
                    "descriptors" if low.endswith(".xml") else "jars" if low.endswith(".jar") else "")
            if not part:
                continue
            if os.path.islink(path):                # 링크를 따라 읽지 않는다. os.walk도 링크한 폴더로 내려가지 않는다
                continue
            try:
                if part == "java":
                    fact = _java_fact(path, rel)
                    if _is_test(rel):               # 테스트 소스는 근거가 아니다. 흔적 메모에만 이름을 남긴다
                        if fact.struts:
                            inv.test_files.append(rel)
                        continue
                    inv.java_total += 1
                    facts.append(fact)
                    if fact.struts:
                        inv.java_struts += 1
                        inv.families["code"].append(rel)
                elif part == "jsp":
                    uses = bool(_TAGLIB_RE.search(_read_head(path, _HEAD_BYTES)))
                    if _is_test(rel):
                        if uses:
                            inv.test_files.append(rel)
                        continue
                    inv.jsp_total += 1
                    if uses:
                        inv.jsp_struts += 1
                        inv.families["code"].append(rel)
                elif part == "descriptors":
                    if low == "web.xml":
                        if not _is_test(rel):
                            web_xmls.append((rel, _servlets(_read_xml(path))))
                    elif _root_tag(_read_head(path, _XML_HEAD)) == "struts-config":
                        # 이름과 상관없이 루트 요소가 struts-config인 XML은 Struts 1 설정이다
                        if _is_test(rel):
                            inv.test_files.append(rel)
                        else:
                            configs.add(rel)
                            _count_config(inv, rel, path)
                elif _JAR_RE.match(name):
                    inv.families["build"].append(rel)
                    inv.artifacts.append(rel)
            except Exception as e:  # noqa: BLE001 - 파일 하나 때문에 다른 근거를 잃으면 안 된다
                _failed(inv, part, e, rel)
        if "walk" in inv.incomplete:
            break
    # web.xml이 ActionServlet이나 그 하위 클래스(프로젝트의 Struts 1 코드가 상속한 것)를 등록하면 연결된 것이다
    try:
        servlet_classes = {ACTION_SERVLET} | _subclasses(facts, frozenset({"ActionServlet"}),
                                                         frozenset({ACTION_SERVLET}))
    except Exception as e:  # noqa: BLE001
        _failed(inv, "java", e)
        servlet_classes = {ACTION_SERVLET}
    _link_configs(inv, root, web_xmls, servlet_classes, configs, skip, is_ignored)
    try:
        inv.action_classes = len(_subclasses(facts, ACTION_SUPERS))
        inv.form_classes = len(_subclasses(facts, FORM_SUPERS))
    except Exception as e:  # noqa: BLE001
        _failed(inv, "java", e)
    try:
        if poms is None:
            poms = _parse_poms(ws, root)
        for pom in poms or []:
            if _skipped(posixpath.dirname(pom.path), skip, None):
                continue
            for d in getattr(pom, "dependencies", None) or []:
                if _is_build_dep(d.group_id, d.artifact_id, d.version):
                    entry = f"{pom.path}: {d.group_id}:{d.artifact_id}:{d.version or '?'}"
                    inv.families["build"].append(entry)
                    inv.artifacts.append(entry)
    except Exception as e:  # noqa: BLE001
        _failed(inv, "poms", e)
    return inv


def journal_counts(s: Struts1Summary) -> dict[str, Any]:
    """저널 이벤트에 넣을 값을 만든다. 계열별 개수, 근거 예시(최대 20개), 규모를 담는다."""
    examples = [f"{f}: {p}" for f in FAMILIES for p in (s.evidence or {}).get(f, [])][:_CAP_EXAMPLES]
    return {"families": list(s.families), "basis": project_basis(s), "evidence_counts": dict(s.evidence_counts), "examples": examples,
            "test_files": s.test_files, "action_classes": s.action_classes, "form_classes": s.form_classes,
            "jsp_struts": s.jsp_struts, "jsp_total": s.jsp_total, "config_files": s.config_files,
            "action_mappings": s.action_mappings, "form_beans": s.form_beans, "java_struts": s.java_struts,
            "java_total": s.java_total, "servlets": list(s.servlets), "artifacts": list(s.artifacts),
            "linked_mappings": getattr(s, "linked_mappings", 0), "missing_configs": list(getattr(s, "missing_configs", [])),
            "incomplete": list(s.incomplete), "error": s.error}
