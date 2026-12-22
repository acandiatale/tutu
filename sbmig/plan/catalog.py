"""레시피 카탈로그(``knowledge/recipes/catalog.yml``)를 읽는 모듈.
카탈로그는 sbmig가 아는 레시피 id의 유일한 목록이다.

The planner takes from here each recipe's jar, the LLM plan advisor's allow list, what a recipe covers and
the gates; ``sbmig recipes …`` reads it too. ``check()`` finds where the config recipe sets
(``openrewrite.recipes.*``) and recipe artifacts disagree with the catalog: a company config that re-fills
an empty set must also list that id in the entry's ``sets:``. Only OpenRewrite recipes run; the recipe BOM
is pinned to 3.37.0 (``openrewrite.recipe_bom_version``). A missing or broken catalog file logs a warning
and the built-in minimal catalog (``_BUILTIN``) is used.

No project, library or KB recipes. Operator doc: docs/RECIPES.md.
"""
from __future__ import annotations

import re

import logging
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import yaml
from pydantic import BaseModel, Field

from sbmig.core.config import PACKAGE_ROOT, Config
from sbmig.core.models import CaseType, ProjectProfile

log = logging.getLogger("sbmig.plan.catalog")

DEFAULT_CATALOG_PATH = PACKAGE_ROOT / "knowledge" / "recipes" / "catalog.yml"
CORE_GROUP = "org.openrewrite:"       # core 레시피는 rewrite-maven-plugin에 들어 있다. 설정 아티팩트가 아니다

# 카탈로그에 없는 id의 jar는 접두어로 추정한다. 가장 길게 맞는 접두어를 고른다
PREFIX_ARTIFACTS: dict[str, str] = {
    "org.openrewrite.java.spring": "org.openrewrite.recipe:rewrite-spring",
    "org.openrewrite.java.migrate": "org.openrewrite.recipe:rewrite-migrate-java",
    "org.openrewrite.java.testing": "org.openrewrite.recipe:rewrite-testing-frameworks",
    "org.openrewrite.staticanalysis": "org.openrewrite.recipe:rewrite-static-analysis",
}


# ---------------------------------------------------------------------------
# 이름 붙은 게이트
# ---------------------------------------------------------------------------
# 조언자가 레시피를 더하려면 프로젝트 정보가 뒷받침해야 한다(게이트). 작은 모델이 필요 없는 레시피를 권하지 않게 하기 위해서다
_ADVISOR_EE = ("javax.servlet", "javax.persistence", "javax.validation", "javax.annotation", "javax.inject",
               "javax.transaction", "javax.ws", "javax.jms", "javax.mail", "javax.websocket", "javax.el",
               "javax.xml.bind")


def _has_javax_ee(profile: ProjectProfile) -> bool:
    """소스가 Java EE javax 패키지를 import하면 True를 반환한다(게이트 ``has_javax_ee``)."""
    return any(k.startswith(_ADVISOR_EE) for k in profile.source.javax_imports)


def _has_javax_xml_bind(p: ProjectProfile) -> bool:
    return any(k.startswith("javax.xml.bind") for k in p.source.javax_imports)


def _has_xml_bind_any(p: ProjectProfile) -> bool:
    return any(k.startswith(("javax.xml.bind", "jakarta.xml.bind"))
               for k in {**p.source.javax_imports, **p.source.jakarta_imports})


def _is_spring(p: ProjectProfile) -> bool:
    return p.case_type in (CaseType.SPRING_LEGACY, CaseType.SPRING_BOOT) or p.spring_version is not None


GATES: dict[str, Callable[[ProjectProfile], bool]] = {
    "has_junit4": lambda p: p.has_library("junit4"),
    "has_javax_ee": _has_javax_ee,
    "has_javax_xml_bind": _has_javax_xml_bind,
    "has_xml_bind_any": _has_xml_bind_any,
    "has_spring_security": lambda p: p.has_library("spring-security"),
    # 분석기의 라이브러리 이름이다. `hibernate`는 Hibernate를 직접 쓰는 경우이고, JPA만 쓰는 프로젝트는 `jpa`만 있다
    "has_spring_batch": lambda p: p.has_library("spring-batch"),
    "has_hibernate": lambda p: p.has_library("hibernate"),
    "is_spring": _is_spring,
    "is_boot": lambda p: p.spring_boot_version is not None,
    "has_tests": lambda p: p.source.test_files > 0,
    "always": lambda p: True,
}


# ---------------------------------------------------------------------------
# 모델
# ---------------------------------------------------------------------------
class CatalogEntry(BaseModel):
    """카탈로그 항목 하나를 담는 데이터 클래스.
    레시피 id, 출처, jar, 단계, 설명, 포함하는 레시피(covers), 게이트, 조언자가 쓸 수 있는지, 속한 설정 세트(sets)다."""
    id: str
    origin: str = "openrewrite"                # openrewrite만 받는다. 다른 값은 `check`가 문제로 보고한다
    artifact: Optional[str] = None
    provided_by: Optional[str] = None          # `artifact`를 전이로 가져오는 설정 아티팩트
    phase: Literal["jdk21", "spring", "restructure"] = "spring"
    description: str = ""
    docs: Optional[str] = None
    covers: list[str] = Field(default_factory=list)
    gate: Optional[str] = None
    advisor: bool = False
    sets: list[str] = Field(default_factory=list)
    verified: Optional[str] = None
    notes: Optional[str] = None
    # 이 id를 정의하는 선언형 레시피 파일(저장소 기준 경로). 실행용 rewrite.yml에 그대로 넣는다
    file: Optional[str] = None
    # 레시피 파일 안의 버전 자리표시자. 실행 전에 sbmig가 정한 버전으로 바꾼다
    # 항목마다 placeholder, groupId, artifactId, source(target-boot | repository-release)를 쓴다
    versions: list[dict[str, str]] = Field(default_factory=list)


# 설정 레시피 세트 이름(``openrewrite.recipes.*``, extra 제외). catalog.yml의 ``sets:``와 대조한다
_RECIPE_SET_NAMES = ("jdk21", "jakarta", "servlet_jakarta_10", "spring_boot_4", "spring_framework_7", "spring_security_7",
                     "spring_batch_6", "hibernate_7", "hystrix_resilience4j", "hystrix_aspectj", "sleuth_micrometer",
                     "springfox_legacy", "springfox_springdoc", "springfox_ui", "starter_logging_exclusion",
                     "junit5")


def config_recipe_sets(cfg: Config) -> dict[str, list[str]]:
    """설정에 있는 레시피 세트 이름별 id 목록을 반환한다. ``extra.<case>`` 세트도 그 이름으로 담는다."""
    rs = cfg.openrewrite.recipes
    out = {name: list(getattr(rs, name)) for name in _RECIPE_SET_NAMES}
    for case, ids in (rs.extra or {}).items():
        out[f"extra.{case}"] = list(ids)
    return out


class RecipeCatalog:
    """카탈로그를 파일 순서대로 메모리에 담는 클래스. 경로와 수정 시각이 같으면 캐시를 쓴다."""

    def __init__(self, entries: list[CatalogEntry], path: Optional[Path] = None, version: int = 1):
        self.entries = list(entries)
        self.path = path
        self.version = version
        self._by_id = {e.id: e for e in self.entries}

    # ---- 읽기 -------------------------------------------------------
    _cache: dict[tuple[str, float], "RecipeCatalog"] = {}

    @classmethod
    def from_dict(cls, data: dict, path: Optional[Path] = None) -> "RecipeCatalog":
        """dict로 카탈로그를 만든다. id가 중복되면 ValueError를 던진다. 어느 쪽을 믿을지 알 수 없기 때문이다."""
        entries = [CatalogEntry.model_validate(r) for r in (data.get("recipes") or [])]
        seen: set[str] = set()
        for e in entries:
            if e.id in seen:
                raise ValueError(f"duplicate recipe id {e.id} in catalog {path}")
            seen.add(e.id)
        return cls(entries, path=path, version=int(data.get("version", 1)))

    @classmethod
    def load(cls, path: str | Path) -> "RecipeCatalog":
        """카탈로그 파일을 읽는다. (경로, 수정 시각)으로 캐시하고, 파일이 바뀌면 다시 읽는다."""
        p = Path(path).resolve()
        key = (str(p), p.stat().st_mtime)
        hit = cls._cache.get(key)
        if hit is not None:
            return hit
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        cat = cls.from_dict(data, path=p)
        cls._cache = {k: v for k, v in cls._cache.items() if k[0] != str(p)}
        cls._cache[key] = cat
        return cat

    # ---- 조회 -------------------------------------------------------
    def get(self, recipe_id: str) -> Optional[CatalogEntry]:
        """id로 항목 하나를 반환한다. 없으면 None을 반환한다."""
        return self._by_id.get(recipe_id)

    def ids(self) -> list[str]:
        """id 목록을 파일 순서대로 반환한다."""
        return [e.id for e in self.entries]

    def __contains__(self, recipe_id: object) -> bool:
        return recipe_id in self._by_id

    def __len__(self) -> int:
        return len(self.entries)

    def advisor_catalog(self) -> dict[str, str]:
        """LLM 계획 조언자가 더할 수 있는 레시피(id와 설명)를 반환한다."""
        return {e.id: e.description for e in self.entries if e.advisor}

    def coverage(self) -> dict[str, list[str]]:
        """묶음 레시피마다 이미 포함하는 레시피 목록을 반환한다. 조언자가 겹치는 레시피를 권하지 않게 하는 데 쓴다."""
        return {e.id: list(e.covers) for e in self.entries if e.covers}

    def gates(self) -> dict[str, Callable[[ProjectProfile], bool]]:
        """레시피 id별 게이트 함수를 반환한다. 모르는 게이트 이름은 경고를 남기고 항상 허용한다."""
        out: dict[str, Callable[[ProjectProfile], bool]] = {}
        for e in self.entries:
            if e.gate is None:
                continue
            fn = GATES.get(e.gate)
            if fn is None:
                log.warning("catalog: unknown gate %r for %s (treated as always allowed)", e.gate, e.id)
                continue
            out[e.id] = fn
        return out

    def artifact_for(self, recipe_id: str) -> Optional[str]:
        """레시피의 jar를 반환한다.
        카탈로그를 먼저 보고 없으면 id 접두어로 추정한다. core 레시피나 모르는 레시피는 None을 반환한다."""
        e = self._by_id.get(recipe_id)
        if e is not None:
            return e.artifact
        return prefix_artifact(recipe_id)

    def covered_by(self, planned_ids: set[str] | list[str]) -> dict[str, str]:
        """계획된 묶음 레시피가 이미 포함하는 레시피를 찾아 {레시피 id: 포함하는 묶음 레시피}로 반환한다.
        여기에 있는 레시피는 따로 계획에 넣을 필요가 없다."""
        planned = set(planned_ids)
        out: dict[str, str] = {}
        for comp, inner in self.coverage().items():
            if comp in planned:
                for rid in inner:
                    out.setdefault(rid, comp)
        return out

    # ---- 검사 ----------------------------------------------------
    def check(self, cfg: Config) -> list[str]:
        """카탈로그, 설정 레시피 세트, 레시피 아티팩트가 서로 어긋나는 곳을 찾는다.
        ``sbmig recipes check``의 오프라인 검사다.
        문제가 없으면 빈 리스트를 반환한다. 실제 jar 확인은 ``--jars``(jarcheck.py)가 한다."""
        problems: list[str] = []
        sets = config_recipe_sets(cfg)
        artifacts = set(cfg.openrewrite.recipe_artifacts)

        for name, ids in sets.items():
            for rid in ids:
                if rid not in self:
                    problems.append(f"config set openrewrite.recipes.{name}: {rid} is not in the catalog")
                elif name not in self._by_id[rid].sets:
                    problems.append(f"catalog {rid}: sets lacks {name!r} (referenced by openrewrite.recipes.{name})")

        for e in self.entries:
            for s in e.sets:
                if s not in sets or e.id not in sets[s]:
                    problems.append(f"catalog {e.id}: lists set {s!r} but openrewrite.recipes.{s} does not contain it")
            if e.gate is not None and e.gate not in GATES:
                problems.append(f"catalog {e.id}: unknown gate {e.gate!r} (known: {', '.join(GATES)})")
            for c in e.covers:
                if c not in self:
                    problems.append(f"catalog {e.id}: covers unknown recipe {c}")
            if e.origin != "openrewrite":
                problems.append(f"catalog {e.id}: origin {e.origin!r} is not supported — sbmig runs OpenRewrite "
                                "recipes only (no project / KB recipes)")
            elif e.artifact and not e.artifact.startswith(CORE_GROUP):
                if e.artifact not in artifacts and (e.provided_by or "") not in artifacts:
                    problems.append(f"catalog {e.id}: artifact {e.artifact} is not in openrewrite.recipe_artifacts")
            if e.file:
                problems += self._check_file(e, cfg)
        return problems

    def _check_file(self, e: CatalogEntry, cfg: Config) -> list[str]:
        """항목의 ``file``이 그 id를 정의하는지 확인한다. 그 안에서 쓰는 레시피가 모두 카탈로그에 있는지도 본다.
        찾은 문제를 문장 목록으로 반환한다."""
        path = recipe_file_path(e, cfg)
        if path is None or not path.is_file():
            return [f"catalog {e.id}: file {e.file} not found"]
        try:
            docs = [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if isinstance(d, dict)]
        except (OSError, yaml.YAMLError) as exc:
            return [f"catalog {e.id}: file {e.file} is not readable YAML ({exc})"]
        doc = next((d for d in docs if d.get("name") == e.id), None)
        if doc is None:
            return [f"catalog {e.id}: file {e.file} does not define it"]
        out: list[str] = []
        out += _check_version_placeholders(e, path.read_text(encoding="utf-8"))
        defined = {str(d.get("name")) for d in docs if d.get("name")}
        for item in doc.get("recipeList") or []:
            rid = item if isinstance(item, str) else (str(next(iter(item))) if isinstance(item, dict) and item else "")
            if rid and rid not in defined and rid not in self:
                out.append(f"catalog {e.id}: building block {rid} (in {e.file}) is not in the catalog")
        return out

    # ---- 목록 -------------------------------------------------------
    def rows(self) -> list[dict[str, Any]]:
        """``sbmig recipes list``에 출력할 dict 목록을 만든다."""
        return [e.model_dump() for e in self.entries]


# 레시피 파일에 쓰는 버전 자리표시자 모양과 버전 출처
PLACEHOLDER_RE = re.compile(r"@sbmig\.version:([a-z0-9][a-z0-9-]*)@")
VERSION_SOURCES = ("target-boot", "repository-release")


def _check_version_placeholders(e: CatalogEntry, text: str) -> list[str]:
    """레시피 파일의 버전 플레이스홀더와 카탈로그 항목의 ``versions`` 선언이 서로 맞는지 확인한다.
    선언이 빠지면 실제 버전을 채울 수 없고, 쓰지 않는 선언이 남으면 저장소를 쓸데없이 조회한다.
    문제를 한 문장씩 반환한다. 빈 목록이면 맞는다.

    Every placeholder the file uses is declared once with a known source and coordinates; a declared one the file
    does not use is reported too (a stale declaration would make the planner ask the repository for nothing)."""
    out: list[str] = []
    used = set(PLACEHOLDER_RE.findall(text))
    declared: dict[str, dict[str, str]] = {}
    for v in e.versions:
        name = str(v.get("placeholder") or "")
        if not PLACEHOLDER_RE.fullmatch(f"@sbmig.version:{name}@"):
            out.append(f"catalog {e.id}: version placeholder name {name!r} is not valid")
            continue
        if name in declared:
            out.append(f"catalog {e.id}: version placeholder {name} declared twice")
        if v.get("source") not in VERSION_SOURCES:
            out.append(f"catalog {e.id}: version placeholder {name}: unknown source {v.get('source')!r}")
        if not v.get("groupId") or not v.get("artifactId"):
            out.append(f"catalog {e.id}: version placeholder {name}: groupId and artifactId are required")
        declared[name] = v
    for name in sorted(used - set(declared)):
        out.append(f"catalog {e.id}: file {e.file} uses version placeholder {name}, not declared in `versions`")
    for name in sorted(set(declared) - used):
        out.append(f"catalog {e.id}: version placeholder {name} is declared but {e.file} does not use it")
    return out


def recipe_file_path(entry: Optional[CatalogEntry], cfg: Optional[Config] = None) -> Optional[Path]:
    """항목의 ``file``을 절대 경로로 반환한다. ``file``이 없으면 None을 반환한다."""
    if entry is None or not entry.file:
        return None
    p = Path(entry.file)
    if p.is_absolute():
        return p
    return cfg.resolve_path(p) if cfg is not None else PACKAGE_ROOT / p


def prefix_artifact(recipe_id: str) -> Optional[str]:
    """카탈로그에 없는 id의 jar를 가장 긴 접두어로 추정한다. 찾지 못하면 None을 반환한다."""
    best, best_len = None, -1
    for prefix, art in PREFIX_ARTIFACTS.items():
        if recipe_id.startswith(prefix) and len(prefix) > best_len:
            best, best_len = art, len(prefix)
    return best


# ---------------------------------------------------------------------------
# 파일이 없거나 읽지 못할 때만 쓰는 내장 카탈로그. 정식 목록은 catalog.yml이니 여기에 id를 늘리지 않는다
# ---------------------------------------------------------------------------
_MIGRATE = "org.openrewrite.recipe:rewrite-migrate-java"
_SPRING = "org.openrewrite.recipe:rewrite-spring"
_TESTING = "org.openrewrite.recipe:rewrite-testing-frameworks"
_SEC7_DESCRIPTION = ("Spring Security 6.x → 7.0 (version bump, SecurityConfigurer init/configure lose `throws Exception`, "
                     "AuthorizationManager.check → authorize); planned after the 6.0 … 6.5 steps")
# Framework 7 레시피와 Boot 묶음 레시피가 이미 실행하는 레시피. rewrite-spring 6.37.0 등에서 확인했다
_FW7_COVERS = ["org.openrewrite.java.migrate.jakarta.JavaxMigrationToJakarta",
               "org.openrewrite.java.migrate.jakarta.RemovalsServletJakarta10",
               "org.openrewrite.apache.httpclient5.UpgradeApacheHttpClient_5",
               "org.openrewrite.java.jackson.CodehausToFasterXML"]
_BOOT4_ROUND10_COVERS = [*(f"org.openrewrite.java.spring.security6.UpgradeSpringSecurity_6_{v}" for v in range(6)),
                         "org.openrewrite.java.spring.batch.SpringBatch5To6Migration",
                         "org.openrewrite.hibernate.MigrateToHibernate71",
                         "org.openrewrite.java.spring.boot3.MigrateThymeleafDependencies",
                         "org.openrewrite.java.migrate.jakarta.RemovalsServletJakarta10",
                         "org.openrewrite.apache.httpclient5.UpgradeApacheHttpClient_5",
                         "org.openrewrite.java.jackson.CodehausToFasterXML"]

_BUILTIN: list[dict[str, Any]] = [
    {"id": "org.openrewrite.java.migrate.UpgradeToJava21", "artifact": _MIGRATE, "phase": "jdk21",
     "covers": ["org.openrewrite.java.migrate.javax.AddJaxbDependenciesWithRuntime"]},
    {"id": "org.openrewrite.java.migrate.jakarta.JavaxMigrationToJakarta", "artifact": _MIGRATE, "advisor": True,
     "gate": "has_javax_ee",
     "description": "javax.* EE packages → jakarta.* (servlet, persistence, validation, annotation, inject …)"},
    {"id": "org.openrewrite.java.migrate.javax.AddJaxbDependenciesWithRuntime", "artifact": _MIGRATE,
     "phase": "jdk21", "advisor": True, "gate": "has_xml_bind_any",
     "description": "add JAXB API + runtime when javax.xml.bind is used (removed from the JDK)"},
    {"id": "org.openrewrite.java.migrate.jakarta.JavaxXmlBindMigrationToJakartaXmlBind", "artifact": _MIGRATE,
     "advisor": True, "gate": "has_javax_xml_bind", "description": "javax.xml.bind → jakarta.xml.bind"},
    {"id": "org.openrewrite.java.spring.boot4.UpgradeSpringBoot_4_0", "artifact": _SPRING, "advisor": True,
     "gate": "is_boot", "description": "Spring Boot 2.x/3.x → 4.0 umbrella (Boot projects only)",
     "covers": ["org.openrewrite.java.migrate.jakarta.JavaxMigrationToJakarta",
                "org.openrewrite.java.spring.framework.UpgradeSpringFramework_7_0",
                "org.openrewrite.java.spring.security7.UpgradeSpringSecurity_7_0",
                "org.openrewrite.java.spring.boot4.ReplaceMockBeanAndSpyBean",
                "org.openrewrite.java.spring.boot4.SpringBootProperties_4_0",
                "org.openrewrite.java.springdoc.SpringFoxToSpringDoc",
                "org.openrewrite.java.springdoc.UpgradeSpringDoc_3_0",
                "org.openrewrite.java.spring.cloud2022.MigrateCloudSleuthToMicrometerTracing",
                "org.openrewrite.java.spring.cloud2025.UpgradeSpringCloud_2025_1", *_BOOT4_ROUND10_COVERS]},
    {"id": "org.openrewrite.java.spring.boot4.SpringBootProperties_4_1", "artifact": _SPRING, "advisor": True,
     "gate": "is_boot", "description": "Spring Boot 4.1 property renames"},
    {"id": "org.openrewrite.java.spring.boot4.ReplaceMockBeanAndSpyBean", "artifact": _SPRING, "advisor": True,
     "gate": "has_tests", "description": "@MockBean/@SpyBean → @MockitoBean/@MockitoSpyBean"},
    {"id": "org.openrewrite.java.spring.framework.UpgradeSpringFramework_7_0", "artifact": _SPRING,
     "advisor": True, "gate": "is_spring",
     "description": "Spring Framework 5.x/6.x → 7.0 (non-Boot Spring projects)", "covers": list(_FW7_COVERS)},
    {"id": "org.openrewrite.java.spring.security7.UpgradeSpringSecurity_7_0", "artifact": _SPRING,
     "advisor": True, "gate": "has_spring_security", "description": _SEC7_DESCRIPTION},
    {"id": "org.openrewrite.java.springdoc.SpringFoxToSpringDoc", "artifact": _SPRING},
    {"id": "org.openrewrite.java.springdoc.UpgradeSpringDoc_3_0", "artifact": _SPRING},
    {"id": "org.openrewrite.java.spring.cloud2022.MigrateCloudSleuthToMicrometerTracing", "artifact": _SPRING},
    {"id": "org.openrewrite.java.spring.cloud2025.UpgradeSpringCloud_2025_1", "artifact": _SPRING},
    {"id": "org.openrewrite.java.testing.junit5.JUnit4to5Migration", "artifact": _TESTING, "advisor": True,
     "gate": "has_junit4", "description": "JUnit 4 → JUnit 5"},
]


def builtin_catalog() -> RecipeCatalog:
    """내장 최소 카탈로그를 반환한다."""
    return RecipeCatalog.from_dict({"version": 1, "recipes": _BUILTIN})


def default_catalog(cfg: Optional[Config] = None) -> RecipeCatalog:
    """설정의 카탈로그 파일(없으면 저장소의 catalog.yml)을 읽는다.
    파일이 없거나 깨졌으면 경고를 남기고 내장 카탈로그를 반환한다.
    예외를 던지지 않는다. 카탈로그 문제로 계획 단계가 멈추면 안 된다.

    The file is `cfg.recipe_catalog_file`."""
    path = cfg.recipe_catalog_file if cfg is not None else DEFAULT_CATALOG_PATH
    try:
        return RecipeCatalog.load(path)
    except FileNotFoundError:
        log.warning("recipe catalog %s not found; using the built-in minimal catalog", path)
    except Exception as e:
        log.warning("recipe catalog %s unreadable (%s: %s); using the built-in minimal catalog",
                    path, type(e).__name__, e)
    return builtin_catalog()
