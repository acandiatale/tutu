"""사내 프레임워크를 Spring Boot를 지원하는 버전으로 올리는 패키지. 변환 규칙과 편집 계획을 둔다.

Rules and module contract: docs/FW-UPGRADE.md. The modules here read a project tree and return **edits**
(``model.Edit``); they write nothing themselves. ``pipeline.upgrade_project`` puts the edits together and the intake
step of a run in mode ``upgrade`` applies them. The framework's name never appears in this package: rules carry
the token ``{Fw}`` and ``rules.load_rules`` fills it in."""
