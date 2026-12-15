"""v2.1z-eg: fixed reports whose renders must not change (built from models only, so the code before can build them).

`tests/advisory/golden/eg_before.json` holds what the code before v2.1z-eg (commit d207683) rendered for them; it
was written by `render_all` with that code first on `sys.path` (`python -I`, a `git show` copy of `sbmig/`,
`knowledge/`, `config/`). Regenerate only from a copy of the code before, never from the working tree.
"""
from __future__ import annotations

from datetime import datetime, timezone

T0 = datetime(2026, 12, 15, tzinfo=timezone.utc)
EHCACHE_TITLE = "Ehcache 2 — Spring 6+ removed org.springframework.cache.ehcache (EhCacheCacheManager)"
EHCACHE_FOLLOWUP = ("Replace EhCacheCacheManager with JCacheCacheManager (or spring.cache.type=jcache + "
                    "spring.cache.jcache.config=classpath:ehcache.xml), rewrite ehcache.xml to the Ehcache 3 schema "
                    "(<cache alias> / <heap> / <expiry>) and drop net.sf.ehcache; direct net.sf.ehcache.CacheManager "
                    "use is ported to javax.cache.")
EHCACHE_FOLLOWUP_KO = ("`EhCacheCacheManager`를 `JCacheCacheManager`로 바꾸거나 `spring.cache.type=jcache`와 "
                       "`spring.cache.jcache.config=classpath:ehcache.xml`을 설정해 주세요. ehcache.xml은 Ehcache 3 "
                       "스키마(`<cache alias>` / `<heap>` / `<expiry>`)로 다시 쓰고 `net.sf.ehcache`를 빼 주세요.")


def hystrix():
    from sbmig.core.models import AdvisoryFinding
    return AdvisoryFinding(advisory_id="hystrix", library="hystrix", status="eol", title="Hystrix is discontinued",
                           detected_version="1.5.18", artifacts=["com.netflix.hystrix:hystrix-core"],
                           outcome="still-present", replacement="io.github.resilience4j:resilience4j-spring-boot3",
                           followup="replace @HystrixCommand with Resilience4j circuit breakers")


def ehcache(**kw):
    from sbmig.core.models import AdvisoryFinding
    base = dict(advisory_id="ehcache2", library="ehcache2", status="eol", title=EHCACHE_TITLE,
                summary="net.sf.ehcache:ehcache is end of life.", artifacts=["net.sf.ehcache:ehcache"],
                outcome="still-present", replacement="org.ehcache:ehcache (classifier jakarta) through JCache",
                replacement_version="3.12.0", followup=EHCACHE_FOLLOWUP,
                title_ko="Ehcache 2: Spring 6부터 org.springframework.cache.ehcache가 삭제되었습니다",
                summary_ko="Ehcache 2는 지원 종료 상태입니다.", followup_ko=EHCACHE_FOLLOWUP_KO,
                replacement_ko="JCache를 통한 `org.ehcache:ehcache`(classifier `jakarta`)")
    base.update(kw)
    return AdvisoryFinding(**base)


def report(findings, *, manual=(), flags=("tests-not-compiled",)):
    from sbmig.advisory import followups_for
    from sbmig.core.models import CaseType, HandoverSummary, RunReport
    from sbmig.report.handover import _from_here
    fus = list(followups_for(findings))
    r = RunReport(run_id="r1", project_name="demo", case_type=CaseType.SPRING_BOOT, started_at=T0, finished_at=T0,
                  success=True, advisories=list(findings), flags=list(flags),
                  manual_followups=["web.xml not migrated", *fus, *manual])
    r.handover = HandoverSummary()
    r.handover.from_here = _from_here(r.handover, r, None)
    return r


def samples() -> dict:
    """이름별 보고서를 반환한다."""
    from sbmig.analyze.framework_libs import LIBRARIES, AdapterUse, kept_line
    kept = kept_line(LIBRARIES["ehcache2"], "Example", AdapterUse(java=["src/main/java/com/example/CacheConfig.java"]))
    return {"none": report([hystrix()]),
            "kept": report([hystrix()], manual=[kept], flags=("tests-not-compiled", "framework-project")),
            "old": report([ehcache(), hystrix()])}


def render_all() -> dict:
    """보고서마다 영어 보고서, 한국어 안내서, 후속 작업, 할 일 목록, report.json을 만든다."""
    from sbmig.advisory import followups_for
    from sbmig.report import render_markdown
    out = {}
    for name, r in samples().items():
        out[name] = {"en": render_markdown(r, "en"), "ko": render_markdown(r, "ko"),
                     "followups": list(followups_for(r.advisories)), "from_here": list(r.handover.from_here),
                     "json": r.model_dump_json(indent=2)}
    return out


if __name__ == "__main__":   # python -I eg_samples.py <code root> <out.json>
    import json
    import sys
    sys.path.insert(0, sys.argv[1])
    json.dump(render_all(), open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
