"""프레임워크 업그레이드의 부품을 이어 붙여 트리 전체의 편집 목록을 만드는 모듈. 파일에는 쓰지 않는다.

Contract: docs/FW-UPGRADE.md sections 3 to 10, records in ``sbmig/fwupgrade/model.py``. Entry functions:
``upgradable_summary`` (= ``modules.upgradable_summary``), ``upgrade_project`` (reads, returns ``UpgradeResult``)
and ``check_result`` (the wall between the parts; empty list = fine). The caller applies the edits
(``sbmig.loop.upgrade.apply_edits``).

Order inside ``upgrade_project`` (each part reads the state the earlier ones left, so one path gets one edit):
1. per web module: ``web.xml`` (``parse_web_xml``), its dispatcher files (``read_dispatcher``), the root context
   files (``applicationContext.xml`` at a resource root, the ``contextConfigLocation`` files of a
   ``ContextLoaderListener``) and every file they ``<import>``, resolved inside the module only (a location that
   cannot be resolved is an item, never a guess); ``plan_context`` over all of them; files under the webapp root
   move to the resource root keeping their path below ``WEB-INF`` (a taken name gets the prefix ``webinf-``);
   ``<import resource>`` values that would no longer resolve after a move become ``classpath:`` locations;
   ``plan_web`` with the context's bean ids; carried dispatcher files get a free name; the application class, the
   registrations class and the merged ``application.properties``;
2. per other module: section 7 on every Spring XML file of its resource roots (``NOT_WEB`` comes from pomplan);
3. the whole tree: logback fixes, namespaces (section 8), ``MONGO_OPTIONAL``, one ``CONFIG_PATH`` item;
4. the poms (``plan_poms``) with ``PomFacts.datasource_moved``;
5. per web module whose registrations class registers a web.xml filter or a servlet on ``*.jsp`` / ``*.jspx``:
   the Tomcat safeguard classes of the ordinary flow (``_safeguards``, docs/INTERFACES.md "v2.1z-di"), decided
   after the pom plan because the embedded server is read from the poms as they will be.

Decisions where the document is silent or would break the run (*sbmig*):
- ``@ImportResource`` names only the root context files that no other file of the set imports: Spring loads an
  imported file through its ``<import>``, and loading it twice registers every bean twice (Boot refuses bean
  definition overriding by default);
- an unreadable ``web.xml`` stops the upgrade (``errors``): half a web module (Boot starters without the
  application class) would be worse than the project as uploaded;
- the same property key from two parts with different values: the first is written, item ``WEB_FOLLOWUP``.

``UpgradeOptions.generated_root`` (docs/INTERFACES.md "v2.1z-co"): that root pom is read only to find the
modules; it gets no edit (an edit touching it is an error), no module row, no item and no count, and the single
top pom it lists stands in wherever "the root pom" gives a name (``Tree.top_pom``: the application package).

Item texts (``what``): ``<reason>``, ``<reason>: <names>`` or names and counts, never a sentence; the report words
one sentence per code. The reason codes of this module are ``PIPELINE_REASONS``.

Walls: every project file is read through ``modules.safe_file`` (no symlinked directory, regular files) and
``contextxml.read_xml_bytes`` (size cap); a refused file is item ``UNREADABLE`` and is left alone. Walks are
sorted, bounded and never follow links. Item texts hold names and counts only."""
from __future__ import annotations

import dataclasses
import logging
import os
import posixpath
import re
import stat
from collections.abc import Callable, Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sbmig.analyze.pom_parser import pom_encoding
from sbmig.analyze.webxml import parse_web_xml
from sbmig.fwupgrade import contextxml, dispatcher, modules, pomplan, skeleton, transactions, webplan, xmlfix, xmlns
from sbmig.fwupgrade import model as model_mod
from sbmig.fwupgrade.model import (
    COUNT_KEYS,
    EDIT_DELETE,
    EDIT_MOVE,
    EDIT_WRITE,
    ITEM_CODES,
    ContextFile,
    DispatcherFile,
    Edit,
    Item,
    MergeFacts,
    Module,
    Prop,
    SpanEdit,
    Summary,
    UpgradeOptions,
    UpgradeResult,
)
from sbmig.restructure import tomcat_safeguards as tsg
from sbmig.restructure.pom_editor import PomEditor
from sbmig.restructure.webxml_registrations import CLASS_NAME, ClassInfo, RegistrationFacts, registration_record

log = logging.getLogger(__name__)

_MAX_ENTRIES = 200_000
_MAX_CONTEXT_FILES = 500
_ALWAYS_SKIP = (".git", ".sbmig")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_./*:\-]{1,200}$")
_JAVA_PACKAGE = re.compile(rb"^[ \t]*package[ \t]+([A-Za-z_][\w.]*)[ \t]*;", re.MULTILINE)
_ANNOTATED = re.compile(rb"@(?:[\w.]+\.)?Web(?:Servlet|Filter|Listener)\b")
_HTTP_SERVLET = re.compile(rb"\bextends\s+(?:[\w.]+\.)?HttpServlet\b")
_CLASSPATH_LITERAL = re.compile(rb'"classpath\*?:([^"\\\r\n]{1,300})"')
_VALUE_AFTER_EQ = re.compile(r"=\S")
# 이름만 담아야 하는 항목의 글. 쉼표로 나눈 이름, "이름: 개수", "+N more"만 된다
_NAME_LIST = re.compile(r"^(?:(?:[^\s,]+(?:: \d+)?|\+\d+(?: more)?)(?:, (?:[^\s,]+(?:: \d+)?|\+\d+(?: more)?))*)?$")
NAME_ONLY_CODES = ("XML_BEANS_KEPT", "CONFIG_PATH", "XMLNS", "MONGO_OPTIONAL")
# 이 모듈이 만드는 확인 항목의 사유 코드. ``what``은 ``<사유>`` 또는 ``<사유>: <이름>``이다
PIPELINE_REASONS = (
    "not-resolved",        # 모듈 안에서 찾지 못한 위치(classpath가 아닌 것). 그대로 두었다
    "outside-module",      # 모듈 안에 없는 classpath 위치. @ImportResource에 쓰인 그대로 넣었다
    "two-values",          # 두 부분이 같은 키를 다른 값으로 주었다. 처음 값을 썼다
    "already-set",         # 프로젝트의 application.properties가 이미 다른 값으로 정한 키
    "kept-as-context",     # 루트 컨텍스트 파일이기도 한 dispatcher 파일. 컨텍스트 파일로 남겼다
    "yaml-overridden",     # 같은 폴더의 application.yml / .yaml. 같은 키는 생성한 properties가 이긴다
    "missing",             # 읽으려던 파일이 없다
    "entry-limit",         # 트리의 항목이 너무 많아 뒤쪽은 보지 않았다
    "pattern-as-written",  # classpath 패턴 위치. 다른 모듈과 jar에도 맞을 수 있어 쓰인 그대로 가져왔다
    "imported-as-written", # 읽지 못한 루트 컨텍스트 파일. 내용을 고치지 않고 그대로 가져왔다
    "boot-app-present",    # 이미 Boot 애플리케이션 클래스가 있는 모듈의 web.xml. Spring Boot는 읽지 않는다
    "placeholder-location",  # ${…}가 있는 contextConfigLocation 위치. 쓰인 그대로 가져왔다. 항목에는 매개변수 이름만 쓴다
    "single-dispatcher",    # Spring Boot 애플리케이션이 된 웹 모듈. dispatcher 하나가 모든 주소를 받는다
    "annotated-controllers",  # 트리의 소스에 어노테이션 컨트롤러가 있다. Spring Boot가 그 주소를 연다
    "annotated-controllers-unchecked",  # 소스가 많아 어노테이션 컨트롤러가 있는지 다 보지 못했다
    "shape-may-open",       # Boot 방식 모듈의 프레임워크 버전이 Boot 라인을 넘어 올라간다. 웹 처리기가 기본으로 켜진다
    # 내장 Tomcat 보완 클래스(forward 뒤 응답 유지, 프로젝트 서블릿의 *.jsp). 이름은 필터, 서블릿, 패턴이다
    "keep-open-written",    # forward 뒤에도 응답을 열어 두는 클래스를 만들었다. 이름은 필터(세 개까지, 나머지는 +<n>)
    "keep-open-names-taken",  # 두 클래스 이름이 다 쓰여 있어 그 클래스를 만들지 못했다
    "context-xml-written",  # 외부 Tomcat이 읽는 META-INF/context.xml을 만들었다
    "context-xml-written-alone",  # 위와 같다. 다만 같은 일을 하는 클래스는 이름이 다 쓰여 있어 만들지 못했다
    "context-xml-class-changed",  # 위와 같다. 다만 같은 일을 하는 클래스가 실행 끝에 만든 그대로가 아니다(Orchestrator가 바꾼다)
    # 실행 끝에 사라진 보완 파일. 수정 루프 뒤에 결과에 없거나 하는 일을 잃은 것이다(Orchestrator가 넣는다)
    "keep-open-removed", "jsp-mapping-removed", "context-xml-removed",
    "context-xml-extend",   # 프로젝트의 META-INF/context.xml이 이미 있다. 고치지 않았다
    "jsp-mapping-written",  # 프로젝트 서블릿이 *.jsp 주소를 받게 하는 클래스를 만들었다. 이름은 서블릿, 그다음 패턴
    "jsp-mapping-names-taken",  # 두 클래스 이름이 다 쓰여 있어 그 클래스를 만들지 못했다
    "jsp-mapping-not-tomcat",   # 내장 서버가 Tomcat이 아니라 만들지 않았다
    "jsp-mapping-not-boot-4",   # Spring Boot 4가 아니라 만들지 않았다
)
# 보완 클래스를 만들지 못한 이유(tomcat_safeguards.server_block)의 사유 코드
_JSP_BLOCK_REASONS = {tsg.WHY_NOT_BOOT_4: "jsp-mapping-not-boot-4", tsg.WHY_NOT_TOMCAT: "jsp-mapping-not-tomcat"}
# 이 모듈이 UNREADABLE에 쓰는 코드. contextxml.UNREADABLE_REASONS와 위 코드에서 고른다
_READ_REASON = {"symbolic link": "not-regular-file", "not a regular file": "not-regular-file",
                "a parent of the path is not a folder": "not-regular-file", "missing": "missing"}


def upgradable_summary(root: Path, rules: Any, core_match: Callable[[str, str], bool],
                       generated_root: str = "") -> Summary:
    """프로젝트가 프레임워크를 쓰는지, 올릴 것이 있는지 판단한다. ``modules.upgradable_summary``와 같다.
    파일은 읽기만 한다. ``generated_root``의 임시 루트 pom은 모듈로 보지 않는다."""
    return modules.upgradable_summary(Path(root), rules, core_match, generated_root)


# ---------------------------------------------------------------------------
# 상태
# ---------------------------------------------------------------------------
def _join(d: str, rel: str) -> str:
    """폴더와 그 안의 경로를 잇는다. 폴더가 ``.``이거나 비어 있으면 프로젝트 루트라 앞에 붙이지 않는다."""
    rel = rel.strip("/")
    return rel if d in ("", ".") else (f"{d}/{rel}" if rel else d)


def _read_reason(why: str) -> str:
    """파일을 읽지 못한 이유를 사유 코드로 바꿔 반환한다. 모르는 이유는 ``cannot-read``다."""
    w = (why or "").strip()
    if w in contextxml.UNREADABLE_REASONS or w in PIPELINE_REASONS or w in modules.UNREADABLE_REASONS:
        return w
    return _READ_REASON.get(w, "cannot-read")


def _named(reason: str, label: str = "") -> str:
    """확인 항목의 글 ``<사유>: <이름>``을 만든다. 이름이 비어 있으면 사유만 반환한다."""
    return f"{reason}: {label}" if label else reason


def _placeholder_ok(loc: str) -> bool:
    """플레이스홀더가 있는 위치를 생성 Java에 그대로 써도 되면 True를 반환한다.
    줄바꿈과 제어 문자, 따옴표와 역슬래시가 없고 인증 정보로 보이는 것이 없어야 한다.
    비었거나 300자를 넘는 위치도 False다.

    The credential wall is `sbmig.fwconvert.datasource.may_carry_credentials` (a word for password / token / key,
    or an `@`), so `${db.password}` style names are never written."""
    from sbmig.fwconvert.datasource import may_carry_credentials
    t = (loc or "").strip()
    if not t or len(t) > 300 or any(ord(c) < 0x20 or ord(c) == 0x7F for c in t) or '"' in t or "\\" in t:
        return False
    try:
        return not may_carry_credentials(t)
    except Exception:  # noqa: BLE001 - 판단할 수 없으면 쓰지 않는다
        return False


def _safe_label(text: str) -> str:
    """프로젝트에서 읽은 이름이나 경로를 확인 항목에 그대로 써도 되는지 거른다. 써도 되면 그 글을 반환한다.
    비었거나, 200자를 넘거나, 경로에 쓰는 문자가 아닌 것이나 ``${…}``가 있으면 빈 문자열이다.
    그때 호출하는 쪽은 다른 이름을 쓰거나 이름 없이 항목을 남긴다."""
    t = (text or "").strip()
    return t if _SAFE_NAME.match(t) and "${" not in t else ""


class _Survey:
    """프로젝트 전체의 Spring XML을 한 번 읽어 모은 정보를 담는 클래스.
    기본 빈과 데이터소스 빈을 XML에서 지워도 되는지는 다른 모듈의 XML까지 봐야 정할 수 있다.

    docs/FW-UPGRADE.md sections 6 and 11: `parents` = every `parent` reference (and `<alias>` target) of every
    Spring XML file of the tree; `overrides` = a `PropertyOverrideConfigurer` / `<context:property-override>`
    exists in some file; `complete` = every `.xml` file of the modules could be decoded and parsed and the walk
    ended within its budget. `files` / `by_module` keep the parsed files for `plan_context(other_files=)` and the
    classes a module's kept XML uses (`boot.kept_class_libraries`)."""

    def __init__(self) -> None:
        self.parents: set[str] = set()
        self.overrides = False
        self.complete = True
        self.files: dict[str, ContextFile] = {}
        self.by_module: dict[str, list[str]] = {}
        self.own_classes: frozenset[str] = frozenset()   # 트리에 소스나 class 파일이 있는 빈 클래스
        self._tree: Any = None

    def tree(self) -> Any:
        """모은 정보를 컨텍스트 계획(``plan_context``)이 받는 ``TreeFacts``로 묶어 반환한다. 한 번만 만든다.
        XML을 모두 읽은 뒤에 호출해야 한다. 그 뒤에 바뀐 값은 들어가지 않는다."""
        if self._tree is None:
            more: dict[str, Any] = {}
            if "own_classes" in {f.name for f in dataclasses.fields(contextxml.TreeFacts)}:
                more["own_classes"] = self.own_classes
            self._tree = contextxml.TreeFacts(parents_named=frozenset(self.parents), overrides=bool(self.overrides),
                                              complete=bool(self.complete), **more)
        return self._tree


_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def _decoded_xml(data: bytes) -> bytes:
    """UTF-16으로 저장된 XML이면 UTF-8 바이트로 바꿔 반환한다. 그 밖에는 그대로 반환한다."""
    if data[:2] in _UTF16_BOMS or (len(data) > 3 and (data[1:2] == b"\x00" or data[:1] == b"\x00")):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            return data
        text = re.sub(r"""(<\?xml[^>]*encoding\s*=\s*)(["'])[^"']*\2""", r"\g<1>\g<2>UTF-8\g<2>", text, count=1)
        return text.lstrip("\ufeff").encode("utf-8")
    return data


def _override_present(cf: ContextFile, rules: Any) -> bool:
    """파일에 빈 이름으로 속성을 덮어쓰는 설정이 있으면 True를 반환한다."""
    return bool(contextxml.override_configurers(cf, rules))


_CLASS_FILE_EXTS = (".java", ".kt", ".groovy", ".class")


def _survey_walk(st: Any, mods: list[Module], budget: list[int],
                 class_files: list[str] | None = None) -> list[str]:
    """트리에서 모든 모듈의 ``.xml`` 파일을 찾는다. 빌드 산출물과 무시 폴더는 빼고 링크는 따라가지 않는다.
    ``files.skip_dirs``의 이름은 모듈 폴더 바로 아래에서만 뺀다. ``src`` 안에서는 빼지 않는다.
    ``class_files``를 주면 같은 걸음에서 소스와 class 파일(``.java`` 등)의 경로도 모은다. 파일은 열지 않는다."""
    from sbmig.core.workspace import is_build_output_path
    skip_names = set(st.rules.strs("files.skip_dirs"))
    ignored = _ignored(st.rules)
    module_dirs = {("" if m.dir in ("", ".") else m.dir) for m in mods}
    out: list[str] = []
    stack = [""]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(st.root / d if d else st.root) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            budget[0] -= 1
            if budget[0] < 0:
                return out
            rel = f"{d}/{e.name}" if d else e.name
            try:
                info = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode):
                in_src = "src" in rel.split("/")[:-1]
                if e.name in _ALWAYS_SKIP or any(rel == x or rel.startswith(x + "/") for x in ignored):
                    continue
                if not in_src and (is_build_output_path(rel + "/x", st.root) or
                                   (e.name in skip_names and d in module_dirs)):
                    continue
                stack.append(rel)
            elif stat.S_ISREG(info.st_mode) and e.name.lower().endswith(".xml") and e.name != "pom.xml":
                out.append(rel)
            elif class_files is not None and stat.S_ISREG(info.st_mode) and e.name.endswith(_CLASS_FILE_EXTS):
                class_files.append(rel)
    return sorted(out)


def _survey_xml(st: Any, mods: list[Module]) -> _Survey:
    """계획을 세우기 전에 트리의 모든 ``.xml`` 파일을 한 번 읽어 ``_Survey``를 만든다.
    읽지 못하거나 풀지 못한 XML 파일이 있거나 항목 수 상한에 걸리면 트리 사실이 완전하지 않다.

    One walk of the whole tree (`_survey_walk`, entry budget `_MAX_ENTRIES`): a resource folder the pom adds
    (`src/main/config`) or XML under `src/main/java` is seen. A UTF-16 file is decoded (BOM or NUL bytes) before
    parsing. The bytes stay in `_State.read`'s cache, so no plan reads a file from disk again; each file is
    parsed here and once more where it is planned."""
    sv = _Survey()
    budget = [_MAX_ENTRIES]
    class_files: list[str] = []
    bean_classes: set[str] = set()
    for rel in _survey_walk(st, mods, budget, class_files):
        data, why = st.read(rel)
        if data is None:
            if why != "missing":
                sv.complete = False                       # 읽지 못한 XML 안에 자식 빈이 있을 수 있다
            continue
        if posixpath.basename(rel) == "web.xml":
            bean_classes |= _web_xml_classes(data, rel)   # web.xml이 이름으로 부르는 필터, 서블릿, 리스너 클래스
        cf = contextxml.read_context(_decoded_xml(data), rel, st.rules)
        if not cf.ok:
            if cf.problem != "not-beans-root":
                sv.complete = False                       # 풀지 못한 XML이다
            continue
        sv.files[rel] = cf
        owner = _module_of(mods, rel)
        sv.by_module.setdefault(owner.dir if owner is not None else ".", []).append(rel)
        sv.parents |= set(contextxml.parent_refs(cf))
        bean_classes |= set(contextxml.kept_classes(cf))
        if not sv.overrides and _override_present(cf, st.rules):
            sv.overrides = True
    if budget[0] < 0:
        sv.complete = False
    sv.own_classes = _own_classes(bean_classes, class_files)
    return sv


def _web_xml_classes(data: bytes, rel: str) -> set[str]:
    """``web.xml``에 등록된 필터, 서블릿, 리스너의 클래스 이름을 모아 반환한다.
    이 가운데 프로젝트가 직접 만든 클래스를 가려내서 프레임워크 클래스로 잘못 보지 않게 한다.
    파일을 읽지 못하면 빈 집합이다. 읽지 못한 파일은 웹 모듈 계획이 따로 알린다.

    Candidates for `own_classes` (docs/FW-UPGRADE.md section 5.2: a project filter or servlet named like the
    framework's is the project's). Parsed with the same reader the web plan uses (`parse_web_xml`)."""
    try:
        model = parse_web_xml(_decoded(_decoded_xml(data)), rel)
    except Exception:  # noqa: BLE001 - 읽지 못한 web.xml은 웹 계획이 따로 알린다
        return set()
    out = {str(f.filter_class or "").strip() for f in model.filters}
    out |= {str(sv.servlet_class or "").strip() for sv in model.servlets}
    out |= {str(c or "").strip() for c in model.listeners}
    return {c for c in out if c}


def _own_classes(classes: Iterable[str], class_files: list[str]) -> frozenset[str]:
    """빈 클래스 가운데 트리에 그 클래스의 소스나 class 파일이 있는 것을 반환한다. 파일은 열지 않는다.

    docs/FW-UPGRADE.md section 6: what the tree builds itself is the project's, whatever its name. A file matches
    when its path without the extension ends, at a path-segment boundary, with `<package as folders>/<Outer>`
    (`a.b.Outer$Inner` and `a.b.Outer.Inner` look for `a/b/Outer`; a class without a package looks for the bare
    name). Files are indexed by their name once, so each class costs only the files of that name."""
    by_stem: dict[str, list[str]] = {}
    for rel in class_files:
        stem = posixpath.splitext(rel)[0]
        by_stem.setdefault(posixpath.basename(stem), []).append(stem)
    own: set[str] = set()
    for c in classes:
        name = str(c or "").strip().split("$", 1)[0]
        parts = [x for x in name.split(".") if x]
        if not parts or not all(re.fullmatch(r"[A-Za-z_][\w]*", x) for x in parts):
            continue
        for k in range(len(parts), 0, -1):            # a.b.Outer.Inner처럼 바깥 클래스가 마지막이 아닐 수 있다
            want = "/".join(parts[:k])
            if any(stem == want or stem.endswith("/" + want) for stem in by_stem.get(parts[k - 1], [])):
                own.add(str(c).strip())
                break
            if k < len(parts) and not parts[k - 1][:1].isupper():
                break                                     # 소문자로 시작하면 바깥 클래스가 아니라 패키지다
    return frozenset(own)


class _State:
    """업그레이드 계획을 세우는 동안의 상태를 담는 클래스. 쓸 파일, 옮길 파일, 지울 파일, 확인 항목, 개수를 모은다.
    디스크에는 쓰지 않는다. 각 단계는 이 상태로 읽어서 앞 단계가 바꾼 내용을 본다."""

    def __init__(self, root: Path, rules: Any):
        self.root = Path(root)
        self.rules = rules
        self.writes: dict[str, bytes] = {}
        self.moves: dict[str, tuple[str, bytes]] = {}
        self.deletes: set[str] = set()
        self.originals: dict[str, bytes] = {}
        self.items: list[Item] = []
        self._item_keys: set[tuple[str, str, str]] = set()   # 같은 항목을 두 번 넣지 않으려고 키를 모은다
        self.errors: list[str] = []
        self.counts: dict[str, int] = {k: 0 for k in COUNT_KEYS}
        self.kept_xml: list[str] = []
        self.handled: set[str] = set()          # 웹 모듈 단계가 이미 판단한 XML 파일
        self.web_datasource: dict[str, str] = {}  # 웹 모듈 폴더별 datasource 판단(moved, kept, none)
        self.xml_kept: set[str] = set()         # 읽고 남긴 Spring XML 파일(업그레이드 뒤의 경로)
        self.root_locations: dict[str, list[str]] = {}   # 웹 모듈별 web.xml의 컨텍스트 위치
        self.controller_seen: dict[tuple[str, ...], str] = {}   # 소스 폴더 묶음별 컨트롤러 검사 결과
        self.survey: _Survey | None = None      # 트리 전체의 Spring XML(7절 고침을 한 번에 정하는 범위)
        self.safeguards: list[_Safeguard] = []  # pom 계획 뒤에 내장 Tomcat 보완 클래스를 정할 웹 모듈
        self.web_xml: list[dict[str, Any]] = []   # 등록 클래스마다 경로와 등록 기록. 실행 끝에 살아 있는지 비교한다
        self.safeguard_files: list[dict[str, str]] = []   # 만든 보완 파일(종류, 경로, 빈 이름)
        self.app_roots: dict[str, list[str]] = {}  # 만든 애플리케이션 클래스마다 그 모듈의 리소스 폴더

    # ---- 항목 ----
    def item(self, code: str, file: str, what: str) -> None:
        """사람이 확인할 항목 하나를 남긴다. ``what``에는 이유 코드와 이름만 쓰고 설정값은 쓰지 않는다."""
        self.add_items([Item(code, file, what)])

    def add_items(self, items: Iterable[Item]) -> None:
        """항목을 차례대로 넣는다. 코드, 파일, 글이 같은 항목은 한 번만 넣는다. 키 집합으로 찾으므로 항목 수에 비례한다."""
        for it in items:
            key = (it.code, it.file, it.what)
            if key not in self._item_keys:
                self._item_keys.add(key)
                self.items.append(it)

    def rekey(self) -> None:
        """이미 넣은 항목의 파일 경로를 고친 뒤 호출한다. 그래야 같은 항목을 두 번 넣지 않는 검사가 계속 맞는다."""
        self._item_keys = {(x.code, x.file, x.what) for x in self.items}

    def count(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + int(n or 0)

    # ---- 읽기 ----
    def read(self, rel: str) -> tuple[bytes | None, str]:
        """프로젝트 파일을 읽어 (바이트, 문제)를 반환한다. 없으면 (None, "missing")이다.
        이번 계획에서 이미 바꾼 파일이면 바뀐 내용을 반환한다."""
        if rel in self.writes:
            return self.writes[rel], ""
        if rel in self.deletes or rel in self.moves:
            return None, "missing"
        if rel in self.originals:
            return self.originals[rel], ""             # 이미 읽은 파일은 다시 읽지 않는다
        path, why = modules.safe_file(self.root, rel)
        if path is None:
            return None, why
        data, problem = contextxml.read_xml_bytes(path, self.rules)
        if data is None:
            return None, problem or "not read"
        self.originals.setdefault(rel, data)
        return data, ""

    def on_disk(self, rel: str) -> bool:
        """경로에 무엇이든 이미 있으면 True를 반환한다. 링크도 있는 것으로 본다."""
        try:
            os.lstat(self.root / rel)
            return True
        except OSError:
            return False

    def taken(self, rel: str) -> bool:
        """지금까지의 편집을 적용하면 그 경로에 파일이 있게 되는지 확인한다.
        새 파일의 이름을 정할 때와 가져오는 파일이 실제로 있는지 볼 때 쓴다."""
        if rel in self.writes or any(d == rel for d, _ in self.moves.values()):
            return True
        if rel in self.deletes or rel in self.moves:
            return False
        return self.on_disk(rel)

    # ---- 쓰기 ----
    def write(self, rel: str, data: bytes) -> None:
        """파일 하나의 새 내용을 정한다. 원래 내용과 같으면 아무것도 하지 않는다."""
        if rel in self.moves or rel in self.deletes:
            raise ValueError(f"{rel}: written after it was moved or removed")
        for src, (dest, _d) in self.moves.items():
            if dest == rel:
                self.moves[src] = (dest, data)
                return
        orig = self.originals.get(rel)
        if orig is None and rel not in self.writes and self.on_disk(rel):
            got, _why = self.read(rel)
            orig = got
        if orig is not None and data == orig and rel not in self.writes:
            return
        self.writes[rel] = data

    def move(self, src: str, dest: str, data: bytes) -> None:
        """파일을 옮기면서 내용을 ``data``로 바꾸기로 정한다. ``src``에 쓰려던 내용은 버린다."""
        self.writes.pop(src, None)
        self.moves[src] = (dest, data)

    def delete(self, rel: str) -> None:
        self.writes.pop(rel, None)
        self.deletes.add(rel)

    def edits(self) -> list[Edit]:
        """모은 쓰기, 옮기기, 지우기를 경로 순서의 편집 목록으로 반환한다. 이 목록이 업그레이드 결과가 된다."""
        out = [Edit(EDIT_WRITE, p, d) for p, d in self.writes.items()]
        out += [Edit(EDIT_MOVE, s, d, dest) for s, (dest, d) in self.moves.items()]
        out += [Edit(EDIT_DELETE, p) for p in self.deletes]
        return sorted(out, key=lambda e: (e.path, e.kind))


# ---------------------------------------------------------------------------
# 트리 훑기
# ---------------------------------------------------------------------------
def _walk(root: Path, base: str, skip: set[str], budget: list[int], ignored: tuple[str, ...] = ()) -> list[str]:
    """``base`` 아래 일반 파일의 프로젝트 기준 경로를 이름 순서로 반환한다. 링크는 따라가지 않는다.
    ``ignored``에 있는 폴더(프로젝트 기준 경로)와 그 아래는 보지 않는다."""
    start = root / base if base not in ("", ".") else root
    if base not in ("", ".") and modules.safe_dir(root, base) is None:
        return []
    out: list[str] = []
    stack = [start]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        dirs: list[Path] = []
        for e in entries:
            budget[0] -= 1
            if budget[0] < 0:
                return out
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                rel_dir = Path(e.path).relative_to(root).as_posix()
                if e.name not in skip and not any(rel_dir == d or rel_dir.startswith(d + "/") for d in ignored):
                    dirs.append(Path(e.path))
            elif stat.S_ISREG(st.st_mode):
                out.append(Path(e.path).relative_to(root).as_posix())
        stack.extend(reversed(dirs))
    return out


def _skip(rules: Any) -> set[str]:
    """파일을 찾을 때 들어가지 않을 폴더 이름을 반환한다. 규칙의 ``files.skip_dirs``에 ``.git``과 ``.sbmig``를 더한다."""
    return set(rules.strs("files.skip_dirs")) | set(_ALWAYS_SKIP)


def _ignored(rules: Any) -> tuple[str, ...]:
    """이번 실행이 프로젝트의 일부로 보지 않는 폴더를 프로젝트 기준 경로로 반환한다. 이 폴더 안의 파일은 찾지 않는다.
    값은 규칙의 ``files.ignored_paths``이고 실행할 때 엔진이 채운다. 빈 튜플이면 뺄 폴더가 없다."""
    return tuple(p.strip("/") for p in rules.strs("files.ignored_paths") if p and p.strip("/"))


def _resource_roots(rules: Any, m: Any) -> list[str]:
    """모듈의 리소스 폴더(``files.resource_roots``)를 프로젝트 기준 경로로 반환한다. 규칙이 없으면 기본 폴더다."""
    roots = [r.strip("/") for r in (rules.strs("files.resource_roots") if rules is not None else [])] \
        or ["src/main/resources"]
    return [_join(m.dir, r) for r in roots]


# ---------------------------------------------------------------------------
# 웹 모듈
# ---------------------------------------------------------------------------
def _class_lookup(st: _State, source_dirs: list[str]) -> Callable[[str], ClassInfo | None]:
    """web.xml에 나온 클래스를 프로젝트 소스에서 찾는 함수를 반환한다. 패키지 경로로 바로 찾는다."""
    cache: dict[str, ClassInfo | None] = {}

    def lookup(fqcn: str) -> ClassInfo | None:
        if fqcn in cache:
            return cache[fqcn]
        outer = (fqcn or "").split("$", 1)[0]
        pkg, _, simple = outer.rpartition(".")
        found: ClassInfo | None = None
        if simple and re.fullmatch(r"[A-Za-z_$][\w$]*", simple) and re.fullmatch(r"[\w.]*", pkg):
            for sd in source_dirs:
                rel = _join(sd, "/".join([*pkg.split("."), f"{simple}.java"]) if pkg else f"{simple}.java")
                path, _why = modules.safe_file(st.root, rel)
                data = modules.read_capped(path, 4 * 1024 * 1024) if path is not None else None
                if data is None:
                    continue
                m = _JAVA_PACKAGE.search(data[:65536])
                if (m.group(1).decode("ascii", "replace") if m else "") != pkg:
                    continue
                found = ClassInfo(path=rel, annotated=bool(_ANNOTATED.search(data)),
                                  http_servlet="$" not in fqcn and bool(_HTTP_SERVLET.search(data)))
                break
        cache[fqcn] = found
        return found
    return lookup


def _class_source(st: _State, source_dirs: list[str]) -> Callable[[str], bytes | None]:
    """클래스 이름으로 프로젝트의 .java 파일 내용을 돌려주는 함수를 반환한다. 찾지 못하면 None이다.
    모듈 안의 일반 파일만 읽고 크기는 4 MiB까지다. 패키지 선언이 다르면 그 파일이 아니다.

    For `webplan.plan_web(source=)` (it fills `MergeFacts.servlet_config_aware`). The same walls as
    `_class_lookup`: `modules.safe_file` (regular files under the project, no link) and `read_capped`."""
    cache: dict[str, bytes | None] = {}

    def source(fqcn: str) -> bytes | None:
        if fqcn in cache:
            return cache[fqcn]
        outer = (fqcn or "").split("$", 1)[0]
        pkg, _, simple = outer.rpartition(".")
        found: bytes | None = None
        if simple and re.fullmatch(r"[A-Za-z_$][\w$]*", simple) and re.fullmatch(r"[\w.]*", pkg):
            for sd in source_dirs:
                rel = _join(sd, "/".join([*pkg.split("."), f"{simple}.java"]) if pkg else f"{simple}.java")
                path, _why = modules.safe_file(st.root, rel)
                data = modules.read_capped(path, 4 * 1024 * 1024) if path is not None else None
                if data is None:
                    continue
                m = _JAVA_PACKAGE.search(data[:65536])
                if (m.group(1).decode("ascii", "replace") if m else "") != pkg:
                    continue
                found = data
                break
        cache[fqcn] = found
        return found
    return source


def _find_in_roots(st: _State, roots: list[str], rel: str) -> str:
    """리소스 폴더들에서 ``rel``을 찾아 프로젝트 기준 경로를 반환한다. 없으면 첫 폴더 기준 경로를 반환한다."""
    rel = posixpath.normpath(rel.lstrip("/"))
    for r in roots:
        cand = _join(r, rel)
        if st.taken(cand):
            return cand
    return _join(roots[0], rel)


def _leaves(rel: str) -> bool:
    """정리한 상대 경로가 기준 폴더 밖으로 나가거나 쓸 수 없는 꼴이면 True를 반환한다."""
    return not rel or rel in (".", "..") or rel.startswith("../") or rel.startswith("/") or "\\" in rel \
        or "\x00" in rel


_WILDCARD = re.compile(r"[*?]")


def _ant_regex(pattern: str) -> re.Pattern[str]:
    """Spring의 경로 패턴(``*``, ``?``, ``**``)을 정규식으로 바꿔 반환한다. ``**``는 폴더 여러 단계다."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:[^/]*/)*")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _matches(st: _State, base: str, pattern: str) -> list[str]:
    """``base`` 폴더 아래에서 패턴에 맞는 파일의 프로젝트 기준 경로를 이름 순서로 반환한다. 링크는 따라가지 않는다.
    패턴의 앞쪽 고정된 폴더부터만 훑는다."""
    parts = pattern.split("/")
    fixed: list[str] = []
    for part in parts[:-1]:
        if _WILDCARD.search(part):
            break
        fixed.append(part)
    start = _join(base, "/".join(fixed)) if fixed else base
    rx = _ant_regex(pattern)
    budget = [20_000]
    found = []
    for rel in _walk(st.root, start, _skip(st.rules), budget, _ignored(st.rules)):
        under = rel[len(base) + 1:] if base not in ("", ".") else rel
        if rx.match(under):
            found.append(rel)
    return sorted(found)


def _resolve_all(st: _State, m: Module, roots: list[str], importer: str | None, loc: str) -> tuple[list[str], str]:
    """컨텍스트 위치 하나를 모듈 안의 프로젝트 기준 경로 목록으로 바꾸고 (경로 목록, 결과)를 반환한다.
    결과는 ``ok``, ``outside-module``(모듈 안에 없는 classpath 위치), ``not-resolved``(그 밖에 판단할 수 없는 위치)다.
    ``importer``가 없으면 web.xml의 값이다. 이때 접두사 없는 경로는 webapp 루트 기준이다.
    패턴이 아닌 경로는 파일이 없어도 그 경로를 반환한다. 패턴은 맞는 파일을 모두 반환한다."""
    r = (loc or "").strip()
    if not r or "${" in r or "#{" in r:
        return [], "not-resolved"
    for pre in ("classpath*:", "classpath:"):
        if r.startswith(pre):
            tail = posixpath.normpath(r[len(pre):].lstrip("/"))
            if _leaves(tail):
                return [], "not-resolved"
            if _WILDCARD.search(tail):
                hits = [h for root in roots for h in _matches(st, root, tail)]
                return (sorted(dict.fromkeys(hits)), "ok") if hits else ([], "outside-module")
            for root in roots:
                cand = _join(root, tail)
                if st.taken(cand):
                    return [cand], "ok"
            return [], "outside-module"
    if ":" in r.split("/", 1)[0]:
        return [], "not-resolved"                       # file:, http: 같은 다른 위치
    in_webapp = bool(m.webapp) and (importer is None or importer.startswith(m.webapp + "/"))
    if r.startswith("/") or importer is None:
        tail = posixpath.normpath(r.lstrip("/"))
        if _leaves(tail):
            return [], "not-resolved"
        base = m.webapp if in_webapp else roots[0]
        if _WILDCARD.search(tail):
            hits = _matches(st, base, tail)
            return (hits, "ok") if hits else ([], "not-resolved")
        if in_webapp:
            return [_join(m.webapp, tail)], "ok"
        for root in roots:
            cand = _join(root, tail)
            if st.taken(cand):
                return [cand], "ok"
        return [_join(roots[0], tail)], "ok"
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(importer), r))
    mbase = m.dir if m.dir not in ("", ".") else ""
    if _leaves(joined) or (mbase and not joined.startswith(mbase + "/")):
        return [], "not-resolved"
    if _WILDCARD.search(joined):
        d = posixpath.dirname(importer)
        hits = _matches(st, d, posixpath.normpath(r)) if d else []
        return (hits, "ok") if hits else ([], "not-resolved")
    return [joined], "ok"


def _resource_rel(roots: list[str], path: str) -> str | None:
    """리소스 폴더 안의 경로면 그 폴더 기준 경로를 반환한다. 아니면 None이다."""
    for r in roots:
        if path.startswith(r + "/"):
            return path[len(r) + 1:]
    return None


def _moved_name(st: _State, roots: list[str], m: Module, path: str, used: set[str]) -> str:
    """webapp 아래 컨텍스트 파일이 옮겨 갈 리소스 경로를 정한다. WEB-INF 아래의 경로는 그대로 둔다.
    이미 있는 이름이면 파일 이름 앞에 ``webinf-``를 붙인다."""
    under = path[len(m.webapp) + 1:] if m.webapp and path.startswith(m.webapp + "/") else posixpath.basename(path)
    under = under.removeprefix("WEB-INF/")
    base = roots[0]
    cand = _join(base, under)
    d, name = posixpath.split(under)
    i = 1
    while cand in used or st.taken(cand):
        prefix = "webinf-" if i == 1 else f"webinf{i}-"
        cand = _join(base, posixpath.join(d, prefix + name) if d else prefix + name)
        i += 1
    used.add(cand)
    return cand


def _decoded(data: bytes) -> str:
    """XML 바이트를 선언된 인코딩으로 읽는다. 읽지 못하면 UTF-8로 읽고 깨진 문자는 바꿔 넣는다."""
    try:
        return data.decode(pom_encoding(data))
    except (UnicodeDecodeError, LookupError):
        return data.decode("utf-8", "replace")


def _dispatchers(st: _State, m: Module, roots: list[str], model: Any) -> list[DispatcherFile]:
    """web.xml에 등록된 DispatcherServlet마다 그 컨텍스트 XML을 찾아 읽는다.
    파일이 없으면 모양이 ``missing``인 결과를 넣는다. 위치를 찾지 못하면 확인 항목만 남기고 건너뛴다.
    파일이 있는데 읽지 못하면 ``st.errors``에 남겨 업그레이드를 멈춘다. 그 서블릿이 받던 주소를 알 수 없기 때문이다."""
    out: list[DispatcherFile] = []
    # Spring Boot에서 그 dispatcher가 받는 주소 패턴이다. 접두어 하나뿐인 dispatcher는 /*다(webplan과 같은 값)
    by_name = webplan.boot_patterns(model, st.rules)

    def read(data: bytes, path: str, servlet: str) -> DispatcherFile:
        # 같은 서블릿의 파일은 모두 같은 패턴을 받는다
        return dispatcher.read_dispatcher(data, path, servlet, st.rules, patterns=by_name.get(servlet, []),
                                          **_tree_kw(st, dispatcher.read_dispatcher), **_own_kw(st))
    for servlet, loc in webplan.dispatcher_servlets(model, st.rules):
        paths, state = _resolve_all(st, m, roots, None, loc)
        if not paths:
            st.item("WEB_FOLLOWUP", m.web_xml, _named(state, _safe_label(loc) or _safe_label(servlet)))
            continue
        for path in paths:
            data, why = st.read(path)
            if data is None and why == "missing":
                out.append(read(b"", path, servlet))
                continue
            d = (DispatcherFile(servlet=servlet, path=path, shape="unreadable", problem=_read_reason(why))
                 if data is None else read(data, path, servlet))
            if d.shape == "unreadable":
                # 읽지 못한 dispatcher 파일의 주소는 모르는 채로 둘 수 없다. 업그레이드를 멈춘다
                name = _safe_label(path) or "(dispatcher file)"
                st.errors.append(f"the dispatcher file {name} could not be read ({_read_reason(d.problem)}); its "
                                 "addresses cannot be kept, so the framework was not upgraded")
            out.append(d)
    return out


def _context_extras(st: _State, m: Module, files: list[ContextFile],
                    dispatchers: list[DispatcherFile]) -> dict[str, Any]:
    """``plan_context``에 넘길 추가 인수를 만든다. 트리의 다른 Spring XML 파일(``other_files``)과 트리 사실이다.

    `other_files` = this module's dispatcher files and every other Spring XML file of the TREE (every module) that
    is not one of this plan's root files: a reference to a core bean or the datasource there keeps it
    (docs/FW-UPGRADE.md sections 6.1 and 6.3). Keywords are passed only when the callee declares them."""
    out: dict[str, Any] = {}
    roots = {f.path for f in files}
    if _names_keyword(contextxml.plan_context, "other_files"):
        sv = st.survey
        other: list[ContextFile] = []
        for d in dispatchers:
            data, _why = st.read(d.path)
            if data and d.path not in roots:
                other.append(contextxml.read_context(data, d.path, st.rules))
        seen = roots | {o.path for o in other}
        for rel, cf in (sv.files.items() if sv is not None else []):
            if rel not in seen:
                other.append(cf)
                seen.add(rel)
        out["other_files"] = other
    out.update(_tree_kw(st, contextxml.plan_context))
    return out


def _own_kw(st: _State) -> dict[str, Any]:
    """``read_dispatcher``에 더 넘길 인수를 만든다. 프로젝트가 직접 만든 클래스 목록(``own_classes``)이다.
    프로젝트 전체를 아직 읽지 않았거나 그 함수가 이 인수를 받지 않으면 빈 dict다."""
    sv = st.survey
    if sv is None or not _names_keyword(dispatcher.read_dispatcher, "own_classes"):
        return {}
    return {"own_classes": sv.own_classes}


def _tree_kw(st: _State, fn: Callable[..., Any]) -> dict[str, Any]:
    """프로젝트 전체에서 모은 정보를 ``fn``에 넘길 ``tree`` 인수로 만들어 반환한다.
    프로젝트 전체를 아직 읽지 않았거나 ``fn``이 ``tree``를 받지 않으면 빈 dict다. 그대로 펼쳐 넘기면 된다."""
    sv = st.survey
    if sv is None or not _names_keyword(fn, "tree"):
        return {}
    facts = sv.tree()
    return {"tree": facts} if facts is not None else {}


def _names_keyword(fn: Callable[..., Any], name: str) -> bool:
    """함수가 이 이름의 매개변수를 직접 받으면 True다. ``**kwargs``만 받는 함수는 False다."""
    import inspect
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


class _Roots:
    """웹 모듈 하나의 루트 컨텍스트 파일을 읽은 결과를 담는 클래스.

    `files` are the context files looked at; `tops` the files no other file of the set imports; `imports` per file the `(resource as written, project path)` pairs resolved inside the module;
    `carried` classpath root locations that match nothing inside the module (imported as written); `unknown` =
    some root location or import could not be looked at, so the "no datasource" exclusion is not written;
    `incomplete` = part of the context cannot be seen (a classpath pattern, an unresolved root location, an
    unreadable root file imported as written): `plan_context(..., complete=False)`."""

    def __init__(self) -> None:
        self.files: list[ContextFile] = []
        self.tops: list[str] = []
        self.imports: dict[str, list[tuple[str, str]]] = {}
        self.carried: list[str] = []
        self.unknown = False
        self.incomplete = False                 # 컨텍스트의 일부가 보이지 않는다(plan_context의 complete=False)
        self.unreadable: dict[str, str] = {}    # 읽지 못한 파일과 그 이유 코드


def _context_files(st: _State, m: Module, roots: list[str], locations: list[str]) -> _Roots:
    """루트 컨텍스트 파일과 그 파일이 가져오는 파일을 모두 읽는다.
    패턴은 모듈 안에서 맞는 파일을 모두 찾는다. 모듈 안에 없는 classpath 위치는 쓰인 그대로 가져오고 항목을 남긴다.
    그 밖에 찾지 못한 위치는 항목으로 남기고 datasource 상태를 모르는 것으로 본다."""
    out = _Roots()
    tops: list[str] = []
    for name in st.rules.strs("files.context_names") or ["applicationContext.xml"]:
        for r in roots:
            p = _join(r, name)
            if st.taken(p) and p not in tops:
                tops.append(p)
    extra: list[str] = []                       # 패턴이 모듈 안에서 맞은 파일. 읽고 고치지만 이름으로 다시 가져오지 않는다
    for k, loc in enumerate(locations):
        if "${" in loc:
            # 플레이스홀더가 있는 위치는 실행 때 정해진다. 검사를 통과하면 쓰인 그대로 가져오고 위치 글은 항목에 쓰지 않는다
            out.unknown = out.incomplete = True
            if _placeholder_ok(loc):
                out.carried.append(loc.strip())
                st.item("WEB_FOLLOWUP", m.web_xml, _named("placeholder-location", "contextConfigLocation"))
                # 플레이스홀더를 *로 본 패턴에 맞는 모듈 안 파일은 패턴과 같이 읽고 옮기지 않고 고친다
                as_pattern = re.sub(r"\$\{[^}]*\}", "*", loc.strip())
                if as_pattern.startswith("classpath") and "${" not in as_pattern:
                    hits, _state = _resolve_all(st, m, roots, None, as_pattern)
                    extra += [p for p in hits if st.taken(p) and p not in extra]
            else:
                st.item("WEB_FOLLOWUP", m.web_xml, _named("not-resolved", "contextConfigLocation"))
            continue
        paths, state = _resolve_all(st, m, roots, None, loc)
        paths = [p for p in paths if st.taken(p)]
        label = _safe_label(loc)
        if loc.strip().startswith("classpath") and _WILDCARD.search(loc) and label:
            # classpath 패턴은 다른 모듈과 jar에도 맞을 수 있다. 쓰인 그대로 가져오고 datasource 상태는 모른다
            out.carried.append(label)
            st.item("WEB_FOLLOWUP", m.web_xml, _named("pattern-as-written", label))
            out.unknown = True
            out.incomplete = True
            extra += [p for p in paths if p not in extra]
            continue
        if not paths:
            if state == "outside-module" and label and label.startswith("classpath"):
                out.carried.append(label)
            st.item("WEB_FOLLOWUP", m.web_xml, _named(state if state != "ok" else "not-resolved",
                                                      label or "contextConfigLocation"))
            out.unknown = True
            out.incomplete = True
            continue
        tops += [p for p in paths if p not in tops]
    seen: set[str] = set()
    todo = list(tops) + [p for p in extra if p not in tops]
    while todo and len(seen) < _MAX_CONTEXT_FILES:
        p = todo.pop(0)
        if p in seen:
            continue
        seen.add(p)
        data, why = st.read(p)
        if data is None:
            out.files.append(ContextFile(path=p, ok=False, problem=_read_reason(why)))
            out.unreadable[p] = _read_reason(why)
            out.unknown = out.incomplete = True
            continue
        cf = contextxml.read_context(data, p, st.rules)
        out.files.append(cf)
        if not cf.ok:
            out.unreadable[p] = "structure"
            out.unknown = out.incomplete = True
        out.imports[p] = []
        for r in cf.imports:
            targets, state = _resolve_all(st, m, roots, p, r)
            targets = [t for t in targets if st.taken(t)]
            if not targets:
                out.unknown = True
                if state != "outside-module":            # classpath의 다른 모듈 파일은 쓰인 그대로 둔다
                    st.item("WEB_FOLLOWUP", p, _named("not-resolved", _safe_label(r)))
                continue
            for t in targets:
                out.imports[p].append((r, t))
                if t not in seen:
                    todo.append(t)
    imported = {t for lst in out.imports.values() for _r, t in lst}
    out.tops = [p for p in tops if p not in imported]
    return out


def _kept_root_files(ctx: _Roots, cplan: Any, readable: set[str]) -> list[ContextFile]:
    """모듈 안에 남는 루트 컨텍스트 파일을 읽은 순서대로 반환한다. 패턴으로 찾은 모듈 안 파일도 넣는다.
    계획이 지우는 파일과 읽지 못해 그대로 가져온 파일은 넣지 않는다.

    `ctx.files` holds only files inside the module (exact names, in-module pattern matches, their imports); files
    of other modules and jars are never read, so they stay unknown (docs/FW-UPGRADE.md section 5.1)."""
    return [f for f in ctx.files
            if f.ok and f.path in readable and f.path not in ctx.unreadable and f.path not in cplan.deleted]


def _planned_file(st: _State, f: ContextFile, cplan: Any) -> ContextFile:
    """컨텍스트 파일을 계획된 새 내용으로 다시 읽어 반환한다. 내용이 바뀌지 않으면 받은 것을 그대로 반환한다."""
    data = cplan.files.get(f.path, f.data)
    return f if data == f.data else contextxml.read_context(data, f.path, st.rules)


def _merge_facts(st: _State, kept: list[ContextFile], cplan: Any) -> MergeFacts:
    """남는 루트 컨텍스트 파일에서 빈 클래스와 프록시 요소를 모아 ``MergeFacts``를 만든다.
    파일의 계획된 내용을 읽는다. 계획이 지우는 빈은 세지 않는다.

    `contextxml.bean_classes` gives top-level beans only (an inner bean is no injection candidate). `mvc_view` / `servlet_config_aware` are
    the web planner's to fill (docs/FW-UPGRADE.md section 5.1)."""
    classes: set[str] = set()
    proxying: list[str] = []
    for f in kept:
        cf = _planned_file(st, f, cplan)
        try:
            classes.update(contextxml.bean_classes(cf))
            proxying += [x for x in contextxml.proxying_elements(cf, st.rules) if x not in proxying]
        except Exception:  # noqa: BLE001 - 한 파일을 읽지 못해도 나머지 사실은 모은다
            continue
    return MergeFacts(root_classes=frozenset(classes), root_proxying=tuple(proxying))


_SCAN_FILES = 20_000                     # 컨트롤러를 찾으며 볼 .java 파일 수 상한
_SCAN_BYTES = 64 * 1024 * 1024           # 컨트롤러를 찾으며 읽을 바이트 수 상한
_SCAN_FILE_CAP = 4 * 1024 * 1024


def _controller_regex(rules: Any) -> re.Pattern[bytes]:
    """컨트롤러 어노테이션을 찾는 정규식을 만든다. 규칙에 목록이 없으면 ``Controller``와 ``RestController``다."""
    words = [w for w in (rules.strs("web.controller_annotations") or []) if re.fullmatch(r"[A-Za-z_]\w*", w)]
    words = words or ["Controller", "RestController"]
    alt = "|".join(re.escape(w) for w in words)
    return re.compile(rb"@(?:[A-Za-z_][\w$]*\.)*(?:" + alt.encode() + rb")(?![\w$])")


def _has_controller(st: _State, dirs: list[str]) -> str:
    """모듈의 main 소스에 컨트롤러 어노테이션(``web.controller_annotations``)이 붙은 클래스가 있는지 본다.
    찾으면 ``yes``, 없으면 ``no``다. 처음 찾으면 멈춘다. 상한에 걸리거나 너무 큰 파일을 만나면 ``unchecked``다.

    Same walls as `_class_source`: `_walk` (no link, regular files only, entry budget), `modules.safe_file`,
    `read_capped`. A simple name or a fully qualified one matches; `@ControllerAdvice` does not."""
    pat = _controller_regex(st.rules)
    files_left, bytes_left = _SCAN_FILES, _SCAN_BYTES
    for d in dirs:
        budget = [_MAX_ENTRIES]
        rels = [r for r in _walk(st.root, d, _skip(st.rules), budget, _ignored(st.rules)) if r.endswith(".java")]
        if budget[0] < 0:
            return "unchecked"                            # 다 보지 못했다
        for rel in rels:
            files_left -= 1
            if files_left < 0:
                return "unchecked"
            path, _why = modules.safe_file(st.root, rel)
            if path is None:
                continue
            data = modules.read_capped(path, _SCAN_FILE_CAP)
            if data is None:
                return "unchecked"                        # 너무 큰 파일은 읽지 않는다
            bytes_left -= len(data)
            if bytes_left < 0:
                return "unchecked"
            if pat.search(data):
                return "yes"
    return "no"


def _single_dispatcher_items(st: _State, props: str, source_dirs: list[str]) -> None:
    """웹 모듈이 Boot 애플리케이션이 되면서 열릴 수 있는 주소를 확인 항목으로 알린다.
    이제 dispatcher 하나가 모든 주소를 받는다는 항목은 항상 남긴다.
    소스에 어노테이션 컨트롤러가 있으면 그 주소가 열린다는 항목도 남긴다. 소스를 다 보지 못했으면 그렇다고 알린다.

    docs/FW-UPGRADE.md section 5.1: one dispatcher on `/` now serves everything, so `single-dispatcher` (no names)
    is written for every converted web module. `annotated-controllers` when the main sources of ANY module of the
    tree hold a class annotated with one of `web.controller_annotations` (however it becomes a bean; no scan
    element needed); `annotated-controllers-unchecked` when the source scan stopped at its budget. The scan of a
    set of folders runs once."""
    st.item("WEB_FOLLOWUP", props, "single-dispatcher")
    key = tuple(source_dirs)
    if key not in st.controller_seen:
        st.controller_seen[key] = _has_controller(st, source_dirs)
    seen = st.controller_seen[key]
    if seen == "yes":
        st.item("WEB_FOLLOWUP", props, "annotated-controllers")
    elif seen == "unchecked":
        st.item("WEB_FOLLOWUP", props, "annotated-controllers-unchecked")


_WELCOME_ENTRIES = 50_000                # 환영 파일을 찾으며 볼 항목 수 상한


def _welcome_files(st: _State, m: Module, names: list[str], budget: int = _WELCOME_ENTRIES) -> tuple[list[str], bool]:
    """웹 루트와 그 아래 폴더에서 환영 파일 이름에 맞는 일반 파일의 웹 루트 기준 경로를 정렬해 반환한다.
    ``WEB-INF``와 ``META-INF``는 보지 않는다. 항목 수 상한에서 멈추면 두 번째 값이 True다.

    For `webplan.plan_web(welcome=, welcome_truncated=)` (docs/FW-UPGRADE.md section 5.2). A name of the list may hold a sub-path:
    a file matches when its path equals the entry or ends with `/` + the entry. Walls of `_walk`: no link, regular
    files only, `files.skip_dirs` and the workspace's ignored paths."""
    if not m.webapp:
        return [], False
    wanted = [n.strip().strip("/") for n in names if n and n.strip().strip("/")]
    if not wanted:
        return [], False
    left = [budget]
    rels = _walk(st.root, m.webapp, _skip(st.rules) | {"WEB-INF", "META-INF"}, left, _ignored(st.rules))
    truncated = left[0] < 0
    out = []
    for rel in rels:
        under = rel[len(m.webapp) + 1:] if rel.startswith(m.webapp + "/") else rel
        top = under.split("/", 1)[0].upper()
        if top in ("WEB-INF", "META-INF"):
            continue
        if any(under == w or under.endswith("/" + w) for w in wanted):
            out.append(under)
    return sorted(out), truncated


def _rewrite_imports(st: _State, data: bytes, path: str, new_path: str, imports: list[tuple[str, str]],
                     dest: dict[str, str], roots: list[str]) -> bytes:
    """옮긴 파일이나 옮긴 파일을 가리키는 ``<import>``가 옮긴 뒤에도 같은 파일을 가리키도록 고친다.
    고쳐야 할 import는 ``classpath:`` 위치로 바꾼다. 나머지 바이트는 그대로 둔다."""
    if path == new_path and not any(t in dest for _r, t in imports):
        return data
    doc, _problem = contextxml.parse_xml(data, st.rules)
    if doc is None or not contextxml.beans_root(doc):
        return data
    by_resource: dict[str, str] = {}
    multi: set[str] = set()
    for r, t in imports:
        if r.strip() in by_resource and by_resource[r.strip()] != t:
            multi.add(r.strip())
        by_resource.setdefault(r.strip(), t)
    for r in multi:
        by_resource.pop(r, None)                        # 패턴이 여러 파일에 맞으면 고치지 않는다
    edits = []
    for d in contextxml.declarations(doc, path, st.rules):
        if d.bean.element != "import" or d.el.ns != doc.root.ns:
            continue
        a = d.el.attr("resource")
        if a is None:
            continue
        target = by_resource.get(a.value.strip())
        if target is None:
            continue
        new_target = dest.get(target, target)
        rel = _resource_rel(roots, new_target)
        if rel is None:
            continue                                    # 리소스 폴더 밖에 남는 파일은 classpath로 가리킬 수 없다
        if path == new_path and target == new_target:
            continue
        edits.append(SpanEdit(a.vstart, a.vend, contextxml.xml_attr_bytes("classpath:" + rel,
                                                                                     doc.encoding)))
    return contextxml.apply_spans(data, edits) if edits else data


def _merge_props(st: _State, rel: str, groups: list[list[Prop]]) -> None:
    """속성을 합쳐 application.properties에 덧붙인다. 같은 키를 다른 값으로 두 번 주면 처음 것을 쓴다."""
    props: list[Prop] = []
    seen: dict[str, str] = {}
    for g in groups:
        for p in g:
            if not p.key:
                continue
            if p.key in seen:
                if seen[p.key] != p.value:
                    st.item("WEB_FOLLOWUP", rel, _named("two-values", _safe_label(p.key)))
                continue
            seen[p.key] = p.value
            props.append(p)
    if not props:
        return
    existing, why = st.read(rel)
    if existing is None and why != "missing":
        st.errors.append(f"{rel}: cannot be read ({why}); the properties of the upgrade were not merged")
        return
    for key in skeleton.conflicting_keys(existing, props):
        st.item("WEB_FOLLOWUP", rel, _named("already-set", _safe_label(key)))
    have = skeleton.defined_keys(existing or b"")
    new = skeleton.merge_properties(existing, props)
    st.count("properties", sum(1 for p in props if p.key not in have))
    if existing is None or new != existing:
        st.write(rel, new)
    # 같은 폴더의 YAML 설정은 같은 키에서 properties에 진다. 그 사실을 알린다
    folder = posixpath.dirname(rel)
    for name in ("application.yml", "application.yaml"):
        yml = _join(folder, name)
        if st.taken(yml):
            st.item("WEB_FOLLOWUP", yml, _named("yaml-overridden", name))


# 트랜잭션 자동 설정을 끄는 줄의 설명. 데이터소스 자동 설정도 함께 끄면 둘을 한 줄로 말한다
TX_EXCLUDE_COMMENT = "트랜잭션 관리자가 여럿이라 XML의 tx:annotation-driven 선언을 쓰도록 트랜잭션 자동 설정을 끈다"
BOTH_EXCLUDE_COMMENT = ("DataSource 빈이 없어서 datasource 자동 설정을 끄고, 트랜잭션 관리자가 여럿이라 XML의 "
                        "tx:annotation-driven 선언을 쓰도록 트랜잭션 자동 설정을 끈다")


def _exclude_value(st: _State, rel: str, groups: list[list[Prop]]) -> str | None:
    """``spring.autoconfigure.exclude``에 이미 정해진 값을 반환한다. 기존 파일이 이기고, 그다음은 앞선 묶음이다.
    정해진 값이 없으면 None이다."""
    existing, _why = st.read(rel)
    have = skeleton.property_value(existing, skeleton.EXCLUDE_KEY)
    if have is not None:
        return have
    for g in groups[:-1]:
        for p in g:
            if p.key == skeleton.EXCLUDE_KEY:
                return p.value
    return None


def _transaction_props(st: _State, rel: str, groups: list[list[Prop]], tx: Any) -> list[Prop]:
    """트랜잭션 관리자가 여럿일 때 XML의 선언을 계속 쓰도록 자동 설정을 끄는 속성을 더한다.
    속성 묶음 가운데 마지막 것에 더해 반환하고, 무엇을 했는지 확인 항목을 남긴다. 할 일이 없으면 받은 묶음 그대로다.
    프로젝트가 같은 키를 이미 정했으면 덮어쓰지 않고 항목으로만 알린다.

    docs/FW-UPGRADE.md section 6.4. Nothing to do: the last group is returned as it is (byte-identical result).
    ``spring.autoconfigure.exclude`` is one key: with the "no datasource" exclusion in the group the result is one
    property, its classes first. When the key is already set elsewhere (the project's file, an earlier group) with
    a value that lacks a class of ours, nothing is written for it and the item says ``declaration-replaced``; a
    value that already holds every class keeps the declaration (``declaration-kept``)."""
    last = list(groups[-1])
    if not tx.reason:
        return last
    reason = tx.reason
    if tx.excludes:
        have = _exclude_value(st, rel, groups)
        if have is not None:
            present = {x.strip() for x in have.split(",") if x.strip()}
            reason = "declaration-kept" if all(c in present for c in tx.excludes) else "declaration-replaced"
        else:
            mine = next((p for p in last if p.key == skeleton.EXCLUDE_KEY), None)
            if mine is None:
                last.append(Prop(skeleton.EXCLUDE_KEY, ",".join(tx.excludes), TX_EXCLUDE_COMMENT))
            else:
                classes = [x.strip() for x in mine.value.split(",") if x.strip()]
                classes += [c for c in tx.excludes if c not in classes]
                last[last.index(mine)] = Prop(skeleton.EXCLUDE_KEY, ",".join(classes), BOTH_EXCLUDE_COMMENT)
    st.item(transactions.ITEM_CODE, tx.file or rel, tx.what(reason))
    return last


def _xml_import_props(rules: Any) -> list[Prop]:
    """XML을 가져오는 애플리케이션에 넣을 속성(``boot.xml_import_props``)을 반환한다.
    예전 Spring처럼 같은 이름의 빈 정의는 나중 것이 이긴다."""
    table = rules.get("boot.xml_import_props", None) or {}
    props = [Prop(str(k), str(v)) for k, v in table.items()] if isinstance(table, dict) else []
    if props:
        props[0].comment = "XML 빈 정의를 예전처럼 읽는다. 같은 이름의 빈은 나중 정의가 이긴다"
    return props


def _switch_offs(rules: Any, present: tuple[str, ...] = ()) -> list[Prop]:
    """프레임워크의 웹 처리기 가운데 프로젝트에 없던 모양을 끄는 속성을 반환한다. ``present``는 있던 모양이다."""
    out: list[Prop] = []
    for shape in webplan.SHAPES:
        key = rules.text(f"dispatcher.shapes.{shape}.enabled_key")
        if key and shape not in present:
            out.append(Prop(key, "false", "프로젝트에 없던 주소는 열지 않는다"))
    return out


def _below_boot_line(rules: Any, version: str) -> bool:
    """모듈의 업그레이드 전 프레임워크 버전이 Boot를 지원하는 첫 버전(``upgrade.min_version``)보다 낮으면 True를 반환한다.
    True면 새 버전에서 웹 처리기가 기본으로 켜져 없던 주소가 열릴 수 있다. 그래서 항목으로 알린다.
    버전을 모르거나 비교할 수 없어도 True다. 기준 버전이 정해져 있지 않으면 False다."""
    from sbmig.build.repo_versions import parse_version
    have = str(version or "").strip()
    floor = rules.text("upgrade.min_version").strip()
    if not floor:
        return False
    if not have or have == modules.UNKNOWN_VERSION or "${" in have:
        return True
    try:
        return parse_version(have) < parse_version(floor)
    except Exception:  # noqa: BLE001 - 비교할 수 없으면 모르는 것으로 본다
        return True


def _boot_style_module(st: _State, m: Module, budget: list[int]) -> None:
    """이미 Boot 방식인 모듈에 XML 고침을 적용한다. 설정 파일은 고치지 않고, 열릴 수 있는 주소를 pom의 항목으로 알린다.

    docs/FW-UPGRADE.md section 5.1: no switch-off is written into a module that has a Spring Boot application
    class (with or without `web.xml`, web application or not). When the module's own framework version before
    the upgrade (`Module.family_version`) is below `upgrade.min_version`, unknown or empty, the new version serves
    the framework's shapes by default: `WEB_FOLLOWUP` `shape-may-open: <shapes>` on the module's pom. A module
    whose own version is known and not below the minimum gets no item."""
    _other_module(st, m, budget)
    if not _below_boot_line(st.rules, getattr(m, "family_version", "")):
        return
    shapes = [sh for sh in webplan.SHAPES if st.rules.text(f"dispatcher.shapes.{sh}.enabled_key")]
    if shapes:
        st.item("WEB_FOLLOWUP", m.pom, _named("shape-may-open", ", ".join(shapes)))


def _web_module(st: _State, m: Module, tree: Any, root_group: str, taken_packages: set[str],
                reg_facts: RegistrationFacts, source_dirs: list[str], own_packages: frozenset[str]) -> None:
    """web.xml로 실행되던 웹 모듈 하나를 Boot 애플리케이션으로 바꾸는 편집을 ``st``에 모은다.
    1. web.xml, dispatcher XML, 루트 컨텍스트 XML을 읽는다
    2. Boot가 대신하는 빈을 뺀 컨텍스트 XML을 리소스 폴더에 두고, 서로 가져오는 위치를 고친다
    3. web.xml의 나머지 선언을 Java 등록 클래스와 속성으로 바꾸고, 옮길 dispatcher XML의 새 경로를 정한다
    4. 애플리케이션 클래스와 ``application.properties``를 만든다. 애플리케이션 클래스는 프로젝트의 루트 패키지에 둔다
    ``own_packages``는 프로젝트 자신의 패키지다. ``taken_packages``에는 이 실행이 만든 패키지도 쌓인다.
    web.xml을 읽지 못하면 ``st.errors``에 남기고 끝낸다. 이미 Boot 방식인 모듈에는 클래스를 만들지 않는다."""
    rules = st.rules
    roots = _resource_roots(rules, m)
    res_dir = roots[0]
    data, why = st.read(m.web_xml)
    if data is None:
        st.item("UNREADABLE", m.web_xml, _read_reason(why))
        st.errors.append(f"{m.web_xml}: web.xml could not be read ({why}); the web module was not upgraded")
        return
    doc, problem = contextxml.parse_xml(data, rules)
    if doc is None:
        st.item("UNREADABLE", m.web_xml, _read_reason(problem))
        st.errors.append(f"{m.web_xml}: web.xml could not be parsed ({problem}); the web module was not upgraded")
        return
    model = parse_web_xml(_decoded(data), m.web_xml)
    if doc.root.local != "web-app" or any("could not be parsed" in w or "no <web-app>" in w for w in model.warnings):
        st.item("UNREADABLE", m.web_xml, "structure")
        st.errors.append(f"{m.web_xml}: web.xml could not be parsed; the web module was not upgraded")
        return
    st.handled.add(m.web_xml)
    if m.boot_style:
        # 이미 Boot 애플리케이션이다. 클래스를 하나 더 만들지 않는다. web.xml은 그대로 두고 항목으로 알린다
        st.item("WEB_FOLLOWUP", m.web_xml, _named("boot-app-present", "web.xml"))
        _boot_style_module(st, m, budget=[_MAX_ENTRIES])
        return
    lookup = _class_lookup(st, source_dirs)
    dispatchers = _dispatchers(st, m, roots, model)
    st.handled.update(d.path for d in dispatchers)
    pre = webplan.plan_web(model, dispatchers, rules, lookup=lookup, taken_ids=set(), resources_dir=res_dir,
                           facts=reg_facts, data=data)
    ctx = _context_files(st, m, roots, pre.context_locations)
    st.root_locations[m.dir] = list(pre.context_locations)
    files, tops, imports = ctx.files, ctx.tops, ctx.imports
    st.handled.update(f.path for f in files)
    # 패턴이 다른 모듈에 닿거나 그대로 가져온 파일이 있으면 컨텍스트의 일부가 보이지 않는다
    cplan = contextxml.plan_context(files, rules, complete=not ctx.incomplete,
                                    **_context_extras(st, m, files, dispatchers))
    st.add_items(cplan.items)
    for k in ("context_files", "beans_removed", "beans_kept", "xml_fixes"):
        st.count(k, cplan.counts.get(k, 0))
    # 웹 루트 아래의 컨텍스트 파일은 리소스 폴더로 옮긴다
    readable = {f.path for f in files if f.ok}
    # 읽지 못한 루트 파일도 버리지 않는다. 일반 파일이면 그대로 옮기고 가져온다
    raw = {p for p, why in ctx.unreadable.items() if why not in ("missing", "not-regular-file", "symbolic-link",
                                                                 "not-regular", "cannot-read")}
    dest: dict[str, str] = {}
    used: set[str] = set()
    for f in files:
        if (f.path in readable or f.path in raw) and f.path not in cplan.deleted \
                and _resource_rel(roots, f.path) is None:
            dest[f.path] = _moved_name(st, roots, m, f.path, used)
    for p in sorted(raw):
        if p in dest:
            st.moves[p] = (dest[p], b"")                # 내용은 건드리지 않고 자리만 옮긴다
    seen: list[tuple[str, bytes]] = []                 # 컨텍스트에 남는 읽은 파일의 마지막 내용(6.4절)
    for f in files:
        if f.path not in readable:
            continue
        if f.path in cplan.deleted:
            st.delete(f.path)
            continue
        new = cplan.files.get(f.path, f.data)
        new = _rewrite_imports(st, new, f.path, dest.get(f.path, f.path), imports.get(f.path, []), dest, roots)
        seen.append((dest.get(f.path, f.path), new))
        if f.path in dest:
            st.move(f.path, dest[f.path], new)
        else:
            st.write(f.path, new)
    # 남는 컨텍스트 파일(읽지 못해 그대로 옮긴 파일 포함)을 업그레이드 뒤의 경로로 기록한다
    for f in files:
        if (f.path in readable or f.path in raw) and f.path not in cplan.deleted:
            st.xml_kept.add(dest.get(f.path, f.path))
    imports_of_app: list[str] = []
    for p in tops:
        if p in ctx.unreadable:
            rel = _resource_rel(roots, dest.get(p, p))
            if rel is not None:
                imports_of_app.append("classpath:" + rel)
                st.item("WEB_FOLLOWUP", dest.get(p, p), "imported-as-written")
            continue
        if p not in readable or p in cplan.deleted:
            continue
        rel = _resource_rel(roots, dest.get(p, p))
        if rel is not None:
            imports_of_app.append("classpath:" + rel)
    # 남는 루트 컨텍스트 파일(패턴으로 찾은 모듈 안 파일 포함). 합칠 때의 사실과 component-scan 항목에 쓴다
    kept = _kept_root_files(ctx, cplan, readable)
    _single_dispatcher_items(st, _join(res_dir, "application.properties"), source_dirs)
    # 옮긴 파일을 가리키는 항목은 옮긴 뒤의 경로를 쓴다
    for it in st.items:
        if it.file in dest:
            it.file = dest[it.file]
    st.rekey()
    # 모듈 안에 없는 classpath 위치는 쓰인 그대로 가져온다. 다른 모듈이나 jar에 있을 수 있다
    imports_of_app += [c for c in ctx.carried if c not in imports_of_app]
    # 웹 루트의 환영 파일. Spring Boot는 웹 루트의 index.html만 환영 페이지로 내준다
    welcome, welcome_cut = _welcome_files(st, m, webplan.welcome_names(model, rules))
    # dispatcher XML과 나머지 web.xml 선언. 옮기는 dispatcher가 합쳐질 루트 컨텍스트의 사실을 함께 넘긴다
    more: dict[str, Any] = _tree_kw(st, webplan.plan_web)       # 옮기는 파일의 메모도 트리 사실로 판단한다
    if st.survey is not None and _names_keyword(webplan.plan_web, "own_classes"):
        more["own_classes"] = st.survey.own_classes             # carried_notes가 같은 프로젝트 클래스를 본다
    wplan = webplan.plan_web(model, dispatchers, rules, lookup=lookup, taken_ids=set(cplan.bean_ids),
                             resources_dir=res_dir, facts=reg_facts, data=data,
                             merge=_merge_facts(st, kept, cplan), source=_class_source(st, source_dirs),
                             welcome=welcome, welcome_truncated=welcome_cut, **more)
    st.add_items(wplan.items)
    # order를 넣은 핸들러 매핑 수는 항목과 같은 메모에서 센 웹 계획의 값을 쓴다
    for k in ("dispatcher_files", "dispatcher_carried", "registrations", "mapping_orders"):
        st.count(k, wplan.counts.get(k, 0))
    carried_from: set[str] = set()
    for carried_path, content in wplan.carried:
        target = carried_path
        if st.taken(target):
            d, name = posixpath.split(carried_path)
            stem = name.removesuffix(".xml")
            i = 2
            while st.taken(target):
                target = posixpath.join(d, f"{stem}-{i}.xml")
                i += 1
            moved_items = [it for it in st.items if it.code == "DISPATCHER_CARRIED" and it.file == carried_path]
            for it in moved_items:
                it.file = target
            if moved_items:
                st.rekey()
        # 옮긴 dispatcher 파일은 지운 파일이 아니다. 새 자리로 옮기고 고친 내용을 쓴다
        src = next((x.path for x in dispatchers if content and content in (x.rest, x.whole)
                    and x.path not in carried_from and x.path in wplan.removed and x.path not in readable
                    and x.path not in dest and x.path not in st.writes), "")
        if src:
            carried_from.add(src)
            st.move(src, target, content)
        else:
            st.write(target, content)
        st.xml_kept.add(target)                         # 옮긴 dispatcher 파일은 새 경로로 남는다
        seen.append((target, content))
        rel = _resource_rel(roots, target)
        if rel is not None:
            imports_of_app.append("classpath:" + rel)
    for p in wplan.removed:
        if p in carried_from:
            continue
        if p in readable or p in dest or p in st.writes:
            st.item("WEB_FOLLOWUP", p, _named("kept-as-context", posixpath.basename(p)))
            continue
        st.delete(p)
    # 생성 파일
    tp = tree.poms.get(m.pom)
    src_dir = _join(m.dir, modules.source_dir(tp))
    pkg, cls = skeleton.application_names(root_group or m.group_id, m.artifact_id, taken_packages, rules)
    # 애플리케이션 클래스는 루트 패키지에, 나머지 생성 클래스는 그 클래스가 스캔하는 pkg에 둔다
    app_pkg = skeleton.root_package(root_group or m.group_id, own_packages)
    app_dir = _join(src_dir, app_pkg.replace(".", "/"))
    app_path = _join(app_dir, f"{cls}.java")
    if st.taken(app_path):
        cls = f"Boot{cls}"
        app_path = _join(app_dir, f"{cls}.java")
    if st.taken(app_path):
        st.errors.append(f"{app_path}: the application class would overwrite an existing file")
        return
    st.write(app_path, skeleton.application_source(app_pkg, cls, imports_of_app, war=True,
                                                   scan_package=pkg).encode("utf-8"))
    st.app_roots[app_path] = list(roots)           # 벽(check_result)은 가져오는 위치를 이 폴더들에서 찾는다
    reg = skeleton.registrations_source(pkg, wplan)
    if reg:
        reg_path = _join(src_dir, "/".join([*pkg.split("."), f"{CLASS_NAME}.java"]))
        if st.taken(reg_path):
            st.errors.append(f"{reg_path}: the registrations class would overwrite an existing file")
            return
        st.write(reg_path, reg.encode("utf-8"))
        regs = wplan.registrations
        filters = [str(f.get("name", "")) for f in regs.filters]
        jsp = tsg.jsp_pattern_servlets(model, regs.servlets)
        # 내장 서버는 pom 계획이 끝나야 알 수 있다. 판단과 쓰기는 그 뒤에 한다
        st.safeguards.append(_Safeguard(m, pkg, src_dir, reg_path, f"{pkg}.{CLASS_NAME}", filters, jsp,
                                        registration_record(regs)))
    taken_packages.add(pkg)
    for loc in imports_of_app:
        if loc not in st.kept_xml:
            st.kept_xml.append(loc)
    # 읽지 못한 위치가 있으면 datasource가 있는지 모른다. 그때는 datasource 자동 설정을 끄지 않는다
    extra = skeleton.no_datasource_props(rules) if cplan.datasource == "none" and not ctx.unknown else []
    groups = [_xml_import_props(rules) if imports_of_app else [], cplan.props, wplan.props, extra]
    props_rel = _join(res_dir, "application.properties")
    groups[-1] = _transaction_props(st, props_rel, groups, transactions.decide(transactions.survey(seen, rules), rules))
    _merge_props(st, props_rel, groups)
    st.web_datasource[m.dir] = cplan.datasource


# ---------------------------------------------------------------------------
# 내장 Tomcat 보완 클래스
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class _Safeguard:
    """등록 클래스를 만든 웹 모듈 하나에서 보완 클래스를 정할 때 쓰는 사실."""
    module: Module
    package: str
    src_dir: str
    registrations_path: str
    registrations: str
    filters: list[str]
    jsp: list[tuple[str, list[str]]]
    record: list[dict[str, str]]


def _item_names(names: Iterable[str], cap: int = 0) -> str:
    """항목에 쓸 수 있는 이름만 쉼표로 이어 반환한다. ``cap``이 있으면 그 수까지 쓰고 나머지는 ``+<n>``으로 쓴다."""
    names = list(names)
    shown = [n for n in (_safe_label(x) for x in names) if n]
    shown = shown[:cap] if cap else shown
    # 줄인 이름과 항목에 쓸 수 없는 이름은 수로만 센다
    more = len(names) - len(shown) if cap else 0
    return ", ".join([*shown, f"+{more}"] if more else shown)


def _safeguard_row(kind: str, path: str, bean: str, st: _State, m: Module) -> dict[str, str]:
    """만든 보완 파일 하나의 기록을 반환한다. 종류, 경로, 빈 이름, 웹 모듈 폴더, 쓴 바이트의 SHA-256 값이다."""
    return {"kind": kind, "path": path, "bean": bean, "module": m.dir, "sha256": tsg.digest(st.writes[path])}


def _chain_editors(st: _State, tree: Any, m: Module) -> list[PomEditor]:
    """웹 모듈의 pom부터 트리 안 부모 pom까지, 업그레이드 뒤의 내용으로 편집기를 만들어 반환한다. 읽지 못한 pom은 뺀다."""
    out: list[PomEditor] = []
    for rel in tree.chain(m.pom):
        data, _why = st.read(rel)
        if data is None:
            continue
        try:
            out.append(PomEditor(rel, text=data.decode(pom_encoding(data), errors="replace")))
        except Exception:  # noqa: BLE001 - 읽지 못한 pom은 판단에 쓰지 않는다
            continue
    return out


def _pom_server_tomcat(st: _State, tree: Any, m: Module) -> bool:
    """웹 모듈의 pom과 트리 안 부모 pom이 업그레이드 뒤에 Jetty나 Undertow를 쓰지 않으면 True를 반환한다.
    읽지 못한 pom은 판단에 쓰지 않는다.

    The poms as the edits leave them (`st.writes` first). The rule is `tomcat_safeguards.other_server`, the one
    the ordinary flow asks; only the module's own chain counts, because another module's server does not
    run this WAR (a server that arrives through a sibling module is a known limit)."""
    return not any(tsg.other_server(ed) for ed in _chain_editors(st, tree, m))


_BASEDIR_PREFIXES = ("${basedir}/", "${project.basedir}/")


def _packaged_web_root(st: _State, tree: Any, m: Module) -> bool:
    """웹 모듈의 웹 루트를 빌드가 WAR에 담으면 True를 반환한다.
    war 플러그인의 ``warSourceDirectory``가 있으면 그 폴더, 없으면 ``src/main/webapp``이 WAR에 담기는 폴더다.
    값에 풀 수 없는 ``${…}``가 있으면 담는다고 보지 않는다.

    Read from the poms as the edits leave them, the module's own first (a parent's setting is relative to the
    module's folder). Contract: docs/INTERFACES.md "v2.1z-di"."""
    wsd = ""
    for ed in _chain_editors(st, tree, m):
        for el in ed.find_plugins(*pomplan.WAR_PLUGIN):
            wsd = (ed.text_of(ed.child(el, "configuration"), "warSourceDirectory") or "").strip()
            if wsd:
                break
        if wsd:
            break
    if not wsd:
        return m.webapp == _join(m.dir, "src/main/webapp")
    for pre in _BASEDIR_PREFIXES:
        if wsd.startswith(pre):
            wsd = wsd[len(pre):]
    if "${" in wsd or wsd.startswith("/") or ":" in wsd:
        return False
    return posixpath.normpath(_join(m.dir, wsd)) == posixpath.normpath(m.webapp)


def _safeguards(st: _State, tree: Any, boot_version: str, source_dirs: list[str]) -> None:
    """등록 클래스가 web.xml 필터나 ``*.jsp`` 서블릿을 등록하는 웹 모듈에 일반 이관과 같은 보완 클래스를 만든다.
    - forward 뒤 응답 유지: 필터가 있고, Spring Boot 4이고, 내장 서버가 Tomcat이면 만든다. 웹 루트에 context.xml도 쓴다
    - 프로젝트 서블릿의 ``*.jsp``: 만들거나, 만들지 못한 이유를 항목으로 남긴다
    - 클래스 이름이 이미 있으면 ``Sbmig``를 붙인다. 둘 다 있으면 만들지 않고 항목으로 알린다

    The decision, the names, the sources and the context.xml text are `sbmig.restructure.tomcat_safeguards`; only
    the places, `st.write` / `st.taken` and the items are this flow's. The class doc carries no date (the upgrade's
    generated files are deterministic). Contract: docs/INTERFACES.md "v2.1z-di"."""
    for sg in st.safeguards:
        m = sg.module
        st.web_xml.append({"file": sg.registrations_path, "registrations": list(sg.record)})
        if not sg.filters and not sg.jsp:
            continue
        pkg_dir = "/".join(sg.package.split("."))
        dirs = list(dict.fromkeys([sg.src_dir, *source_dirs]))

        def taken(name: str, dirs: list[str] = dirs, pkg_dir: str = pkg_dir) -> bool:
            return any(st.taken(_join(d, f"{pkg_dir}/{name}.java")) for d in dirs)

        def path(name: str, sg: _Safeguard = sg, pkg_dir: str = pkg_dir) -> str:
            return _join(sg.src_dir, f"{pkg_dir}/{name}.java")

        # Boot 메이저가 4가 아니면 pom을 읽지 않는다
        why = tsg.server_block(boot_version, True) or tsg.server_block(boot_version, _pom_server_tomcat(st, tree, m))
        filters = _item_names(sg.filters, tsg.LISTED_FILTERS)
        if tsg.keep_open_needed(sg.filters, boot_version, not why):
            cls = tsg.free_class_name(tsg.KEEP_OPEN_CLASS, taken)
            if cls:
                st.write(path(cls), tsg.keep_open_source(sg.package, cls, sg.filters, sg.registrations,
                                                         war=True).encode("utf-8"))
                st.item("WEB_FOLLOWUP", path(cls), _named("keep-open-written", filters))
                st.safeguard_files.append(_safeguard_row("keep-open", path(cls), tsg.KEEP_OPEN_BEAN, st, m))
            else:
                st.item("WEB_FOLLOWUP", sg.registrations_path, _named("keep-open-names-taken", filters))
            # WAR에 담기는 웹 루트에만 쓴다. 다른 폴더에 쓴 파일은 어느 결과물에도 들어가지 않는다
            context = _join(m.webapp, tsg.CONTEXT_XML)
            if _packaged_web_root(st, tree, m):
                if st.taken(context):
                    st.item("WEB_FOLLOWUP", context, "context-xml-extend")   # 프로젝트의 context.xml은 고치지 않는다
                else:
                    st.write(context, tsg.KEEP_OPEN_CONTEXT_XML.encode("utf-8"))
                    st.item("WEB_FOLLOWUP", context, "context-xml-written" if cls else "context-xml-written-alone")
                    st.safeguard_files.append(_safeguard_row("context-xml", context, "", st, m))
        if not sg.jsp:
            continue
        names = [n for n, _ in sg.jsp]
        pats = tsg.jsp_patterns(sg.jsp)
        # 이름은 서블릿 다음에 그 서블릿들이 받는 JSP 패턴을 쓴다
        label = ", ".join(x for x in (_item_names(names), _item_names(pats)) if x)
        cls = "" if why else tsg.free_class_name(tsg.JSP_MAPPING_CLASS, taken)
        if cls:
            st.write(path(cls), tsg.jsp_mapping_source(sg.package, cls, names, pats, sg.registrations)
                     .encode("utf-8"))
            st.item("WEB_FOLLOWUP", path(cls), _named("jsp-mapping-written", label))
            st.safeguard_files.append(_safeguard_row("jsp-mapping", path(cls), tsg.JSP_MAPPING_BEAN, st, m))
        else:
            reason = _JSP_BLOCK_REASONS.get(why, "jsp-mapping-names-taken")
            st.item("WEB_FOLLOWUP", sg.registrations_path, _named(reason, label))


# ---------------------------------------------------------------------------
# 트리 전체
# ---------------------------------------------------------------------------
def _other_module(st: _State, m: Module, budget: list[int]) -> None:
    """Boot 애플리케이션으로 새로 바꾸지 않는 모듈의 Spring XML을 고친다. 새 버전에서 이름이 바뀐 클래스 등을 맞춘다.
    리소스 폴더의 파일만 보고, 다른 단계가 이미 다룬 파일은 건너뛴다. 읽지 못한 파일은 항목으로 알린다.
    ``budget``은 여러 모듈이 함께 깎아 쓰는, 앞으로 볼 수 있는 폴더 항목 수다."""
    skip = _skip(st.rules)
    for r in _resource_roots(st.rules, m):
        for p in _walk(st.root, r, skip, budget, _ignored(st.rules)):
            if not p.lower().endswith(".xml") or p in st.handled:
                continue
            data, why = st.read(p)
            if data is None:
                st.item("UNREADABLE", p, _read_reason(why))
                continue
            doc, _problem = contextxml.parse_xml(data, st.rules)
            if doc is None or not contextxml.beans_root(doc):
                continue
            new, n, notes = xmlfix.fix_spring_xml_report(data, st.rules)
            parts = [contextxml.item_what(code, ids) for code, ids in sorted((notes or {}).items()) if ids]
            if parts:
                # 바꾼 JSON 뷰와 바꾸지 못한 JSON 뷰는 남긴 빈 항목에 이유별로 쓴다. 이름이 없어도 이유는 남긴다
                names = contextxml.item_what("", [i for ids in notes.values() for i in ids])
                st.item("XML_BEANS_KEPT", p, "; ".join([names, *parts]))
            if n:
                st.write(p, new)
                st.count("xml_fixes", n)
            st.handled.add(p)


def _raised_modules(root: Path, rules: Any, summary: Summary, tree: Any, st: _State,
                    core_match: Callable[[str, str], bool]) -> set[str]:
    """이번 계획으로 프레임워크 버전이 올라가는 모듈의 폴더를 반환한다. 계획한 pom으로 버전을 다시 계산해 정한다.

    The module's family version is resolved on the PLANNED poms the way the summary resolves it on the uploaded
    ones (`modules.module_family_version`: the module's own family declarations, versions through the chain's
    properties and management): the poms of the tree are copied, with the planned bytes, into a temporary folder
    and read there (only poms; a few KiB each). A module counts as raised when that version is known and differs
    from its `family_version` before the upgrade, wherever the version text lives (the root's property included).
    A failure to read the copy gives no raised module (the row then says what the edits alone say)."""
    import tempfile
    planned = {rel: data for rel, data in st.writes.items() if posixpath.basename(rel) == "pom.xml"}
    if not planned:
        return set()
    # 임시 루트 pom도 복사해야 모듈 목록을 다시 따라갈 수 있다
    copied = [*tree.poms, *([tree.generated] if tree.generated else [])]
    out: set[str] = set()
    try:
        with tempfile.TemporaryDirectory(prefix="sbmig-poms-") as tmp:
            base = Path(tmp)
            for rel in copied:
                path, _why = modules.safe_file(root, rel)
                data = planned.get(rel)
                if data is None and path is not None:
                    data = modules.read_capped(path, 4 * 1024 * 1024)
                if data is None:
                    continue
                (base / rel).parent.mkdir(parents=True, exist_ok=True)
                (base / rel).write_bytes(data)
            after = modules.read_tree(base, rules, tree.generated)
            fw = modules.find_framework(after, core_match, rules)
            for m in summary.modules:
                new = modules.module_family_version(after, m.pom, fw, rules)
                before = str(getattr(m, "family_version", "") or "")
                if new and new != modules.UNKNOWN_VERSION and new != before:
                    out.add(m.dir)
            # 올라간 모듈에 의존하는 모듈도 실행할 때의 프레임워크 버전이 올라간다
            out |= _depending_modules(after, summary, out)
    except Exception as e:  # noqa: BLE001 - 다시 계산하지 못하면 편집으로만 판단한다
        log.debug("framework upgrade: the planned module versions could not be resolved: %s", type(e).__name__)
        return set()
    return out


def _depending_modules(tree: Any, summary: Summary, raised: set[str]) -> set[str]:
    """프레임워크 버전이 올라간 모듈에 의존하는 프로젝트 안의 모듈을 찾아 그 폴더를 반환한다.
    직접 의존하는 모듈과 다른 모듈을 거쳐 의존하는 모듈을 모두 찾는다. ``raised``에 이미 있는 모듈은 넣지 않는다.
    이런 모듈도 새 프레임워크로 실행되므로 결과에서 바뀐 모듈로 표시한다.

    A module that declares no family artifact itself but depends on an in-tree module whose family version rises
    runs on the new framework version too. In-tree modules are matched by `groupId:artifactId` of their poms."""
    by_ga: dict[str, str] = {}
    for m in summary.modules:
        tp = tree.poms.get(m.pom)
        if tp is not None and tp.artifact_id:
            by_ga[f"{tp.group_id}:{tp.artifact_id}"] = m.dir
    uses: dict[str, set[str]] = {}
    for m in summary.modules:
        tp = tree.poms.get(m.pom)
        if tp is None:
            continue
        for el, managed in modules.dependency_elements(tp.root):
            if managed:
                continue
            g, a = modules.dep_key(tree, m.pom, el)[:2]
            target = by_ga.get(f"{g}:{a}")
            if target and target != m.dir:
                uses.setdefault(m.dir, set()).add(target)
    out: set[str] = set()
    changed = True
    while changed:
        changed = False
        for d, targets in uses.items():
            if d not in raised and d not in out and targets & (raised | out):
                out.add(d)
                changed = True
    return out


def _same_bytes(st: _State, rel: str, data: bytes) -> bool:
    """편집이 쓰려는 내용이 지금 파일의 바이트와 같으면 True다. 읽을 수 없거나 없는 파일이면 False다."""
    path, _why = modules.safe_file(st.root, rel)
    if path is None:
        return False
    try:
        return path.stat().st_size == len(data) and path.read_bytes() == data
    except OSError:
        return False


def _kept_libraries(st: _State, mods: list[Module]) -> dict[str, set[str]]:
    """남는 Spring XML이 계속 쓰는 클래스의 라이브러리를 모듈 폴더별 ``groupId:artifactId``로 모아 반환한다.
    예전에는 프레임워크가 끌어오던 라이브러리가 새 버전에는 없을 수 있다. pom 계획이 이 목록을 보고 의존성을 더한다.
    클래스와 라이브러리의 짝은 규칙의 ``boot.kept_class_libraries``다. 찾은 라이브러리가 없으면 빈 dict다.
    규칙에 표가 없거나 프로젝트 전체의 XML을 아직 읽지 않았을 때도 빈 dict다.

    docs/FW-UPGRADE.md section 7 / P7: the old pool and view classes are kept, so their library must stay on the
    classpath (an old framework version may have brought it). Every Spring XML file the survey found in the module
    that still exists after the plan is read in its planned content (a moved file at its destination); every
    bean's class counts, inner beans included. The pom plan adds a library no pom of the module's chain declares."""
    table = st.rules.get("boot.kept_class_libraries", None) or {}
    if not isinstance(table, dict) or st.survey is None:
        return {}
    wanted = {str(k): v for k, v in table.items() if isinstance(v, dict) and v.get("group_id") and v.get("artifact_id")}
    classes_of = contextxml.kept_classes
    out: dict[str, set[str]] = {}
    for mdir, paths in st.survey.by_module.items():
        for p in paths:
            if p in st.deletes:
                continue
            if p in st.moves:
                data = st.moves[p][1] or st.originals.get(p, b"")
            else:
                data, _why = st.read(p)
            if not data:
                continue
            try:
                classes = classes_of(contextxml.read_context(_decoded_xml(data), p, st.rules))
            except Exception:  # noqa: BLE001 - 읽지 못한 파일은 넘어간다
                continue
            for c in classes:
                lib = wanted.get(str(c))
                if lib:
                    out.setdefault(mdir, set()).add(f"{lib['group_id']}:{lib['artifact_id']}")
    return out


_JAVA_COMMENT = re.compile(rb"/\*.*?\*/|//[^\n]*", re.S)
_IMPORT_RESOURCE = re.compile(rb"@(?:[\w$]+\.)*ImportResource\s*\(([^)]*)\)", re.S)
_JAVA_STRING = re.compile(rb'"((?:[^"\\\n]|\\.){1,300})"')


def _boot_import_resources(st: _State, m: Module, tree: Any) -> list[str]:
    """이미 Boot 방식인 모듈의 애플리케이션 클래스가 ``@ImportResource``로 불러오는 위치를 쓰인 그대로 반환한다.
    실행할 때 읽히는 Spring XML이 무엇인지 찾는 출발점이다. 찾은 위치가 없으면 빈 목록이다.
    검사하는 파일 수와 크기에 상한이 있어서, 빈 목록이어도 XML을 불러오지 않는다고 단정할 수는 없다.

    An application class is a main-source class annotated with one of `files.boot_annotations`. Comments are
    removed before the annotations are looked for (a commented-out `@ImportResource` imports nothing). Same walls
    as `_has_controller`: `_walk`, `modules.safe_file`, `read_capped` (4 MiB a file) and the file budget."""
    src = _join(m.dir, modules.source_dir(tree.poms.get(m.pom) if tree is not None else None))
    names = [w for w in (st.rules.strs("files.boot_annotations") or ["SpringBootApplication"])
             if re.fullmatch(r"[A-Za-z_]\w*", w)]
    boot = re.compile(rb"@(?:[\w$]+\.)*(?:" + "|".join(names).encode() + rb")(?![\w$])")
    out: list[str] = []
    left = [_MAX_ENTRIES]
    for rel in _walk(st.root, src, _skip(st.rules), left, _ignored(st.rules))[:_SCAN_FILES]:
        if not rel.endswith(".java"):
            continue
        path, _why = modules.safe_file(st.root, rel)
        data = modules.read_capped(path, _SCAN_FILE_CAP) if path is not None else None
        if not data or b"ImportResource" not in data:
            continue
        code = _JAVA_COMMENT.sub(b" ", data)
        if not boot.search(code):
            continue
        for mm in _IMPORT_RESOURCE.finditer(code):
            for lit in _JAVA_STRING.finditer(mm.group(1)):
                text = lit.group(1).decode("utf-8", "replace").strip()
                if text and text not in out:
                    out.append(text)
    return out


_MAX_LOADABLE = 5_000                    # 불러올 수 있는 XML을 찾으며 볼 파일 수 상한


def _module_of(mods: list[Module], rel: str) -> Module | None:
    """파일이 속한 모듈을 반환한다. 여러 모듈의 폴더 안에 있으면 가장 안쪽 모듈이다.
    None이면 어느 모듈의 폴더에도 들어 있지 않은 파일이다."""
    best: Module | None = None
    for m in mods:
        d = m.dir if m.dir not in ("", ".") else ""
        if (not d or rel.startswith(d + "/")) and (best is None or len(d) > len(best.dir if best.dir != "." else "")):
            best = m
    return best


def _loadable_xml(st: _State, mods: list[Module], tree: Any = None) -> list[str]:
    """업그레이드한 애플리케이션이 트리에서 불러올 수 있는 Spring XML 파일을 업그레이드 뒤의 경로로 정렬해 반환한다.
    웹 모듈의 컨텍스트 파일, 옮긴 dispatcher 파일, 그리고 그 파일들이 가리키는 위치에 맞는 모든 모듈의 파일이다.

    docs/FW-UPGRADE.md section 11 (what the fix loop's guard protects). Seeds: `st.xml_kept` (each web module's
    context set as the plan read it, the carried dispatcher files). Then every `web.xml` root location and every
    `<import resource>` of a listed file is resolved (patterns and `${…}` read as `*`): a `classpath:` /
    `classpath*:` location under the resource roots of EVERY module, a webapp location under that module's webapp
    root, a relative one beside its importer. A matched file that cannot be read (too large) is listed and not
    followed. Bounded by `_MAX_LOADABLE` files; a stray Spring XML file nothing names is not listed."""
    out = {x for x in st.xml_kept if st.taken(x)}
    todo: list[tuple[Module | None, str | None, str]] = []
    for m in mods:
        for loc in st.root_locations.get(m.dir, []):
            todo.append((m, None, loc))
        if m.boot_style:
            # Boot 방식 모듈은 애플리케이션 클래스의 @ImportResource가 불러오는 XML을 쓴다
            for loc in _boot_import_resources(st, m, tree):
                todo.append((m, None, loc if ":" in loc.split("/", 1)[0] else "classpath:" + loc.lstrip("/")))
    queue = sorted(out)
    seen_files: set[str] = set()
    steps = 0
    while (queue or todo) and steps < _MAX_LOADABLE:
        steps += 1
        if queue:
            rel = queue.pop()
            if rel in seen_files:
                continue
            seen_files.add(rel)
            data, _why = st.read(rel)
            if data is None and rel in {d for d, _b in st.moves.values()}:
                data = next((b for d, b in st.moves.values() if d == rel), None) or None
            if not data:
                continue
            cf = contextxml.read_context(data, rel, st.rules)
            owner = _module_of(mods, rel)
            todo += [(owner, rel, r) for r in cf.imports if r]
            continue
        m, importer, loc = todo.pop()
        pattern = re.sub(r"\$\{[^}]*\}", "*", loc.strip())
        if "${" in pattern or "#{" in pattern or not pattern:
            continue
        hits: list[str] = []
        if pattern.startswith("classpath"):
            for m2 in mods:
                if m2.packaging == "pom" and not m2.web_xml:
                    continue
                found, state = _resolve_all(st, m2, _resource_roots(st.rules, m2), None, pattern)
                hits += found if state == "ok" else []
        elif m is not None:
            roots = _resource_roots(st.rules, m)
            found, state = _resolve_all(st, m, roots, importer, pattern)
            hits += found if state == "ok" else []
        for h in hits:
            if st.taken(h) and h not in out:
                out.add(h)
                queue.append(h)
    return sorted(out)


def _tree_fixes(st: _State, paths: list[str]) -> None:
    """모듈과 상관없이 프로젝트 전체의 파일을 이름으로 골라 고친다. 이미 옮기거나 지우기로 한 파일은 건너뛴다.
    - logback 설정: 새 버전에 맞게 고친다
    - 서비스 XML과 SQL XML: 루트 요소에 빠진 이름공간을 넣는다. 넣을 주소를 모르면 개수만 항목으로 알린다
    - 서비스 XML에 MongoDB 조회가 있으면 항목으로 알린다"""
    rules = st.rules
    logback = {n.lower() for n in rules.strs("files.logback_names")}
    suffix = rules.text("files.service_xml_suffix", "-service.xml").lower()
    sql_ext = rules.text("files.sql_extension", "").lower()
    mongo = [n.encode("utf-8") for n in rules.strs("activities.mongo_find") if n]
    base = rules.text("xmlns.base").strip()
    missing: dict[str, int] = {}
    skipped: dict[str, int] = {}
    for p in paths:
        if p in st.deletes or p in st.moves:
            continue
        name = posixpath.basename(p).lower()
        if name in logback:
            data, why = st.read(p)
            if data is None:
                st.item("UNREADABLE", p, _read_reason(why))
                continue
            new, n = xmlfix.fix_logback(data)
            if n:
                st.write(p, new)
                st.count("logback_fixes", n)
            continue
        is_service = bool(suffix) and name.endswith(suffix)
        is_sql = bool(sql_ext) and name.endswith(sql_ext)
        if not (is_service or is_sql):
            continue
        data, why = st.read(p)
        if data is None:
            st.item("UNREADABLE", p, _read_reason(why))
            continue
        found = [x.decode("utf-8") for x in mongo if x in data] if is_service else []
        if found:
            st.item("MONGO_OPTIONAL", p, ", ".join(found))
        skip_why = xmlns.namespace_skip(data, rules)
        if skip_why:
            skipped[skip_why] = skipped.get(skip_why, 0) + 1   # DOCTYPE나 스키마 위치가 있는 파일은 건드리지 않는다
        elif base:
            new, kind = xmlns.add_namespace(data, rules)
            if kind:
                st.write(p, new)
                st.count("namespaces")
        else:
            kind = xmlns.missing_namespace(data, rules)
            if kind:
                missing[kind] = missing.get(kind, 0) + 1
    if missing:
        st.item("XMLNS", "", ", ".join(f"{k}: {n}" for k, n in sorted(missing.items())))
    if skipped:
        st.item("XMLNS", "", ", ".join(f"{k}: {n}" for k, n in sorted(skipped.items())))


def _counts_finish(st: _State) -> None:
    """모든 편집을 모은 뒤 쓴 파일 수와 지운 파일 수를 정한다."""
    # 옮긴 파일은 새 자리에 쓴 파일이고 지운 파일이 아니다
    st.counts["files_written"] = len(st.writes) + len(st.moves)
    st.counts["files_removed"] = len(st.deletes)


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------
def upgrade_project(root: Path, rules: Any, options: UpgradeOptions) -> UpgradeResult:
    """프로젝트를 프레임워크의 Boot 라인으로 올리는 편집 목록을 만든다. 파일에는 쓰지 않는다.
    - 프레임워크 프로젝트가 아니거나 올릴 것이 없으면 ``upgraded``가 False이고 ``reason``에 이유가 있다
    - core 아티팩트에 대상 버전 릴리스가 없으면 아무것도 바꾸지 않는다
    - 바꿀 것이 하나도 없으면 ``upgraded``가 False다
    - 계속할 수 없는 문제는 ``errors``에 남긴다. 그때 편집은 쓰면 안 된다"""
    root = Path(root)
    generated = getattr(options, "generated_root", "") or ""
    summary = upgradable_summary(root, rules, options.core_match, generated)
    res = UpgradeResult(framework=options.framework, from_version=summary.current_version,
                        modules=[{"path": m.dir, "web": "true" if m.web_xml else "false", "packaging": m.packaging,
                                  "from_version": str(getattr(m, "family_version", "") or ""),
                                  "boot_style": "true" if m.boot_style else "false", "changed": "false",
                                  "edited": "false"}
                                 for m in summary.modules])
    if not summary.framework or not summary.upgradable:
        res.reason = summary.reason
        return res
    facts = options.facts
    if facts is None:
        res.reason = "no repository facts were given"
        res.errors.append(res.reason)
        return res
    res.to_version, res.boot_version = facts.target_version, facts.boot_version
    if not pomplan.core_published(summary, facts):
        res.reason = (f"{summary.release_group()}:{summary.core} has no release at {facts.target_version}; nothing "
                      "was changed")
        res.items.append(Item("REMOVED_MODULE", "", f"{summary.release_group()}:{summary.core}"))
        return res
    st = _State(root, contextxml.cached(rules))
    tree = modules.read_tree(root, rules, generated)
    # 임시 루트 pom이 있으면 그 pom이 나열한 최상위 pom이 루트 pom 자리에 선다
    root_tp = tree.poms.get(tree.top_pom)
    root_group = root_tp.group_id if root_tp is not None else ""
    taken_packages = {p for m in summary.modules for p in m.packages}
    own_packages = frozenset(taken_packages)
    source_dirs = [_join(m.dir, modules.source_dir(tree.poms.get(m.pom))) for m in summary.modules]
    artifacts: set[str] = set()
    for rel, tp in tree.poms.items():
        for el, _managed in modules.dependency_elements(tp.root):
            g, a = tree.resolve(rel, modules.text(el, "groupId")), tree.resolve(rel, modules.text(el, "artifactId"))
            if g and a:
                artifacts.add(f"{g}:{a}")
    reg_facts = RegistrationFacts(artifacts=artifacts)
    # 7절의 이름 바꾸기를 정할 범위를 트리 전체에서 한 번 만든다. 어느 계획보다 먼저다
    st.survey = _survey_xml(st, list(summary.modules))
    budget = [_MAX_ENTRIES]
    for m in summary.modules:
        if m.web_xml:
            _web_module(st, m, tree, root_group, taken_packages, reg_facts, source_dirs, own_packages)
    for m in summary.modules:
        if not m.web_xml and m.packaging != "pom":
            if m.boot_style:
                _boot_style_module(st, m, budget)       # Boot 방식 모듈은 설정을 고치지 않고 항목으로 알린다
            else:
                _other_module(st, m, budget)
    _tree_fixes(st, _walk(root, ".", _skip(rules), budget, _ignored(rules)))
    if any(m.web_xml for m in summary.modules):
        st.item("CONFIG_PATH", "", _safe_label(rules.text("files.properties_file", "")))
    if budget[0] < 0:
        st.item("UNREADABLE", "", "entry-limit")
    moved = {d for d, state in st.web_datasource.items() if state == "moved"}
    kept = {d for d, state in st.web_datasource.items() if state == "kept"}
    more_facts: dict[str, Any] = {}
    if "kept_libraries" in {f.name for f in dataclasses.fields(facts)}:
        more_facts["kept_libraries"] = _kept_libraries(st, list(summary.modules))
    pfacts = dataclasses.replace(facts, **more_facts, datasource_moved=set(facts.datasource_moved) | moved,
                                 datasource_kept=set(getattr(facts, "datasource_kept", set()) or set()) | kept)
    # 임시 루트 pom이 있을 때만 넘긴다. 없으면 예전과 같은 호출이다
    pplan = (pomplan.plan_poms(root, summary, rules, pfacts, generated_root=generated) if generated
             else pomplan.plan_poms(root, summary, rules, pfacts))
    same = 0
    for rel, data in sorted(pplan.files.items()):
        if rel in st.writes or rel in st.moves or rel in st.deletes:
            st.errors.append(f"{rel}: the pom plan and another part both edit this file")
            continue
        if _same_bytes(st, rel, data):
            same += 1                                   # 같은 바이트를 다시 쓰는 편집은 만들지 않는다
            continue
        st.writes[rel] = data
    if same:
        log.debug("framework upgrade: %d pom(s) the pom plan wrote back unchanged were dropped", same)
    st.add_items(pplan.items)
    for k in ("poms", "family_versions", "managed_versions", "newer_pins_kept", "classifiers_removed",
              "classifiers_kept", "groups_changed"):
        st.count(k, pplan.counts.get(k, 0))
    _safeguards(st, tree, facts.boot_version, source_dirs)
    _counts_finish(st)
    res.edits = st.edits()
    if tree.generated:
        # 임시 루트 pom은 결과에 남지 않으므로 어떤 편집도 그 파일에 닿으면 안 된다
        for e in res.edits:
            if tree.generated in (e.path, e.dest):
                st.errors.append(f"{tree.generated}: an edit touches the generated root pom")
    res.items = st.items
    res.counts = dict(st.counts)
    res.kept_xml = list(st.kept_xml)
    res.xml_files = _loadable_xml(st, list(summary.modules), tree)
    res.web_xml = list(st.web_xml)
    res.safeguards = list(st.safeguard_files)
    res.app_resource_roots = {k: list(v) for k, v in st.app_roots.items()}
    # 모듈마다 이번 계획의 편집이 그 모듈의 파일을 건드리는지 적는다
    touched: set[str] = set()
    for e in res.edits:
        for rel in (e.path, e.dest):
            owner = _module_of(list(summary.modules), rel) if rel else None
            if owner is not None:
                touched.add(owner.dir)
    raised = _raised_modules(root, rules, summary, tree, st, options.core_match)
    # 프로젝트 안의 부모 pom이 바뀐 모듈도 바뀐 것이다. 상속한 설정과 관리 버전이 달라진다
    edited = {e.path for e in res.edits}
    inherits = {m.dir for m in summary.modules if any(p in edited for p in tree.chain(m.pom)[1:])}
    pom_of = {m.dir: m.pom for m in summary.modules}
    for row in res.modules:
        path = row.get("path")
        # 웹 모듈의 packaging은 계획이 war로 바꿀 수 있다. 보고서가 결과와 같게 말하도록 계획이 쓴 pom에서 다시 읽는다
        written = modules.parse_pom_bytes(st.writes.get(pom_of.get(path, ""), b""))
        if written is not None:
            row["packaging"] = modules.text(written, "packaging") or "jar"
        row["changed"] = "true" if path in touched or path in raised or path in inherits else "false"
        # 모듈 안의 파일을 실제로 바꾸는 편집이 있을 때만 true다. 부모 pom만 바뀐 모듈은 false다
        row["edited"] = "true" if path in touched else "false"
    res.removed = sorted(st.deletes)
    res.moved = sorted(dest for dest, _data in st.moves.values())
    res.errors = st.errors
    if not res.edits:
        res.reason = "nothing to change: the project needs no edit for the framework's Boot line"
        return res
    res.upgraded = True
    res.reason = summary.reason
    return res


# ---------------------------------------------------------------------------
# 경계 검사
# ---------------------------------------------------------------------------
def _path_problem(root: Path, rel: str, must_exist: bool) -> str:
    """편집할 경로에 써도 되는지 확인하고 문제가 있으면 그 내용을 문장으로 반환한다. 빈 문자열이면 문제가 없다.
    프로젝트 밖으로 나가거나, 링크를 거치거나, 일반 파일이 아닌 경로는 문제다.
    ``must_exist``가 True면 파일이 없는 것도 문제다. 지우거나 옮길 파일을 볼 때 그렇게 쓴다."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel or re.match(r"^[A-Za-z]:", rel):
        return f"{rel or '(empty)'}: not a path inside the project"
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or parts[0] in _ALWAYS_SKIP:
        return f"{rel}: not a path inside the project"
    cur = Path(root)
    for i, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return f"{rel}: does not exist" if must_exist else ""
        except OSError as e:
            return f"{rel}: cannot be checked ({type(e).__name__})"
        last = i == len(parts) - 1
        if stat.S_ISLNK(st.st_mode):
            return f"{rel}: goes through a symbolic link"
        if last and not stat.S_ISREG(st.st_mode):
            return f"{rel}: not a regular file"
        if not last and not stat.S_ISDIR(st.st_mode):
            return f"{rel}: a parent of the path is not a folder"
    return ""


_REASON_CODE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")


def _bad_text(text: str) -> bool:
    """확인 항목의 글에 설정값이 섞였을 수 있으면 True를 반환한다. ``${…}``, 줄바꿈, ``=값``이 있는 글이다."""
    return "${" in text or "\n" in text or "\r" in text or bool(_VALUE_AFTER_EQ.search(text))


def _names_with_reasons(what: str) -> bool:
    """이름만 쓰는 항목의 글이 맞는 꼴이면 True다. 첫 부분은 이름 목록이고, ``; `` 뒤의 부분은 ``<사유>: <이름>``이다.

    For example `shopDao, view; json-view-kept: view` (`XML_BEANS_KEPT`, docs/FW-UPGRADE.md section 10). A
    reason part may stand without names (`; json-view-kept`: the bean's id is not a safe name)."""
    parts = what.split("; ")
    if not _NAME_LIST.match(parts[0]):
        return False
    for part in parts[1:]:
        head, sep, rest = part.partition(": ")
        if not sep and _REASON_CODE.match(part):
            continue                                    # 이름 없이 이유만 남은 부분
        if not (sep and _REASON_CODE.match(head) and rest and _NAME_LIST.match(rest)):
            return False
    return True


def _repair_item(it: Item) -> None:
    """글의 형식이 맞지 않는 확인 항목을 고친다. 이유 코드는 남기고 이름은 버린다. 로그 한 줄을 남긴다.

    `model.ITEM_NAMES_FIRST` codes carry names first: a part without a colon there is names, never a reason code,
    so a broken text is dropped whole. Elsewhere the reason code before the first ``:`` stays."""
    bad_file = _bad_text(it.file or "")
    what = it.what or ""
    bad_what = _bad_text(what) or (it.code in NAME_ONLY_CODES and not _names_with_reasons(what))
    if not bad_file and not bad_what:
        return
    if bad_file:
        it.file = ""
    if bad_what:
        head = what.split(":", 1)[0].strip()
        names_first = it.code in getattr(model_mod, "ITEM_NAMES_FIRST", ())
        it.what = "" if names_first or not _REASON_CODE.match(head) else head
    log.warning("framework upgrade: check item %s had a text that is not names or a reason code; it was shortened",
                it.code)


DEFAULT_MAX_NAMES = 20
_MORE = re.compile(r"^\+(\d+)(?: more)?$")


def max_names(rules: Any) -> int:
    """확인 항목 한 부분에 적는 이름의 최대 개수(``report.max_names``)를 반환한다. 값이 잘못되면 20이다."""
    try:
        n = int(rules.get("report.max_names", DEFAULT_MAX_NAMES)) if rules is not None else DEFAULT_MAX_NAMES
        return n if n >= 1 else DEFAULT_MAX_NAMES
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_MAX_NAMES


def _cap_names(names: list[str], cap: int) -> list[str]:
    """이름 목록을 ``cap``개까지만 남기고, 줄인 수를 마지막에 ``+<n>``으로 붙인다. 이미 줄인 목록이면 수를 더한다."""
    extra = 0
    if names and _MORE.match(names[-1]):            # 이미 줄인 목록이면 그 수를 이어서 센다
        extra = int(_MORE.match(names[-1]).group(1))
        names = names[:-1]
    if len(names) <= cap and not extra:
        return names
    if len(names) > cap:
        extra += len(names) - cap
        names = names[:cap]
    return names + [f"+{extra}"]


def cap_item_names(what: str, cap: int) -> str:
    """확인 항목 글의 각 부분이 이름을 ``cap``개까지만 적도록 줄인다. 넘친 수는 마지막 이름 ``+<n>``으로 쓴다.
    부분은 ``; ``로, 이름은 ``, ``로 나뉜다. ``<사유>: <이름>`` 부분은 사유를 그대로 둔다.

    docs/FW-UPGRADE.md section 10: `+<n>` is the only name that may start with `+`; an existing `+<n>` / `+<n> more` at the end of
    a part is added to the new count, so capping twice gives the same text."""
    if not what or ", " not in what:
        return what
    parts = []
    for part in what.split("; "):
        head, sep, rest = part.partition(": ")
        if sep and _REASON_CODE.match(head) and rest and not rest[0].isdigit():
            parts.append(f"{head}: {', '.join(_cap_names(rest.split(', '), cap))}")
        else:
            parts.append(", ".join(_cap_names(part.split(", "), cap)))
    return "; ".join(parts)


def _row_dir(path: Any) -> str:
    """결과에 기록된 모듈 폴더를 비교하기 좋게 다듬는다. 앞의 ``./``와 뒤의 ``/``를 뗀다.
    빈 문자열은 프로젝트 루트를 뜻한다."""
    d = str(path or "").strip()
    while d.startswith("./"):
        d = d[2:]
    d = d.rstrip("/")
    return "" if d in ("", ".") else d


def _inside(d: str, rel: str) -> bool:
    """``rel``이 폴더 ``d`` 안에 있으면 True를 반환한다. ``d``가 빈 문자열이면 프로젝트 루트라 항상 True다."""
    return not d or rel == d or rel.startswith(d + "/")


def _owner_dir(result: UpgradeResult, rel: str) -> str:
    """결과에 기록된 모듈 가운데 ``rel``이 속한 가장 안쪽 모듈의 폴더를 반환한다.
    속한 모듈이 없으면 빈 문자열이다. 그때는 프로젝트 루트에 속한 파일로 본다."""
    best = ""
    for row in result.modules:
        d = _row_dir(row.get("path"))
        if d and _inside(d, rel) and len(d) > len(best):
            best = d
    return best


def _import_roots(result: UpgradeResult, path: str, rules: Any) -> list[str]:
    """만든 Java 파일이 가져오는 ``classpath:`` 위치를 어느 리소스 폴더에서 찾아야 하는지 반환한다.
    결과를 쓰기 전에, 가져오는 XML이 실제로 있는지 확인할 때 쓴다.
    계획이 남긴 폴더 기록을 쓰고, 기록이 없거나 다른 모듈의 폴더면 규칙이 정한 리소스 폴더를 쓴다.

    The class's module is the innermost row of `result.modules` whose folder holds the file (the tree root when
    none does). The pipeline records, for every application class it writes, the resource roots of that module
    (`UpgradeResult.app_resource_roots`); the record is believed only when the innermost row holding each
    recorded root is that same module (a nested child module's folder, or a child's folder for a class of the
    tree root, is not). Otherwise (no record, or a record that points elsewhere) the module's roots come from the
    same `_resource_roots` the pipeline uses: the wall repeats no folder rule of its own."""
    best = _owner_dir(result, path)
    recorded = (getattr(result, "app_resource_roots", None) or {}).get(path)
    if recorded and all(_owner_dir(result, _row_dir(r)) == best for r in recorded):
        return list(recorded)
    return _resource_roots(rules, SimpleNamespace(dir=best or "."))


def check_result(root: Path, result: UpgradeResult, rules: Any = None) -> list[str]:
    """업그레이드 결과를 쓰기 전에 부품 사이의 약속을 확인하고 문제 문장 목록을 반환한다. 비어 있으면 괜찮다.
    - 경로 하나에 편집은 하나이고, 모든 경로가 트리 안의 일반 파일 자리다
    - 애플리케이션 클래스가 가져오는 ``classpath:`` 위치는 편집 뒤에 그 클래스 모듈의 리소스 폴더에 있어야 한다
    - 다른 편집이 지우는 파일을 쓰는 편집이 없다
    - 확인 항목의 코드는 아는 코드다. 글의 형식이 맞지 않는 항목은 멈추지 않고 고친다(``_repair_item``)
    - 항목 한 부분의 이름은 ``report.max_names``개까지만 남긴다. ``rules``가 없으면 20개다"""
    root = Path(root)
    cap = max_names(rules)
    problems: list[str] = []
    seen: dict[str, int] = {}
    written: set[str] = set()
    removed: set[str] = set()
    for e in result.edits:
        if e.kind not in (EDIT_WRITE, EDIT_MOVE, EDIT_DELETE):
            problems.append(f"{e.path}: unknown edit kind {e.kind!r}")
            continue
        targets = [e.path] + ([e.dest] if e.kind == EDIT_MOVE else [])
        if e.kind == EDIT_MOVE and not e.dest:
            problems.append(f"{e.path}: a move without a destination")
            continue
        for p in targets:
            seen[p] = seen.get(p, 0) + 1
        if e.kind == EDIT_WRITE:
            written.add(e.path)
            pr = _path_problem(root, e.path, must_exist=False)
        elif e.kind == EDIT_DELETE:
            removed.add(e.path)
            pr = _path_problem(root, e.path, must_exist=True)
        else:
            removed.add(e.path)
            written.add(e.dest)
            pr = _path_problem(root, e.path, must_exist=True) or _path_problem(root, e.dest, must_exist=False)
            if not pr and os.path.lexists(root / e.dest):
                pr = f"{e.dest}: a move would overwrite an existing file"
        if pr:
            problems.append(pr)
    for p, n in sorted(seen.items()):
        if n > 1:
            problems.append(f"the planned changes edit {p} {n} times")
    for p in sorted(written & removed):
        problems.append(f"the planned changes write {p} and remove it at the same time")

    def exists_after(rel: str) -> bool:
        if rel in written:
            return True
        if rel in removed:
            return False
        return not _path_problem(root, rel, must_exist=True)

    for e in result.edits:
        if e.kind != EDIT_WRITE or not e.path.endswith(".java") or b"@ImportResource" not in e.data:
            continue
        roots = _import_roots(result, e.path, rules)
        for m in _CLASSPATH_LITERAL.finditer(e.data):
            loc = m.group(1).decode("utf-8", "replace").lstrip("/")
            as_written = m.group(0).decode("utf-8", "replace").strip('"')
            if "${" in loc and any((it.what or "").startswith("placeholder-location")
                                   for it in result.items if it.code == "WEB_FOLLOWUP"):
                continue                                 # 플레이스홀더 위치는 실행할 때 정해진다. 항목이 이를 알린다
            if _WILDCARD.search(loc) or not any(exists_after(_join(r, loc)) for r in roots):
                # 모듈 안에 없는 위치는 그 위치를 이름으로 든 항목이 있어야 한다(쓰인 그대로 가져온 것)
                if any(as_written in (it.what or "") for it in result.items if it.code == "WEB_FOLLOWUP"):
                    continue
                problems.append(f"the generated {posixpath.basename(e.path)} would import classpath:{loc}, which does not "
                                "exist after the upgrade")
    for it in result.items:
        if it.code not in ITEM_CODES:
            problems.append(f"the upgrade made a check item of an unknown kind ({_safe_label(it.code) or '?'})")
            continue
        _repair_item(it)
        it.what = cap_item_names(it.what or "", cap)
    return problems


__all__ = ["cap_item_names", "check_result", "max_names", "upgradable_summary", "upgrade_project"]
