"""취약점 조치 결과를 라이브러리 단위로 나누어 세는 모듈.
보고서, 상태 집계, 화면이 같은 수를 쓰도록 한 곳에서 계산한다.

A library is (g:a, version) of an actionable baseline finding, case-folded; proposals and residuals are matched to
it by g:a (a later round works on the raised version). `split` puts every baseline library in exactly one group,
in this order: `fixed` (a committed proposal changed it AND a complete rescan reports nothing for its g:a),
`inhouse` (an `inhouse_artifact` residual), `raised` (changed, still reported), `manual` (not changed, a residual
left for the owners; also when the rescan no longer reports it), `other` (everything else: not changed and left
without a residual, or not changed and no longer reported). A library nothing was changed for is never `fixed`.
The groups add up to `base`; the report lists each library in the section of its group. With no complete final
scan `fixed` and `raised` are None and `left` is None. Contract: docs/INTERFACES.md "v2.1z-dk".
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .matching import ga_key
from .models import R_INHOUSE_ARTIFACT

Key = tuple[str, str]


def lib_key(ga: Any, version: Any) -> Key:
    """(g:a, 버전)을 대소문자 구분 없는 라이브러리 키로 만든다. 보고서의 라이브러리 수는 이 키로 센다.
    취약점이 여러 건이거나 대소문자만 다르게 보고돼도 라이브러리 하나로 세기 위해서다."""
    return (str(ga or "").casefold(), str(version or "").casefold())


def _ga(identifier: Any) -> str:
    """점검 결과의 라이브러리 이름에서 g:a만 비교용 키로 만든다. 버전이 바뀌어도 같은 라이브러리로 맞춰 볼 때 쓴다."""
    return ga_key(":".join(str(identifier or "").split(":")[:2]))


def split(base_act: Iterable[Any], final_act: Iterable[Any] | None, committed: Iterable[Any],
          residuals: Iterable[Any]) -> dict[str, set[Key] | None]:
    """조치 전 라이브러리를 결과마다 한 묶음에만 넣어 나눈다. 묶음의 합은 조치 전 라이브러리 수와 같다.
    버전을 바꾸지 않은 라이브러리는 재검사에 나오지 않아도 조치 완료가 아니다.
    재검사가 끝나지 않았으면(``final_act``가 None) 조치 완료와 버전을 올렸지만 남은 묶음은 None이다."""
    base = {lib_key(f.identifier, f.version) for f in base_act}
    residuals = list(residuals)

    def by_ga(gas: set[str]) -> set[Key]:
        # 라운드를 거치며 버전이 바뀐 라이브러리도 같은 라이브러리다. 그래서 g:a로 맞춘다
        return {k for k in base if ga_key(k[0]) in gas}

    changed = by_ga({ga_key(p.ga) for p in committed})
    inhouse_all = by_ga({ga_key(r.ga) for r in residuals if r.reason == R_INHOUSE_ARTIFACT})
    manual_all = by_ga({ga_key(r.ga) for r in residuals if r.reason != R_INHOUSE_ARTIFACT})
    out: dict[str, set[Key] | None] = {"base": base, "changed": changed}
    if final_act is None:
        inhouse = inhouse_all
        manual = manual_all - inhouse
        out.update(fixed=None, left=None, raised=None, inhouse=inhouse, manual=manual,
                   other=base - inhouse - manual)
        return out
    left_gas = {_ga(f.identifier) for f in final_act}
    left = {k for k in base if ga_key(k[0]) in left_gas}
    # 이 실행이 버전을 바꾸었고 재검사에 남은 것이 없을 때만 조치 완료다
    fixed = (changed - left)
    inhouse = inhouse_all - fixed
    raised = (changed & left) - inhouse
    manual = manual_all - fixed - inhouse - raised
    other = base - fixed - inhouse - raised - manual
    out.update(fixed=fixed, left=left, inhouse=inhouse, manual=manual, raised=raised, other=other)
    return out


def counts(groups: dict[str, set[Key] | None]) -> dict[str, int]:
    """나눈 묶음을 상태 집계의 라이브러리 수로 바꾼다. 재검사가 끝나지 않았으면 남은 수와 조치 완료 수는 넣지 않는다.

    Keys: `baseline_libraries`, `changed_libraries`, `inhouse_libraries`, `manual_libraries`, `other_libraries`
    always; `final_libraries`, `fixed_libraries`, `raised_libraries` with a complete final scan. `fixed`, `inhouse`,
    `raised`, `manual` and `other` add up to `baseline_libraries`."""
    out = {"baseline_libraries": len(groups["base"] or ()), "changed_libraries": len(groups["changed"] or ()),
           "inhouse_libraries": len(groups["inhouse"] or ()), "manual_libraries": len(groups["manual"] or ()),
           "other_libraries": len(groups["other"] or ())}
    if groups.get("left") is not None:
        out.update(final_libraries=len(groups["left"] or ()), fixed_libraries=len(groups["fixed"] or ()),
                   raised_libraries=len(groups["raised"] or ()))
    return out
