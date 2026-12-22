"""권고 라이브러리의 버전이 결과물에서 어떻게 되었는지 보고서에 있는 기록으로 판단한다.

What the run did to an advisory library's version is read from the FINAL tree as the report recorded it: the
versions table (`HandoverSummary.changes` incl. each row's `elsewhere`, and `removed`, all from the final poms), the
tries of the error list (who changed it: a zero-LLM pre-try `sbmig-*`, a fix, the structure review) and the version
tidy (who removed an explicit version, and the version the build then used). No Maven call, no file read. Both
reports word the advisory item from `library_version`, so "kept at the as-is version" is said only when the final
poms still hold that version. Contract: docs/INTERFACES.md "v2.1z-db"."""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any, Optional

__all__ = ["Outcome", "VersionFact", "by_text", "library_version", "replacement_with_run_version", "run_version",
           "same_coordinates"]

KEPT_RESULTS = ("improved", "partial", "build_ok")   # 수정 루프가 되돌리지 않고 남긴 시도의 결과
MAX_OUTCOMES_NAMED = 3                               # 모듈마다 결과가 다를 때 하나씩 말하는 최대 수
_PLAIN_VERSION = re.compile(r"^\d[\w.\-]*$")


@dataclass(frozen=True)
class Outcome:
    """최종 pom 하나에서 라이브러리 버전이 어떻게 되었는지 담는 클래스.

    `state`: `kept`, `changed` (`after` is the final version), `managed` (the explicit version is gone; the parent
    chain or an imported BOM decides it, `after` is the version the build used when known, else ""), `gone`."""
    state: str
    pom: str = ""
    after: str = ""


@dataclass(frozen=True)
class VersionFact:
    """라이브러리 버전이 결과물에서 어떻게 되었는지 담는 클래스.

    `state`: `kept`, `changed`, `managed`, `gone` (one outcome for every final pom) or `mixed` (the outcomes differ
    by pom: `outcomes` names each). `key` is the g:a of the row, `by` who changed it: `sbmig-jakarta` / … (a
    zero-LLM pre-try), `fix`, `review`, `tidy` (the version tidy after the build) or "" (not known)."""
    state: str
    before: str = ""
    after: str = ""
    key: str = ""
    by: str = ""
    outcomes: list[Outcome] = field(default_factory=list)


def _keys(f: Any) -> list[str]:
    """권고가 가리키는 라이브러리의 ``g:a`` 목록을 반환한다. ``*``가 든 패턴일 수도 있다."""
    return [":".join(str(a).split(":")[:2]) for a in (getattr(f, "artifacts", None) or []) if ":" in str(a)]


def _matches(key: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(key, p) for p in patterns)


def _tidied(report: Any, key: str) -> Optional[Any]:
    """빌드가 통과한 뒤 pom에서 이 좌표의 버전 표기를 지웠으면 그 기록을 반환한다. 부모 pom이 정하는 버전이 들어 있다.
    None이면 지우지 않았거나 버전 정리가 적용되지 않은 실행이다."""
    tidy = getattr(report, "version_tidy", None)
    if tidy is None or getattr(tidy, "state", "") not in ("applied", "partial"):
        return None
    return next((x for x in getattr(tidy, "removed", None) or [] if getattr(x, "key", "") == key), None)


def _changed_by(report: Any, key: str, after: str) -> str:
    """버전을 바꾼 쪽을 찾는다. 되돌리지 않은 시도 가운데 이 좌표를 바꾼 것을 먼저 본다."""
    for entry in getattr(report, "error_entries", None) or []:
        for t in getattr(entry, "tries", None) or []:
            if getattr(t, "result", "") not in KEPT_RESULTS:
                continue
            src = str(getattr(t, "source", "") or "")
            hit = any(getattr(c, "key", "") == key and (not after or getattr(c, "after", "") == after)
                      for c in getattr(t, "major_upgrades", None) or [])
            text = " ".join(str(getattr(t, n, "") or "") for n in ("analysis", "solution", "verify"))
            if hit or (src.startswith("sbmig-") and key in text):
                if src.startswith("sbmig-"):
                    return src
                return "review" if src == "review" else "fix"
    return "tidy" if _tidied(report, key) is not None else ""


def _row_outcomes(report: Any, row: Any) -> list[Outcome]:
    """버전 표의 한 줄에서, 그 라이브러리의 버전이 pom마다 어떻게 되었는지를 만든다. 다른 pom의 결과는 ``elsewhere``에 있다.
    그대로면 ``kept``, 바뀌었으면 ``changed``, 버전 표기가 없어지고 부모나 BOM이 정하면 ``managed``다."""
    before = str(getattr(row, "before", "") or "")
    key = str(getattr(row, "key", "") or "")
    tidy = _tidied(report, key)
    measured = str(getattr(tidy, "managed", "") or "") if tidy is not None and \
        getattr(getattr(report, "version_tidy", None), "measured", "") == "measured" else ""

    def one(pom: str, value: Optional[str], managed: bool) -> Outcome:
        if managed:
            return Outcome("managed", pom, measured)
        if value and value != before:
            return Outcome("changed", pom, value)
        return Outcome("kept", pom, value or before)

    after = getattr(row, "after", None)
    out = [one(str(getattr(row, "pom", "") or ""), after,
               not after and getattr(row, "after_source", "") == "managed")]
    for item in getattr(row, "elsewhere", None) or []:
        pom, _, v = str(item).rpartition("=")
        out.append(one(pom, None if v == "managed" else v, v == "managed"))
    return out


def library_version(report: Any, f: Any) -> Optional[VersionFact]:
    """권고 라이브러리의 버전이 결과물에서 그대로인지, 바뀌었는지, 부모나 BOM이 정하는지, 빠졌는지 반환한다.
    pom마다 결과가 다르면 ``mixed``이고 ``outcomes``에 각 결과가 들어 있다.
    보고서에 버전 표가 없으면 None을 반환한다. 그때는 판단하지 않는다."""
    h = getattr(report, "handover", None) if report is not None else None
    if h is None:
        return None
    pats = _keys(f)
    if not pats:
        return None
    before = str(getattr(f, "detected_version", "") or "").strip()
    rows = [c for c in getattr(h, "changes", None) or []
            if getattr(c, "kind", "") in ("dependency", "bom") and _matches(getattr(c, "key", ""), pats)]
    outcomes: list[Outcome] = []
    for row in rows:
        outcomes += _row_outcomes(report, row)
    for r in getattr(h, "removed", None) or []:
        coord = re.sub(r"^(?:bom|parent) ", "", str(r)).split(" ")[0]
        if _matches(":".join(coord.split(":")[:2]), pats):
            outcomes.append(Outcome("gone", ""))
    if not outcomes:
        return VersionFact("kept", before)
    distinct = list(dict.fromkeys((o.state, o.after) for o in outcomes))
    first = next((c for c in rows if before and getattr(c, "before", "") == before), rows[0] if rows else None)
    key = str(getattr(first, "key", "") or "") if first is not None else ""
    row_before = str(getattr(first, "before", "") or before) if first is not None else before
    if len(distinct) == 1:
        state, after = distinct[0]
        if state == "kept":
            return VersionFact("kept", before)
        if state == "gone" and not key:
            gone = next(str(r) for r in h.removed or [] if _matches(
                ":".join(re.sub(r"^(?:bom|parent) ", "", str(r)).split(" ")[0].split(":")[:2]), pats))
            key = ":".join(re.sub(r"^(?:bom|parent) ", "", gone).split(" ")[0].split(":")[:2])
        return VersionFact(state, row_before, after, key, _changed_by(report, key, after), outcomes)
    return VersionFact("mixed", row_before, "", key, _changed_by(report, key, ""), outcomes)


def run_version(report: Any, f: Any) -> Optional[str]:
    """이번 실행이 결과물에 넣은 이 라이브러리의 버전을 반환한다. 한 버전으로 바꾸지 않았으면 None을 반환한다."""
    fact = library_version(report, f)
    return fact.after if fact is not None and fact.state == "changed" else None


def same_coordinates(f: Any) -> bool:
    """다른 라이브러리로 바꾸는 것이 아니라 버전만 올리라는 권고면 True를 반환한다. 대체 좌표가 자기 좌표와 같은 경우다.
    보고서는 이런 라이브러리를 교체했다고 쓰지 않고 버전이 어떻게 되었는지로 쓴다."""
    rep = str(getattr(f, "replacement", "") or "").strip()
    ga = ":".join(rep.split(":")[:2]) if rep and " " not in rep and rep.count(":") in (1, 2) else ""
    return bool(ga) and ga in _keys(f)


def replacement_with_run_version(text: str, f: Any, version: Optional[str]) -> str:
    """대체 라이브러리 문장에 이번 실행이 적용한 버전을 넣는다.
    문장의 대체 좌표가 바꾼 좌표와 같을 때만 넣는다. 권고 문장의 버전 자리를 이번 실행의 버전으로 바꾼다."""
    if not text or not version:
        return text
    keys = _keys(f)
    rep = str(getattr(f, "replacement", "") or "")
    if not any(k in rep for k in keys if "*" not in k):
        return text
    rv = str(getattr(f, "replacement_version", "") or "").strip()
    if rv and (_PLAIN_VERSION.match(rv) or re.fullmatch(r"\d+\.x", rv)) and rv in text:
        return text.replace(rv, version)
    return text


def by_text(by: str, lang: str) -> str:
    """이 버전을 어느 단계가 바꿨는지를 보고서 문장에 넣을 짧은 말로 바꾼다. ``lang``이 ko면 한국어, 아니면 영어다.
    어느 단계인지 모르면 빈 문자열이고, 보고서는 단계 이름 없이 쓴다."""
    if not by:
        return ""
    if by.startswith("sbmig-"):
        return (f"LLM을 쓰지 않는 자동 수정({by})" if lang == "ko" else f"the zero-LLM pre-try `{by}`")
    words = {"fix": ("빌드 오류 자동 수정", "a build-error fix"),
             "review": ("구조 점검", "the structure review"),
             "tidy": ("빌드 뒤 버전 정리", "the version tidy after the build")}
    ko, en = words.get(by, ("", ""))
    return ko if lang == "ko" else en
