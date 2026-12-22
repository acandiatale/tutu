"""재구성 뒤 프로젝트가 어떻게 바뀌었는지 LLM에 알려 주는 모듈.
수정 프롬프트의 "Project after the restructure" 절에 들어갈 줄을 만든다.

The prompt's head shows only the analyze-time profile, so the Boot application conversion, the module
layout, the generated files and the company-artifact rules are told here. The fix loop builds these lines
for every LLM request from ``BuildFixLoop.restructure_results`` into ``FixContext.layout_facts``. Every
value comes from the restructure results and ``cfg.artifacts`` / ``cfg.layout``; no coordinate or version
is written in the code. The section is about 1,500 characters; when it overflows, the lowest-priority
lines go first. Nothing here raises.

docs/INTERFACES.md "v2.1v". Each line appears only when its value exists:

* `converted by sbmig: <case> → Spring Boot application (company layout)` (a Boot as-is project split by
  `layout.boot_as_is: layout`: `restructured by sbmig: …`);
* `boot module <dir>: artifactId <a>, packaging <jar | war (executable, java -jar)>, parent <g:a:v>, starter <s>`;
* `back module <dir>: every source incl. controllers, parent <g:a:v>`; `front module <dir>: static under <dir>, JSPs
  under <dir>`;
* `generated: <Application FQCN>, <dir>/legacy-config/ (N XML imported via @ImportResource: …), <other FQCNs>`;
* `XML not imported: …`, `legacy properties written: …`, `scopes restored: …`, `source encodings written: …`;
* `company artifacts: root parent <g:a:v>; …; mandatory <keys> declared in <root | modules>; optional in-house artifacts
  only where already used; versions managed by the parent chain — never write a literal for them`;
* `BOM imported: …`, `parents set: …` (≤ 6), `- <key>: <value>` per `conversion_facts` entry.

Boot as-is / MSA pom-only results (`boot_pom` / `msa_pom`) give the company-artifact, BOM and parents lines only.
"""
from __future__ import annotations

import logging
import posixpath
from collections.abc import Callable, Iterable
from typing import Any

log = logging.getLogger("sbmig.loop")

# 절 전체의 문자 수 상한. 프롬프트 패커는 이 절을 자르지 않는다
# 실제 회사 레이아웃(front 경로, 필수 g:a 두 개)에서 목록까지 약 1,300자가 필요하다
LAYOUT_FACTS_CHARS = 1500
LIST_ITEMS = 4                       # 목록 줄(`XML not imported: …` 등) 하나에 넣는 항목 수
ITEM_CHARS = 140                     # 그 목록 항목 하나의 최대 문자 수
PARENTS_SET_MAX = 6                  # `parents set: …`에 넣는 항목 수
BOM_IMPORTS_MAX = 3
CONVERSION_FACTS_MAX = 6
POM_ONLY_MODES = frozenset({"boot_pom", "msa_pom"})   # Boot as-is와 MSA는 디렉토리를 두고 pom만 바꾼다
BOOT_CASES = frozenset({"spring_boot", "msa"})
JAVA_ROOT = "/src/main/java/"
LEGACY_DIR = "legacy-config/"


def _short(text: Any, limit: int = ITEM_CHARS) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _items(values: Iterable[Any], cap: int = LIST_ITEMS) -> str:
    """목록 값을 앞의 ``cap``개와 남은 개수로 줄인 문자열을 만든다. 항목마다 ``ITEM_CHARS``자까지 남긴다.

    Joined with "; ", plus "(+N more)"."""
    vals = [_short(v) for v in values if str(v or "").strip()]
    text = "; ".join(vals[:cap])
    return text + (f" (+{len(vals) - cap} more)" if len(vals) > cap else "")


def spec_gav(spec: Any) -> str:
    """설정의 아티팩트 정보(ArtifactSpec)를 ``g:a:v`` 문자열로 만든다. 버전이 없으면 ``g:a``를 반환한다.
    None이거나 group, artifact가 비어 있으면 빈 문자열을 반환한다."""
    if spec is None:
        return ""
    g, a, v = (str(getattr(spec, k, "") or "") for k in ("group_id", "artifact_id", "version"))
    if not g or not a:
        return ""
    return f"{g}:{a}:{v}" if v else f"{g}:{a}"


def _new_parents(res: Any) -> dict[str, str]:
    """재구성 결과의 ``parents_set`` 항목에서 pom별로 새로 지정한 부모(g:a:v)를 모은다."""
    out: dict[str, str] = {}
    for entry in list(getattr(res, "parents_set", None) or []):
        pom, sep, rest = str(entry).partition(": ")
        if not sep or "→" not in rest:
            continue
        out[pom.strip()] = rest.rsplit("→", 1)[-1].strip()
    return out


def _mode_of(res: Any, mode: str | None) -> str:
    """재구성 결과의 모드(layout / boot_pom / msa_pom)를 반환한다.
    모드를 모르면 생성한 ``.java`` 파일이 있을 때 layout으로 본다. 없으면 pom만 바꾸는 모드다."""
    if mode:
        return str(mode)
    gen = [str(f) for f in (getattr(res, "generated_files", None) or [])]
    return "layout" if any(f.endswith(".java") and JAVA_ROOT in "/" + f for f in gen) else "pom_only"


def _fqcn(rel: str) -> str:
    """소스 경로를 클래스 이름(FQCN)으로 바꾼다.
    ``<module>/src/main/java/com/x/App.java``는 ``com.x.App``이 된다."""
    tail = ("/" + rel).split(JAVA_ROOT, 1)[1]
    return tail[: -len(".java")].replace("/", ".")


def _generated_line(res: Any, cfg: Any) -> str:
    """생성한 파일을 설명하는 줄을 만든다. 생성한 파일이 없으면 빈 문자열을 반환한다.
    Application 클래스, ``legacy-config/``에 복사한 XML 설정, 그 밖에 생성한 클래스 순서로 쓴다."""
    gen = [str(f) for f in (getattr(res, "generated_files", None) or [])]
    java = [_fqcn(f) for f in gen if f.endswith(".java") and JAVA_ROOT in "/" + f]
    app_name = str(getattr(getattr(cfg, "layout", None), "application_class_name", "") or "")
    app = [x for x in java if app_name and x.rsplit(".", 1)[-1].endswith(app_name)][:1]
    others = [x for x in java if x not in app]
    imports = [str(x) for x in (getattr(res, "xml_imports", None) or [])]
    copies = [f for f in gen if LEGACY_DIR in f and f.lower().endswith(".xml")]
    names = [x.split(LEGACY_DIR, 1)[1] if LEGACY_DIR in x else posixpath.basename(x) for x in (imports or copies)]
    parts = list(app)
    if names:
        where = (copies[0].split(LEGACY_DIR, 1)[0] + LEGACY_DIR) if copies else LEGACY_DIR
        parts.append(f"{where} ({len(names)} XML imported via @ImportResource: {_items(names, 6)})")
    parts += others[:LIST_ITEMS]
    return ("generated: " + ", ".join(parts)) if parts else ""


def _company_line(cfg: Any) -> str:
    """사내 아티팩트 규칙을 한 줄로 만든다. 값은 ``cfg.artifacts``에서만 가져온다."""
    A = getattr(cfg, "artifacts", None)
    if A is None:
        return ""
    parts: list[str] = []
    root = spec_gav(getattr(A, "parent", None))
    if root:
        parts.append(f"root parent {root}")
    boot, comp = spec_gav(getattr(A, "boot_parent", None)), spec_gav(getattr(A, "comp_parent", None))
    if boot and comp:
        parts.append(f"role parents {boot} (boot modules) / {comp} (every other module)")
    mand = [str(getattr(s, "key", "") or "") for s in (getattr(A, "mandatory", None) or [])]
    mand = [k for k in mand if k]
    if mand:
        target = str(getattr(A, "mandatory_target", "root") or "root")
        parts.append(f"mandatory {', '.join(mand)} declared in {'root' if target == 'root' else 'modules'}")
    parts.append("optional in-house artifacts only where already used")
    parts.append("versions managed by the parent chain — never write a literal for them")
    return "company artifacts: " + "; ".join(parts)


def _layout_lines(res: Any, cfg: Any, case: str, read_artifact_id: Callable[[str], str] | None
                  ) -> list[tuple[int, str]]:
    """회사 레이아웃으로 모듈을 나눈 결과를 (우선순위, 줄) 목록으로 만든다.
    우선순위 숫자가 작을수록 마지막까지 남는다."""
    L = getattr(cfg, "layout", None)
    parents = _new_parents(res)
    A = getattr(cfg, "artifacts", None)
    out: list[tuple[int, str]] = []
    boot = getattr(res, "boot_module", None)
    comp = getattr(res, "comp_module", None)
    front = getattr(res, "front_module", None)
    who = case or "the project"
    if case in BOOT_CASES:
        roles = " / ".join(x for x, d in (("boot", boot), ("back", comp), ("front", front)) if d)
        out.append((0, f"restructured by sbmig: {who} → company layout ({roles or 'modules'})"))
    else:
        out.append((0, f"converted by sbmig: {who} → Spring Boot application (company layout)"))

    def parent_of(module: str, spec: Any) -> str:
        return parents.get(f"{module}/pom.xml") or spec_gav(spec)

    if boot:
        bits: list[str] = []
        aid = ""
        if read_artifact_id is not None:
            try:
                aid = str(read_artifact_id(f"{boot}/pom.xml") or "")
            except Exception as e:  # noqa: BLE001 - 정보 한 줄 때문에 수정이 실패하면 안 된다
                log.debug("artifactId of %s unavailable: %s", boot, e)
        if aid:
            bits.append(f"artifactId {aid}")
        pk = str(getattr(res, "boot_packaging", "") or "")
        if pk:
            bits.append("packaging " + ("war (executable, java -jar)" if pk == "war" else pk))
        par = parent_of(boot, getattr(A, "boot_parent", None) if A is not None else None)
        if par:
            bits.append(f"parent {par}")
        starter = str(getattr(res, "starter", "") or "")
        if starter:
            bits.append(f"starter {starter}")
        out.append((0, f"boot module {boot}: " + ", ".join(bits) if bits else f"boot module {boot}"))
    if comp:
        par = parent_of(comp, getattr(A, "comp_parent", None) if A is not None else None)
        out.append((1, f"back module {comp}: every source incl. controllers" + (f", parent {par}" if par else "")))
    if front:
        static = str(getattr(L, "front_static_dir", "") or "")
        jsp = str(getattr(L, "front_jsp_dir", "") or "")
        bits = [x for x in ((f"static under {front}/{static}" if static else ""),
                            (f"JSPs under {front}/{jsp}" if jsp else "")) if x]
        out.append((1, f"front module {front}: " + ", ".join(bits) if bits else f"front module {front}"))
    gen = _generated_line(res, cfg)
    if gen:
        out.append((1, gen))
    for prio, label, attr in ((3, "XML not imported", "xml_skipped"),
                              (3, "legacy properties written", "legacy_properties_written"),
                              (3, "scopes restored", "scope_restored"),
                              (3, "source encodings written", "source_encodings_written")):
        vals = list(getattr(res, attr, None) or [])
        if vals:
            out.append((prio, f"{label}: {_items(vals)}"))
    return out


def _pom_lines(res: Any, layout: bool = False) -> list[tuple[int, str]]:
    """모든 모드에 공통인 pom 줄(BOM import, 부모 교체)을 만든다.
    레이아웃 모드에서는 boot / back / front 줄에 이미 나온 모듈 pom을 뺀다."""
    out: list[tuple[int, str]] = []
    boms = list(getattr(res, "bom_imports", None) or [])
    if boms:
        out.append((2, f"BOM imported: {_items(boms, BOM_IMPORTS_MAX)}"))
    sets = list(getattr(res, "parents_set", None) or [])
    if layout:
        shown = {f"{m}/pom.xml" for m in (getattr(res, "boot_module", None), getattr(res, "comp_module", None),
                                          getattr(res, "front_module", None)) if m}
        sets = [x for x in sets if str(x).partition(": ")[0].strip() not in shown]
    if sets:
        out.append((3, f"parents set: {_items(sets, PARENTS_SET_MAX)}"))
    return out


def _conversion_lines(res: Any) -> list[tuple[int, str]]:
    facts = getattr(res, "conversion_facts", None) or {}
    out: list[tuple[int, str]] = []
    if not isinstance(facts, dict):
        return out
    for key, value in list(facts.items())[:CONVERSION_FACTS_MAX]:
        if value in (None, "", [], {}):
            continue
        text = _items(value, LIST_ITEMS) if isinstance(value, (list, tuple, set)) else _short(value)
        out.append((4, f"- {key}: {text}"))
    return out


def _fit(lines: list[tuple[int, str]], budget: int) -> list[str]:
    """우선순위가 높은 줄부터 문자 수 예산 안에 담아 원래 순서대로 반환한다.
    넘치는 줄은 남은 공간이 80자를 넘으면 잘라서 넣고, 아니면 뺀다.

    Lowest priority number = most important."""
    keep: dict[int, str] = {}
    used = 0
    for i in sorted(range(len(lines)), key=lambda k: (lines[k][0], k)):
        text = lines[i][1]
        cost = len(text) + 1
        if used + cost <= budget:
            keep[i], used = text, used + cost
        elif budget - used > 80:
            keep[i] = text[: budget - used - 2] + "…"
            used = budget
    return [keep[i] for i in sorted(keep)]


def layout_fact_lines(results: Iterable[Any], cfg: Any, *, modes: list[str | None] | None = None,
                      case: str = "", read_artifact_id: Callable[[str], str] | None = None,
                      budget: int = LAYOUT_FACTS_CHARS) -> list[str]:
    """재구성 결과로 "Project after the restructure" 절의 줄 목록을 만든다.
    쓸 수 있는 결과가 없으면 빈 목록을 반환한다. 예외를 던지지 않는다.
    ``modes``는 결과마다의 재구성 모드이고 ``case``는 as-is 프로젝트 종류다.
    ``read_artifact_id``는 모듈 pom의 artifactId를 읽는 함수다.

    A missing mode is inferred (`_mode_of`); pom-only results give the company-artifact / BOM / parents lines
    only."""
    try:
        res_list = [r for r in (results or []) if r is not None and getattr(r, "ok", True)]
        if not res_list:
            return []
        mode_list = list(modes or [])
        lines: list[tuple[int, str]] = []
        company_done = False
        for i, res in enumerate(res_list):
            mode = _mode_of(res, mode_list[i] if i < len(mode_list) else None)
            if mode not in POM_ONLY_MODES and mode != "pom_only":
                lines += _layout_lines(res, cfg, str(case or ""), read_artifact_id)
            if not company_done:
                company = _company_line(cfg)
                if company:
                    lines.append((0, company))
                company_done = True
            lines += _pom_lines(res, layout=mode not in POM_ONLY_MODES and mode != "pom_only")
            if mode not in POM_ONLY_MODES and mode != "pom_only":
                lines += _conversion_lines(res)
        seen: set[str] = set()
        uniq = []
        for prio, text in lines:
            if text and text not in seen:
                seen.add(text)
                uniq.append((prio, text))
        return _fit(uniq, budget)
    except Exception as e:  # noqa: BLE001 - 정보 절 때문에 수정 시도가 실패하면 안 된다

        log.debug("layout facts unavailable: %s: %s", type(e).__name__, e)
        return []


# 재구성이 남기는 불러오는 XML의 인수인계 줄 앞부분(sbmig.restructure.legacy_apply)
IMPORTED_LINE_HEAD = "XML bean configs imported via @ImportResource ("


def after_bean_java(results: Iterable[Any], lines: list[str], deleted: Iterable[str], removed: Iterable[str]) -> bool:
    """XML 빈 정의를 Java 설정으로 옮긴 뒤 재구성 결과와 인수인계 줄을 최종 트리에 맞춘다. 바꾼 것이 있으면 True다.
    지운 위치는 불러오는 목록과 줄에서 빼고, 지운 XML 복사본은 생성한 파일 목록에서 뺀다.

    docs/INTERFACES.md "v2.1z-dv" part 6: `RestructureResult.xml_imports` loses the removed `@ImportResource`
    literals and `generated_files` the deleted paths (the `generated:` fact line reads both); the restructure's
    hand-over line `XML bean configs imported via @ImportResource (<locations>)…` keeps its shape with the
    remaining locations, and goes when none is left."""
    gone = {str(p).replace("\\", "/") for p in deleted if p}
    lits = {str(x) for x in removed if x}
    changed = False
    for res in results:
        try:
            imports = [str(x) for x in (getattr(res, "xml_imports", None) or [])]
            kept = [x for x in imports if x not in lits]
            if kept != imports:
                res.xml_imports, changed = kept, True
            gen = [str(x) for x in (getattr(res, "generated_files", None) or [])]
            left = [x for x in gen if x.replace("\\", "/") not in gone]
            if left != gen:
                res.generated_files, changed = left, True
        except Exception as e:  # noqa: BLE001 - 고치지 못한 결과는 그대로 둔다
            log.debug("restructure result not corrected after the bean step: %s", type(e).__name__)
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i]
        if not line.startswith(IMPORTED_LINE_HEAD):
            continue
        inner, sep, tail = line[len(IMPORTED_LINE_HEAD):].partition(")")
        if not sep:
            continue
        items = inner.split(", ")
        kept_items = [x for x in items if x not in lits]
        if kept_items == items:
            continue
        changed = True
        if kept_items:
            lines[i] = IMPORTED_LINE_HEAD + ", ".join(kept_items) + ")" + tail
        else:
            del lines[i]
    return changed


def bean_java_pinned(results: Iterable[Any]) -> dict[str, set[str]]:
    """재구성이 담당 팀에 "이 빈을 지우라"고 알린 JNDI 데이터소스 빈의 이름을 XML 경로별로 반환한다.
    XML 빈 정의를 Java로 옮기는 단계가 이 빈은 XML에 남겨 둔다. 안내를 본 사람이 그 XML에서 빈을 찾기 때문이다.
    경로는 결과의 ``legacy-config`` 복사본이다. 그렇게 알린 빈이나 그 복사본이 없으면 빈 dict다.

    The restructure's own record: `conversion_facts["jndi_beans"]` rows `"<id> (<copy path under the resources
    folder>)"` (`sbmig.restructure.legacy_apply`, the same fact the hand-over line "JNDI DataSource <id> has no JNDI
    in embedded Tomcat: remove the bean …" is written from), the copy found in `generated_files` by its
    `src/main/resources/<copy path>` suffix. Read by the bean-definitions step (docs/INTERFACES.md "v2.1z-dv",
    follow-up 2): the reader is sent to that bean in that XML, so it never moves."""
    out: dict[str, set[str]] = {}
    for res in results:
        if not getattr(res, "ok", True):
            continue
        facts = getattr(res, "conversion_facts", None) or {}
        rows = facts.get("jndi_beans") if isinstance(facts, dict) else None
        if not isinstance(rows, list):
            continue
        gen = [str(g).replace("\\", "/") for g in (getattr(res, "generated_files", None) or [])]
        for row in rows:
            bid, sep, rest = str(row or "").rpartition(" (")
            cp = rest[:-1] if sep and rest.endswith(")") else ""
            if not bid or not cp:
                continue
            for path in gen:
                if path.endswith("/src/main/resources/" + cp) or path == "src/main/resources/" + cp:
                    out.setdefault(path, set()).add(bid.strip())
    return out
