"""사내 프레임워크 프로젝트를 Spring Boot 프로젝트로 전환하는 접수 단계의 도우미 함수를 모은 모듈.

Used by `Orchestrator._intake_convert` (docs/INTERFACES.md "v2.1z-cl" and "v2.1z-cm").
Pure helpers: the run value `framework_mode`, the names read from the as-is root pom, the working-tree swap and the
summary records. Nothing here calls Maven or the network; the repository lookup is passed in.

Carry of the project's own code (docs/INTERFACES.md "v2.1z-do"): `apply_carry` fills the carry fields of
`ConversionInfo` from `ConvertResult.own` / `.context` (rows capped by `carry.cap_rows`, counts uncapped);
`carry_record` is the whole list for `<run dir>/convert/carry.json`, every string through `scrub_text`.

Port of the classes left for using the framework (docs/INTERFACES.md "v2.1z-dp" part 5): `apply_port` fills the
`port*` / `ported*` fields, `port_record` is the `port` key of carry.json; the LLM's text goes through `port_text`
only (scrubbed, newlines to spaces, 300 characters, 8 assumptions per class). `apply_carry` may run a second time on
the same `ConversionInfo` after an applied port: every field it fills is replaced, `web_xml` is read, not written.

Working-tree swap (`TreeSwap`): nothing of the as-is tree is deleted before the conversion commit exists. Every entry
of the project root except `.git` and `.sbmig` is renamed into `<run dir>/convert/asis/` (one `os.rename` per
top-level entry: same file system, no copy, ignored and untracked files included), the generated files are moved in
(`shutil.move`: a rename, the mode bits stay), the caller commits, and only then the aside folder is removed. On any
failure in between `rollback` removes what the generated tree put in place and renames every entry back; a read-only
directory gets the owner's write bit for its rename and its mode back right after. Symlinks are renamed or removed as
links, never followed. A generated path that is absolute, has `..`, or starts with a kept name is refused with
ValueError before anything is moved.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from sbmig.core.models import FRAMEWORK_MODE_REDUCED, FRAMEWORK_MODES, ConversionInfo

CONVERT_COMMIT = "convert: generated Spring Boot project"
FLAG_CONVERTED = "framework-converted"           # 주의 코드가 아니다
FLAG_UNAVAILABLE = "aborted:convert-unavailable"
FLAG_FAILED = "aborted:convert-failed"
QUEUE_CAP = 200                                  # report.json에 넣는 확인 항목 수 상한
RESOURCES_CAP = 200                              # report.json에 넣는 그 밖의 classpath 파일 경로 수 상한
CONVERT_DIR = "convert"                          # 실행 폴더 안에서 전환 결과를 두는 폴더
KEEP_NAMES = (".git", ".sbmig")                  # 작업 트리를 바꿀 때 남기는 이름
UNAVAILABLE_PREFIX = "framework conversion is not available: "
FAILED_PREFIX = "framework conversion failed: "
SKIPPED_LINE = ("framework conversion found nothing to convert (no service XML and no SQL file of the framework): the "
                "project was left as uploaded and migrated as with the way 'reduced'")
UNREADABLE_LINE_HEAD = "framework conversion found "
FLAG_FORCED = "convert-forced"                   # 주의 코드가 아니다
# 프레임워크의 서비스 XML과 SQL 파일이 없는 프로젝트를 전환했을 때의 인수인계 문장
FORCED_LINE = ("framework conversion: the project has no service XML and no SQL file of the framework, so nothing "
               "was generated from service definitions: the result holds the project's own classes, libraries, bean "
               "settings and pages as they were carried over")
# 전환하지 않고 넘어간 이유 코드. 저널 framework_convert_skipped의 reason이다
SKIP_NOTHING, SKIP_UNREADABLE, SKIP_CARRY_OFF, SKIP_NO_CARRY, SKIP_DRY_RUN = (
    "nothing to convert", "nothing readable", "carry off", "nothing to carry", "dry_run")
CHOSEN_SKIPPED_HEAD = "framework conversion was chosen for this run but was not done ("
CHOSEN_SKIPPED_TAIL = "): the project was left as uploaded and migrated as with the way 'reduced'"
_CHOSEN_WHY = {
    SKIP_NOTHING: "no service XML and no SQL file of the framework, and converting such a project is switched off",
    SKIP_CARRY_OFF: ("no service XML and no SQL file of the framework, and carrying the project's own code is "
                     "switched off"),
    SKIP_NO_CARRY: "no service XML and no SQL file of the framework, and no Java source or page to carry",
}


def chosen_skipped_line(reason: str, candidates: int = 0) -> str:
    """전환을 직접 고른 실행이 전환하지 않고 넘어갔을 때의 인수인계 문장을 반환한다.
    모르는 이유 코드면 "nothing to convert"의 문장을 쓴다.

    Contract: docs/INTERFACES.md "v2.1z-dq" part 4. The Korean patterns of sbmig/report/i18n.py depend on the exact
    wording of every variant."""
    if reason == SKIP_UNREADABLE:
        why = (f"{int(candidates)} files look like framework files by name but none could be read as one, and "
               "converting such a project is switched off")
    else:
        why = _CHOSEN_WHY.get(reason, _CHOSEN_WHY[SKIP_NOTHING])
    return f"{CHOSEN_SKIPPED_HEAD}{why}{CHOSEN_SKIPPED_TAIL}"


def forced_unreadable_line(candidates: int) -> str:
    """서비스 XML과 SQL 파일 없이 전환했는데 이름이 프레임워크 파일 같은 파일을 하나도 읽지 못했을 때의 문장을 반환한다.
    전환한 실행에 쓰는 문장이다. 전환하지 않은 실행에는 :func:`unreadable_line`을 쓴다."""
    return (f"framework conversion: {int(candidates)} files look like framework files by name, but none could be "
            "read as one; nothing was generated from them")


def unreadable_line(candidates: int) -> str:
    """이름은 프레임워크 파일 같은데 하나도 읽지 못해서 전환하지 않았을 때의 인수인계 문장을 만든다.
    ``candidates``는 그런 파일의 수다. 프레임워크 파일이 아예 없던 실행의 문장(``SKIPPED_LINE``)과 구분한다."""
    return (f"{UNREADABLE_LINE_HEAD}{candidates} files that look like framework files by name, but none could be read "
            "as one: the project was handled without the conversion, as with the way 'reduced'")


CONVERTED_WAY = "convert"                         # 전환한 실행의 FrameworkUse.way 값
STILL_REACHED_HEAD = "framework conversion: the generated project still reaches the in-house framework: "
STILL_REACHED_LIBRARY = ("the owners must replace or upgrade the named library with a version that does not depend on "
                         "the framework")
STILL_REACHED_OTHER = "the owners must take the framework out of the named place"
STILL_REACHED_SHOWN = 5                           # 이 문장에 보여 주는 항목 수 상한


def keep_full_scope(use: Any) -> Any:
    """전환한 실행의 프레임워크 검사 결과를 전체 이관으로 고정한 복사본을 반환한다. 찾은 근거는 그대로 둔다.
    전환한 결과는 Spring Boot 프로젝트라서, 라이브러리가 프레임워크를 가져와도 이관 범위를 줄이지 않는다.

    `way` = `convert` tells later readers (`framework_libs.framework_run`) that this is not a framework run.
    Contract: docs/INTERFACES.md "v2.1z-ft"."""
    from sbmig.analyze.framework import summary_text
    return use.model_copy(update={
        "scope": "full", "way": CONVERTED_WAY,
        "reason": f"framework artifact {summary_text(use)} found in the converted project → full migration"})


def still_reached_followup(use: Any, own: Iterable[str] = ()) -> str:
    """전환한 프로젝트에 프레임워크를 아직 가져오는 라이브러리와 그 프레임워크 아티팩트를 알리는 인수인계 문장을 만든다.
    근거가 없으면 빈 문자열이다. ``own``은 프로젝트 자신의 모듈(``g:a``)이다. 모듈은 라이브러리로 적지 않는다.

    The library is the first artifact of `via` that is not a module of the project. The Korean pattern of
    sbmig/report/i18n.py depends on the exact wording."""
    modules = set(own)
    items: list[str] = []
    library = other = False
    for e in getattr(use, "evidence", None) or []:
        fw = f"`{e.artifact}{' ' + e.version if e.version else ''}`"
        lib = next((c for c in e.via[:-1] if ":".join(c.split(":")[:2]) not in modules), "")
        if lib:
            item, library = f"`{lib}` brings {fw}", True
        elif e.source == "transitive":
            # 다른 모듈이 직접 선언한 프레임워크다. 경로에 라이브러리가 없으면 그 모듈을 적는다
            item, other = f"{fw} is declared in `{e.via[-2] if len(e.via) > 1 else e.where}`", True
        elif e.source == "parent":
            item, other = f"{fw} is inherited from the parent pom `{e.parent or e.where}`", True
        elif e.source == "bundled":
            item, other = f"{fw} lies in the project as `{e.where}`", True
        else:
            item, other = f"{fw} is declared in `{e.where}`", True
        if item not in items:
            items.append(item)
    if not items:
        return ""
    more = len(items) - STILL_REACHED_SHOWN
    shown = "; ".join(items[:STILL_REACHED_SHOWN]) + (f"; and {more} more" if more > 0 else "")
    todo = "; ".join(x for x, on in ((STILL_REACHED_LIBRARY, library), (STILL_REACHED_OTHER, other)) if on)
    return f"{STILL_REACHED_HEAD}{shown} — the run stayed a full migration; {todo}"


DUPLICATE_LINE_HEAD = "framework conversion: duplicate request mappings in the generated controllers"
FLAG_WEBXML = "webxml-not-carried"               # 주의 코드가 아니다
WEBXML_LINE_HEAD = "framework conversion: the generated project has no web.xml"
WEBXML_SECTION = "web.xml declarations not carried"   # 영어 보고서의 절 제목


def web_xml_followup(total: int, counts: dict[str, int]) -> str:
    """원본 web.xml의 선언이 결과에 없다는 인수인계 문장을 반환한다. 행이 없으면 빈 문자열이다.
    종류별 개수만 쓰고 값은 쓰지 않는다."""
    if total <= 0:
        return ""
    from sbmig.fwconvert.webxml_left import KINDS
    kinds = ", ".join(f"{k} {int(counts[k])}" for k in KINDS if counts.get(k))
    return (f"{WEBXML_LINE_HEAD}; {total} declarations of the source web.xml ({kinds}) are not in the result and "
            "were not carried over: the build passes without them and the difference shows only when the "
            f"application runs (see \"{WEBXML_SECTION}\")")

_JAVA_PACKAGE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
_ARTIFACT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def parse_framework_mode(value: Any, default: Any = FRAMEWORK_MODE_REDUCED) -> str:
    """처리 방법 값(``--framework-mode``)을 ``FRAMEWORK_MODES`` 중 하나로 바꾼다. 대소문자와 앞뒤 공백은 무시한다.
    None이나 빈 문자열이면 ``default``를 쓴다. 모르는 값이면 ValueError를 던진다."""
    text = "" if value is None else str(value).strip().lower()
    if not text:
        text = "" if default is None else str(default).strip().lower()
    if not text:
        return FRAMEWORK_MODE_REDUCED
    if text not in FRAMEWORK_MODES:
        raise ValueError(f"framework_mode must be one of: {', '.join(FRAMEWORK_MODES)}")
    return text


@dataclass(frozen=True)
class PomNames:
    """루트 pom에서 읽은 groupId와 artifactId를 담는 클래스."""
    group_id: str
    artifact_id: str


def _legal_package(name: str) -> bool:
    """groupId를 생성할 프로젝트의 Java 패키지로 쓸 수 있으면 True를 반환한다. Java 예약어가 든 이름은 쓸 수 없다."""
    if not _JAVA_PACKAGE_RE.match(name):
        return False
    from sbmig.fwconvert.naming import JAVA_KEYWORDS
    return not any(seg in JAVA_KEYWORDS for seg in name.split("."))


NO_ROOT_POM = "the project has no root pom to take the package from"
ROOT_POM_SOURCE = "root pom"                     # 이름을 루트 pom에서 가져왔을 때의 출처
TOP_POM_SOURCE = "top pom "                      # 이름을 최상위 pom에서 가져왔을 때의 출처 앞부분. 뒤에 경로가 온다
PLANNED_SOURCE = "top poms "                     # 만들 집계 pom의 계획에서 가져왔을 때의 출처 앞부분. 뒤에 경로들이 온다
SEPARATE_TOPS_SHOWN = 5                          # "separate top poms" 문장에 쓰는 경로 수 상한


def read_root_pom(root: Path) -> tuple[PomNames | None, str]:
    """프로젝트 루트 pom.xml의 groupId와 artifactId를 읽는다. Maven은 호출하지 않는다.
    groupId가 없으면 ``<parent>``의 groupId를 쓴다. 속성은 그 pom의 ``<properties>``로만 푼다.
    쓸 수 있으면 (이름, 빈 문자열)을, 쓸 수 없으면 (None, 그 이유)를 반환한다.

    Reasons (English, they end up in the refusal sentence): "the project has no root pom to take the package from",
    "the root pom cannot be read (<why>)", "the root pom has no groupId", "the root pom's groupId '<g>' cannot be used
    as a package", "the root pom has no artifactId", "the root pom's artifactId '<a>' cannot be used as a project
    name". A Java keyword segment (`new`) is not a legal package."""
    p = Path(root) / "pom.xml"
    try:
        if p.is_symlink() or not p.is_file():
            return None, NO_ROOT_POM
    except OSError as e:
        return None, f"the root pom cannot be read ({type(e).__name__})"
    return _read_pom_names(p, "pom.xml", "the root pom")


def _read_pom_names(p: Path, label: str, subject: str) -> tuple[PomNames | None, str]:
    """pom 하나에서 groupId와 artifactId를 읽어, 생성할 프로젝트의 패키지와 이름으로 쓸 수 있는지 확인한다.
    쓸 수 있으면 (이름, 빈 문자열)을 반환한다.
    쓸 수 없으면 (None, 이유)를 반환한다. 이유는 ``subject``로 시작하는 문장이고, 전환을 거절하는 안내에 쓴다.

    The one set of reading rules for the root pom and a top pom: groupId else the parent's, `${…}` from the pom's
    own `<properties>` only, the groupId must be a legal Java package, the artifactId a legal project name."""
    from sbmig.analyze.pom_parser import interpolate, parse_pom_text
    try:
        if p.is_symlink() or not p.is_file():
            return None, f"{subject} cannot be read (not a regular file)"
        data = p.read_bytes()
    except OSError as e:
        return None, f"{subject} cannot be read ({type(e).__name__})"
    try:
        raw = parse_pom_text(data, label)
    except ValueError as e:
        if "missing <artifactId>" in str(e):
            return None, f"{subject} has no artifactId"
        return None, f"{subject} cannot be read (not well-formed XML)"
    props = dict(raw.properties or {})
    group = (interpolate(raw.eff_group, props) or "").strip()
    artifact = (interpolate(raw.artifact_id, props) or "").strip()
    if not group:
        return None, f"{subject} has no groupId"
    if not _legal_package(group):
        return None, f"{subject}'s groupId '{group[:80]}' cannot be used as a package"
    if not _ARTIFACT_RE.match(artifact):
        return None, f"{subject}'s artifactId '{artifact[:80]}' cannot be used as a project name"
    return PomNames(group_id=group, artifact_id=artifact), ""


def _planned_names(ws: Any) -> tuple[PomNames, str] | None:
    """접수가 이 트리에 만들 집계 pom의 계획에서 패키지와 프로젝트 이름을 가져온다. (이름, 출처)를 반환한다.
    계획이 없거나, 어느 pom에도 groupId가 없거나, 쓸 수 없는 이름이면 None이다. 계획은 읽기만 하고 파일을 만들지 않는다.

    The plan of `sbmig.analyze.aggregator.plan_aggregator` (None = the tree is refused): its `group_id` and its `name`
    (not `artifact_id`, which gets `-aggregator` when a member has the name). The plan's own stand-in group id, used
    when no pom has one, is not a package of the project and is not taken."""
    from sbmig.analyze.aggregator import plan_aggregator
    from sbmig.analyze.pom_parser import parse_poms
    plan = plan_aggregator(ws)
    if plan is None or not plan.modules:
        return None
    group, name = str(plan.group_id or "").strip(), str(plan.name or "").strip()
    if group not in {p.group_id for p in parse_poms(ws)[0]} or not _legal_package(group) or not _ARTIFACT_RE.match(name):
        return None
    shown = ", ".join(f"{m}/pom.xml" for m in plan.modules[:SEPARATE_TOPS_SHOWN])
    more = len(plan.modules) - SEPARATE_TOPS_SHOWN
    return (PomNames(group_id=group, artifact_id=name),
            f"{PLANNED_SOURCE}{shown}" + (f" and {more} more" if more > 0 else ""))


def read_names(ws: Any, planned: bool = False) -> tuple[PomNames | None, str, str]:
    """전환에 쓸 패키지와 프로젝트 이름을 프로젝트의 pom에서 읽는다. Maven은 호출하지 않는다.
    루트 pom이 있으면 루트 pom에서, 없으면 최상위 pom에서 읽는다.
    최상위 pom이 여럿이면 다른 pom을 묶는 pom이 하나뿐일 때 그 pom을 쓴다.
    ``planned``가 True면, 그런 pom이 없을 때 접수가 만들 집계 pom의 계획에서 이름을 가져온다.
    (이름, 문제, 출처)를 반환한다. 쓸 수 없으면 이름은 None이고 문제에 이유가 있다. 예외를 던지지 않는다.

    Source: "root pom", "top pom <path>" or, with `planned` (v2.1z-fy part B: the caller has no
    `convert.package_root` to fall back to), "top poms <paths of the plan's modules>". The root pom path is `read_root_pom` unchanged. A top pom is read by
    the same rules with the subject "the top pom <path>"; several top poms and not exactly one that aggregates =
    "the project has no root pom and <n> separate top poms (<up to 5 paths>); the package cannot be taken from one
    of them". Top poms come from `sbmig.analyze.aggregator.top_poms` (stray copies and unparsable poms left out).
    Never reads a generated aggregator: the conversion runs before intake writes one. Contract:
    docs/INTERFACES.md "v2.1z-dq" part 2."""
    root = Path(ws.root)
    p = root / "pom.xml"
    try:
        regular = p.is_file() and not p.is_symlink()
    except OSError:
        regular = False
    if regular:
        names, problem = read_root_pom(root)
        return names, problem, ROOT_POM_SOURCE
    try:
        from sbmig.analyze.aggregator import top_poms
        tops = [t for t in top_poms(ws) if t.path != "pom.xml"]
    except Exception:  # noqa: BLE001 - pom 목록을 만들지 못하면 루트 pom이 없는 것과 같게 본다
        tops = []
    if not tops:
        return None, NO_ROOT_POM, ""
    if len(tops) == 1:
        top = tops[0]
    else:
        aggregating = [t for t in tops if t.aggregates]
        if len(aggregating) != 1:
            try:
                found = _planned_names(ws) if planned else None
            except Exception:  # noqa: BLE001 - 계획을 읽지 못하면 이름을 정하지 못한 것으로 본다
                found = None
            if found is not None:
                return found[0], "", found[1]
            shown = ", ".join(t.path for t in tops[:SEPARATE_TOPS_SHOWN])
            return (None, f"the project has no root pom and {len(tops)} separate top poms ({shown}); the package "
                          "cannot be taken from one of them", "")
        top = aggregating[0]
    names, problem = _read_pom_names(root / top.path, top.path, f"the top pom {top.path}")
    return names, problem, f"{TOP_POM_SOURCE}{top.path}"


def root_pom_names(root: Path) -> PomNames | None:
    """루트 pom에서 쓸 수 있는 groupId와 artifactId를 반환한다. 쓸 수 없으면 None을 반환한다."""
    return read_root_pom(root)[0]


def project_domain(name: str, domains: Iterable[str]) -> str:
    """프로젝트 이름이 ``<코드>-``로 시작하고 그 코드가 ``domains``에 있으면 설정에 적힌 코드를 반환한다.
    대소문자는 가리지 않는다. 맞는 코드가 없으면 빈 문자열을 반환한다."""
    head = re.split(r"[-_]", str(name or "").strip(), maxsplit=1)[0].lower()
    if not head or head == str(name or "").strip().lower():
        return ""
    for d in domains or []:
        if str(d).strip().lower() == head:
            return str(d).strip()
    return ""


def is_duplicate_mapping(line: str) -> bool:
    """전환 오류 문장이 생성한 컨트롤러의 주소 중복(``duplicate_mappings``의 줄)이면 True를 반환한다."""
    t = str(line or "")
    return ": claimed by " in t or " differ only in case: " in t or t.lower().startswith("duplicate mapping")


def duplicate_followup(errors: Iterable[str], limit: int = 5) -> str:
    """전환이 만든 컨트롤러들의 주소가 겹쳤다는 오류를 인수인계 한 줄로 모은다. 겹치면 애플리케이션이 시작되지 않는다.
    전환 오류 가운데 주소 중복이 없으면 빈 문자열이고, 인수인계에 줄을 넣지 않는다."""
    dups = [str(e) for e in errors or [] if is_duplicate_mapping(e)]
    if not dups:
        return ""
    shown = "; ".join(dups[:limit]) + (f"; (+{len(dups) - limit} more)" if len(dups) > limit else "")
    return (f"{DUPLICATE_LINE_HEAD} ({len(dups)}): two handlers answer the same address and the application does not "
            f"start until the owners keep one of them — {shown}")


def newest_release(lookup: Any, key: str) -> str:
    """저장소 조회기에서 ``g:a``의 최신 정식 릴리스를 찾아 반환한다. 프리릴리스는 뺀다.
    조회기가 없거나 찾지 못하면 빈 문자열을 반환한다. 예외를 던지지 않는다."""
    g, _, a = str(key).partition(":")
    if lookup is None or not g or not a:
        return ""
    try:
        from sbmig.build.repo_versions import is_prerelease
        for v in reversed(list(lookup.versions(g, a) or [])):
            if v and not is_prerelease(v):
                return str(v)
    except Exception:  # noqa: BLE001 - 조회 실패는 찾지 못한 것으로 본다
        return ""
    return ""


def _owner_writable(path: Path) -> int | None:
    # 쓰기 권한이 없는 폴더는 주인 쓰기 권한을 잠시 주고 원래 권한을 반환한다. 이미 쓸 수 있으면 None이다
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_mode & stat.S_IWUSR:
        return None
    os.chmod(path, stat.S_IMODE(st.st_mode) | stat.S_IWUSR)
    return stat.S_IMODE(st.st_mode)


def _chmod_twice(path: Path, mode: int) -> None:
    # 권한을 돌려놓는 일은 한 번 더 시도한다. 두 번째도 실패하면 OSError를 던진다
    try:
        os.chmod(path, mode)
    except OSError:
        os.chmod(path, mode)


def rename_entry(src: Path, dst: Path) -> None:
    """항목 하나를 같은 파일 시스템 안에서 이름만 바꿔 옮긴다. 링크는 따라가지 않는다.
    읽기 전용 폴더는 옮기는 동안만 쓰기 권한을 준다. 옮기지 못해도 원래 권한으로 돌린다.
    실패하면 OSError를 던진다. 옮긴 뒤 권한을 돌리다 실패해도 던진다. 그때 항목은 이미 ``dst``에 있다."""
    src, dst = Path(src), Path(dst)
    restore: list[tuple[Path, int]] = []
    own: int | None = None
    renamed = False
    try:
        for d in {src.parent, dst.parent}:
            m = _owner_writable(d)
            if m is not None:
                restore.append((d, m))
        own = _owner_writable(src)                # 폴더를 다른 폴더로 옮기려면 그 폴더에도 쓰기 권한이 있어야 한다
        os.rename(src, dst)
        renamed = True
    finally:
        errors: list[OSError] = []
        if own is not None:
            try:
                _chmod_twice(dst if renamed else src, own)
            except OSError as e:
                errors.append(e)
        for d, m in restore:
            try:
                _chmod_twice(d, m)
            except OSError:
                pass
        if errors and renamed:
            raise errors[0]


def _force_remove(path: Path) -> None:
    """파일이나 폴더를 지운다. 되돌리기에서 생성한 프로젝트의 파일을 치울 때와 옮겨 둔 폴더를 정리할 때 쓴다.
    읽기 전용이라 지우지 못한 항목은 그 부모 폴더에 쓰기 권한을 주고 다시 지운다. 링크는 링크만 지운다.
    이미 없는 파일이면 그대로 끝낸다. 그래도 지우지 못하면 OSError를 던진다."""
    def again(func: Any, p: str, _exc: Any) -> None:
        for d in (os.path.dirname(p), p):
            try:
                if os.path.isdir(d) and not os.path.islink(d):
                    os.chmod(d, stat.S_IMODE(os.lstat(d).st_mode) | stat.S_IRWXU)
            except OSError:
                pass
        func(p)
    p = Path(path)
    if p.is_symlink() or not p.is_dir():
        try:
            p.unlink()
        except FileNotFoundError:
            return
        except PermissionError:
            again(os.unlink, str(p), None)
        return
    shutil.rmtree(p, onerror=again)


SWAP_MARKER = "swap.json"                         # 작업 트리를 바꾸는 중임을 알리는 표시 파일(실행 폴더의 convert/ 안)


def write_marker(path: Path, data: dict[str, Any]) -> None:
    """표시 파일을 원자적으로 쓴다. 실패하면 OSError를 던진다."""
    import json
    tmp = Path(path).with_name(Path(path).name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class TreeSwap:
    """작업 트리를 생성한 프로젝트로 바꾸는 클래스. 전환 커밋이 생기기 전에는 as-is 파일을 지우지 않는다.
    as-is 항목은 실행 폴더의 ``convert/asis``로 옮겨 두고, 실패하면 그대로 되돌린다.

    An entry counts as moved the moment `os.rename` returns (checked by its presence in the aside folder, so a
    failure after the rename, such as the chmod giving a read-only folder its mode back, never strands it). Each
    entry's own mode is recorded before the move and given back after the move back. `rollback` also sweeps
    whatever is still in the aside folder, and reports it as put back only when that folder is listed empty."""

    def __init__(self, root: Path, aside: Path, keep: Iterable[str] = KEEP_NAMES):
        self.root, self.aside, self.keep = Path(root), Path(aside), set(keep)
        self.pending: list[str] = []     # 아직 옮기지 않은 as-is 항목
        self.moved: list[str] = []       # 옮겨 둔 as-is 항목
        self.modes: dict[str, int] = {}  # 옮기기 전 항목의 권한
        self.asis_names: set[str] = set()  # 옮기려던 as-is 항목 전체
        self.started = False

    def move_aside(self) -> int:
        """``keep``을 뺀 최상위 항목을 모두 옮겨 두고 옮긴 개수를 반환한다.
        옮겨 둘 폴더가 이미 있고 비어 있지 않으면 아무것도 옮기기 전에 ValueError를 던진다."""
        if self.aside.exists() or self.aside.is_symlink():
            if self.aside.is_symlink() or not self.aside.is_dir() or any(self.aside.iterdir()):
                raise ValueError(f"{self.aside} exists and is not empty: the as-is tree was not moved")
        else:
            self.aside.mkdir(parents=True)
        self.pending = sorted(e.name for e in self.root.iterdir() if e.name not in self.keep)
        self.asis_names = set(self.pending)
        self.started = True
        while self.pending:
            name = self.pending[0]
            st = os.lstat(self.root / name)
            if not stat.S_ISLNK(st.st_mode):
                self.modes[name] = stat.S_IMODE(st.st_mode)
            try:
                rename_entry(self.root / name, self.aside / name)
            finally:
                # 이름이 바뀌었으면 그 뒤에 무엇이 실패했든 옮긴 항목이다
                there = self.aside / name
                if there.exists() or there.is_symlink():
                    self.moved.append(self.pending.pop(0))
        return len(self.moved)

    def move_in(self, src: Path, files: Iterable[str]) -> int:
        """생성한 프로젝트의 파일을 비워 둔 프로젝트 루트로 옮긴다. ``move_aside`` 다음에 호출한다."""
        return move_tree(src, self.root, files)

    def _back(self, name: str) -> None:
        """옮겨 둔 as-is 항목 하나를 원래 위치로 되돌리고 원래 권한을 돌려준다. 두 번 해도 안 되면 OSError를 던진다."""
        target = self.root / name
        try:
            rename_entry(self.aside / name, target)
        except OSError:
            # 이름이 바뀐 뒤의 실패면 권한만 아래에서 돌린다. 옮기지 못했으면 한 번 더 시도한다
            if not (target.exists() or target.is_symlink()):
                rename_entry(self.aside / name, target)
        mode = self.modes.get(name)
        if mode is not None and not target.is_symlink() and stat.S_IMODE(os.lstat(target).st_mode) != mode:
            _chmod_twice(target, mode)

    def _listing(self, folder: Path) -> list[str]:
        # 목록을 읽지 못하면 한 번 더 시도한다. 두 번째도 실패하면 OSError를 던진다
        try:
            return sorted(e.name for e in folder.iterdir())
        except OSError:
            return sorted(e.name for e in folder.iterdir())

    def rollback(self) -> tuple[str, list[str]]:
        """생성한 파일을 치우고 옮겨 둔 as-is 항목을 모두 제자리로 되돌린다. 예외를 던지지 않는다.
        (실패 내용, 옮겨 둔 폴더에 남은 항목)을 반환한다. 둘 다 비어 있어야 모두 되돌린 것이다.
        단계마다 따로 보호한다. 옮겨 둔 폴더는 마지막에 다시 읽어서 남은 항목을 반환한다."""
        if not self.started:
            return "", []
        problems: list[str] = []
        still = set(self.pending)
        try:
            names = self._listing(self.root)
        except OSError as e:
            problems.append(f"the project folder could not be listed: {type(e).__name__}: {e}")
            names = []
        for name in names:
            if name in self.keep or name in still:
                continue
            try:
                _force_remove(self.root / name)      # 생성한 트리가 이미 놓은 항목이다
            except OSError as e:
                problems.append(f"{name}: {type(e).__name__}: {e}")
        for name in reversed(list(self.moved)):
            try:
                self._back(name)
                self.moved.remove(name)
            except OSError as e:
                problems.append(f"{name}: {type(e).__name__}: {e}")
        # 목록만 믿지 않는다. 옮겨 둔 폴더에 남은 항목도 되돌린다
        try:
            rest = self._listing(self.aside) if self.aside.is_dir() else []
        except OSError as e:
            problems.append(f"{self.aside}: {type(e).__name__}: {e}")
            rest = []
        for name in rest:
            target = self.root / name
            if target.exists() or target.is_symlink():
                if name not in self.asis_names:
                    problems.append(f"{name}: the project has an entry of that name again")
                    continue
                try:
                    _force_remove(target)            # 같은 이름을 생성한 트리가 놓았다
                except OSError as e:
                    problems.append(f"{name}: {type(e).__name__}: {e}")
                    continue
            try:
                self._back(name)
            except OSError as e:
                problems.append(f"{name}: {type(e).__name__}: {e}")
        left: list[str] = []
        try:
            left = self._listing(self.aside) if self.aside.exists() else []
        except OSError as e:
            problems.append(f"{self.aside}: {type(e).__name__}: {e}")
            left = ["(the folder could not be listed)"]
        if not left and self.aside.is_dir():
            try:
                self.aside.rmdir()
            except OSError as e:
                problems.append(f"{self.aside}: {type(e).__name__}: {e}")
        return "; ".join(dict.fromkeys(problems))[:500], left

    def finish(self) -> None:
        """전환 커밋이 생긴 뒤 옮겨 둔 as-is 항목을 지운다. 실패하면 OSError를 던진다."""
        if self.aside.exists():
            _force_remove(self.aside)


def generated_paths(src: Path, keep: Iterable[str] = KEEP_NAMES) -> tuple[list[str], list[str]]:
    """생성 폴더의 일반 파일 경로 목록과 건너뛸 심볼릭 링크 목록을 정렬해서 반환한다. 링크는 따라가지 않는다.
    경로가 폴더 밖을 가리키거나 남기는 이름(``.git`` 등)으로 시작하면 ValueError를 던진다."""
    kept = set(keep)
    files: list[str] = []
    links: list[str] = []
    base = Path(src)
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        rel_dir = PurePosixPath(Path(dirpath).relative_to(base).as_posix())
        for d in list(dirnames):
            if (Path(dirpath) / d).is_symlink():
                links.append(str(rel_dir / d) if str(rel_dir) != "." else d)
                dirnames.remove(d)
        for f in filenames:
            rel = (rel_dir / f).as_posix() if str(rel_dir) != "." else f
            if (Path(dirpath) / f).is_symlink():
                links.append(rel)
                continue
            parts = PurePosixPath(rel).parts
            if not parts or ".." in parts or PurePosixPath(rel).is_absolute() or parts[0] in kept:
                raise ValueError(f"generated path not allowed in the project: {rel}")
            files.append(rel)
    return sorted(files), sorted(links)


def move_tree(src: Path, dst: Path, files: Iterable[str]) -> int:
    """생성 폴더의 파일을 프로젝트 루트의 같은 경로로 옮기고 옮긴 파일 수를 반환한다. 권한 비트는 유지한다.
    옮길 자리에 이미 무엇이 있으면 ValueError를 던진다."""
    dst_root = Path(dst).resolve()
    n = 0
    for rel in files:
        target = dst_root / rel
        # 프로젝트 밖으로 나가는 경로는 옮기지 않는다
        if dst_root not in target.parent.resolve().parents and target.parent.resolve() != dst_root:
            raise ValueError(f"generated path leaves the project: {rel}")
        if target.exists() or target.is_symlink():
            raise ValueError(f"generated path already exists in the project: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(Path(src) / rel), str(target))
        n += 1
    return n


def remove_empty_dirs(root: Path) -> None:
    """폴더 안의 빈 폴더를 아래에서부터 지우고, 비었으면 그 폴더도 지운다. 실패해도 계속 진행한다."""
    base = Path(root)
    if not base.is_dir() or base.is_symlink():
        return
    for dirpath, _dirs, _files in os.walk(base, topdown=False, followlinks=False):
        try:
            os.rmdir(dirpath)
        except OSError:
            pass


def queue_dicts(result: Any, with_excerpt: bool) -> list[dict[str, str]]:
    """전환 결과의 확인 항목을 dict 목록으로 반환한다. ``with_excerpt``가 False면 원본 발췌와 오류 문장을 뺀다."""
    out: list[dict[str, str]] = []
    for q in list(getattr(result, "queue", None) or []):
        try:
            d = asdict(q)
        except TypeError:
            d = {k: getattr(q, k, "") for k in ("component", "reason", "source_path", "last_error", "excerpt")}
        d = {k: str(v if v is not None else "") for k, v in d.items()}
        if not with_excerpt:
            d = {k: d.get(k, "") for k in ("component", "reason", "source_path")}
        out.append(d)
    return out


def scrub_text(text: str, cfg: Any = None) -> str:
    """원본에서 가져온 문자열의 비밀 값을 가려서 반환한다. 예외를 던지지 않는다.
    비밀번호 같은 키에 붙은 값을 가리고(``sbmig.kb.redact``), 실행 환경의 비밀 값도 가린다(``sbmig.core.scrub``).
    가리다가 실패하면 문자열 대신 정해진 문구를 반환한다."""
    from sbmig.core import scrub
    try:
        from sbmig.kb.redact import redact
        out = redact(str(text or ""), cfg)
        out = scrub.scrub(out if out is not None else "")
        return out
    except Exception:  # noqa: BLE001 - 가리지 못한 원문은 내보내지 않는다
        return scrub.WITHHELD


# 발췌에서만 쓰는 넓은 가리기. 이 단어가 있는 줄의 문자열과 XML 텍스트를 모두 가린다
_SECRET_WORD_RE = re.compile(r"(?i)pass|pwd|secret|credential|token|apikey|api_key|_key|비밀번호|암호|인증키|패스워드")
_QUOTED_RE = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'")
_XML_TEXT_RE = re.compile(r">([^<>\n]*\S[^<>\n]*)<")
_NAME_ATTR_RE = re.compile(r"(?i)\bname\s*=\s*([\"'])([^\"'\n]*)\1")
_VALUE_EL_RE = re.compile(r"(?i)(<value\b[^>]*>)([^<]*)(</value>)")
_TEXT_BLOCK = '"""'
_REACH = 2                                       # 단어가 있는 줄 다음으로 가리는 줄 수


def _mask_line(line: str) -> str:
    """비밀 단어가 있는 줄의 따옴표 안 문자열과 XML 텍스트를 모두 ``***``로 바꾼다."""
    out = _QUOTED_RE.sub(lambda m: m.group(0)[0] + "***" + m.group(0)[0], line)
    return _XML_TEXT_RE.sub(">***<", out)


def blunt_mask(text: str) -> str:
    """비밀 값을 담을 만한 줄을 넓게 가려서 반환한다. 정확하지 않아도 된다(발췌는 볼 곳을 알려 주는 용도다).
    - ``pass``, ``token``, ``_key``, ``비밀번호`` 같은 단어가 있는 줄과 그 다음 두 줄은 따옴표 문자열과 XML 텍스트를 ``***``로 바꾼다
    - 그런 줄에서 자바 텍스트 블록(따옴표 세 개)이 열리면 닫힐 때까지 모두 가린다
    - ``name=`` 속성 값에 그런 단어가 있으면 그 줄과 다음 두 줄의 ``<value>`` 내용도 가린다"""
    lines = str(text or "").split("\n")
    mask_until = value_until = -1
    in_block = False
    for i, line in enumerate(lines):
        if in_block:
            # 텍스트 블록 안이다. 닫는 따옴표 앞까지 가린다
            close = line.find(_TEXT_BLOCK)
            if close < 0:
                lines[i] = (line[: len(line) - len(line.lstrip())] + "***") if line.strip() else line
                continue
            lead = line[:close]
            lines[i] = ((lead[: len(lead) - len(lead.lstrip())] + "***") if lead.strip() else lead) + line[close:]
            in_block = False
            continue
        named = any(_SECRET_WORD_RE.search(m.group(2)) for m in _NAME_ATTR_RE.finditer(line))
        if named:
            value_until = max(value_until, i + _REACH)
        trigger = bool(_SECRET_WORD_RE.search(line))
        if trigger:
            mask_until = max(mask_until, i + _REACH)
        out = line
        if trigger and line.count(_TEXT_BLOCK) % 2 == 1:
            head, _, tail = line.partition(_TEXT_BLOCK)
            out, in_block = _mask_line(head) + _TEXT_BLOCK + ("***" if tail.strip() else tail), True
        elif i <= mask_until:
            out = _mask_line(line)
        if i <= value_until:
            out = _VALUE_EL_RE.sub(lambda m: m.group(1) + ("***" if m.group(2).strip() else m.group(2)) + m.group(3),
                                   out)
        lines[i] = out
    return "\n".join(lines)


def scrub_excerpt(text: str, cfg: Any = None) -> str:
    """원본 발췌의 비밀 값을 가려서 반환한다. ``scrub_text``에 넓은 가리기(``blunt_mask``)를 더한다.
    예외를 던지지 않는다. 실패하면 정해진 문구를 반환한다."""
    from sbmig.core import scrub
    try:
        return scrub_text(blunt_mask(str(text or "")), cfg)
    except Exception:  # noqa: BLE001 - 가리지 못한 원문은 내보내지 않는다
        return scrub.WITHHELD


# 원본 소스의 줄을 담을 수 있는 필드. convert/queue.json에만 쓰고 발췌처럼 가린다
SOURCE_FIELDS = ("excerpt", "last_error")


def safe_queue(result: Any, cfg: Any = None) -> list[dict[str, str]]:
    """convert/queue.json에 쓸 확인 항목 목록을 반환한다. 발췌를 포함한 모든 값의 비밀 값을 가린다.

    The only place an excerpt of a source file leaves the converter: report.json and the journal carry none.
    `excerpt` and `last_error` get the blunt layer too (`scrub_excerpt`); the other fields `scrub_text` only."""
    return [{k: (scrub_excerpt(v, cfg) if k in SOURCE_FIELDS else scrub_text(v, cfg)) for k, v in d.items()}
            for d in queue_dicts(result, with_excerpt=True)]


def datasource_text(result: Any) -> str:
    """전환이 DB 연결을 설정했는지를 전환 기록에 남길 짧은 코드로 반환한다. 접속 주소나 계정은 넣지 않는다.
    - ``configured:<벤더>``: 연결을 설정했다. 벤더를 모르면 ``unknown``이다
    - ``not_found``나 그 밖의 이유 코드: 연결 정보를 찾지 못했거나 설정하지 못했다"""
    ds = getattr(result, "datasource", None)
    if ds is None:
        return "not_found"
    if getattr(ds, "configured", False):
        return f"configured:{getattr(ds, 'vendor', '') or 'unknown'}"
    return str(getattr(ds, "reason", "") or "not_found")


def result_problem(result: Any) -> str:
    """전환 결과를 쓸 수 없으면 그 이유를 한 문장으로 반환한다. 쓸 수 있으면 빈 문자열을 반환한다.
    - 출력 폴더를 거부해서 아무것도 쓰지 않았으면 실패다
    - 전환은 했지만 pom을 쓰지 못했으면 실패다. 생성한 트리를 빌드할 수 없다

    Pipeline wording (sbmig/fwconvert/pipeline.py `_out_root_problem`, skeleton.py `check_options`): "<out>: the output
    folder …" and "skeleton: … no pom written". `converted=True` with any "no pom written" error is a failed
    conversion, not a converted run."""
    errors = [str(e) for e in getattr(result, "errors", None) or []]
    if not getattr(result, "converted", False):
        hit = next((e for e in errors if ": the output folder " in e or "cannot check the output folder" in e), "")
        return f"the output folder was refused ({hit})" if hit else ""
    hit = next((e for e in errors if "no pom written" in e), "")
    return f"the generated project has no poms ({hit})" if hit else ""


CARRY_FILE = "carry.json"                         # 실행 폴더의 convert/ 안에 두는, 옮긴 것과 옮기지 않은 것의 전체 목록


def carry_rows(result: Any) -> list[Any]:
    """전환 결과에서 옮기지 않은 것의 행을 모두 반환한다. 클래스와 라이브러리 행이 먼저이고 빈 설정 행이 뒤다."""
    own, ctx = getattr(result, "own", None), getattr(result, "context", None)
    return list(getattr(own, "rows", None) or []) + list(getattr(ctx, "rows", None) or [])


def carry_counts(result: Any) -> dict[str, int]:
    """전환 결과에서 옮긴 것의 개수를 반환한다. 옮기기를 하지 않았으면 빈 사전이다.
    키는 classes, libraries, context_files, beans, properties, resources, aliases, jars다."""
    own, ctx = getattr(result, "own", None), getattr(result, "context", None)
    if own is None and ctx is None:
        return {}
    counts = {"classes": len(getattr(own, "carried", None) or {}),
              "libraries": len(getattr(own, "libraries", None) or [])}
    from sbmig.fwconvert.carry import CARRIED_KEYS
    ctx_counts = dict(getattr(ctx, "counts", None) or {})
    for key in (*CARRIED_KEYS[2:], "aliases"):
        counts[key] = int(ctx_counts.get(key, 0) or 0)
    counts["jars"] = len(getattr(own, "jars", None) or {})
    return counts


def _scrubbed_row(row: Any, cfg: Any = None) -> dict[str, str]:
    """옮기지 않은 항목 하나를 기록할 dict로 바꾼다. 모든 값에서 비밀 값을 가린다."""
    d = row.as_dict() if hasattr(row, "as_dict") else {k: str(getattr(row, k, "") or "") for k in
                                                       ("kind", "name", "why", "cls", "file", "ref")}
    return {k: scrub_text(str(v or ""), cfg) for k, v in d.items()}


def apply_carry(info: ConversionInfo, result: Any, cfg: Any = None) -> None:
    """옮긴 것과 옮기지 않은 것을 ``ConversionInfo``에 채운다. 아무것도 옮기지 않았고 행도 없으면 그대로 둔다.
    행은 ``carry.cap_rows``로 줄여서 넣고, 전체 수와 "종류:이유"별 개수는 줄이지 않고 넣는다.
    ``info.web_xml``이 이름으로 가리키는 클래스의 행은 줄이지 않는다. 먼저 ``web_xml``을 채운 뒤에 호출한다.
    같은 객체에 다시 호출하면 채우는 값을 모두 새 결과로 바꾼다."""
    from sbmig.fwconvert import carry
    counts = carry_counts(result)
    rows = carry_rows(result)
    if not rows and not any(counts.values()):
        return
    own, ctx = getattr(result, "own", None), getattr(result, "context", None)
    info.carried = counts
    info.carried_libraries = [str(x) for x in getattr(own, "libraries", None) or []]
    info.carried_jars = sorted(scrub_text(str(v), cfg) for v in (getattr(own, "jars", None) or {}).values())
    info.context_imports = [str(x) for x in getattr(ctx, "imports", None) or []]
    info.carried_resources = [scrub_text(str(x), cfg) for x in (getattr(ctx, "resources", None) or [])[:RESOURCES_CAP]]
    info.carried_logging = [scrub_text(str(x), cfg) for x in getattr(ctx, "logging", None) or []]
    info.own_module = str(getattr(own, "module", "") or "")
    # web.xml 행이 이름으로 가리키는 클래스의 행은 줄이지 않는다
    keep = {str(r.get("cls") or "") for r in (info.web_xml or []) if isinstance(r, dict)}
    info.own_left = [_scrubbed_row(r, cfg) for r in carry.cap_rows(rows, keep=keep)]
    kept = dict(getattr(ctx, "datasource_kept", None) or {}) if ctx is not None else {}
    # 두 번째 호출에서도 앞 호출의 값이 남지 않게 늘 새로 채운다
    info.datasource_kept = {str(k): scrub_text(str(v or ""), cfg) for k, v in kept.items()}
    by_key: dict[str, int] = {}
    for r in rows:
        k = carry.count_key(r)
        by_key[k] = by_key.get(k, 0) + 1
    # 그 밖의 파일 옮기기는 이유마다 행 수를 줄인다. 정확한 개수는 left_counts에 있다
    exact = {str(k): int(v) for k, v in (getattr(ctx, "left_counts", None) or {}).items()}
    info.own_left_listed = {k: by_key.get(k, 0) for k, v in sorted(exact.items()) if v > by_key.get(k, 0)}
    by_key.update(exact)
    info.own_left_total = len(rows) + sum(v - info.own_left_listed[k] for k, v in exact.items()
                                          if k in info.own_left_listed)
    info.own_left_counts = dict(sorted(by_key.items()))


def carry_record(result: Any, cfg: Any = None) -> dict[str, Any]:
    """convert/carry.json에 쓸 전체 목록을 반환한다. 값은 담지 않고 이름만 담는다. 비밀 값은 가린다."""
    own, ctx = getattr(result, "own", None), getattr(result, "context", None)
    fw = getattr(result, "framework_types", None)
    return {
        "carried": carry_counts(result),
        "module": str(getattr(own, "module", "") or ""),
        "classes": {scrub_text(k, cfg): scrub_text(v, cfg) for k, v in sorted((getattr(own, "carried", None) or {})
                                                                            .items())},
        "stereotyped": {scrub_text(k, cfg): v for k, v in sorted((getattr(own, "stereotyped", None) or {}).items())},
        "libraries": [{"key": d.key, "version": d.version, "scope": d.scope, "source": d.source}
                      for d in getattr(own, "deps", None) or []],
        "reencoded": int(getattr(own, "reencoded", 0) or 0),
        "jars": {"count": len(getattr(own, "jars", None) or {}),
                 "files": {scrub_text(k, cfg): scrub_text(v, cfg)
                           for k, v in sorted((getattr(own, "jars", None) or {}).items())}},
        "context_imports": [scrub_text(str(x), cfg) for x in getattr(ctx, "imports", None) or []],
        "resources": {"files": {scrub_text(k, cfg): scrub_text(str((getattr(ctx, "sources", None) or {}).get(k, "")), cfg)
                                for k in getattr(ctx, "resources", None) or []},
                      "logging": [scrub_text(str(x), cfg) for x in getattr(ctx, "logging", None) or []],
                      "left": {str(k): int(v) for k, v in sorted((getattr(ctx, "left_counts", None) or {}).items())}},
        "framework": {"packages": len(getattr(fw, "packages", None) or ()),
                      "prefixes": list(getattr(fw, "prefixes", None) or ()),
                      "by_name": bool(getattr(fw, "by_name", False)),
                      "jars": [scrub_text(str(x), cfg) for x in getattr(fw, "sources", None) or []],
                      "notes": [scrub_text(str(x), cfg) for x in getattr(fw, "notes", None) or []]},
        "rows": [_scrubbed_row(r, cfg) for r in carry_rows(result)],
    }


def conversion_info(result: Any, framework: str, commit: str = "", *, names_from: str = "") -> ConversionInfo:
    """전환 결과로 report.json의 ``conversion``을 만든다. 확인 항목은 발췌 없이 ``QUEUE_CAP``개까지 넣는다.
    ``names_from``은 패키지와 프로젝트 이름을 가져온 곳이다."""
    ident = getattr(result, "identity", None)
    mods = getattr(ident, "modules", None)
    queue = queue_dicts(result, with_excerpt=False)
    counts = {str(k): int(v) for k, v in dict(getattr(result, "counts", None) or {}).items()
              if isinstance(v, (int, float)) and not isinstance(v, bool)}
    return ConversionInfo(
        converted=bool(getattr(result, "converted", False)),
        forced=bool(getattr(result, "converted", False) and getattr(result, "forced", False)),
        names_from=str(names_from or ""), framework=framework,
        project=str(getattr(ident, "project_name", "") or ""), package=str(getattr(ident, "package_base", "") or ""),
        modules=[str(m) for m in ((mods.boot, mods.domain, mods.service, mods.store) if mods is not None else ())],
        commit=commit, counts=counts, datasource=datasource_text(result) if getattr(result, "converted", False) else "",
        queue=queue[:QUEUE_CAP], queue_total=len(queue),
        unexposed=[str(u) for u in getattr(result, "unexposed", None) or []],
        skipped=[str(s) for s in getattr(result, "skipped", None) or []],
        errors=[str(e) for e in getattr(result, "errors", None) or []])


# ---- 프레임워크를 쓰던 클래스를 LLM으로 옮겨 쓴 결과 ------------------------------------------------------

PORT_COMMIT = "port: classes rewritten from the framework"
FLAG_PORTED = "own-code-ported"                  # 주의 코드가 아니다
FLAG_PORT_UNCONFIRMED = "convert-port-unconfirmed"
PORT_TEXT_CAP = 300                              # LLM이 쓴 문장 하나의 길이 상한
PORT_ASSUMPTIONS_CAP = 8                         # 클래스 하나에 남기는 가정 수의 상한
PORT_APPLIED_LINE = ('framework conversion: {n} class(es) that used the framework were rewritten by the LLM and {m} '
                     'more were brought into {module}; the application was not started: check each class listed '
                     'under "Classes rewritten from the framework"')
# 다시 작성한 클래스 말고 함께 들어간 클래스가 없을 때의 문장
PORT_APPLIED_ALONE_LINE = ('framework conversion: {n} class(es) that used the framework were rewritten by the LLM and '
                           'brought into {module}; the application was not started: check each class listed under '
                           '"Classes rewritten from the framework"')
PORT_UNCONFIRMED_LINE = ('framework conversion: the tree could not be put back to commit {sha} after the LLM rewrite '
                         'of the framework classes was rolled back; no build confirmed the delivered tree: compare it '
                         'with that commit')
PORT_RECORD_INCOMPLETE_LINE = ('framework conversion: the record of the LLM rewrite of the framework classes is '
                               'incomplete (it could not be written in full); the rewritten classes are in commit {sha}: '
                               'check them against that commit')
PORT_COUNT_KEYS = ("candidates", "asked", "ported", "unlocked", "left", "builds", "llm_calls", "beans",
                   "context_files", "helpers", "renamed", "adapted")


def port_text(text: Any, cfg: Any = None) -> str:
    """LLM이 쓴 문장 하나를 기록할 수 있게 만든다. 비밀 값을 가리고 줄바꿈을 공백으로 바꾼 뒤 300자로 자른다.

    The only way the LLM's text (an assumption, a registration note, a blocked reason) reaches a record
    (docs/INTERFACES.md "v2.1z-dp" part 5)."""
    raw = str(text or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    out = scrub_text(raw, cfg).replace("\r", " ").replace("\n", " ").strip()
    return out[:PORT_TEXT_CAP]


def _port_name(text: Any, cfg: Any = None) -> str:
    return scrub_text(str(text or ""), cfg)[:PORT_TEXT_CAP]


def port_source(value: Any) -> str:
    """옮겨 쓴 클래스의 원본 경로를 기록해도 되는지 확인하고 그대로 반환한다.
    올린 프로젝트 안의 상대 경로만 기록한다. 보고서가 이 경로로 원본과 결과를 짝짓는다.
    경로가 비었거나, 절대 경로이거나, ``..``나 역슬래시 등이 있으면 빈 문자열이다. 원본을 모르는 것으로 기록한다."""
    text = str(value or "")
    if not text or "\\" in text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return ""
    if any(part in ("..", "") for part in text.split("/")):
        return ""
    return text


def _port_row(row: Any, cfg: Any = None) -> dict[str, Any]:
    """LLM이 옮겨 쓴 클래스 하나를 보고서와 기록에 넣을 dict로 만든다.
    이름, 결과 파일, 원본, 함께 만든 도우미 클래스, LLM이 밝힌 가정, 등록 방법, 빈 이름이 들어간다.
    모든 값에서 비밀 값을 가리고 길이를 자른다."""
    d = row if isinstance(row, dict) else dict(getattr(row, "__dict__", {}) or {})
    assumptions = [port_text(a, cfg) for a in list(d.get("assumptions") or [])[:PORT_ASSUMPTIONS_CAP]]
    out = {"name": _port_name(d.get("name"), cfg), "file": _port_name(d.get("file"), cfg),
           "source": _port_name(port_source(d.get("source")), cfg),
           "how": _port_name(d.get("how"), cfg),
           "helpers": [_port_name(h, cfg) for h in list(d.get("helpers") or [])],
           "assumptions": [a for a in assumptions if a],
           "registration": port_text(d.get("registration"), cfg),
           "beans": [_port_name(b, cfg) for b in list(d.get("beans") or [])]}
    raw = d.get("members_not_shown")
    # 보여 주지 못한 프레임워크 멤버 라벨은 40개까지 남긴다. 비어 있으면 키를 두지 않아서 기록과 보고서가 전과 같다
    hidden = [h for h in (_port_name(x, cfg) for x in (list(raw) if isinstance(raw, (list, tuple)) else [])[:40]
                          if x is not None) if h]
    if hidden:
        out["members_not_shown"] = hidden
    return out


def _port_left_row(row: Any, cfg: Any = None) -> dict[str, str]:
    """옮겨 쓰지 못한 클래스 하나를 이름, 이유 코드, 설명으로 된 dict로 만든다. 비밀 값은 가린다."""
    d = row if isinstance(row, dict) else dict(getattr(row, "__dict__", {}) or {})
    return {"name": _port_name(d.get("name"), cfg), "why": _port_name(d.get("why"), cfg),
            "note": port_text(d.get("note"), cfg)}


def _cap_by(rows: list[dict[str, Any]], key: str, cap: int) -> list[dict[str, Any]]:
    """보고서에 넣을 행을 ``cap``개까지로 줄인다. ``key`` 값(이유)이 같은 행끼리 묶는다.
    묶음마다 돌아가며 뽑아서 어느 이유도 통째로 빠지지 않게 한다. 남긴 행은 받은 순서 그대로다."""
    if len(rows) <= cap:
        return list(rows)
    groups: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        groups.setdefault(str(r.get(key, "")), []).append(i)
    picked: set[int] = set()
    at = 0
    while len(picked) < cap:
        moved = False
        for idx in groups.values():
            if at < len(idx) and len(picked) < cap:
                picked.add(idx[at])
                moved = True
        if not moved:
            break
        at += 1
    return [r for i, r in enumerate(rows) if i in picked]


def port_counts(outcome: Any) -> dict[str, int]:
    """옮겨 쓰기 결과의 개수를 정해진 키 순서로 반환한다. 없는 키는 0이다."""
    counts = dict(getattr(outcome, "counts", None) or {})
    return {k: int(counts.get(k, 0) or 0) for k in PORT_COUNT_KEYS}


def apply_port(info: ConversionInfo, outcome: Any, cfg: Any = None) -> None:
    """옮겨 쓰기 결과를 ``ConversionInfo``의 ``port*``와 ``ported*`` 값에 채운다.
    행은 ``carry.ROWS_CAP``개까지만 넣고 전체 수는 따로 넣는다. LLM이 쓴 문장은 가리고 자른 뒤에만 넣는다.

    Applied ports call `apply_carry(info, port.final_result(plan, applied), cfg)` first (docs/INTERFACES.md
    "v2.1z-dp" part 5); this function touches only the port fields."""
    from sbmig.fwconvert import carry
    ported = [_port_row(r, cfg) for r in list(getattr(outcome, "ported", None) or [])]
    left = [_port_left_row(r, cfg) for r in list(getattr(outcome, "left", None) or [])]
    info.port_status = str(getattr(outcome, "status", "") or "")
    info.port_reason = str(getattr(outcome, "reason", "") or "")
    info.port = port_counts(outcome)
    info.ported = ported[:carry.ROWS_CAP]
    info.ported_total = len(ported)
    info.port_left = _cap_by(left, "why", carry.ROWS_CAP)
    info.port_left_total = len(left)
    info.port_commit = str(getattr(outcome, "commit", "") or "")
    info.port_facts_unread = port_facts_unread(outcome)


def port_facts_unread(outcome: Any) -> str:
    """LLM이 프레임워크 클래스의 내용을 보지 못한 채 옮겨 썼는지 알려 준다. 값이 있으면 보고서에 나온다.
    ``no-jar``는 프레임워크 jar를 찾지 못한 경우, ``no-javap``는 jar를 읽을 javap가 없는 경우다.
    그런 기록이 없거나 모르는 값이면 빈 문자열이고, 따로 알리지 않는다."""
    value = str(getattr(outcome, "facts_unread", "") or "")
    return value if value in ("no-jar", "no-javap") else ""


def port_record(outcome: Any, cfg: Any = None) -> dict[str, Any]:
    """convert/carry.json의 ``port`` 키에 쓸 전체 기록을 반환한다. 행은 줄이지 않는다.
    이름과 코드, 개수만 담는다. LLM이 쓴 문장은 가리고 자른 것만 담는다.
    프레임워크에서 아무것도 읽지 못했으면 ``facts_unread``를 더한다. 읽었으면 키가 없다."""
    out = {"status": str(getattr(outcome, "status", "") or ""),
           "reason": str(getattr(outcome, "reason", "") or ""),
           "counts": port_counts(outcome),
           "commit": str(getattr(outcome, "commit", "") or ""),
           "ported": [_port_row(r, cfg) for r in list(getattr(outcome, "ported", None) or [])],
           "left": [_port_left_row(r, cfg) for r in list(getattr(outcome, "left", None) or [])]}
    unread = port_facts_unread(outcome)
    if unread:
        out["facts_unread"] = unread
    return out


def port_applied_line(outcome: Any, module: str) -> str:
    """LLM이 옮겨 쓴 클래스를 결과에 반영했을 때, 그 클래스들을 확인해 달라는 인수인계 문장을 만든다.
    옮겨 쓴 덕분에 다른 클래스도 함께 들어갔으면 그 수를 따로 말한다."""
    c = port_counts(outcome)
    if not c["unlocked"]:
        return PORT_APPLIED_ALONE_LINE.format(n=c["ported"], module=module or "the boot module")
    return PORT_APPLIED_LINE.format(n=c["ported"], m=c["unlocked"], module=module or "the boot module")


def port_record_incomplete_line(sha: str) -> str:
    """반영한 옮겨 쓰기의 기록을 다 쓰지 못했을 때의 인수인계 문장을 반환한다. 커밋을 이름으로 말한다."""
    return PORT_RECORD_INCOMPLETE_LINE.format(sha=(sha or "?")[:12])


def port_unconfirmed_line(sha: str) -> str:
    """옮겨 쓴 결과를 되돌리지 못했을 때의 인수인계 문장을 반환한다. 인수인계 목록의 맨 앞에 넣는다."""
    return PORT_UNCONFIRMED_LINE.format(sha=(sha or "?")[:12])


# ---- XML 빈 정의를 Java 설정으로 옮긴 뒤의 전환 기록 ------------------------------------------------------

def generated_app_class(result: Any) -> str:
    """전환이 만든 애플리케이션 클래스의 경로를 반환한다.
    XML 빈 정의를 Java로 옮기는 단계가 이 클래스에서 불러오는 XML을 찾는다.
    전환하지 않았거나 이름을 알 수 없으면 빈 문자열이다. 그러면 그 단계는 이 클래스를 보지 않는다.

    The same path `sbmig.fwconvert.port` computes (`Layout.java_path(pkg, skeleton.application_class(layout))`);
    read by the bean-definitions step (docs/INTERFACES.md "v2.1z-dv" part 1)."""
    ident = getattr(result, "identity", None)
    if ident is None or not getattr(result, "converted", False):
        return ""
    try:
        from sbmig.fwconvert.model import Layout
        from sbmig.fwconvert.skeleton import application_class
        layout = Layout(ident)
        return str(layout.java_path(layout.pkg, application_class(layout)))
    except Exception:  # noqa: BLE001 - 이름을 모르면 옮기기 단계가 이 클래스를 보지 않는다
        return ""


def after_bean_java(info: ConversionInfo, removed: Iterable[str]) -> bool:
    """XML 빈 정의를 Java 설정으로 옮긴 뒤 전환 기록의 불러오는 위치 목록에서 지운 위치를 뺀다. 바꿨으면 True다.

    docs/INTERFACES.md "v2.1z-dv" part 6. `carried` counts and `convert/carry.json` stay: they say what the
    conversion carried; the reports read `report.bean_java` beside them."""
    lits = {str(x) for x in removed if x}
    kept = [x for x in info.context_imports if x not in lits]
    if kept == info.context_imports:
        return False
    info.context_imports = kept
    return True


def bean_java_pinned(result: Any) -> dict[str, set[str]]:
    """전환이 "원본 그대로 옮겼다"고 알린 데이터소스 빈의 이름을 XML 경로별로 반환한다.
    XML 빈 정의를 Java로 옮기는 단계가 이 빈은 XML에 남겨 둔다. 보고서에서 한 말과 결과가 어긋나지 않게 한다.
    그대로 옮긴 데이터소스가 없거나 전환이 옮긴 XML이 없으면 빈 dict다.

    `ConversionInfo.datasource_kept` names the bean and its AS-IS file only, so the name is pinned in every carried
    context file of the result (`ContextCarry.files`, result paths); a file that does not define it pins nothing.
    Read by the bean-definitions step (docs/INTERFACES.md "v2.1z-dv", follow-up 2)."""
    ctx = getattr(result, "context", None)
    kept = getattr(ctx, "datasource_kept", None) or {}
    name = str(kept.get("name", "") or "").strip() if isinstance(kept, dict) else ""
    if not name:
        return {}
    out: dict[str, set[str]] = {}
    for f in list(getattr(ctx, "files", None) or []):
        path = str(getattr(f, "path", "") or "").replace("\\", "/").strip("/")
        if path.lower().endswith(".xml"):
            out.setdefault(path, set()).add(name)
    return out
