"""받아들인 답으로 쓸 Java 파일, 줄인 XML, 지울 XML, 고친 애플리케이션 클래스를 계산하는 모듈.
트리를 읽거나 쓰지 않고 조사 결과의 원래 바이트만 쓴다.

Contract: docs/INTERFACES.md "v2.1z-dv" parts 4, 5 (blame) and 6 (rows, counts). ``plan_edits`` is pure and total;
taking a file back = planning again without it (planning is a function of the accepted set only).

- The XML file is its ORIGINAL bytes minus the spans of the moved elements. A span takes the one comment directly
  above the element when only white space with at most one line break separates them, and, when the span stands
  alone on its lines, the indentation before it and the line break after it. Spans are byte ranges of the scanner
  of ``sbmig/fwupgrade/contextxml.py`` (``SpanEdit`` / ``apply_spans``); nothing is re-serialised.
- A file whose remaining top-level content is only ``<description>`` (no element left, no ``<import>`` left) is
  deleted when it is ``deletable`` (every importer an editable literal, the application class without an unresolved
  location) and every importing XML file is itself rewritten by this plan, deleted, or ``nothing-offered`` (the PM's
  call: a file that only imports is an editable importer; it is never asked, only its ``<import>`` of a deleted file
  is cut, and it is deleted itself when nothing else is left; its row stays ``unchanged`` / ``nothing-offered`` with
  ``xml_state`` ``reduced`` or ``deleted``); the literal is removed from
  the application class (``appclass.remove_locations``) and the ``<import>`` from the importing file. A fixpoint:
  deleting a file can empty its importer. If the application class cannot be edited after all, its files stay.
- Elements that move by rule (``Element.rule``, "v2.1z-fj") go with their file: their lines are inserted into the
  accepted answer's class, or sbmig writes the class itself; the file is cut like any other. An answer without the one
  ``@Configuration`` line the lines go above keeps the file's rule elements in the XML.
- A Java target that already exists (``Survey.taken``) is never written: that file is planned as not applied.
"""
from __future__ import annotations

import posixpath
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from sbmig.beanjava.appclass import remove_locations
from sbmig.beanjava.elements import (ALIAS, SCHEDULING, aliases_source, annotation_lines, config_class, insert_lines,
                                     scheduling_source)
from sbmig.beanjava.model import (COUNT_KEYS, MODEL_KEPT, Answer, Blame, Edit, Element, Plan, Survey, XmlFile,
                                  kept_elements)
from sbmig.beanjava.prompt import safe_name
from sbmig.fix.prompt_mask import WITHHELD, mask_file_text, mask_text
from sbmig.fwupgrade import contextxml as cx
from sbmig.fwupgrade.model import SpanEdit

MAX_COMPILE_PROBLEMS = 40
MAX_COMPILE_CHARS = 400


def cut_span(data: bytes, start: int, end: int, *, with_comment: bool) -> tuple[int, int]:
    """요소 하나를 잘라 낼 구간을 반환한다. 바로 위 주석과, 혼자 있는 줄이면 들여쓰기와 줄바꿈을 함께 넣는다."""
    s = start
    if with_comment:
        k = start
        while k > 0 and data[k - 1:k] in (b" ", b"\t", b"\r", b"\n"):
            k -= 1
        if data[:k].endswith(b"-->") and data[k:start].count(b"\n") <= 1:
            c = data.rfind(b"<!--", 0, k - 3)
            if c >= 0:
                s = c
    line_start = data.rfind(b"\n", 0, s) + 1
    if data[line_start:s].strip(b" \t") == b"":
        k = cx._line_end(data, end)
        if k < 0:
            # 같은 줄 뒤의 주석 하나는 그 요소의 것이다
            j = end
            while j < len(data) and data[j:j + 1] in (b" ", b"\t"):
                j += 1
            if data.startswith(b"<!--", j):
                c = data.find(b"-->", j + 4)
                if c >= 0 and b"\n" not in data[j:c]:
                    k = cx._line_end(data, c + 3)
        if k >= 0:
            return line_start, k
        if data.startswith(b"</", end):
            # 같은 줄에 닫는 태그가 오면 앞의 들여쓰기도 함께 지운다
            return line_start, end
    return s, end


def _cut(data: bytes, spans: list[tuple[int, int]]) -> bytes:
    """원래 바이트에서 구간들을 잘라 낸 결과를 반환한다. 겹치는 구간은 먼저 합친다."""
    return cx.apply_spans(data, [SpanEdit(s, e, b"") for s, e in cx.merge_spans(spans)])


def _record_name(survey: Survey, e: Element) -> str:
    """실행 기록에 쓸 요소 이름을 반환한다. 이름이 없는 요소는 태그 이름을 쓴다.
    조사가 XML에서 본 이름이 아니거나 기록에 쓸 수 없는 이름이면 요소 번호로 대신한다."""
    if not e.names:
        return e.tag if safe_name(e.tag) else f"(element {e.index})"
    k = e.names[0]
    return k if safe_name(k) and k in survey.names else f"(element {e.index})"


def _rule_files(f: XmlFile, rules: Sequence[Element], answer: Mapping[str, str] | None
                ) -> tuple[dict[str, str], tuple[int, int] | None] | None:
    """규칙으로 옮기는 요소의 Java 파일을 만든다. ``answer``가 있으면 그 주 클래스에 줄을 넣고, 없으면 클래스를 직접 쓴다.
    (경로에서 글로 가는 dict, 넣은 줄의 위치)를 반환한다. 답에 줄을 넣을 곳이 없으면 None이다.
    ``context:annotation-config``만 있는 파일은 필요한 Java가 없어 dict가 비어 있다.
    스케줄러와 예약 작업은 따로 만드는 클래스에만 쓴다. 그 클래스는 컴포넌트 스캔이 찾으므로 넣을 줄이 없다."""
    forms = [e.rule for e in rules if e.rule is not None]
    lines = annotation_lines(forms, f.aliases_class)
    out = dict(answer or {})
    place: tuple[int, int] | None = None
    if lines and answer is None:
        out[f.target.java_path] = config_class(f.target, f.path, lines)
    elif lines:
        main = out[f.target.java_path].replace("\r\n", "\n")
        got = insert_lines(main, f.target.class_name, lines)
        if got is None:
            return None
        out[f.target.java_path], place = got[0], (got[1], len(lines))
    pairs = [x.pair for x in forms if x.kind == ALIAS]
    if pairs:
        out[f.aliases_path] = aliases_source(f.target.package, f.aliases_class, f.path, pairs)
    if any(x.kind in SCHEDULING for x in forms):
        out[f.scheduling_path] = scheduling_source(f.target.package, f.scheduling_class, f.path, forms)
    return out, place


def plan_edits(survey: Survey, accepted: Mapping[str, Answer], *, leave: Collection[str] = ()) -> Plan:
    """조사 결과와 받아들인 답으로 모든 쓰기와 지우기, 파일마다의 기록 행을 계산해 반환한다. 순수 함수다.
    답이 없는 파일도 규칙으로 옮길 요소가 있으면 옮긴다. ``leave``는 그렇게 하지 않고 그대로 둘 XML 경로다."""
    acc = {p: a for p, a in (accepted or {}).items() if isinstance(a, Answer) and a.status == "ok"}
    moved: dict[str, list[Element]] = {}
    model_kept: dict[str, set[int]] = {}
    alias_kept: dict[str, set[int]] = {}
    java: dict[str, dict[str, str]] = {}
    why: dict[str, str] = {}
    ruled: dict[str, list[Element]] = {}
    plan = Plan()
    written: set[str] = set()                   # 앞의 답이 쓰는 경로. 뒤의 답은 같은 경로를 쓸 수 없다

    def by_rule(f: XmlFile, answer: Mapping[str, str] | None) -> None:
        # 파일의 규칙 요소를 옮긴다. 쓸 경로가 겹치거나 줄을 넣을 곳이 없으면 요소는 XML에 남는다
        rules = f.by_rule if f.target.java_path and f.path not in leave else []
        got = _rule_files(f, rules, answer) if rules else None
        own = {p.lower() for p in (f.aliases_path, f.scheduling_path) if p}
        if got is None or own & {p.lower() for p in answer or ()}:
            return
        new = {p.lower() for p in got[0] if p not in (answer or {})}
        if new & written or any(posixpath.basename(p) in survey.taken.get(f.target.folder, ()) for p in new):
            return
        written.update(new)
        ruled[f.path] = rules
        java[f.path] = got[0]
        moved[f.path] = sorted([*moved.get(f.path, ()), *rules], key=lambda e: e.index)
        plan.rule_only.update(p for p in got[0] if p not in (answer or {}))
        if got[1] is not None:
            plan.inserted[f.target.java_path] = got[1]

    for f in survey.files:
        a = acc.get(f.path) if not f.why and f.target.java_path else None
        if a is None:
            why[f.path] = f.why
            by_rule(f, None)
            continue
        kept, aliases = kept_elements(f, a.kept)
        mv = [e for e in f.offered if e.index not in kept and e.index not in aliases]
        taken = survey.taken.get(f.target.folder, frozenset())
        if not mv:
            why[f.path] = MODEL_KEPT
            model_kept[f.path], alias_kept[f.path] = kept, aliases
            by_rule(f, None)
            continue
        paths = {p.lower() for p in a.files}
        if (any(posixpath.basename(p).lower() in taken for p in a.files) or f.target.java_path not in a.files
                or paths & written):
            why[f.path] = "answer-rejected"
            by_rule(f, None)
            continue
        written |= paths
        moved[f.path] = mv
        model_kept[f.path] = kept
        alias_kept[f.path] = aliases
        java[f.path] = dict(a.files)
        why[f.path] = ""
        by_rule(f, a.files)
    blocked: set[str] = set()
    while True:
        deleted = _deleted(survey, moved, blocked)
        app_texts, failed = _app_edits(survey, deleted)
        if not failed:
            break
        blocked |= failed
    for f in survey.files:
        if f.path not in moved:
            continue
        for p, text in java[f.path].items():
            plan.edits.append(Edit(path=p, kind="write", data=text.replace("\r\n", "\n").encode("utf-8")))
            plan.owner[p] = f.path
    reduced: set[str] = set()
    for f in survey.files:
        cut_imports = [i for i in f.imports if i.target in deleted]
        if f.path not in moved and not (_import_only(f) and (f.path in deleted or cut_imports)):
            continue
        if f.path in deleted:
            plan.edits.append(Edit(path=f.path, kind="delete"))
            continue
        spans = [cut_span(f.data, e.start, e.end, with_comment=True) for e in moved.get(f.path, ())]
        spans += [cut_span(f.data, i.start, i.end, with_comment=False) for i in cut_imports]
        plan.edits.append(Edit(path=f.path, kind="write", data=_cut(f.data, spans)))
        reduced.add(f.path)
    for path, text in app_texts.items():
        plan.edits.append(Edit(path=path, kind="write", data=text.encode("utf-8")))
    for f in survey.files:
        plan.rows.append(_row(survey, f, moved.get(f.path), model_kept.get(f.path, set()), java.get(f.path, {}),
                              why.get(f.path, f.why), f.path in deleted, f.path in reduced,
                              alias_kept.get(f.path, set()), ruled.get(f.path, ())))
    return plan


def _import_only(f: XmlFile) -> bool:
    """묻지 않았지만 ``<import>``를 고칠 수 있는 파일이면 True를 반환한다. 이유가 ``nothing-offered``인 파일이다."""
    return f.why == "nothing-offered" and bool(f.data)


def _deleted(survey: Survey, moved: Mapping[str, list[Element]], blocked: set[str]) -> set[str]:
    """빈을 모두 옮겨 비게 된 XML 가운데 지워도 되는 파일을 모아 반환한다. 빈 집합이면 지울 파일이 없다.
    남은 요소와 ``<import>``가 없고, 이 파일을 가져오는 곳을 모두 고칠 수 있어야 지운다.
    한 파일을 지우면 그 파일을 가져오던 XML도 비게 될 수 있다. 그래서 더 나오지 않을 때까지 되풀이한다.
    ``blocked``는 애플리케이션 클래스를 고칠 수 없어서 지우지 않기로 한 파일이다."""
    editable = {f.path for f in survey.files if f.path in moved or _import_only(f)} - blocked
    deleted: set[str] = set()
    changed = True
    while changed:
        changed = False
        for f in survey.files:
            if f.path not in editable or f.path in deleted or not f.deletable:
                continue
            if f.path not in moved and not f.imports:
                # 원래 비어 있던 파일은 이 단계가 비운 것이 아니다. 지우지 않는다
                continue
            gone = {e.index for e in moved.get(f.path, ())}
            if any(e.index not in gone for e in f.elements):
                continue
            if any(i.target not in deleted for i in f.imports):
                continue
            if not all(i.kind == "app" or i.path in editable or i.path in deleted for i in f.importers):
                continue
            deleted.add(f.path)
            changed = True
    return deleted


def _app_edits(survey: Survey, deleted: set[str]) -> tuple[dict[str, str], set[str]]:
    """지울 XML을 가져오는 애플리케이션 클래스에서 그 위치를 뺀다. 없는 파일을 가져오면 기동에 실패한다.
    (클래스 경로에서 고친 글로 가는 dict, 지우면 안 되는 XML 집합)을 반환한다.
    두 번째 값이 비어 있지 않으면 호출하는 쪽이 그 파일을 빼고 지울 파일을 다시 정한다."""
    remove: dict[str, set[str]] = {}
    files_of: dict[str, set[str]] = {}
    for f in survey.files:
        if f.path not in deleted:
            continue
        for i in f.importers:
            if i.kind == "app":
                remove.setdefault(i.path, set()).add(i.location)
                files_of.setdefault(i.path, set()).add(f.path)
    out: dict[str, str] = {}
    failed: set[str] = set()
    for path, locs in remove.items():
        app = survey.apps.get(path)
        text = remove_locations(app.text, app.shape, locs) if app is not None else None
        if text is None:
            failed |= files_of[path]
        else:
            out[path] = text
    return out, failed


def _row(survey: Survey, f: XmlFile, mv: list[Element] | None, kept: set[int], java: Mapping[str, str], why: str,
         deleted: bool, reduced: bool = False, aliases: set[int] | None = None,
         rules: Sequence[Element] = ()) -> dict:
    """XML 파일 하나의 결과를 실행 기록에 남길 행으로 만든다. 보고서가 이 행으로 무엇이 옮겨졌는지 보여 준다.
    ``mv``는 옮긴 요소다. None이면 옮긴 것이 없는 파일이라 상태는 ``unchanged``이고 ``why``가 이유다.
    옮긴 파일이면 만든 Java 파일, 옮긴 빈, XML에 남은 빈과 그 이유가 들어간다. 규칙으로 옮긴 요소는 태그만 적는다.
    답을 쓰지 못한 파일에서 규칙 요소만 옮겼으면 ``why``가 맡겼던 빈이 남은 이유가 된다. 모르면 비워 둔다."""
    # 옮긴 빈이 없어도 import만 고친 파일은 줄었거나 지워진 것으로 적는다
    xml_state = "deleted" if deleted else "reduced" if reduced else "kept"
    row: dict[str, Any] = {"xml": f.path, "app": f.app, "state": "unchanged", "why": why or "", "xml_state": xml_state,
                           "java": [], "beans_java": [], "beans_xml": [], "by_rule": [], "asks": 0}
    if mv is None:
        return row
    gone = {e.index for e in mv}
    row.update(state="moved", why="", xml_state="deleted" if deleted else "reduced", java=list(java),
               beans_java=[_record_name(survey, e) for e in mv if e.rule is None],
               by_rule=[e.tag for e in rules])
    aliases = aliases or set()
    row["beans_xml"] = [{"name": _record_name(survey, e),
                         "why": MODEL_KEPT if e.index in kept else "alias-target-stays" if e.index in aliases
                         else e.stay_why or why}
                        for e in f.elements if e.index not in gone]
    return row


def _norm(p: Any) -> str:
    return str(p or "").replace("\\", "/").strip()


def _owner_of(path: str, java_paths: Sequence[str]) -> str:
    """빌드 오류에 나온 파일 경로가 ``java_paths`` 가운데 어느 것인지 찾아 반환한다. 절대 경로도 뒷부분으로 맞춘다.
    맞는 경로가 없거나 받은 경로를 읽을 수 없으면 빈 문자열이다."""
    p = _norm(path)
    if not p:
        return ""
    for jp in java_paths:
        if p == jp or p.endswith("/" + jp):
            return jp
    return ""


def blame(error_files: Sequence[str], plan: Plan) -> Blame:
    """빌드 오류가 가리키는 파일로 탓할 XML 파일을 정해 반환한다. 단계가 쓰지 않은 파일이 하나라도 있으면 ``unclear``다."""
    files = list(error_files or ())
    if not files:
        return Blame(unclear=True)
    xml: set[str] = set()
    for ef in files:
        jp = _owner_of(ef, list(plan.owner))
        if not jp:
            return Blame(unclear=True)
        xml.add(plan.owner[jp])
    return Blame(unclear=False, xml=tuple(sorted(xml)))


def _get(e: Any, key: str) -> Any:
    """빌드 오류에서 값 하나를 읽는다. 오류는 dict일 수도 객체일 수도 있다."""
    return e.get(key) if isinstance(e, Mapping) else getattr(e, key, None)


def _masked_line(line: str) -> str:
    """LLM에 보낼 컴파일 오류 메시지에서 비밀 값을 가린다. URL 비밀번호와 ``password=x`` 꼴의 값이다.
    비밀 값이 있는지 검사하지 못하면 빈 문자열을 반환한다. 그런 메시지는 보내지 않는다."""
    text = mask_text(line)
    text = mask_file_text("compile-error.properties", text)
    return "" if WITHHELD in text else text


def compile_problems(errors: Sequence[Any], java_paths: Sequence[str]) -> tuple[str, ...]:
    """주어진 Java 파일의 컴파일 오류만 ``경로:줄: 메시지`` 문장으로 바꿔 반환한다. 메시지는 가린다."""
    out: list[str] = []
    paths = [_norm(p) for p in (java_paths or ()) if _norm(p)]
    for e in errors or ():
        jp = _owner_of(_get(e, "file"), paths)
        if not jp:
            continue
        line = _get(e, "line")
        msg = " ".join(str(_get(e, "message") or "").split())[:MAX_COMPILE_CHARS]
        text = _masked_line(msg)
        if text or not msg:
            out.append(f"{jp}:{line if isinstance(line, int) else '?'}: {text}")
        if len(out) >= MAX_COMPILE_PROBLEMS:
            break
    return tuple(dict.fromkeys(out))


def counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """기록 행을 세어 ``COUNT_KEYS``의 값을 반환한다. 모양이 틀린 행은 센 수에 넣지 않는다."""
    c = dict.fromkeys(COUNT_KEYS, 0)
    for r in rows or ():
        if not isinstance(r, Mapping):
            continue
        c["files"] += 1
        moved = r.get("state") == "moved"
        c["files_moved" if moved else "files_unchanged"] += 1
        if r.get("xml_state") == "deleted":
            c["xml_deleted"] += 1
        elif r.get("xml_state") == "reduced":
            c["xml_reduced"] += 1
        java, bj, bx = r.get("java"), r.get("beans_java"), r.get("beans_xml")
        rule = r.get("by_rule")
        c["elements_rule"] += len(rule) if moved and isinstance(rule, list) else 0
        c["java_files"] += len(java) if moved and isinstance(java, list) else 0
        c["beans_java"] += len(bj) if moved and isinstance(bj, list) else 0
        if isinstance(bx, list):
            c["beans_xml"] += len(bx)
            c["beans_model_kept"] += sum(1 for b in bx if isinstance(b, Mapping) and b.get("why") == MODEL_KEPT)
    return c
