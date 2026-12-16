"""apply.verify_resolution, v2.1z-el F7: "directly declared" is a fact of one module.

A version change of a library no proposal is about is a problem only when the library is direct IN THE MODULE whose
resolution changed; when it is only transitive there (although a sibling module declares it), the line is today's
`info: … (transitive)`. A module present in only one of the two resolutions keeps today's rule (every module's
direct declarations). Both shapes: one reactor with a top pom, and separate services."""
from __future__ import annotations

import pytest

from sbmig.remediations.apply import verify_resolution
from sbmig.remediations.models import ModuleResolution, Proposal, ResolvedDep, ResolvedModel, TextEdit

SF = "org.springframework"


def dep(a, v, direct=False, g=SF):
    return ResolvedDep(group_id=g, artifact_id=a, version=v, direct=direct)


def mod(d, *deps):
    return ModuleResolution(dir=d, group_id="com.example", artifact_id=d.replace("/", "-"), version="1", dependencies=list(deps))


def raise_core(module):
    return Proposal(id="p-1-1", round=1, ga=f"{SF}:spring-core", from_version="6.2.10", to_version="7.0.2",
                    kind="property_version", modules=[module],
                    edits=[TextEdit(pom=f"{module}/pom.xml", line=1, old="6.2.10", new="7.0.2")])


@pytest.mark.parametrize("a,b", [("core", "web"), ("svc-a", "svc-b")], ids=["top-pom-reactor", "services"])
def test_a_transitive_drop_is_info_although_a_sibling_declares_it(a, b):
    before = ResolvedModel(modules=[mod(a, dep("spring-core", "6.2.10", True), dep("spring-jcl", "6.2.10")),
                                    mod(b, dep("spring-core", "6.2.10", True), dep("spring-jcl", "6.2.10", True))])
    after = ResolvedModel(modules=[mod(a, dep("spring-core", "7.0.2", True)),
                                   mod(b, dep("spring-core", "6.2.10", True), dep("spring-jcl", "6.2.10", True))])
    lines = verify_resolution([raise_core(a)], before, after, [])
    assert f"info: {SF}:spring-jcl in module {a} changed 6.2.10 → absent (transitive)" in lines
    assert not [ln for ln in lines if not ln.startswith("info:")]


@pytest.mark.parametrize("a,b", [("core", "web"), ("svc-a", "svc-b")], ids=["top-pom-reactor", "services"])
def test_a_change_of_a_library_direct_in_that_module_is_still_a_problem(a, b):
    before = ResolvedModel(modules=[mod(a, dep("spring-core", "6.2.10", True), dep("spring-jcl", "6.2.10", True)),
                                    mod(b, dep("spring-core", "6.2.10", True))])
    after = ResolvedModel(modules=[mod(a, dep("spring-core", "7.0.2", True), dep("spring-jcl", "6.2.19", True)),
                                   mod(b, dep("spring-core", "6.2.10", True))])
    lines = verify_resolution([raise_core(a)], before, after, [])
    assert f"{SF}:spring-jcl in module {a} changed 6.2.10 → 6.2.19 without a proposal covering it" in lines


def test_a_module_in_only_one_resolution_keeps_todays_rule():
    before = ResolvedModel(modules=[mod("svc-a", dep("spring-core", "6.2.10", True)),
                                    mod("svc-b", dep("spring-jcl", "6.2.10", True))])
    after = ResolvedModel(modules=[mod("svc-a", dep("spring-core", "7.0.2", True)),
                                   mod("svc-b", dep("spring-jcl", "6.2.10", True)),
                                   mod("svc-c", dep("spring-jcl", "6.2.19"))])            # not resolved before
    lines = verify_resolution([raise_core("svc-a")], before, after, [])
    # today's rule: spring-jcl is direct somewhere, so the change in the module the first resolution lacked is a problem
    assert f"{SF}:spring-jcl in module svc-c changed absent → 6.2.19 without a proposal covering it" in lines
