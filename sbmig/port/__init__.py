"""프레임워크를 쓰던 클래스를 프레임워크 없이 다시 써 달라고 LLM에 묻는 패키지.

Import from the modules: `from sbmig.port.ask import ask, PortRequest, …`, `from sbmig.port.signatures import
public_signatures`, `from sbmig.port.members import used_members, MemberFacts`. This file exports nothing on
purpose, so `sbmig.port.ask` is always the module (a re-exported function of the same name would hide it).
Contract: docs/INTERFACES.md "v2.1z-dp", part 4; v2.1z-dw part 2 (`members`).
"""
from __future__ import annotations
