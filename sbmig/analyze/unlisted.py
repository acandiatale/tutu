"""루트 pom.xml이 있는 프로젝트에서 그 pom이 모듈로 이어지지 않는 pom을 찾는 모듈.
이런 pom은 실행이 바꾸지도 빌드하지도 않는다. 보고서가 이름을 알린다. 파일은 읽기만 한다.

Contract docs/INTERFACES.md "v2.1z-fl" part B. A tree without a root pom has its own rules
(`sbmig.analyze.aggregator`), so it gives nothing here. Named = not reached from `pom.xml` through `<modules>` (main
and every profile, whatever its activation), not a parent of a reached pom, not below a `src` folder, not build
output; only the tops (a pom another unlisted pom lists is not named on its own). When a pom of the tree could not be
read or a module entry holds `${`, what the root reaches is not known and nothing is named. A module entry that
differs from a folder only in case reaches it (the company's file systems read it).
"""
from __future__ import annotations

import posixpath
from typing import Any

from sbmig.core.models import PomInfo
from sbmig.core.workspace import is_build_output_path

from .aggregator import _Listings, _module_target, _subtree, in_tree_parent
from .pom_only import parser_skipped
from .pom_parser import parse_poms


def _parent(p: PomInfo, by_path: dict[str, PomInfo]) -> PomInfo | None:
    """프로젝트 안에 있는 부모 pom을 반환한다. 경로로 찾지 못하면 좌표가 같은 pom을 찾는다."""
    found = in_tree_parent(p, by_path)
    if found is not None or p.parent is None or not p.parent_in_repo:
        return found
    want = (p.parent.group_id, p.parent.artifact_id)
    return next((q for q in by_path.values() if q is not p and (q.group_id, q.artifact_id) == want), None)


def unlisted_tops(ws: Any) -> list[tuple[str, str]]:
    """루트 pom이 닿지 않는 최상위 pom을 (경로, 부모 pom)으로 반환한다. 얕은 폴더부터, 같은 깊이면 경로 순이다.
    부모 pom은 이번 실행이 빌드하는 pom일 때만 적고 아니면 빈 문자열이다."""
    poms, warnings = parse_poms(ws)
    by_path = {p.path: p for p in poms}
    root = by_path.get("pom.xml")
    if root is None or len(poms) < 2 or parser_skipped(warnings):
        return []
    lst = _Listings(ws, by_path)
    fold = {p.casefold(): p for p in by_path}
    listed: dict[str, list[str]] = {}
    unknown: set[str] = set()
    for p in poms:
        for m in [*p.modules, *(m for _pid, mods, _default in lst.raw(p.path) for m in mods)]:
            if "${" in m:
                unknown.add(p.path)
            target = fold.get((_module_target(p.path, m) or "").casefold())
            if target is not None and target != p.path:
                listed.setdefault(p.path, []).append(target)
    reached = {p.path for p in _subtree(root, by_path, listed)}
    if unknown & reached:
        return []
    kept = set(reached)
    todo = sorted(reached)
    while todo:
        par = _parent(by_path[todo.pop()], by_path)
        if par is not None and par.path not in kept:
            kept.add(par.path)
            todo.append(par.path)
    rest = [p for p in poms if p.path not in kept and "src" not in p.path.split("/")[:-1]
            and not is_build_output_path(p.path, ws.root)]
    below = {t for p in rest for t in listed.get(p.path, ())}
    out: list[tuple[str, str]] = []
    for p in sorted(rest, key=lambda q: (q.path.count("/"), q.path)):
        if p.path not in below:
            par = in_tree_parent(p, by_path)
            out.append((posixpath.normpath(p.path), par.path if par is not None and par.path in reached else ""))
    return out


def unlisted_poms(ws: Any) -> list[str]:
    """루트 pom이 닿지 않아 이번 실행이 바꾸지도 빌드하지도 않는 최상위 pom의 경로를 반환한다.
    루트 pom.xml이 없으면 빈 목록이다."""
    return [p for p, _parent_pom in unlisted_tops(ws)]
