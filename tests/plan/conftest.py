"""계획 테스트 공통: v2.1o 부터 재구성 전 컴파일(``transform.compile``)은 기본으로 꺼져 있다. 이 디렉토리의 기존 테스트는
v2.1 순서(변환 → 컴파일 → 재구성 → 검토 → 검증)를 그대로 단언하므로 자동 픽스처가 ``plan.compile_after_rewrite`` 를 켠다;
기본값 자체는 ``test_planner.py::test_default_plans_no_compile_before_restructure`` 가 본다.

Plan tests: since v2.1o the compile between the rewrite and the restructure is off by default; the existing tests here
assert the v2.1 order, so an autouse fixture switches `plan.compile_after_rewrite` on. The default is covered by
`test_default_plans_no_compile_before_restructure`."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _v21_compile_step(cfg):
    """v2.1 순서를 단언하는 기존 계획 테스트를 위해 컴파일 단계를 켠다."""
    cfg.plan.compile_after_rewrite = True
    return cfg


# v2.1z-cs: the library sets carry versions sbmig resolves at plan time (sbmig/rewrite/recipe_versions.py). The root
# conftest answers every repository lookup "offline", which leaves those sets out; plan tests see a repository that
# holds a stable release (and a newer pre-release, never taken) of each artifact the composites name.
PLAN_REPOSITORY = {
    ("org.springdoc", "springdoc-openapi-starter-webmvc-ui"): ["2.8.9", "3.2.1", "9.9.0-M1"],
    ("org.springdoc", "springdoc-openapi-starter-webflux-ui"): ["3.2.1", "9.9.0-RC1"],
    ("org.springframework.cloud", "spring-cloud-starter-circuitbreaker-resilience4j"): ["5.0.3", "5.1.0-M2"],
}


class PlanRepositoryLookup:
    def __init__(self, cfg=None, *, fetch=None):
        self.cfg = cfg

    def versions(self, group_id, artifact_id):
        return list(PLAN_REPOSITORY.get((group_id, artifact_id), []))

    def _lookup(self, group_id, artifact_id):
        return (self.versions(group_id, artifact_id), "plan tests", "")


@pytest.fixture(autouse=True)
def _plan_repository(monkeypatch):
    monkeypatch.setattr("sbmig.build.repo_versions.RepositoryLookup", PlanRepositoryLookup)
    yield PLAN_REPOSITORY
