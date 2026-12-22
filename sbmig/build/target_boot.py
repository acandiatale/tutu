"""이번 실행이 옮겨 갈 Spring Boot 버전을 정하는 모듈.
사내 부모 체인이 Boot를 관리하면 그 버전을 쓰고, 아니면 ``target.spring_boot_version``을 쓴다.

The one answer to "which Spring Boot does this run migrate to". Rule: the configured parent chain was read, it
reaches the Boot BOM (`ParentChainFacts.reaches_boot_bom is True`), `artifacts.parent_manages_spring_boot` is not
`false`, and a role parent's own chain manages `org.springframework.boot:spring-boot` with a plain version: that
version, source `chain`. Anything else (facts `None` / empty / unreadable, a chain that does not reach or manage
Boot, a value that is not a version): `target.spring_boot_version`, source `setting`, exactly as before.
Role parents are judged one by one (`ParentChainFacts.managed_for(root, own=True)`, so the Boot BOM add-on never
answers) in the order `artifacts.boot_parent`, `artifacts.parent`, `artifacts.comp_parent`; the first that answers
counts, and when another role parent manages a different version `TargetBoot.disagreement` says so (a plan note).
The same root's `org.springframework:spring-core` is `TargetBoot.framework` (the prompts' Framework text, only when
the Boot answer differs from the setting).

Two mismatches are reported, never acted on: a chain on another MAJOR than the setting's (the line the recipes of
this sbmig migrate to; `major_mismatch`): the library recipes' `target-boot` versions and the Spring Cloud lookup
keep the setting (`recipe_version`); and an explicit `parent_manages_spring_boot: false` while the chain manages
another Boot version (`ignored_chain`): the setting stays the answer, but the build gets that chain's managed
versions next to the Boot BOM the restructure imports, a mix that need not start.

Once per run: `Orchestrator._run_guard` opens `begin_run()` and closes it with `end_run()`; inside, the first
`target_boot(cfg)` stores its answer and every later call returns it (a context variable holding a mutable box,
so the graph engine's copied contexts see the same box). Outside a run every call computes afresh. A framework
run (scope `jdk-jakarta`) does not ask. `target_boot(cfg)` calls `parent_chain.load_parent_chain_facts` as a
module attribute (the tests' stand-in applies) and never raises. Contract: docs/INTERFACES.md "v2.1z-cy".
"""
from __future__ import annotations

import contextvars
import logging
import re
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("sbmig.build.target_boot")

BOOT_KEY = "org.springframework.boot:spring-boot"
SPRING_CORE_KEY = "org.springframework:spring-core"
SOURCE_CHAIN = "chain"
SOURCE_SETTING = "setting"
# 인수인계에서 이 문장을 찾는 앞부분. sbmig.report.handover가 같은 값을 쓴다
MAJOR_MISMATCH_PREFIX = "the parent chain manages Spring Boot "
# 역할 부모를 보는 순서. 앞의 부모가 답하면 그 버전을 쓴다
_ROLES: tuple[tuple[str, str], ...] = (("boot_parent", "artifacts.boot_parent"), ("parent", "artifacts.parent"),
                                       ("comp_parent", "artifacts.comp_parent"))
_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*(?:[.-][0-9A-Za-z]+)*$")


@dataclass(frozen=True)
class TargetBoot:
    """이번 실행의 목표 Spring Boot 버전과 그 버전을 어디서 정했는지 담는 클래스."""
    version: str
    source: str                     # chain | setting
    setting: str                    # target.spring_boot_version 값
    root: str = ""                  # source가 chain일 때 답한 사내 부모의 g:a:v
    disagreement: str = ""          # 역할 부모끼리 관리 버전이 다를 때의 계획 노트
    framework: str = ""             # 답한 부모 체인이 관리하는 spring-core 버전
    ignored_chain: str = ""         # 설정이 false라서 쓰지 않은 체인의 Boot 버전
    ignored_root: str = ""          # 그 체인의 사내 부모 g:a:v

    @property
    def line(self) -> str:
        """버전의 앞 두 자리를 반환한다. 예를 들어 4.2.0이면 4.2다."""
        return boot_line(self.version)

    @property
    def differs(self) -> bool:
        """부모 체인이 정한 Boot 버전이 설정 값과 다르면 True를 반환한다.
        True면 설정과 다른 버전으로 옮긴다는 것을 계획 노트와 경고 로그로 알린다.
        체인에서 정하지 않았거나 두 값이 같으면 False다."""
        return self.source == SOURCE_CHAIN and self.version != self.setting

    @property
    def major_mismatch(self) -> bool:
        """부모 체인의 Boot 메이저 버전이 설정 값의 메이저와 다르면 True를 반환한다.
        이 sbmig의 레시피는 설정 값의 메이저로 옮긴다."""
        return self.differs and _major(self.version) != _major(self.setting)

    @property
    def recipe_version(self) -> str:
        """레시피가 쓸 Boot 버전과 Spring Cloud 트레인을 고를 Boot 버전을 반환한다.
        체인이 다른 메이저에 있으면 설정 값을 쓴다. 그 체인을 따르면 레시피가 다른 메이저 버전을 pom에 쓴다."""
        return self.setting if self.major_mismatch else self.version

    def framework_text(self, setting: str) -> str:
        """프롬프트에 쓸 Spring Framework 버전을 반환한다.
        Boot 답이 설정과 다르고 체인이 spring-core를 관리하면 그 버전이다. 아니면 ``setting``이다."""
        return self.framework if self.differs and self.framework else setting

    def sentence(self) -> str:
        """체인과 설정이 다를 때 계획 노트, 저널, 경고 로그에 쓰는 한 문장을 만든다."""
        return (f"target Spring Boot {self.version} from the parent chain {self.root}; "
                f"target.spring_boot_version says {self.setting or '-'}")

    def major_sentence(self) -> str:
        """체인이 레시피와 다른 메이저에 있을 때 계획 노트, 경고 로그, 인수인계에 쓰는 문장을 만든다."""
        m = _major(self.setting) or "?"
        return (f"{MAJOR_MISMATCH_PREFIX}{self.version} ({self.root}) while the recipes of this sbmig migrate to "
                f"Spring Boot {m}: the result mixes the two; raise the parent to Spring Boot {m} (or update sbmig) "
                "before the result is used")

    def ignored_sentence(self) -> str:
        """설정이 false인데 체인이 다른 Boot 버전을 관리할 때 계획 노트와 경고 로그에 쓰는 문장을 만든다."""
        return (f"artifacts.parent_manages_spring_boot is false while the parent chain {self.ignored_root} manages "
                f"Spring Boot {self.ignored_chain}: the result mixes Spring Boot {self.ignored_chain} from the parent "
                f"with the Spring Boot {self.setting or '-'} BOM sbmig imports; set it to auto (or true) or raise "
                "target.spring_boot_version to the parent's version")

    def as_journal(self) -> dict[str, Any]:
        """어떤 Boot 버전을 어디서 정했는지 저널에 남길 ``target_boot`` 이벤트를 만든다."""
        return {"event": "target_boot", "version": self.version, "source": self.source, "root": self.root,
                "setting": self.setting, "sentence": self.sentence(), "major_mismatch": self.major_mismatch}


def boot_line(version: str) -> str:
    """버전의 앞 두 숫자(``4.1.2``면 ``4.1``)를 반환한다. ``TargetBoot.line``의 값이다.
    버전이 비어 있으면 빈 문자열이다. 목표 Boot 버전이 정해지지 않은 경우다."""
    return ".".join(str(version or "").strip().split(".")[:2])


def _major(version: str) -> str:
    return str(version or "").strip().split(".")[0]


def _setting(cfg: Any) -> str:
    return str(getattr(getattr(cfg, "target", None), "spring_boot_version", "") or "")


def from_setting(cfg: Any) -> TargetBoot:
    """설정 값 ``target.spring_boot_version``만으로 답을 만든다. 부모 체인은 읽지 않는다."""
    s = _setting(cfg)
    return TargetBoot(version=s, source=SOURCE_SETTING, setting=s)


def _role_roots(cfg: Any) -> list[tuple[str, str]]:
    """설정한 역할 부모를 (설정 키, g:a:v) 목록으로 반환한다. 버전이 없는 부모와 중복 좌표는 뺀다."""
    a = getattr(cfg, "artifacts", None)
    out: list[tuple[str, str]] = []
    for attr, label in _ROLES:
        spec = getattr(a, attr, None)
        if spec is None:
            continue
        g, art, v = (str(getattr(spec, k, "") or "").strip() for k in ("group_id", "artifact_id", "version"))
        coord = f"{g}:{art}:{v}"
        if g and art and v and coord not in [c for _l, c in out]:
            out.append((label, coord))
    return out


def _chain_answer(cfg: Any, facts: Any, setting: str) -> TargetBoot | None:
    """체인이 Boot를 관리하면 그 답을 만든다. 관리하지 않으면 None을 반환한다."""
    if facts is None or getattr(facts, "empty", True) or getattr(facts, "reaches_boot_bom", None) is not True:
        return None
    answers: list[tuple[str, str, str, str]] = []
    for label, coord in _role_roots(cfg):
        managed = facts.managed_for(coord, own=True) or {}
        v = str(managed.get(BOOT_KEY) or "").strip()
        if v and _VERSION_RE.match(v):
            fw = str(managed.get(SPRING_CORE_KEY) or "").strip()
            answers.append((label, coord, v, fw if _VERSION_RE.match(fw) else ""))
    if not answers:
        return None
    label, coord, version, fw = answers[0]
    others = [(lb, c, v) for lb, c, v, _f in answers[1:] if v != version]
    note = ""
    if others:
        rest = ", ".join(f"{lb} {c} manages {v}" for lb, c, v in others)
        note = (f"the role parents manage different Spring Boot versions: {label} {coord} manages {version}, "
                f"{rest}; the {label} version {version} counts")
    return TargetBoot(version=version, source=SOURCE_CHAIN, setting=setting, root=coord, disagreement=note,
                      framework=fw)


def from_facts(cfg: Any, facts: Any) -> TargetBoot:
    """이미 읽은 부모 체인 정보로 답을 만든다. 예외를 던지지 않는다.
    체인 정보가 없거나 체인이 Boot를 관리하지 않으면 설정 값을 쓴다.
    ``parent_manages_spring_boot``가 false면 설정 값을 쓰고, 체인이 다른 버전을 관리하면 그 사실을 함께 담는다."""
    base = from_setting(cfg)
    try:
        chain = _chain_answer(cfg, facts, base.setting)
        if chain is None:
            return base
        # 설정이 false면 재구성이 설정 버전의 Boot BOM을 직접 import한다. 체인이 관리하는 다른 버전과 섞인다
        if getattr(getattr(cfg, "artifacts", None), "parent_manages_spring_boot", None) is False:
            if chain.version == base.setting:
                return base
            return TargetBoot(version=base.version, source=SOURCE_SETTING, setting=base.setting,
                              ignored_chain=chain.version, ignored_root=chain.root)
        return chain
    except Exception as e:  # noqa: BLE001 - 답을 정하지 못하면 설정 값을 쓴다
        log.debug("target boot from facts failed: %s: %s", type(e).__name__, e)
        return base


class _RunBox:
    """한 실행 동안 정한 답을 담아 두는 상자."""
    __slots__ = ("answer",)

    def __init__(self) -> None:
        self.answer: TargetBoot | None = None


_RUN: contextvars.ContextVar[_RunBox | None] = contextvars.ContextVar("sbmig_target_boot_run", default=None)


def begin_run() -> contextvars.Token:
    """실행 하나를 시작한다. 이 실행 안에서는 처음 정한 답을 다시 쓴다. 반환한 토큰을 ``end_run``에 넘긴다."""
    return _RUN.set(_RunBox())


def end_run(token: contextvars.Token) -> None:
    """``begin_run``으로 시작한 실행을 끝낸다. 다음 실행은 답을 새로 정한다."""
    try:
        _RUN.reset(token)
    except ValueError:              # 다른 컨텍스트에서 끝내면 상자만 비운다
        box = _RUN.get()
        if box is not None:
            box.answer = None


def target_boot(cfg: Any) -> TargetBoot:
    """이번 실행이 옮겨 갈 Spring Boot 버전을 정해 반환한다. 예외를 던지지 않는다.
    실행 안에서는 처음 정한 답을 다시 쓴다. 부모 체인을 읽지 못하면 설정 값을 쓴다."""
    box = _RUN.get()
    if box is not None and box.answer is not None:
        return box.answer
    if cfg is None:
        return from_setting(cfg)
    try:
        from sbmig.build import parent_chain
        facts = parent_chain.load_parent_chain_facts(cfg)
    except Exception as e:  # noqa: BLE001 - 체인을 읽지 못하면 설정 값을 쓴다
        log.debug("target boot: parent chain facts unavailable: %s: %s", type(e).__name__, e)
        facts = None
    answer = from_facts(cfg, facts)
    if box is not None:
        box.answer = answer
    return answer


__all__ = ["BOOT_KEY", "MAJOR_MISMATCH_PREFIX", "SOURCE_CHAIN", "SOURCE_SETTING", "SPRING_CORE_KEY", "TargetBoot",
           "begin_run", "boot_line", "end_run", "from_facts", "from_setting", "target_boot"]
