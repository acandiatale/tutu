"""Spring XML의 빈 정의를 LLM이 Java 설정 클래스로 옮기게 하는 순수 기능을 모은 패키지.
조사, 프롬프트, 답 읽기, 검사, 편집 계획, 빌드 오류 탓하기가 있고 Maven, git, 네트워크는 쓰지 않는다.

Contract: docs/INTERFACES.md "v2.1z-dv" part 9. The step (``sbmig/loop/beanjava_step.py``) imports only the names
below, through its deps object.
"""
from __future__ import annotations

from sbmig.beanjava.ask import ask
from sbmig.beanjava.checks import check_answer, problems_text
from sbmig.beanjava.model import (
    COUNT_KEYS,
    FILE_REASONS,
    FINDING_CODES,
    STAY_REASONS,
    Answer,
    Blame,
    Edit,
    Element,
    Finding,
    Plan,
    Survey,
    Target,
    XmlFile,
)
from sbmig.beanjava.plan import blame, compile_problems, counts, plan_edits
from sbmig.beanjava.survey import signatures_for, survey

__all__ = ["COUNT_KEYS", "FILE_REASONS", "FINDING_CODES", "STAY_REASONS", "Answer", "Blame", "Edit", "Element",
           "Finding", "Plan", "Survey", "Target", "XmlFile", "ask", "blame", "check_answer", "compile_problems",
           "counts", "plan_edits", "problems_text", "signatures_for", "survey"]
