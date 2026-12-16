"""report.py, v2.1z-el fix list 1 (F6): the newest release the repository lists (rule 3c, fact `newest`) is shown in the
per-library reason of a `no_candidate_version` item, not only in the folded raw record. Without the fact nothing
changes."""
from __future__ import annotations

from sbmig.remediations import report
from sbmig.remediations.models import Residual


def _row(**facts):
    return Residual(ga="org.springframework:spring-jcl", version="6.2.10", origin="transitive",
                    reason="no_candidate_version", detail="…", facts={"why": "repo_short", "need": "7.0.3", **facts})


def test_the_reason_names_the_newest_release_when_the_fact_is_there():
    why, todo = report._why_todo(_row(repo_max="6.2.19", newest="6.2.19"))
    assert why == "저장소에 7.0.3 이상 버전이 없습니다(저장소에 있는 가장 새 버전: 6.2.19)."
    assert todo.startswith("저장소 담당자에게 7.0.3 이상 버전을")


def test_a_listing_that_ends_on_a_pre_release_says_both():
    why, _ = report._why_todo(_row(repo_max="7.0.0-M1", newest="6.2.19"))
    assert why == ("저장소에 7.0.3 이상 버전이 없습니다(저장소에 있는 가장 새 버전: 6.2.19). 저장소 목록에는 7.0.0-M1까지 "
                   "있습니다.")


def test_without_the_fact_the_reason_is_unchanged():
    assert report._why_todo(_row(repo_max="6.2.19"))[0] == "저장소에 7.0.3 이상 버전이 없습니다. 저장소에는 6.2.19까지 있습니다."
    assert report._why_todo(_row())[0] == "저장소에서 이 라이브러리의 버전 목록을 찾지 못했습니다."
