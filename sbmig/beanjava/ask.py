"""XML 파일 하나의 빈 정의를 Java 설정으로 옮겨 달라고 LLM에 한 번 묻고 답을 읽는 모듈.
예외를 던지지 않고 상태로 돌려준다.

Contract: docs/INTERFACES.md "v2.1z-dv" parts 3 and 9; modelled on ``sbmig/port/ask.py``. Role ``beanjava``;
``metadata`` passed through; ``model`` / ``max_tokens`` / ``temperature`` from ``cfg.llm``. Statuses:
- ``not-sent``: the file is not askable (``why`` set, no target, nothing offered), its masked text is missing or
  ``WITHHELD``, or the prompt could not be built; the client is not called;
- ``llm-error``: the client raised or returned no text;
- ``no-answer``: empty text or the fake / replay client's "nothing matched" answer;
- else what ``parse_answer`` says (``ok`` / ``invalid``). A cut answer (``finish_reason`` length / max_tokens)
  that is invalid keeps its sub-code; the fact is logged.
Logging: DEBUG only, sizes and statuses.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import Any

from sbmig.beanjava.answer import parse_answer
from sbmig.beanjava.model import Answer, XmlFile
from sbmig.beanjava.prompt import build_messages
from sbmig.core.interfaces import ChatMessage
from sbmig.fix.prompt_mask import WITHHELD

log = logging.getLogger("sbmig.beanjava")

ROLE = "beanjava"


def _in_flight() -> Any:
    """LLM 호출 중임을 알리는 컨텍스트를 반환한다. 준비하지 못하면 아무 일도 하지 않는 컨텍스트다."""
    try:
        from sbmig.fix.client import llm_call_in_flight  # LLM 호출 중에는 루프 감시가 경고하지 않게 한다
        return llm_call_in_flight()
    except Exception:  # noqa: BLE001
        return nullcontext()


def _no_fix_text() -> str:
    """가짜 LLM과 재생 LLM이 맞는 응답이 없을 때 주는 정해진 문구를 반환한다. 이 문구가 오면 답이 없는 것으로 본다."""
    try:
        from sbmig.fix.client import NO_FIX_RESPONSE
        return NO_FIX_RESPONSE
    except Exception:  # noqa: BLE001
        return "<analysis>no fix</analysis>"


def _unset(v: Any) -> bool:
    """설정의 모델 이름이 정해지지 않았으면 True를 반환한다.
    비었거나, 문자열이 아니거나, ``default``거나, ``${…}``가 풀리지 않은 값이다."""
    return not v or not isinstance(v, str) or "${" in v or v == "default"


def ask(llm: Any, cfg: Any, file: XmlFile, signatures: str, *, metadata: Mapping[str, Any],
        previous: Answer | None = None, problems: Sequence[str] = (), written: Sequence[str] = ()) -> Answer:
    """LLM에 XML 파일 하나의 빈 정의를 옮겨 달라고 한 번 묻고 읽은 답을 반환한다. 예외를 던지지 않는다.
    ``written``은 이미 받아들인 다른 답이 쓰는 경로다. 프롬프트에 알려서 같은 이름을 피하게 한다."""
    try:
        if file.why or not file.target.java_path or not file.offered:
            return Answer(status="not-sent", reason="not-askable")
        if not file.masked or file.masked == WITHHELD:
            return Answer(status="not-sent", reason="not-checked-for-secrets")
        raw = build_messages(file, signatures, previous=previous, problems=problems, written=written)
        messages = [ChatMessage(role=m["role"], content=m["content"]) for m in raw]
    except Exception as e:  # noqa: BLE001
        log.debug("beanjava %s: prompt not built (%s)", getattr(file, "path", "?"), type(e).__name__)
        return Answer(status="not-sent", reason="prompt-not-built")
    llm_cfg = getattr(cfg, "llm", None)
    model = getattr(llm_cfg, "model", None)
    model = None if _unset(model) else model
    log.debug("beanjava %s: asking (%d chars sent)", file.path, sum(len(m.content) for m in messages))
    try:
        with _in_flight():
            resp = llm.complete(messages, model=model, max_tokens=getattr(llm_cfg, "max_output_tokens", None),
                                temperature=getattr(llm_cfg, "temperature", None), role=ROLE,
                                metadata=dict(metadata or {}))
    except Exception as e:  # noqa: BLE001 - 전송 오류, 한도 초과, 예산 초과는 모두 llm-error다
        log.debug("beanjava %s: client raised %s", file.path, type(e).__name__)
        return Answer(status="llm-error", reason=type(e).__name__[:80])
    content = getattr(resp, "content", None)
    if not isinstance(content, str):
        return Answer(status="llm-error", reason="no-text")
    if not content.strip() or content.strip() == _no_fix_text():
        return Answer(status="no-answer", reason="no-answer")
    ans = parse_answer(content, file)
    finish = str(getattr(resp, "finish_reason", "") or "")
    if ans.status == "invalid" and finish in ("length", "max_tokens"):
        log.debug("beanjava %s: the answer was cut at the output token limit", file.path)
    log.debug("beanjava %s: answer %s (%d chars, %d file(s), %d kept)", file.path, ans.status, len(content),
              len(ans.files), len(ans.kept))
    return ans
