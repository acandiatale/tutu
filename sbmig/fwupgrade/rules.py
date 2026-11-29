"""업그레이드 규칙 파일을 읽어 프레임워크 이름을 채워 넣는다. 회사 값은 덧씌울 값으로 받는다.

Contract: docs/FW-UPGRADE.md section 1. The vocabulary is ``knowledge/fwupgrade/rules.yml``; the loader, the
tokens and the overlay rules are those of ``sbmig.fwconvert.rules``. Modules of this package read rules only through
the returned object (``get`` / ``strs`` / ``text``)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from sbmig.fwconvert.rules import ConvertRules, RulesError, load_rules as _load

RULES_FILE = "knowledge/fwupgrade/rules.yml"

UpgradeRules = ConvertRules

__all__ = ["RULES_FILE", "RulesError", "UpgradeRules", "load_rules", "rules_path"]


def rules_path(cfg: Any = None) -> Path:
    """규칙 파일의 경로를 반환한다. 설정이 있으면 그 저장소 루트를 기준으로 한다."""
    if cfg is not None and hasattr(cfg, "resolve_path"):
        return Path(cfg.resolve_path(RULES_FILE))
    from sbmig.core.config import PACKAGE_ROOT
    return PACKAGE_ROOT / RULES_FILE


def load_rules(name: str, overlay: Optional[dict[str, Any]] = None,
               path: Optional[str | Path] = None) -> UpgradeRules:
    """규칙 파일에 ``overlay``를 덧씌우고 프레임워크 이름을 채워 반환한다.
    이름이 비어 있거나 파일을 읽지 못하면 ``RulesError``를 던진다."""
    return _load(name, overlay, path or rules_path())
