"""javax에서 jakarta로 이름이 바뀐 기업용 API의 타입인지 판단하는 모듈.
JDK에 남은 javax 패키지와 이름만 javax인 다른 라이브러리는 옮겨진 것으로 보지 않는다.

Names are the internal form of a class file (`javax/servlet/Filter`). Strict on purpose: the answer goes into a sentence
for the requester. Used by `sbmig.analyze.javax_jars` only. Contract: docs/INTERFACES.md "v2.1z-gl"."""
from __future__ import annotations

__all__ = ["moved_package"]

# 패키지 전체가 옮겨진 것. 하위 패키지도 함께 옮겨졌다
_MOVED = ("javax/servlet", "javax/persistence", "javax/validation", "javax/inject", "javax/transaction", "javax/ws/rs",
          "javax/jms", "javax/mail", "javax/websocket", "javax/el", "javax/faces", "javax/xml/bind", "javax/xml/ws",
          "javax/xml/soap", "javax/jws", "javax/activation", "javax/json", "javax/batch", "javax/ejb", "javax/resource",
          "javax/interceptor", "javax/decorator", "javax/enterprise/concurrent", "javax/enterprise/context",
          "javax/enterprise/event", "javax/enterprise/inject", "javax/enterprise/util", "javax/security/enterprise",
          "javax/security/jacc", "javax/security/auth/message", "javax/annotation/security", "javax/annotation/sql")
# 위 패키지 안에 있지만 JDK에 남은 것
_KEPT = ("javax/transaction/xa",)
# javax.annotation은 JDK와 JSR-305도 쓰는 패키지라 옮겨진 클래스만 이름으로 적는다
_ANNOTATION = "javax/annotation"
_ANNOTATION_TYPES = frozenset({"Generated", "ManagedBean", "PostConstruct", "PreDestroy", "Priority", "Resource",
                               "Resources"})


def moved_package(name: str) -> str:
    """타입이 jakarta로 옮겨진 API면 그 패키지를 ``javax.servlet`` 형태로 반환한다. 아니면 빈 문자열이다.
    ``name``은 class 파일 안의 표기다. 다른 라이브러리가 자기 패키지 아래에 넣은 사본은 옮겨진 것으로 보지 않는다."""
    if not name.startswith("javax/"):
        return ""
    if any(name.startswith(k + "/") for k in _KEPT):
        return ""
    for p in _MOVED:
        if name.startswith(p + "/"):
            return p.replace("/", ".")
    head, _, simple = name.rpartition("/")
    if head == _ANNOTATION and simple.split("$", 1)[0] in _ANNOTATION_TYPES:
        return _ANNOTATION.replace("/", ".")
    return ""
