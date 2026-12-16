"""What "the repository has" means for the remediation: the whole repository set, then a direct probe.

The cause of the false "not in the repository": `RepositoryLookup._lookup` stops at the FIRST repository whose
`maven-metadata.xml` answers. A hosted repository that holds a few versions of a library answers first, and the
version the scanner asks for, which the proxy behind it serves, was reported missing. A remote that could not be
read while the local repository had a list produced the same sentence. The remediation now asks every repository,
probes an asked version before calling it missing, and says "could not be confirmed" when a repository could not
be read. The migration's callers of `RepositoryLookup` get the answers they got before.
"""
from __future__ import annotations

from types import SimpleNamespace

from sbmig.build import repo_versions as rv
from sbmig.core.config import RemediationConfig, RemediationPolicyConfig
from sbmig.remediations import planner as P
from sbmig.remediations.models import O_DIRECT_LITERAL, Inventory, InventoryItem, PomLocation

# the real class, taken before the autouse fixture of tests/conftest.py replaces it with the offline stand-in
RealLookup = rv.RepositoryLookup

HOSTED = "https://nexus.invalid/repository/releases/"
PROXY = "https://nexus.invalid/repository/central-proxy/"
OTHER = "https://unapproved.invalid/maven2/"
POM = """<project>
  <groupId>com.example</groupId>
  <artifactId>app</artifactId>
  <version>1.0</version>
  <dependencies>
    <dependency>
      <groupId>com.example</groupId>
      <artifactId>lib</artifactId>
      <version>2.12.3</version>
    </dependency>
  </dependencies>
</project>
"""
L_DEP = 9


def _meta(versions):
    return "<metadata><versioning><versions>" + "".join(f"<version>{v}</version>" for v in versions) + \
        "</versions></versioning></metadata>"


class Repos:
    """Two repositories on nexus.invalid: metadata lists, served poms, and per-repository failures."""

    def __init__(self, lists, poms=None, broken=None, order=(HOSTED, PROXY)):
        self.order = list(order)
        self.lists = lists                    # base -> {g:a: [versions]}
        self.poms = poms or {}                # base -> {g:a: [versions whose pom is served]}
        self.broken = broken or {}            # base -> error text (e.g. "HTTP 401", "timeout after 10s")
        self.calls: list[str] = []

    def _split(self, url):
        for base in (HOSTED, PROXY, OTHER):
            if url.startswith(base):
                parts = url[len(base):].split("/")
                if parts[-1] == "maven-metadata.xml":
                    return base, ".".join(parts[:-2]) + ":" + parts[-2], ""
                return base, ".".join(parts[:-3]) + ":" + parts[-3], parts[-2]
        raise AssertionError(url)

    def lookup(self):
        repos = self

        class Lookup(RealLookup):
            def repository_urls(self):
                return [(b, None, f"repository {n}") for n, b in enumerate(repos.order)]

            def _local_dir(self, g, a):
                return None

        def fetch(url, creds, timeout):
            repos.calls.append(url)
            base, ga, _v = repos._split(url)
            if base in repos.broken:
                lk._last_error = repos.broken[base]
                return None
            got = repos.lists.get(base, {}).get(ga)
            if got is None:
                lk._last_error = "HTTP 404"
                return None
            return _meta(got)

        def status(url, creds, timeout, method):
            repos.calls.append(url)
            base, ga, v = repos._split(url)
            if base in repos.broken:
                return None, repos.broken[base]
            served = set(repos.lists.get(base, {}).get(ga, [])) | set(repos.poms.get(base, {}).get(ga, []))
            return (200, "") if v in served else (404, "HTTP 404")

        lk = Lookup(SimpleNamespace(build=None, libraries=None), fetch=fetch, status=status)
        # like the urllib functions, the fakes leave the failure text in `_last_error`
        return lk


def _cfg(**policy):
    return SimpleNamespace(remediation=RemediationConfig(policy=RemediationPolicyConfig(**policy)))


def _item(hints=("2.15.0",), version="2.12.3"):
    return InventoryItem(ga="com.example:lib", version=version, origin=O_DIRECT_LITERAL, finding_ids=["CVE-1"],
                         patched_versions=list(hints), location=PomLocation("pom.xml", L_DEP, version),
                         finding_hints={"CVE-1": ", ".join(hints)})


def _plan(tmp_path, repos, item=None, cfg=None, hosts=("nexus.invalid",)):
    (tmp_path / "pom.xml").write_text(POM, encoding="utf-8")
    src = P.RepositoryVersionSource(cfg or _cfg(), lookup=repos.lookup(), allowed_hosts=list(hosts))
    return P.plan_round(tmp_path, Inventory(items=[item or _item()]), cfg or _cfg(), src, round=1,
                        source_tree_hash="t" * 64), src


# ------------------------------------------------------------------------------------------------- the cause
def test_the_lookup_lists_only_the_first_repository_that_answers():
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]},
                   PROXY: {"com.example:lib": ["2.12.3", "2.15.0", "2.16.1"]}})
    lk = repos.lookup()
    assert lk.versions("com.example", "lib") == ["2.12.3"]                 # the proxy's 2.15.0 is never seen
    assert lk._answered[("com.example", "lib")] == HOSTED
    assert [u for u, _o in lk.lookup_trace("com.example", "lib")] == [HOSTED.rstrip("/") + "/"]


def test_a_version_only_the_second_repository_lists_is_proposed(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]},
                   PROXY: {"com.example:lib": ["2.12.3", "2.15.0", "2.16.1"]}})
    plan, _src = _plan(tmp_path, repos)
    assert not plan.residuals
    p = plan.proposals[0]
    assert (p.to_version, p.evidence) == ("2.15.0", "repository:nexus.invalid")


def test_the_listing_records_which_repository_lists_each_version():
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]},
                   PROXY: {"com.example:lib": ["2.12.3", "2.15.0"]}})
    got = repos.lookup().listing("com.example", "lib")
    assert got.versions == {"2.12.3": [HOSTED, PROXY], "2.15.0": [PROXY]}
    assert got.unreadable == []


# ------------------------------------------------------------------------------------------------- the probe
def test_a_stale_metadata_file_does_not_hide_a_version_whose_pom_is_served(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]}, PROXY: {"com.example:lib": ["2.12.3"]}},
                  poms={PROXY: {"com.example:lib": ["2.15.0"]}})
    plan, src = _plan(tmp_path, repos)
    assert [(p.to_version, p.evidence) for p in plan.proposals] == [("2.15.0", "repository:nexus.invalid")]
    assert "2.15.0" in src.versions("com.example", "lib")


def test_missing_is_said_only_after_every_repository_answered_and_the_probe_found_nothing(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]}, PROXY: {"com.example:lib": ["2.12.3", "2.14.0"]}})
    plan, _src = _plan(tmp_path, repos)
    r = plan.residuals[0]
    assert r.reason == "no_candidate_version"
    assert r.detail.endswith("; the hinted 2.15.0 is not in the repository (the newest release there is 2.14.0)")
    assert r.facts == {"why": "repo_short", "need": "2.15.0", "repo_max": "2.14.0", "newest": "2.14.0"}
    assert any(u.endswith("/2.15.0/lib-2.15.0.pom") for u in repos.calls)


def test_an_unreadable_repository_makes_the_sentence_say_it_could_not_be_confirmed(tmp_path):
    repos = Repos({PROXY: {"com.example:lib": ["2.12.3", "2.14.0"]}}, broken={HOSTED: "HTTP 401"})
    plan, _src = _plan(tmp_path, repos)
    r = plan.residuals[0]
    assert "is not in the repository" not in r.detail
    assert r.detail.endswith("; the hinted 2.15.0 could not be confirmed: "
                             "https://nexus.invalid/repository/releases/ could not be read")
    assert r.facts["unreadable"] == "https://nexus.invalid/repository/releases/"


def test_the_probe_is_bounded_per_library(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]}, PROXY: {"com.example:lib": ["2.12.3"]}})
    hints = ("2.12.9", "2.13.9", "2.14.9", "2.15.9", "2.16.9")
    _plan(tmp_path, repos, item=_item(hints=hints))
    probed = {u.rsplit("/", 2)[-2] for u in repos.calls if u.endswith(".pom")}
    assert len(probed) == P.PROBE_LIMIT
    assert probed == {"2.16.9", "2.15.9", "2.14.9"}                     # the highest asked versions first


def test_a_local_copy_is_no_evidence_and_never_turns_into_not_in_the_repository(tmp_path):
    repos = Repos({}, broken={HOSTED: "timeout after 10s", PROXY: "timeout after 10s"})
    lk = repos.lookup()
    lk._local_dir = lambda g, a: None
    src = P.RepositoryVersionSource(_cfg(), lookup=lk, allowed_hosts=["nexus.invalid"])
    assert src.evidence("com.example", "lib", "2.15.0") == ""
    assert src.unreadable("com.example", "lib") == [HOSTED, PROXY]


# ------------------------------------------------------------------------------------------------- the migration's answers
def test_the_migration_callers_get_the_same_answers_after_the_listing():
    lists = {HOSTED: {"com.example:lib": ["2.12.3"]}, PROXY: {"com.example:lib": ["2.12.3", "2.15.0"]}}
    plain = Repos(lists).lookup()
    before = (plain.versions("com.example", "lib"), plain._lookup("com.example", "lib"),
              dict(plain._answered), plain.lookup_trace("com.example", "lib"))
    mixed = Repos(lists).lookup()
    mixed.listing("com.example", "lib")
    mixed.probe("com.example", "lib", "2.16.0")
    after = (mixed.versions("com.example", "lib"), mixed._lookup("com.example", "lib"),
             dict(mixed._answered), mixed.lookup_trace("com.example", "lib"))
    assert after == before
    assert before[0] == ["2.12.3"]


# ------------------------------------------------------------------------------------------------- approved hosts only
def test_a_version_only_an_unapproved_host_lists_never_decides_the_target(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3", "2.14.0", "2.16.0"]},
                   OTHER: {"com.example:lib": ["2.12.3", "2.15.0", "2.19.0"]}}, order=(OTHER, HOSTED))
    plan, src = _plan(tmp_path, repos)
    assert [(p.to_version, p.evidence) for p in plan.proposals] == [("2.16.0", "repository:nexus.invalid")]
    assert "2.15.0" not in src.versions("com.example", "lib")
    # without a hint: the newest the approved host serves, never the unapproved 2.19.0
    plan, _src = _plan(tmp_path, Repos(repos.lists, order=(OTHER, HOSTED)), item=_item(hints=()))
    assert [p.to_version for p in plan.proposals] == ["2.16.0"]


def test_an_unapproved_host_that_cannot_be_read_is_not_named(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3", "2.14.0"]}}, broken={OTHER: "HTTP 401"},
                  order=(OTHER, HOSTED))
    plan, _src = _plan(tmp_path, repos)
    r = plan.residuals[0]
    assert r.detail.endswith("; the hinted 2.15.0 is not in the repository (the newest release there is 2.14.0)")
    assert "unreadable" not in r.facts
    assert not any(OTHER in u and u.endswith(".pom") for u in repos.calls)          # never probed


# ------------------------------------------------------------------------------------------------- probe bounds
def test_a_repository_that_hangs_on_poms_is_skipped_after_two_time_outs():
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3"]}, PROXY: {"com.example:lib": ["2.12.3"]}},
                  broken={})
    lk = repos.lookup()
    hang = {"n": 0}
    real = lk._status_fn

    def status(url, creds, timeout, method):
        if url.startswith(HOSTED):
            hang["n"] += 1
            return None, "timeout after 2s"
        return real(url, creds, timeout, method)

    lk._status_fn = status
    for v in ("2.15.0", "2.15.1", "2.15.2", "2.15.3"):
        lk.probe("com.example", "lib", v)
    assert hang["n"] == 2
    assert lk.listing("com.example", "other").asked[0][1].startswith("skipped")


def test_the_probes_of_one_plan_share_one_limit(tmp_path):
    repos = Repos({HOSTED: {}, PROXY: {}})
    (tmp_path / "pom.xml").write_text(POM, encoding="utf-8")
    src = P.RepositoryVersionSource(_cfg(), lookup=repos.lookup(), allowed_hosts=["nexus.invalid"])
    items = [InventoryItem(ga=f"com.example:lib{n}", version="1.0", origin="transitive", finding_ids=[f"CVE-{n}"],
                           patched_versions=["1.1, 1.2.1, 1.3.1"], modules=["."]) for n in range(20)]
    P.plan_round(tmp_path, Inventory(items=items), _cfg(), src, round=1, source_tree_hash="t" * 64)
    poms = [u for u in repos.calls if u.endswith(".pom")]
    assert len({u.rsplit("/", 1)[1] for u in poms}) == P.PROBE_PLAN_LIMIT
    src.begin_plan()
    assert src._plan_probes == 0


# ------------------------------------------------------------------------------------------------- true sentences
def test_no_approved_host_is_not_called_missing(tmp_path):
    repos = Repos({HOSTED: {"com.example:lib": ["2.12.3", "2.15.0"]}, PROXY: {"com.example:lib": ["2.16.0"]}})
    plan, _src = _plan(tmp_path, repos, hosts=("approved.invalid",))
    r = plan.residuals[0]
    assert r.facts["why"] == "no_approved_host" and "not in the repository" not in r.detail
    assert r.facts["hosts"] == f"{HOSTED}, {PROXY}"
    plan, _src = _plan(tmp_path, Repos(repos.lists), item=_item(hints=()), hosts=("approved.invalid",))
    assert plan.residuals[0].facts["why"] == "no_approved_host"


def test_a_library_past_the_check_limit_is_not_called_missing(tmp_path):
    repos = Repos({HOSTED: {}, PROXY: {}})
    (tmp_path / "pom.xml").write_text(POM, encoding="utf-8")
    src = P.RepositoryVersionSource(_cfg(), lookup=repos.lookup(), allowed_hosts=["nexus.invalid"])
    items = [InventoryItem(ga=f"com.example:lib{n:02d}", version="1.0", origin="transitive", finding_ids=[f"CVE-{n}"],
                           patched_versions=["1.1"], modules=["."]) for n in range(P.PROBE_PLAN_LIMIT + 5)]
    plan = P.plan_round(tmp_path, Inventory(items=items), _cfg(), src, round=1, source_tree_hash="t" * 64)
    unchecked = [r for r in plan.residuals if r.facts.get("unchecked")]
    assert len(unchecked) == 5
    assert all(r.detail.endswith("the hinted 1.1 could not be confirmed: the check limit of this run was reached")
               and "not in the repository" not in r.detail for r in unchecked)
