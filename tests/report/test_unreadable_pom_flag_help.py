"""v2.1z-eo: flag `pom-unreadable-left-out` has an explanation in both languages, consistent with its hand-over line."""
from __future__ import annotations

from sbmig.analyze.pom_only import UNREADABLE_FLAG
from sbmig.report.markdown import FLAG_HELP, flag_help


def test_unreadable_pom_flag_has_help_in_both_languages():
    en = flag_help(UNREADABLE_FLAG, "en")
    assert en == FLAG_HELP["pom-unreadable-left-out"] == (
        "an unreadable pom.xml that no pom lists as a module or names as its parent was left out of this run and "
        "named once; what it would build was neither converted nor built, and the file is left as it is")
    ko = flag_help(UNREADABLE_FLAG, "ko")
    assert ko == ("XML로 읽을 수 없고 어느 pom도 모듈이나 부모로 가리키지 않는 pom.xml 파일은 이번 실행에서 빼고 한 번 "
                  "알렸습니다. 그 pom이 빌드하던 소스가 있다면 변환하거나 빌드하지 않았고, 파일은 그대로 두었습니다.")
    assert "—" not in ko and ko.rstrip().endswith("니다.")
