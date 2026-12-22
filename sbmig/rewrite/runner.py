"""``rewrite-maven-plugin``으로 OpenRewrite 레시피를 적용하는 모듈. 빌드는 하지 않는다.

``OpenRewriteRunner`` implements ``RewriteRunnerLike``; the orchestrator calls it in the plan's
``transform.rewrite`` step and the changes become the ``rewrite: …`` commit. Recipe ids are kept in
``knowledge/recipes/catalog.yml``; the ids passed in are used as they are. Retries of the first (forked) run:
once with ``oom_retry_jvm_args`` when the heap runs out, up to ``download_retry`` times after a wait when a
download fails, once with ``-U`` for a cached resolution failure. Then the ladder (contract "v2.1z-cr") when the
forked lifecycle failed in a plugin execution: compile errors tolerated, a failing plugin skipped
(``knowledge/rewrite/skip_properties.yml`` + ``openrewrite.skip_properties``), then ``runNoFork`` with the
reactor's modules in a run-private local repository (``-Dmaven.repo.local.tail``, Maven 3.9+). A failed
conversion returns a RewriteResult and raises nothing, so the run goes on to the build.
"""
from __future__ import annotations

import logging
import re
import shutil
import time
from collections.abc import Iterable, Sequence
from pathlib import Path

from sbmig.build.log_parser import parse_maven_log
from sbmig.build.mvn import base_command, mvn_env, run_logged, with_project_mvn
from sbmig.build.pomless import memo_for, run_logged_with_stubs
from sbmig.build.runner import negative_cache_hits
from sbmig.core.config import PACKAGE_ROOT, Config
from sbmig.core.interfaces import KnowledgeBaseLike
from sbmig.rewrite import recipe_versions as recipe_versions_mod
from sbmig.core.models import RecipeRef, RewriteResult
from sbmig.core.workspace import GitError, Workspace

from .compose import COMPOSITE_RECIPE_ID, compose_rewrite_yaml, recipe_documents, recipe_list_ids
from .ladder import (SKIP_TABLE_REL, TOLERATE_COMPILE, SkipRow, lifecycle_failure, load_skip_table, maven_version,
                     merge_skip_rows, missing_from, place_stubs, plan_stubs, skip_defines, supports_repo_tail,
                     unresolved_artifacts)
from .settings_translate import PreparedSettings, define_names, openrewrite_settings
from .versions import RecipeArtifactError, resolve_recipe_artifact_versions

log = logging.getLogger("sbmig.rewrite")

PLUGIN_GA = "org.openrewrite.maven:rewrite-maven-plugin"
MIGRATE_JAVA = "org.openrewrite.recipe:rewrite-migrate-java"
SPRING = "org.openrewrite.recipe:rewrite-spring"

# 레시피 id 접두어별로 그 레시피가 들어 있는 아티팩트. 가장 긴 접두어가 우선이다
# org.openrewrite.java.*, org.openrewrite.maven.* 같은 핵심 레시피는 플러그인에 들어 있다. 아티팩트가 필요 없다
RECIPE_PREFIX_ARTIFACTS: dict[str, str | None] = {
    "org.openrewrite.java.migrate.": MIGRATE_JAVA,
    "org.openrewrite.java.spring.": SPRING,
    "org.openrewrite.java.springdoc.": SPRING,
    "org.openrewrite.java.testing.": "org.openrewrite.recipe:rewrite-testing-frameworks",
    "org.openrewrite.staticanalysis.": "org.openrewrite.recipe:rewrite-static-analysis",
    "org.openrewrite.java.dependencies.": "org.openrewrite.recipe:rewrite-java-dependencies",
    "org.openrewrite.java.logging.": "org.openrewrite.recipe:rewrite-logging-frameworks",
    "org.openrewrite.java.jackson.": "org.openrewrite.recipe:rewrite-jackson",
    "com.fasterxml.jackson.": "org.openrewrite.recipe:rewrite-jackson",
    "org.openrewrite.hibernate.": "org.openrewrite.recipe:rewrite-hibernate",
    "org.openrewrite.java.apache.": "org.openrewrite.recipe:rewrite-apache",
    "org.openrewrite.apache.": "org.openrewrite.recipe:rewrite-apache",
    "org.openrewrite.java.micronaut.": "org.openrewrite.recipe:rewrite-micronaut",
    "org.openrewrite.quarkus.": "org.openrewrite.recipe:rewrite-quarkus",
    "org.openrewrite.java.joda.": "org.openrewrite.recipe:rewrite-joda",
    "org.openrewrite.okhttp.": "org.openrewrite.recipe:rewrite-okhttp",
    "org.openrewrite.java.jspecify.": MIGRATE_JAVA,
}

_CHANGED_RE = re.compile(r"^\[WARNING\] (?:Changes have been made to|Generated new file|Deleted file) (?P<p>\S+?)"
                         r"(?: by:|:)?\s*$")
_MOVED_RE = re.compile(r"^\[WARNING\] File has been moved from (?P<a>\S+) to (?P<b>\S+) by:")
_DRY_RE = re.compile(r"^\[WARNING\] These recipes would (?:make changes to|generate new file|delete file) "
                     r"(?P<p>\S+?):?\s*$")
_DRY_MOVED_RE = re.compile(r"^\[WARNING\] These recipes would move file from (?P<a>\S+) to (?P<b>\S+?):?\s*$")
_NOT_FOUND_RE = re.compile(r"(Recipe\(s\) not found: .*|Could not find recipe.*|"
                           r"Recipes not found:.*|Did you mean: .*)")
_VALIDATION_RE = re.compile(r"Recipe validation error in (?P<recipe>\S+) for property (?P<prop>.+?)"
                            r"(?: \(in file:[^)]*\))?: (?P<msg>.*)$")
# 플러그인이 파싱하지 못한 파일을 찾는다. 그 파일에는 레시피가 적용되지 않았으니 보고서에 남긴다
# 파일마다 경로가 있는 줄이 나오거나, 경로 없이 "some source files"라고만 요약한 줄이 나온다
_PARSE_PROBLEM_RE = re.compile(r"There were problems parsing (?P<rest>.*)$")
PARSE_PROBLEMS_UNKNOWN = "(unknown files — see the rewrite log)"
_DOES_NOT_EXIST_RE = re.compile(r"recipe '(?P<id>[^']+)' does not exist")
# 플러그인이 pom을 받지 못했을 때의 출력이다. 예외 줄과 pom 안 주석 두 형태로 나온다
_POM_FAIL_RE = re.compile(r"Unable to download POM: (?P<gav>\S+?)\.? Tried repositories:[ \t]*$")
_TRIED_RE = re.compile(r"^(?:\[ERROR\] ?)?(?P<url>[A-Za-z][A-Za-z0-9+.-]*://\S+?): (?P<answer>.+?)(?:\)~~>-->.*)?\s*$")
_ACCESS_RE = re.compile(r"Failed to access maven repository (?P<url>\S+) due to: (?P<reason>.*?)\s*$")
# OpenRewrite가 성공한 실행에도 남기는 경고다. 재시도 판단에서 뺀다
_OR_WARNINGS_RE = re.compile(r"^\[WARNING\] Failed to download .*(?:\n  - .*)*|^\[WARNING\] Failed to access maven "
                             r"repository .*$", re.MULTILINE)
# 오류 문장 뒤에 붙인 pom 부분의 시작이다. 재시도 판단에서 이 부분을 뺀다
_POM_PART_RE = re.compile(r"(?:not reachable: |Unable to download POM: )")
# 저장소에 연결하지 못한 이유 중 기다리면 풀릴 수 있는 것. 호스트 이름만 남은 이유는 DNS 실패다
_ACCESS_PROBLEM_RE = re.compile(r"timed out|timeout|reset|UnknownHost|unknown host|nodename nor servname|"
                                r"Name or service not known|name resolution|^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$",
                                re.IGNORECASE)
_HTTP_4XX_RE = re.compile(r"HTTP 4\d\d")
# 플러그인이 pom을 받지 못했을 때 남기는 문장. pom 부분이 같은 내용을 더 자세히 말하므로 뺀다
_PARSE_FAIL_RE = re.compile(r"plugin_execution: (?:Failed to parse or resolve the Maven POM file or one of its "
                            r"dependencies; We can not reliably continue without this information\.\s*)+(?:; |$)")
# 연결 실패 이유를 짧은 말로 줄인다
_SHORT_REASONS = ((re.compile(r"refused", re.I), "refused"), (re.compile(r"timed out|timeout", re.I), "timed out"),
                  (re.compile(r"reset", re.I), "reset"),
                  (re.compile(r"UnknownHost|unknown host|nodename|name resolution|not known|^[A-Za-z0-9-]+"
                              r"(?:\.[A-Za-z0-9-]+)+$", re.I), "unknown host"))
# 실행 폴더마다 마지막으로 기록한 settings 번역 결과. 같은 결과를 두 번 기록하지 않는다
_SETTINGS_RECORDS: dict[str, dict] = {}
MAX_POMS_NAMED = 3
# runNoFork 단계의 임시 로컬 저장소 폴더 이름(실행 폴더 아래). 실행이 끝나면 지운다
PRIVATE_REPO_DIR = "rewrite-repo"
# Maven 실행 파일마다 `mvn -v`로 읽은 버전 문구. 사다리의 4단계가 한 번만 묻는다
_MAVEN_VERSIONS: dict[str, str] = {}


def pom_download_problems(text: str) -> tuple[list[tuple[str, list[tuple[str, str]]]], list[tuple[str, str]]]:
    """플러그인 출력에서 받지 못한 pom과 연결하지 못한 저장소를 찾는다.
    (좌표, [(물어본 저장소 url, 응답)]) 목록과 (저장소 url, 이유) 목록을 반환한다. 없으면 빈 목록을 반환한다.

    Both forms of `Unable to download POM: G:A:V. Tried repositories:` (the `MavenDownloadingException` line and the
    `<!--~~(…)~~>-->` marker inside the printed pom) followed by one `<url>: <answer>` line per tried repository
    (`[ERROR] ` prefix optional); a coordinate seen twice is merged. `[WARNING] Failed to access maven repository
    <url> due to: <reason>` names a repository OpenRewrite could not reach (it is never in "Tried repositories").
    Urls are returned as printed: callers strip userinfo."""
    poms: dict[str, list[tuple[str, str]]] = {}
    unreachable: dict[str, str] = {}
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        m = _POM_FAIL_RE.search(line.rstrip())
        if m:
            tried = poms.setdefault(m.group("gav"), [])
            for nxt in lines[i + 1:]:
                t = _TRIED_RE.match(nxt)
                if not t:
                    break
                entry = (t.group("url"), t.group("answer").strip())
                if entry not in tried:
                    tried.append(entry)
                if ")~~>" in nxt:
                    break
            continue
        a = _ACCESS_RE.search(line)
        # 0.0.0.0은 차단 미러의 주소라 연결하지 못한 저장소가 아니다
        if a and a.group("url") not in unreachable and "://0.0.0.0" not in a.group("url"):
            unreachable[a.group("url")] = a.group("reason")
    return list(poms.items()), list(unreachable.items())


def _host_path(url: str) -> str:
    from sbmig.build.env_errors import strip_userinfo
    return re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", strip_userinfo(url))


def pom_failure_text(text: str) -> str:
    """받지 못한 pom을 오류 문장 뒤에 붙일 한 줄로 만든다. pom 실패가 없으면 빈 문자열을 반환한다.
    연결하지 못한 저장소, pom 좌표, 물어본 저장소 순서로 쓴다.

    Order (rule 5: the `sbmig.log` line is cut at 300 characters, so what an operator needs first comes first):
    `not reachable: <host and path> (<reason>), …` (the `Failed to access maven repository` warnings, if any, the
    reason shortened to refused / timed out / reset / unknown host when it is one of those),
    then `; Unable to download POM: <g:a:v>, …` (at most `MAX_POMS_NAMED`, then `and N more`), then `; tried
    <host and path>: <answer>, …` (every distinct tried repository once, its distinct answers joined by `/`).
    Userinfo is stripped from every url. Contract "v2.1z-ci" rule 5."""
    poms, unreachable = pom_download_problems(text)
    if not poms:
        return ""
    parts = []
    if unreachable:
        parts.append("not reachable: " + ", ".join(f"{_host_path(u)} ({_short_reason(r)})" for u, r in unreachable))
    coords = ", ".join(gav for gav, _ in poms[:MAX_POMS_NAMED])
    if len(poms) > MAX_POMS_NAMED:
        coords += f" and {len(poms) - MAX_POMS_NAMED} more"
    parts.append("Unable to download POM: " + coords)
    tried: dict[str, list[str]] = {}
    for _gav, entries in poms:
        for url, answer in entries:
            answers = tried.setdefault(_host_path(url), [])
            if answer[:60] not in answers:
                answers.append(answer[:60])
    parts.append("tried " + (", ".join(f"{h}: {'/'.join(a)}" for h, a in tried.items()) or "no repository"))
    return "; ".join(parts)


def _short_reason(reason: str) -> str:
    r = reason.strip()
    return next((word for rx, word in _SHORT_REASONS if rx.search(r)), r[:30])


def _split(value: str) -> list[str]:
    import shlex
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


def _is_windows_abs(p: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:/", p))


def _is_abs(p: str) -> bool:
    return p.startswith("/") or _is_windows_abs(p)


def recipe_artifact_for(recipe_id: str) -> str | None:
    """레시피 id를 담은 레시피 아티팩트(g:a)를 가장 긴 접두어 기준으로 반환한다.
    플러그인 내장 레시피면 None을 반환한다."""
    best: str | None = None
    best_len = -1
    for prefix, art in RECIPE_PREFIX_ARTIFACTS.items():
        if recipe_id.startswith(prefix) and len(prefix) > best_len:
            best, best_len = art, len(prefix)
    return best


def catalog_recipe_files(recipes: Sequence[RecipeRef], cfg: Config) -> list[Path]:
    """카탈로그에서 ``file``이 지정된 레시피의 파일 경로를 반환한다. 요청 순서대로, 중복 없이 반환한다."""
    from sbmig.plan.catalog import default_catalog, recipe_file_path

    cat = default_catalog(cfg)
    out: list[Path] = []
    for r in recipes:
        path = recipe_file_path(cat.get(r.id), cfg)
        if path is not None and path not in out:
            out.append(path)
    return out


class OpenRewriteRunner:
    """OpenRewrite 플러그인을 실행하고 결과를 RewriteResult로 반환하는 클래스.
    실행이 실패해도 예외를 던지지 않는다. 추가 레시피 파일이 없거나 YAML이 깨졌을 때만 던진다.
    ``kb``는 받기만 하고 쓰지 않는다. 오케스트레이터의 생성자 호출과 맞추려는 것이다.

    The only raises come from `compose` (FileNotFoundError / ValueError for an extra recipe file)."""

    def __init__(self, ws: Workspace, cfg: Config, kb: KnowledgeBaseLike | None = None, *,
                 timeout_s: float | None = None):
        self.ws = ws
        self.cfg = cfg
        self.kb = kb
        self.timeout_s = timeout_s if timeout_s is not None else float(cfg.openrewrite.timeout_minutes) * 60.0
        # 합성한 rewrite-N.yml과 레시피 버전 캐시는 rewrite 로그와 같은 폴더에 둔다
        self.work_dir = getattr(ws, "logs_dir", None) or ws.run_dir / "logs"
        self._sleep = time.sleep                 # 다운로드 재시도 대기. 테스트가 기록용 함수로 바꾼다

    # ------------------------------------------------------------------ 레시피 합성
    def _resolvable(self, recipes: Sequence[RecipeRef]) -> tuple[list[RecipeRef], list[str]]:
        """버전 플레이스홀더를 모두 정할 수 있는 레시피만 남긴다. 뺀 레시피는 (id: 이유) 문장 목록으로 반환한다.

        The planner resolves the versions once per plan and the run receives them (`recipe_versions`); this is the
        net for a call without them (an older plan, a company `extra` set, a direct `sbmig rewrite`): a recipe
        whose placeholder has no value never reaches the plugin (its exact-version option would be the token text).
        The runner never asks the repository itself."""
        keep: list[RecipeRef] = []
        left: list[str] = []
        have = getattr(self, "_recipe_versions", None) or recipe_versions_mod.Resolution()
        for r in recipes:
            missing = [d for _rid, d in recipe_versions_mod.declared([r.id], self.cfg)
                       if d["placeholder"] not in have.values]
            if missing:
                why = "; ".join(f"{d['groupId']}:{d['artifactId']} (placeholder {d['placeholder']}) has no version "
                                "in the plan" for d in missing)
                left.append(f"{r.id}: {why}")
                log.warning("rewrite: %s left out of the run: %s", r.id, why)
            else:
                keep.append(r)
        return keep, left

    def _plan_versions(self, recipes: Sequence[RecipeRef]) -> recipe_versions_mod.Resolution:
        """이번에 실행할 레시피가 쓰는 플레이스홀더의 버전만 골라 반환한다. rewrite.yml을 만들 때 이 버전을 넣는다.
        버전은 계획 단계가 정해 둔 것이다. 여기서 저장소를 새로 조회하지 않는다."""
        have = getattr(self, "_recipe_versions", None) or recipe_versions_mod.Resolution()
        names = {d["placeholder"] for _rid, d in recipe_versions_mod.declared([r.id for r in recipes], self.cfg)}
        return recipe_versions_mod.Resolution(values={k: v for k, v in have.values.items() if k in names})

    def compose(self, recipes: Sequence[RecipeRef], extra_recipe_files: Iterable[Path] = ()) -> tuple[Path, str]:
        """이번 실행의 rewrite.yml을 새 번호로 ``logs/rewrite-<n>.yml``에 저장하고 (경로, 텍스트)를 반환한다.
        앞 실행의 파일을 덮어쓰지 않는다. 그래서 재시도마다 무엇을 실행했는지 남는다.
        카탈로그 항목에 ``file``이 있는 레시피는 그 파일도 함께 넣는다."""
        files = list(extra_recipe_files) + catalog_recipe_files(recipes, self.cfg)
        text = compose_rewrite_yaml(recipes, extra_files=files, target=self.cfg.target)
        # 레시피 파일의 버전 플레이스홀더를 계획이 정한 버전으로 바꾼다. 실행기는 저장소를 조회하지 않는다
        resolution = self._plan_versions(recipes)
        text = recipe_versions_mod.substitute(text, resolution)
        self.last_versions = [v.describe() for v in resolution.resolved]
        self.work_dir.mkdir(parents=True, exist_ok=True)
        n = len(list(self.work_dir.glob("rewrite-*.yml"))) + 1
        path = self.work_dir / f"rewrite-{n}.yml"
        while path.exists():
            n += 1
            path = self.work_dir / f"rewrite-{n}.yml"
        path.write_text(text, encoding="utf-8")
        return path, text

    def required_artifacts(self, recipes: Sequence[RecipeRef], composed_text: str) -> list[str]:
        """필요한 레시피 아티팩트 g:a 목록을 구한다.
        ``RecipeRef.artifact``에 지정된 것과 레시피 id에서 추론한 것을 담는다.
        합성 파일에 선언된 레시피면 rewrite-migrate-java, rewrite-spring, 그 recipeList가 가리키는 아티팩트도 담는다."""
        docs = recipe_documents(composed_text)
        needed: list[str] = []

        def add(a: str | None) -> None:
            if a and a not in needed:
                needed.append(a)

        def walk(rid: str, seen: set[str]) -> None:
            if rid in seen:
                return
            seen.add(rid)
            if rid in docs:
                for child in recipe_list_ids(docs[rid]):
                    walk(child, seen)
            else:
                add(recipe_artifact_for(rid))

        for r in recipes:
            add(r.artifact)
            if r.id in docs:
                add(MIGRATE_JAVA)
                add(SPRING)
                walk(r.id, set())
            elif not r.artifact:
                add(recipe_artifact_for(r.id))
        return needed

    # ------------------------------------------------------------------ 명령
    def env(self, jvm_args: Sequence[str] | None = None) -> dict[str, str]:
        """mvn 환경 변수를 만들고 MAVEN_OPTS에 ``jvm_args``를 더한다.
        기본값은 ``openrewrite.jvm_args``(``-Xmx4g``)다. OOM 재시도는 ``oom_retry_jvm_args``를 쓴다."""
        env = mvn_env(self.cfg)
        args = list(self.cfg.openrewrite.jvm_args if jvm_args is None else jvm_args)
        opts = " ".join(x for x in [env.get("MAVEN_OPTS", "").strip(), *args] if x)
        if opts:
            env["MAVEN_OPTS"] = opts
        return env

    def command(self, config_path: Path, coordinates: Sequence[str], *, dry_run: bool = False,
                fork: bool | None = None, extra_args: Iterable[str] = ()) -> list[str]:
        """플러그인 명령을 만든다.
        ``fork=False``면 ``runNoFork``, ``fork=True``면 ``run``, None이면 설정 ``plugin_goal``을 쓴다.
        ``runNoFork``는 compile 생명주기를 fork하지 않는다. 그래서 컴파일되지 않는 프로젝트에서도 동작한다.
        활성 레시피는 합성 레시피 하나다. 잘못된 레시피가 있으면 BUILD FAILURE로 끝난다.
        JSP, HTML은 XML 파서 경고만 낸다. ``openrewrite.exclusions``로 뺀다."""
        if dry_run:
            goal = "dryRun" if fork is not False else "dryRunNoFork"
        elif fork is None:
            goal = self.cfg.openrewrite.plugin_goal
        else:
            goal = "run" if fork else "runNoFork"
        cmd = base_command(self.cfg) + list(extra_args) + [
            f"{PLUGIN_GA}:{self.cfg.openrewrite.plugin_version}:{goal}",
            f"-Drewrite.activeRecipes={COMPOSITE_RECIPE_ID}",
            f"-Drewrite.configLocation={Path(config_path).resolve()}",
        ]
        if coordinates:
            cmd.append(f"-Drewrite.recipeArtifactCoordinates={','.join(coordinates)}")
        cmd.append("-Drewrite.exportDatatables=false")
        cmd.append("-Drewrite.failOnInvalidActiveRecipes=true")    # 모르는 레시피나 잘못된 레시피는 BUILD FAILURE
        excl = [x for x in (getattr(self.cfg.openrewrite, "exclusions", None) or []) if x]
        if excl:
            cmd.append(f"-Drewrite.exclusions={','.join(excl)}")
        return cmd

    # ------------------------------------------------------------------ 결과 읽기
    @staticmethod
    def parse_changed_files(text: str, *, dry_run: bool = False) -> list[str]:
        """플러그인 로그에서 바뀐 파일 목록을 만든다.
        'Changes have been made to …', 'Generated new file', 'Deleted file', 'File has been moved' 줄을 읽는다.
        dryRun이면 'These recipes would …' 줄을 읽는다. 역슬래시는 슬래시로 바꾸고 중복은 없앤다."""
        out: list[str] = []
        for line in text.splitlines():
            line = line.rstrip()
            if dry_run:
                m = _DRY_RE.match(line)
                if m:
                    out.append(m.group("p"))
                    continue
                m = _DRY_MOVED_RE.match(line)
            else:
                m = _CHANGED_RE.match(line)
                if m:
                    out.append(m.group("p"))
                    continue
                m = _MOVED_RE.match(line)
            if m:
                out += [m.group("a"), m.group("b")]
        return list(dict.fromkeys(p.replace("\\", "/") for p in out))

    @staticmethod
    def parse_problems(text: str, *, root: Path | str | None = None) -> list[str]:
        """플러그인이 파싱하지 못했다고 보고한 파일('There were problems parsing <path>')을 반환한다.
        로그 순서대로, 중복 없이 반환한다. 역슬래시는 슬래시로, ``root`` 아래 절대 경로는 상대 경로로 바꾼다.
        요약 줄만 있으면 ``[PARSE_PROBLEMS_UNKNOWN]``을, 아무것도 없으면 빈 리스트를 반환한다."""
        base = (str(root).replace("\\", "/").rstrip("/") + "/") if root else None
        files: list[str] = []
        summary = False
        for line in text.splitlines():
            m = _PARSE_PROBLEM_RE.search(line.rstrip())
            if not m:
                continue
            rest = m.group("rest").strip()
            if not rest or rest.startswith("some source files"):
                summary = True
                continue
            p = rest.split()[0].rstrip(",;:").strip("'\"`").replace("\\", "/")
            if not p:
                continue
            if base:
                win = _is_windows_abs(p)
                if (p.lower().startswith(base.lower()) if win else p.startswith(base)):
                    p = p[len(base):]
            files.append(p)
        files = list(dict.fromkeys(files))
        if not files and summary:
            return [PARSE_PROBLEMS_UNKNOWN]
        return files

    @staticmethod
    def parse_recipe_attribution(text: str) -> dict[str, list[str]]:
        """레시피 id마다 그 레시피가 바꾼 파일을 모은다.
        'Changes have been made to <f> by:' 아래 들여쓴 레시피 줄을 읽는다.
        합성 레시피와 그 안의 기본 레시피를 모두 기록한다."""
        out: dict[str, list[str]] = {}
        current: str | None = None
        for raw in text.splitlines():
            line = raw.rstrip()
            m = _CHANGED_RE.match(line) or _DRY_RE.match(line)
            if m and line.endswith("by:") or (m and ":" in line and _DRY_RE.match(line)):
                current = m.group("p").replace("\\", "/")
                continue
            if current is None:
                continue
            body = line[len("[WARNING]"):] if line.startswith("[WARNING]") else line
            if body.startswith("    ") and body.strip():
                rid = body.strip().split(":")[0].split(" ")[0]
                if rid and not rid.startswith("{"):
                    out.setdefault(rid, [])
                    if current not in out[rid]:
                        out[rid].append(current)
            else:
                current = None
        return out

    @staticmethod
    def validation_problems(text: str) -> tuple[list[str], list[str]]:
        """플러그인의 레시피 검증 오류 줄을 읽는다. (모르는 레시피 id 목록, 그 밖의 검증 메시지)를 반환한다."""
        unknown: list[str] = []
        other: list[str] = []
        for line in text.splitlines():
            for m in _DOES_NOT_EXIST_RE.finditer(line):
                if m.group("id") not in unknown:
                    unknown.append(m.group("id"))
            m = _VALIDATION_RE.search(line)
            if m and not _DOES_NOT_EXIST_RE.search(line) and "uninitialized recipes" not in m.group("msg"):
                msg = f"{m.group('recipe')} {m.group('prop')}: {m.group('msg').strip()}"
                if msg not in other:
                    other.append(msg)
            m = _NOT_FOUND_RE.search(line)
            if m:
                msg = re.sub(r"\s*->\s*\[Help \d+\]\s*$", "", m.group(1)).strip()
                if msg not in other:
                    other.append(msg)
        return unknown, other

    def _error_text(self, text: str) -> str:
        """실패 이유를 한 줄로 만든다.
        레시피 검증 문제가 있으면 그것을 쓴다. 없으면 Maven 로그 파서가 찾은 오류를 앞에서 10개까지 쓴다.
        플러그인이 pom을 받지 못했으면 연결하지 못한 저장소, pom 좌표, 물어본 저장소를 맨 앞에 쓴다.

        With a pom failure: `pom_failure_text`, then ` | ` and the parser's other messages, without the
        plugin's own sentence (`plugin_execution: Failed to parse or resolve the Maven POM file …`, printed
        twice), because `failure.clean_reason` cuts the `transform.rewrite: …` line at 300 characters."""
        unknown, other = self.validation_problems(text)
        parts = []
        if unknown:
            parts.append("unknown recipe(s): " + ", ".join(unknown))
        if other:
            parts.append("recipe validation: " + "; ".join(other[:8]))
        if parts:
            return " | ".join(parts)
        from sbmig.build.log_parser import reactor_artifact_ids_from_poms
        errors = parse_maven_log(text, self.ws.root, known_modules=reactor_artifact_ids_from_poms(self.ws.root))
        msgs = list(dict.fromkeys(f"{e.kind.value}: {e.message}" for e in errors))
        head = "; ".join(msgs[:10]) if msgs else "rewrite run failed (see log)"
        poms = pom_failure_text(text)
        if not poms:
            return head
        # 한 줄 요약은 300자에서 잘린다. pom 부분을 앞에 두고, 같은 말을 하는 플러그인 문장은 뺀다
        head = _PARSE_FAIL_RE.sub("", head).strip().rstrip(";")
        return poms + (f" | {head}" if head else "")

    def _head(self) -> str | None:
        try:
            return self.ws.head()
        except (GitError, OSError):
            return None

    # ------------------------------------------------------------------ 실행
    def run(self, recipes: list[RecipeRef], *, extra_recipe_files: Iterable[Path] = (), module: str | None = None,
            dry_run: bool = False, label: str = "", fork: bool | None = None,
            extra_args: Iterable[str] = (), recipe_versions: dict | None = None) -> RewriteResult:
        """재시도를 포함해 변환을 한 번 실행한다.
        ``extra_args``(예: ``-pl order-service -am``)로 reactor 루트에서 대상 모듈 하나만 실행한다.
        그러면 형제 모듈을 로컬 저장소가 아니라 reactor에서 찾는다.
        HTTP 차단 미러에 막혔으면 재시도하지 않는다. 그 밖에는 아래 순서로 다시 실행한다.
        - OOM이면 큰 힙으로 한 번 다시 실행한다. 아니면 다운로드 실패일 때 기다렸다가 다시 실행한다
        - 캐시된 해결 실패면 -U를 붙여 한 번 다시 실행한다
        - 그래도 fork된 생명주기의 플러그인 실행에서 실패하면 사다리(``_ladder``)로 넘어간다
        결과의 ``rung``, ``tolerated``, ``tried``가 어느 방식으로 얻은 결과인지 말한다."""
        self._extra_args = list(extra_args)      # 이 호출 안의 모든 _run_once가 쓴다(OOM, runNoFork 재시도 포함)
        # 계획이 정한 레시피 버전(PlanStep.params["recipe_versions"]). 실행기는 버전을 직접 정하지 않는다
        self._recipe_versions = recipe_versions_mod.from_params(recipe_versions)
        # 중간에 죽은 실행이 남긴 임시 저장소를 지운다
        leftover = Path(self.ws.run_dir) / PRIVATE_REPO_DIR
        if leftover.is_dir():
            shutil.rmtree(leftover, ignore_errors=True)
        res = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                             label=label, fork=fork)
        jvm_args: list[str] | None = None
        # Maven의 HTTP 차단 미러에 막혔다. 재시도로는 풀리지 않는다. 바로 반환하고, 오케스트레이터가 중단한다
        if not res.ok and self._http_blocked(res):
            log.warning("rewrite: Maven's HTTP repository blocker refused a repository — no retry (fix the Maven settings)")
            return res
        # 레시피 실행이 힙 부족으로 실패하면 oom_retry_jvm_args로 한 번 더 실행한다
        if not res.ok and self._is_oom(res):
            jvm_args = list(self.cfg.openrewrite.oom_retry_jvm_args)
            res = self._oom_retry(res, recipes, extra_recipe_files=extra_recipe_files, module=module,
                                  dry_run=dry_run, label=label, fork=fork, jvm_args=jvm_args)
        # 전송 실패(프록시 429 / 5xx, 연결 끊김, 타임아웃)면 기다렸다가 같은 실행을 다시 한다
        elif not res.ok and self.cfg.openrewrite.download_retry > 0 and self._download_failure(res):
            res = self._download_retry(res, recipes, extra_recipe_files=extra_recipe_files, module=module,
                                       dry_run=dry_run, label=label, fork=fork)
        # 모델 단계의 해결 실패는 오래된 `*.lastUpdated` 표식 때문일 수 있다. -U로 한 번만 다시 실행한다
        # 여기서 막히면 레시피가 실행되지 않는다
        if not res.ok and not self._download_failure(res) and self._may_force_update() and self._force_update_hits(res):
            res = self._force_update_retry(res, recipes, extra_recipe_files=extra_recipe_files, module=module,
                                           dry_run=dry_run, label=label, fork=fork, jvm_args=jvm_args)
        res.rung = "forked" if res.forked else "nofork"
        if res.ok or not res.forked or fork is False:
            return res
        kw = {"extra_recipe_files": extra_recipe_files, "module": module, "dry_run": dry_run, "label": label,
              "jvm_args": jvm_args}
        if not bool(getattr(self.cfg.openrewrite, "ladder", True)):
            # 사다리를 끈 설정: 예전처럼 fork된 compile 실패에만 runNoFork로 한 번 다시 실행한다
            if res.error and "compile" in res.error.lower():
                return self._nofork_rung(res, recipes, tried=[self._tried(res)], first=res, stubs=False,
                                         where=" in compile", **kw)
            return res
        return self._ladder(res, recipes, **kw)

    # ------------------------------------------------------------------ 실행 방식 사다리
    @staticmethod
    def _tried(res: RewriteResult) -> str:
        """실패한 실행 하나를 ``<실행 방식>: <짧은 이유>``로 요약한다.
        결과의 ``tried``에 쌓여, 어떤 방식을 시도했고 왜 실패했는지 알려 준다."""
        reason = (res.error or "failed").replace("\n", " ").strip()
        return f"{res.rung or 'forked'}: {reason[:120]}"

    def _skip_rows(self) -> list[SkipRow]:
        """레시피 실행을 막는 플러그인을 건너뛰게 할 Maven 속성의 표를 반환한다.
        기본 표에 설정 ``openrewrite.skip_properties``를 합친 것이다. 같은 플러그인이면 설정이 이긴다."""
        path = Path(getattr(self.cfg, "repo_root", "") or PACKAGE_ROOT) / SKIP_TABLE_REL
        if not path.is_file():
            path = PACKAGE_ROOT / SKIP_TABLE_REL
        return merge_skip_rows(load_skip_table(path), getattr(self.cfg.openrewrite, "skip_properties", None) or [])

    def _ladder(self, first: RewriteResult, recipes: list[RecipeRef], *, extra_recipe_files: Iterable[Path],
                module: str | None, dry_run: bool, label: str, jvm_args: Sequence[str] | None) -> RewriteResult:
        """fork한 실행이 실패한 뒤의 사다리. 실패한 곳에 따라 다음 실행 방식을 고른다.
        컴파일러에서 실패하면 컴파일 오류를 넘기고, 다른 플러그인에서 실패하면 그 플러그인을 건너뛰고 다시 실행한다.
        그래도 실패하면 runNoFork로 실행한다. 레시피 실행에만 속성을 붙이고 실제 빌드에는 붙이지 않는다.

        Rungs (contract "v2.1z-cr"): `forked` → `tolerant` (`-Dmaven.compiler.failOnError=false`, once) /
        `skipped` (the failing plugin's skip properties from the table + `openrewrite.skip_properties`, one plugin per
        retry, at most `openrewrite.skip_retries` plugins; the properties of earlier rungs are kept) → `nofork-stubs`
        (or `nofork`). A rung follows only a failure in the forked lifecycle (`Failed to execute goal <g>:<a>:<v>:<goal>
        (<id>)` of a plugin other than rewrite-maven-plugin): a model / resolution / recipe failure returns `first`
        unchanged. The same plugin failing again with its skip property, or the compiler again with the tolerance, ends
        the forked rungs. One INFO line per retry says why."""
        rows: list[SkipRow] | None = None
        cap = max(0, int(getattr(self.cfg.openrewrite, "skip_retries", 3) or 0))
        props: list[str] = []
        skipped: list[str] = []
        tried: list[str] = []
        cur = first
        base = label or ("dry" if dry_run else "run")
        while not cur.ok:
            goal = lifecycle_failure(self._failure_text(cur))
            if goal is None:
                if cur is first:
                    return first        # 생명주기 밖의 실패(부모 pom, 의존성 해결, 레시피)는 다른 방식으로 풀리지 않는다
                break
            if goal.is_compiler:
                if TOLERATE_COMPILE in props:
                    log.info("rewrite: %s run failed in the compiler again with compile errors tolerated (%s)",
                             cur.rung, goal.short())
                    break
                add, rung, why = [TOLERATE_COMPILE], "tolerant", "compile errors tolerated"
                where = "compile" if goal.goal == "compile" else "test-compile"
            else:
                if goal.key in skipped:
                    log.info("rewrite: %s still fails with its skip property → no more skipping", goal.short())
                    break
                if rows is None:
                    rows = self._skip_rows()
                add = [p for p in skip_defines(goal, rows) if p not in props]
                if not add:
                    log.info("rewrite: %s failed and has no skip property in the table", goal.short())
                    break
                if len(skipped) >= cap:
                    log.info("rewrite: %s failed; %d plugin(s) already skipped (openrewrite.skip_retries) → no more "
                             "skipping", goal.short(), len(skipped))
                    break
                skipped.append(goal.key)
                rung, why = "skipped", f"{goal.artifact_id} skipped ({', '.join(add)})"
                where = goal.short()
            log.info("rewrite: %s run failed in %s → retrying with %s", cur.rung, where, why)
            tried.append(self._tried(cur))
            props = props + add
            n = sum(1 for t in tried if t.startswith(rung + ":"))
            cur = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                                 label=f"{base}-{rung}" + (str(n + 1) if n else ""), fork=True, jvm_args=jvm_args,
                                 props=props, rung=rung)
        if cur.ok:
            cur.tried = tried
            return cur
        tried.append(self._tried(cur))
        return self._nofork_rung(cur, recipes, tried=tried, first=first, stubs=True,
                                 extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run, label=label,
                                 jvm_args=jvm_args)

    def _maven_supports_tail(self) -> tuple[bool, str]:
        """이 Maven이 ``maven.repo.local.tail``을 읽는지(3.9 이상) ``mvn -v``로 확인한다. (가능 여부, 버전 문구)."""
        exe = str(self.cfg.build.mvn)
        if exe not in _MAVEN_VERSIONS:
            from sbmig.build.mvn import maven_available
            ok, text = maven_available(self.cfg)
            _MAVEN_VERSIONS[exe] = text if ok else ""
        text = _MAVEN_VERSIONS[exe]
        return supports_repo_tail(maven_version(text)), (text.split(";")[0] if text else "unknown Maven version")

    def _nofork_rung(self, last: RewriteResult, recipes: list[RecipeRef], *, tried: list[str], first: RewriteResult,
                     stubs: bool, extra_recipe_files: Iterable[Path], module: str | None, dry_run: bool, label: str,
                     jvm_args: Sequence[str] | None, where: str = "") -> RewriteResult:
        """마지막 방식인 runNoFork를 두 단계로 실행한다.
        먼저 예전 그대로 실행한다(저장소가 주는 모듈 jar는 실제 클래스로 쓰인다). 그것이 reactor 모듈을 해결하지 못해
        실패했고 ``stubs``면, 로컬 저장소에 없는 그 모듈들만 실행 폴더 안 임시 저장소에 두고 한 번 더 실행한다.

        4a `nofork`: plain runNoFork, the run's own local repository, nothing staged (exactly the code before the ladder).
        4b `nofork-stubs`: only when 4a failed in dependency resolution on artifacts that are reactor modules and Maven
        is 3.9+; staged are only the planned modules (`plan_stubs`) whose files the run's local repository does not
        hold after 4a (`missing_from`), with `-Dmaven.repo.local=<run dir>/rewrite-repo` and `-Dmaven.repo.local.tail=`
        that repository. A module the local repository holds is never staged, so a stub never hides a real jar. The
        folder is removed after 4b; a run killed during 4b leaves it until the runner's next start in that run
        directory. `first`'s retry prefixes (`oom-retry: `, `download-retry: `) carry over to a failed result."""
        log.info("rewrite: %s run failed%s → retrying with runNoFork", last.rung or "forked", where)
        res = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                             label=(label or "run") + "-nofork", fork=False, jvm_args=jvm_args, rung="nofork")
        res.rung, res.tried = "nofork", list(tried)
        if not res.ok and stubs:
            staged = self._nofork_stubs(res, recipes, tried=tried, extra_recipe_files=extra_recipe_files,
                                        module=module, dry_run=dry_run, label=label, jvm_args=jvm_args)
            if staged is not None:
                res = staged
        res.error = res.error if not res.ok else None
        if not res.ok and jvm_args is not None and "oom-retry" not in (res.error or ""):
            res.error = f"oom-retry: {res.error}"
        elif not res.ok and "download-retry" in (first.error or "") \
                and "download-retry" not in (res.error or ""):
            res.error = f"download-retry: {res.error}"
        return res

    def _nofork_stubs(self, plain: RewriteResult, recipes: list[RecipeRef], *, tried: list[str],
                      extra_recipe_files: Iterable[Path], module: str | None, dry_run: bool, label: str,
                      jvm_args: Sequence[str] | None) -> RewriteResult | None:
        """4b단계. 보통 runNoFork가 reactor 모듈을 해결하지 못했을 때 로컬 저장소에 없는 모듈만 임시 저장소에 두고
        다시 실행한다. 실행하지 않았으면 None을 반환한다."""
        try:
            from sbmig.analyze.pom_parser import parse_poms
            poms, _warnings = parse_poms(self.ws)
        except Exception as exc:  # noqa: BLE001 - 모듈을 읽지 못하면 4a 결과로 끝낸다
            log.warning("rewrite: the reactor modules for runNoFork could not be read (%s)", exc)
            return None
        reactor = {f"{p.group_id}:{p.artifact_id}" for p in poms if p.group_id and p.artifact_id}
        missing = [ga for ga in unresolved_artifacts(self._failure_text(plain)) if ga in reactor]
        if not missing:
            return None
        supported, version = self._maven_supports_tail()
        if not supported:
            log.info("rewrite: %s has no maven.repo.local.tail (Maven 3.9 or newer) → no runNoFork with the "
                     "project's own modules staged", version)
            return None
        tail = self._tail_repository(base_command(self.cfg) + list(getattr(self, "_extra_args", ())))
        if tail is None:
            log.warning("rewrite: the local repository Maven uses is not an existing folder → no runNoFork with the "
                        "project's own modules staged")
            return None
        plan, notes = plan_stubs(poms)
        for note in notes:
            log.info("rewrite: reactor module not staged: %s", note)
        # 명령에 이미 있는 tail(build.extra_args)도 이 실행의 로컬 저장소다
        tails = [tail] + [Path(x) for a in base_command(self.cfg) + list(getattr(self, "_extra_args", ()))
                          if a.startswith("-Dmaven.repo.local.tail=") for x in a.split("=", 1)[1].split(",") if x]
        plan = missing_from(plan, tails)
        repo = self.ws.run_dir / PRIVATE_REPO_DIR
        placed: list[str] = []
        try:
            shutil.rmtree(repo, ignore_errors=True)
            repo.mkdir(parents=True, exist_ok=True)
            placed = place_stubs(plan, self.ws.root, repo)
        except OSError as exc:
            log.warning("rewrite: the private repository for runNoFork could not be prepared (%s)", exc)
        modules = [p for p in placed if ".jar" in p or ".war" in p or ".ear" in p or ".rar" in p]
        if not modules:
            shutil.rmtree(repo, ignore_errors=True)
            return None
        empty = [p for p in modules if "files from target" not in p]
        log.info("rewrite: nofork run failed on the project's own module(s) %s → retrying with runNoFork with %d of "
                 "the project's own modules staged (%d without classes)", ", ".join(missing[:3]), len(modules),
                 len(empty))
        try:
            res = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                                 label=(label or "run") + "-nofork-stubs", fork=False, jvm_args=jvm_args,
                                 private_repo=repo, rung="nofork-stubs", stubs=placed)
        finally:
            shutil.rmtree(repo, ignore_errors=True)
        res.rung, res.tried = "nofork-stubs", [*tried, self._tried(plain)]
        return res

    # ------------------------------------------------------------------ 힙 부족
    _OOM_RE = re.compile(r"OutOfMemoryError|GC overhead limit exceeded")

    @staticmethod
    def _failure_text(res: RewriteResult) -> str:
        text = res.error or ""
        if res.log_path:
            try:
                text += "\n" + Path(res.log_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
        return text

    def _http_blocked(self, res: RewriteResult) -> bool:
        """실패 텍스트에 Maven의 HTTP 차단 미러가 보이는지 확인한다(``sbmig.build.env_errors.http_blocker_hit``)."""
        from sbmig.build.env_errors import http_blocker_hit
        return http_blocker_hit(self._failure_text(res)) is not None

    def _is_oom(self, res: RewriteResult) -> bool:
        return bool(self._OOM_RE.search(self._failure_text(res)))

    # ------------------------------------------------------------------ 다운로드 실패
    # 전송 문제만 재시도한다. 실제로 없는 아티팩트는 기다려도 생기지 않는다
    # 없는 아티팩트는 오케스트레이터의 부모 확인과 빌드 루프의 해결 오류 분류가 맡는다
    # OpenRewrite의 "Failed to download" 경고는 재시도 조건이 아니다. 성공한 실행에도 나온다
    _DOWNLOAD_RE = re.compile(
        r"Could not transfer artifact|Transfer failed|status code: (?:429|5\d\d)|Too Many Requests|"
        r"Connection reset|Read timed out|Connection timed out|SocketTimeoutException|UnknownHostException|"
        r"Service Unavailable|Bad Gateway|Gateway Time-?out", re.IGNORECASE)

    def _may_force_update(self) -> bool:
        """-U 재시도를 할 수 있는지 반환한다.
        ``build.retry_negative_cache``가 켜져 있고 명령에 -U / -o가 없어야 한다."""
        if not getattr(self.cfg.build, "retry_negative_cache", True):
            return False
        args = list(getattr(self, "_extra_args", ()) or []) + list(getattr(self.cfg.build, "extra_args", ()) or [])
        return not any(a in ("-U", "--update-snapshots", "-o", "--offline") for a in args) and not self.cfg.build.offline

    def _force_update_hits(self, res: RewriteResult) -> list[str]:
        """실패 출력에서 Maven이 예전 실패를 기억해 다시 받지 않은 아티팩트의 좌표를 찾는다. 모델 단계의 해결 실패도 찾는다.
        하나라도 있으면 ``-U``를 붙여 다시 실행해 볼 만하다. 빈 목록이면 그 재시도를 하지 않는다."""
        return negative_cache_hits(self._failure_text(res))

    def _force_update_retry(self, first: RewriteResult, recipes: list[RecipeRef], *, extra_recipe_files: Iterable[Path],
                            module: str | None, dry_run: bool, label: str, fork: bool | None,
                            jvm_args: Sequence[str] | None = None) -> RewriteResult:
        """``-U``를 붙여 한 번 더 실행한다. 이 호출 안의 이후 재시도도 -U를 붙인다.
        끝내 실패하면 오류 앞에 ``force-update-retry: ``를 붙인다.
        저널에 ``rewrite_force_update_retry`` / ``rewrite_force_update_retry_result``를 기록한다."""
        hits = self._force_update_hits(first)
        log.warning("rewrite: cached / model-level resolution failure (%s) → retrying once with -U", ", ".join(hits[:3]))
        self.ws.journal({"event": "rewrite_force_update_retry", "recipes": first.recipes, "module": module,
                         "artifacts": hits, "first_log": first.log_path})
        self._extra_args = [*getattr(self, "_extra_args", ()), "-U"]
        res = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                             label=(label or ("dry" if dry_run else "run")) + "-U", fork=fork, jvm_args=jvm_args)
        if not res.ok:
            res.error = f"force-update-retry: {res.error or 'rewrite run failed'}"
        self.ws.journal({"event": "rewrite_force_update_retry_result", "ok": res.ok, "log": res.log_path, "error": res.error})
        return res

    def _download_failure(self, res: RewriteResult) -> str | None:
        """전송 문제로 실패했으면 그 문구를 반환한다. 아니면 None이다. 반환값은 저널의 ``reason``이 된다.
        경고 줄만으로는 재시도하지 않는다. pom을 받지 못한 실패는 저장소의 응답과 연결 실패 이유로만 판단한다.

        Rule 6 of "v2.1z-ci". With an `Unable to download POM` in the output it alone decides: a tried repository
        whose answer is not `HTTP 4xx` (429 counts as a problem; a bare host name is a DNS failure), or a
        `Failed to access maven repository` reason that is a timeout, a reset or an unknown host (the pom may be on
        that repository); all 404 and only refused connections: None. Otherwise `_DOWNLOAD_RE` on the error text
        (without the pom part `_error_text` appended) and the log without its `[WARNING]` lines (OpenRewrite's
        `Failed to download … Attempted URIs:` blocks included)."""
        text = self._failure_text(res)
        poms, unreachable = pom_download_problems(text)
        if poms:
            for _gav, tried in poms:
                for _url, answer in tried:
                    if not _HTTP_4XX_RE.fullmatch(answer) or answer == "HTTP 429":
                        return f"Unable to download POM ({answer[:40]})"
            for _url, reason in unreachable:
                if _ACCESS_PROBLEM_RE.search(reason.strip()):
                    return f"Unable to download POM (not reachable: {reason[:40]})"
            return None
        error = res.error or ""
        if _POM_PART_RE.match(error.removeprefix("download-retry: ").removeprefix("force-update-retry: ")):
            error = error.split(" | ", 1)[1] if " | " in error else ""
        rest = text[len(res.error or ""):] if text.startswith(res.error or "") else text
        rest = "\n".join(x for x in _OR_WARNINGS_RE.sub("", rest).splitlines() if not x.startswith("[WARNING]"))
        m = self._DOWNLOAD_RE.search(error + "\n" + rest)
        return m.group(0) if m else None

    def _download_retry(self, first: RewriteResult, recipes: list[RecipeRef], *, extra_recipe_files: Iterable[Path],
                        module: str | None, dry_run: bool, label: str, fork: bool | None) -> RewriteResult:
        """``download_retry_wait_s``만큼 기다렸다가 최대 ``download_retry``번 다시 실행한다.
        성공하거나 실패 이유가 더 이상 전송 문제가 아니면 멈춘다.
        끝내 실패하면 오류 앞에 ``download-retry: ``를 붙인다."""
        reason = self._download_failure(first) or ""
        wait_s = max(0, int(self.cfg.openrewrite.download_retry_wait_s))
        total = int(self.cfg.openrewrite.download_retry)
        base = label or ("dry" if dry_run else "run")
        res = first
        for attempt in range(1, total + 1):
            log.warning("rewrite: download failure (%s) → waiting %ss, retry %d/%d", reason, wait_s, attempt, total)
            self.ws.journal({"event": "rewrite_download_retry", "recipes": first.recipes, "module": module,
                             "attempt": attempt, "wait_s": wait_s, "first_log": first.log_path, "reason": reason})
            if wait_s:
                self._sleep(wait_s)
            res = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                                 label=f"{base}-dlretry" + (str(attempt) if attempt > 1 else ""), fork=fork)
            if res.ok:
                break
            again = self._download_failure(res)
            if not again:
                break           # 이제는 다른 이유로 실패한다. 더 기다려도 소용없다
            reason = again
        if not res.ok:
            res.error = f"download-retry: {res.error or 'rewrite run failed'}"
        self.ws.journal({"event": "rewrite_download_retry_result", "ok": res.ok, "log": res.log_path,
                         "error": res.error})
        return res

    def _oom_retry(self, first: RewriteResult, recipes: list[RecipeRef], *, extra_recipe_files: Iterable[Path],
                   module: str | None, dry_run: bool, label: str, fork: bool | None,
                   jvm_args: list[str]) -> RewriteResult:
        """힙 부족(OutOfMemoryError, GC overhead)으로 실패한 실행을 ``oom_retry_jvm_args``로 한 번 더 실행한다.
        실패하면 오류 앞에 ``oom-retry``를 붙인다."""
        log.warning("rewrite: OutOfMemoryError → retrying once with MAVEN_OPTS %s", " ".join(jvm_args))
        self.ws.journal({"event": "rewrite_oom_retry", "recipes": first.recipes, "module": module,
                         "first_log": first.log_path, "jvm_args": jvm_args})
        retry = self._run_once(recipes, extra_recipe_files=extra_recipe_files, module=module, dry_run=dry_run,
                               label=(label or ("dry" if dry_run else "run")) + "-oom", fork=fork, jvm_args=jvm_args)
        if not retry.ok:
            still = " (still out of memory)" if self._is_oom(retry) else ""
            retry.error = f"oom-retry{still}: {retry.error or 'rewrite run failed'}"
        self.ws.journal({"event": "rewrite_oom_retry_result", "ok": retry.ok, "log": retry.log_path,
                         "error": retry.error})
        return retry

    def _run_once(self, recipes: list[RecipeRef], *, extra_recipe_files: Iterable[Path] = (), module: str | None = None,
                  dry_run: bool = False, label: str = "", fork: bool | None = None,
                  jvm_args: Sequence[str] | None = None, props: Sequence[str] = (), private_repo: Path | None = None,
                  rung: str = "", stubs: Sequence[str] = ()) -> RewriteResult:
        """플러그인을 한 번 실행한다. ``props``는 이번 실행에만 붙이는 ``-D`` 속성(``이름=값``)이다.
        ``private_repo``가 있으면 그 폴더를 로컬 저장소로 쓰고 원래 로컬 저장소를 tail로 붙인다.
        rewrite.yml 생성 -> 레시피 아티팩트 버전 결정 -> 명령 실행(``run_logged``) 순서다.
        버전을 정하지 못하면 ok=False 결과를 반환한다.
        exit 0이고, 'BUILD SUCCESS'가 나오고, 레시피 검증 문제가 없어야 성공이다.
        바뀐 파일은 로그에 나온 것과 실행 전 HEAD 이후의 git 변경을 합친다. target/은 뺀다."""
        recipes, left_out = self._resolvable(recipes)
        ids = [r.id for r in recipes]
        if not recipes:
            return RewriteResult(ok=True, recipes=[], dry_run=dry_run)
        config_path, text = self.compose(recipes, extra_recipe_files)
        log_path = self.ws.new_log_path(f"rewrite-{label or ('dry' if dry_run else 'run')}")
        env = self.env(jvm_args)
        cwd = self.ws.abs(module) if module else self.ws.root
        try:
            versions = resolve_recipe_artifact_versions(
                self.cfg, env, artifacts=self.required_artifacts(recipes, text),
                cache_path=self.work_dir / "rewrite-artifact-versions.json", work_dir=self.work_dir)
        except RecipeArtifactError as exc:
            log_path.write_text(f"[ERROR] {exc}\n", encoding="utf-8")
            res = RewriteResult(ok=False, recipes=ids, log_path=str(log_path), error=str(exc), dry_run=dry_run)
            self._journal(res, module)
            return res
        coords = [f"{ga}:{v}" for ga, v in versions.items()]
        cmd = self.command(config_path, coords, dry_run=dry_run, fork=fork, extra_args=getattr(self, "_extra_args", ()))
        # Maven은 프로젝트의 .mvn을 읽지 않는다. 그래서 maven.config의 -D, -P와 프로젝트 루트를 명령에 넣는다
        cmd = with_project_mvn(self.cfg, cmd, cwd, top=self.ws.root)
        cmd = self._with_ladder_props(cmd, props, private_repo)
        goal = cmd[[i for i, c in enumerate(cmd) if c.startswith(PLUGIN_GA)][0]].rsplit(":", 1)[-1]
        forked = goal in ("run", "dryRun")
        head_before = None if dry_run else self._head()
        log.info("rewrite %s (%s)", ", ".join(ids), goal)
        # 번역한 settings 복사본을 이 호출 동안만 쓴다. OpenRewrite가 Maven과 같은 미러를 고르게 하려는 것이다
        # Maven은 MAVEN_ARGS를 명령 인자처럼 읽는다. 그래서 그 -D도 pom 값보다 우선한다
        defines = define_names([*cmd, *_split(env.get("MAVEN_OPTS", "")), *_split(env.get("MAVEN_ARGS", ""))])
        with openrewrite_settings(self.cfg, self.ws.root, defines) as prepared:
            cmd = self._with_settings_copy(cmd, prepared)
            # 저장소에 pom이 없는 라이브러리 때문에 실패하면 최소 pom을 만들어 두고 같은 명령을 다시 실행한다
            pr, log_path = run_logged_with_stubs(self.cfg, cmd, cwd=cwd, env=env, log_path=log_path,
                                                 timeout_s=self.timeout_s, journal=self.ws.journal,
                                                 memo=memo_for(self.ws), project_root=self.ws.root, runner=run_logged)
        out = pr.text
        ok = pr.exit_code == 0 and not pr.timed_out and "BUILD SUCCESS" in out
        # 이전 플러그인은 잘못된 레시피에도 성공으로 끝난다. 로그에 검증 문제가 있으면 실패로 본다
        if ok and any(self.validation_problems(out)):
            ok = False
        prefix = (module.rstrip("/") + "/") if module else ""
        changed = [prefix + p for p in self.parse_changed_files(out, dry_run=dry_run)]
        if head_before is not None:
            try:
                changed += self.ws.changed_files_since(head_before)
            except GitError:
                pass
        changed = sorted({c for c in changed if c and not c.startswith("target/") and "/target/" not in c})
        parse_problems = []
        for p in self.parse_problems(out, root=cwd):
            if _is_abs(p):          # 모듈 폴더 밖의 경로다. 프로젝트 루트 아래면 루트 기준 상대 경로로 바꾼다
                p = self.parse_problems(f"There were problems parsing {p}", root=self.ws.root)[0]
            elif p != PARSE_PROBLEMS_UNKNOWN:
                p = prefix + p
            parse_problems.append(p)
        parse_problems = list(dict.fromkeys(parse_problems))
        if parse_problems:
            log.warning("rewrite could not parse %d file(s): %s", len(parse_problems), ", ".join(parse_problems[:5]))
        error = None
        if not ok:
            if pr.timed_out:
                error = f"rewrite timed out after {self.timeout_s / 60:.1f} minutes"
            elif pr.error:
                error = pr.error
            else:
                error = self._error_text(out)
        res = RewriteResult(ok=ok, recipes=ids, changed_files=changed, log_path=str(log_path),
                            duration_s=round(pr.duration_s, 3), error=error, command=cmd, dry_run=dry_run,
                            recipes_applied=self.parse_recipe_attribution(out), forked=forked,
                            parse_problems=parse_problems, rung=rung or ("forked" if forked else "nofork"),
                            tolerated=self._tolerated(cmd, props, private_repo))
        tail = next((a.split("=", 1)[1] for a in cmd if a.startswith("-Dmaven.repo.local.tail=")), None)
        extra = {"private_repo": str(private_repo), "tail": tail, "stubs": list(stubs)} if private_repo else {}
        extra["versions"] = list(getattr(self, "last_versions", []) or [])
        if left_out:
            extra["versions_left_out"] = left_out
        self._journal(res, module, config=str(config_path), artifacts=coords, **extra)
        log.info("rewrite %s: %d changed files (%.1fs)", "OK" if ok else "FAILED", len(changed), pr.duration_s)
        return res

    def _with_settings_copy(self, cmd: list[str], prepared: PreparedSettings) -> list[str]:
        """그림자 미러를 더한 settings 복사본이 있으면 명령의 ``-s`` 값을 그 복사본으로 바꾼다.
        번역 결과는 실행마다 한 번 기록한다.
        복사본이 없으면 명령을 그대로 반환한다.

        Journal `rewrite_settings {translated, shadows: [{repository, mirror}], skipped: [{repository, reason}],
        reason}` and one INFO line (a WARNING when preparing the copy raised) the first time a run sees a record, and
        again only when the record changes; nothing when the file needs no shadow. Never a url or the copy's
        content."""
        tr = prepared.translation
        if prepared.error is not None:
            rec = {"translated": False, "shadows": [], "skipped": [], "reason": f"error: {prepared.error}"}
        elif tr is not None and tr.needed:
            rec = tr.record()
        else:
            return cmd
        key = str(getattr(self.ws, "run_dir", id(self.ws)))
        if _SETTINGS_RECORDS.get(key) != rec:
            _SETTINGS_RECORDS[key] = rec
            self.ws.journal({"event": "rewrite_settings", **rec})
            name = Path(str(self.cfg.build.settings_file)).name
            skipped = ", ".join(f"{x['repository']} ({x['reason']})" for x in rec["skipped"]) or "none"
            if prepared.error is not None:
                log.warning("rewrite: no settings copy for OpenRewrite could be made from %s (%s); the original is "
                            "passed", name, prepared.error)
            elif rec["reason"]:
                log.info("rewrite: OpenRewrite gets the settings file %s unchanged: %s", name, rec["reason"])
            else:
                shadows = ", ".join(f"{x['repository']} -> {x['mirror'] or 'its own url'}" for x in rec["shadows"])
                log.info("rewrite: OpenRewrite gets a copy of the settings file %s with %d shadow mirror(s) (%s; "
                         "skipped: %s)", name, len(rec["shadows"]), shadows or "none", skipped)
        if prepared.path is None:
            return cmd
        original = str(Path(str(self.cfg.build.settings_file)).expanduser().absolute())
        for i in range(len(cmd) - 1):
            if cmd[i] == "-s" and cmd[i + 1] == original:
                return cmd[:i + 1] + [str(prepared.path)] + cmd[i + 2:]
        return cmd

    def _with_ladder_props(self, cmd: list[str], props: Sequence[str], private_repo: Path | None) -> list[str]:
        """사다리가 정한 ``-D`` 속성을 명령 끝에 붙인다.
        ``private_repo``가 있으면 명령에 있던 ``-Dmaven.repo.local``을 빼고 그 값을 tail로 쓴다.

        The tail is the local repository this command would have used: the last `-Dmaven.repo.local=` already on the
        command (`build.local_repo`, a project maven.config), else `pomless.maven_local_repo(cfg)`. When it cannot be
        known, the private repository is not used (Maven would fetch every artifact into it again)."""
        cmd = list(cmd) + [f"-D{p}" for p in props]
        if private_repo is None:
            return cmd
        tail = self._tail_repository(cmd)
        if tail is None:
            log.warning("rewrite: the local repository Maven uses is not known → runNoFork without a private repository")
            return cmd
        # 명령에 이미 tail이 있으면(build.extra_args) 그 뒤에 이어 붙인다. Maven은 쉼표로 여러 tail을 읽는다
        chain = [str(tail)] + [a.split("=", 1)[1] for a in cmd if a.startswith("-Dmaven.repo.local.tail=")]
        cmd = [a for a in cmd if not a.startswith(("-Dmaven.repo.local=", "-Dmaven.repo.local.tail="))]
        return cmd + [f"-Dmaven.repo.local={private_repo}", f"-Dmaven.repo.local.tail={','.join(chain)}"]

    def _tail_repository(self, cmd: Sequence[str]) -> Path | None:
        """임시 저장소 뒤에 붙일 원래 로컬 저장소를 찾는다. 실제로 있는 폴더만 쓴다. 없으면 None이다.

        Candidates in order: the last `-Dmaven.repo.local=` already on the command, `pomless.maven_local_repo(cfg)`,
        `mvn.local_repo_path(cfg)`, `~/.m2/repository`; the first that is an existing directory wins. A folder that does
        not exist (a `<localRepository>` read out of a settings comment) would make Maven fetch every artifact again
        into the private folder, so it is never used."""
        from sbmig.build.mvn import local_repo_path
        from sbmig.build.pomless import maven_local_repo
        current = [a.split("=", 1)[1] for a in cmd if a.startswith("-Dmaven.repo.local=")]
        candidates: list[Path | str | None] = [current[-1] if current else None]
        for find in (maven_local_repo, local_repo_path):
            try:
                candidates.append(find(self.cfg))
            except Exception:  # noqa: BLE001 - 후보 하나를 못 구해도 다음 후보를 본다
                candidates.append(None)
        candidates.append(Path.home() / ".m2" / "repository")
        for c in candidates:
            if c and Path(c).expanduser().is_dir():
                return Path(c).expanduser().absolute()
        return None

    @staticmethod
    def _tolerated(cmd: Sequence[str], props: Sequence[str], private_repo: Path | None) -> list[str]:
        """이번 실행에 사다리가 붙인 Maven 속성 목록. 임시 저장소를 썼으면 두 속성을 경로 없이 넣는다.
        경로는 저널의 ``private_repo``에 남는다."""
        out = list(props)
        if private_repo is not None and any(a.startswith("-Dmaven.repo.local.tail=") for a in cmd):
            out += [f"maven.repo.local=<run>/{PRIVATE_REPO_DIR}", "maven.repo.local.tail=<local repository>"]
        return out

    def _journal(self, res: RewriteResult, module: str | None, **extra) -> None:
        self.ws.journal({"event": "rewrite", "recipes": res.recipes, "ok": res.ok, "dry_run": res.dry_run,
                         "module": module, "changed_files_count": len(res.changed_files),
                         "parse_problems": len(res.parse_problems),
                         "duration_s": res.duration_s, "log": res.log_path, "error": res.error,
                         "rung": res.rung, "tolerated": res.tolerated, **extra})
