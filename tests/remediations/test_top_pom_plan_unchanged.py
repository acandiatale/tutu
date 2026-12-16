"""v2.1z-el must not change a tree with a pom at its top: inventories (no `roots` key), plans, proposals and the policy
hash are byte for byte what the code before the increment made on the same inputs.

The digests below were produced by the planner and inventory of the commit before v2.1z-el (the controls (c) and (d)
of the first diagnosis and control-hint6, s1, s2, s3a, s3b, s3c of the second). Each case runs the real
`build_inventory` and `plan_round` on a tree written here and a Maven resolution given here. The module is
self-contained on purpose (no imports from the test package), so the same cases can be run against an older checkout
to make the digests again."""
from __future__ import annotations

import hashlib
import json
import types
from pathlib import Path

import pytest

from sbmig.core.config import RemediationConfig
from sbmig.remediations import planner as P
from sbmig.remediations.inventory import build_inventory
from sbmig.remediations.models import Finding, ModuleResolution, ResolvedDep, ResolvedModel

SF = "org.springframework"
LISTING = {"example:lib": ["1.0", "1.1"], "example:t": ["1.0", "1.1"],
           f"{SF}:spring-core": ["6.2.10", "6.2.11", "6.2.19", "7.0.0", "7.0.3"],
           f"{SF}:spring-jcl": ["6.2.10", "6.2.11", "6.2.19"],
           f"{SF}:spring-framework-bom": ["6.2.10", "6.2.11", "6.2.19", "7.0.0", "7.0.3"]}


class Versions:
    def versions(self, g, a):
        return list(LISTING.get(f"{g}:{a}", []))

    def evidence(self, g, a, v):
        return "repository:nexus.invalid" if v in LISTING.get(f"{g}:{a}", []) else ""


def _pom(a, *, packaging="jar", parent=None, modules=(), deps="", props="", dm="", relpath=None):
    par = ""
    if parent:
        g, pa, v = parent
        rp = "    <relativePath/>\n" if relpath == "" else ""
        par = f"  <parent>\n    <groupId>{g}</groupId>\n    <artifactId>{pa}</artifactId>\n    <version>{v}</version>\n{rp}  </parent>\n"
    mods = ("  <modules>\n" + "".join(f"    <module>{m}</module>\n" for m in modules) + "  </modules>\n") if modules else ""
    pr = f"  <properties>\n{props}  </properties>\n" if props else ""
    d = f"  <dependencyManagement>\n    <dependencies>\n{dm}    </dependencies>\n  </dependencyManagement>\n" if dm else ""
    dp = f"  <dependencies>\n{deps}  </dependencies>\n" if deps else ""
    return (f"<project>\n  <modelVersion>4.0.0</modelVersion>\n{par}  <groupId>com.example</groupId>\n"
            f"  <artifactId>{a}</artifactId>\n  <version>1.0.0</version>\n  <packaging>{packaging}</packaging>\n"
            f"{mods}{pr}{d}{dp}</project>\n")


def _dep(ga, version=None, extra=""):
    g, a = ga.split(":")
    v = f"      <version>{version}</version>\n" if version else ""
    return f"    <dependency>\n      <groupId>{g}</groupId>\n      <artifactId>{a}</artifactId>\n{v}{extra}    </dependency>\n"


BOM = (f"      <dependency>\n        <groupId>{SF}</groupId>\n        <artifactId>spring-framework-bom</artifactId>\n"
       "        <version>{v}</version>\n        <type>pom</type>\n        <scope>import</scope>\n      </dependency>\n")
PROP = "    <spring.version>6.2.10</spring.version>\n"
COMPANY = ("com.example.inhouse", "base-parent", "4.0.0")
BATCH = _pom("batch", parent=COMPANY, relpath="")
LIB_T = [("example:lib", "1.0", True, []), ("example:t", "1.0", False, ["example:lib:1.0"])]
SPRING_BOTH = [("spring-core", "6.2.10", True, []), ("spring-jcl", "6.2.10", True, [])]


def _spring(deps):
    return [(f"{SF}:{a}", v, d, p) for a, v, d, p in deps]


def _f(ga, version, hint, fid):
    return Finding(id=fid, kind="library", identifier=ga, version=version, patched_version=hint)


FIND_LIB_T = [_f("example:lib", "1.0", "1.1", "CVE-2026-0001"), _f("example:t", "1.0", "1.1", "CVE-2026-0002")]
FIND_CORE_7 = [_f(f"{SF}:spring-core", "6.2.10", "7.0.3", "CVE-A")]
FIND_CORE_6 = [_f(f"{SF}:spring-core", "6.2.10", "6.2.11, 7.0.3", "CVE-A")]

# name: (files, {module dir: deps}, findings)
CASES = {
    "c_top_single": ({"pom.xml": _pom("dev", deps=_dep("example:lib", "1.0")), "APP/BATCH/pom.xml": BATCH},
                     {".": LIB_T}, FIND_LIB_T),
    "d_top_aggregator": ({"pom.xml": _pom("dev", packaging="pom", modules=("core", "web")),
                          "core/pom.xml": _pom("dev-core", parent=("com.example", "dev", "1.0.0"),
                                               deps=_dep("example:lib", "1.0")),
                          "web/pom.xml": _pom("dev-web", packaging="war", parent=("com.example", "dev", "1.0.0")),
                          "APP/BATCH/pom.xml": BATCH},
                         {".": [], "core": LIB_T, "web": []}, FIND_LIB_T),
    "control-hint6": ({"pom.xml": _pom("app", props=PROP, deps=_dep(f"{SF}:spring-core", "${spring.version}")
                                       + _dep(f"{SF}:spring-jcl", "${spring.version}"))},
                      {".": _spring(SPRING_BOTH)}, FIND_CORE_6),
    "s1": ({"pom.xml": _pom("app", props=PROP, deps=_dep(f"{SF}:spring-core", "${spring.version}")
                            + _dep(f"{SF}:spring-jcl", "${spring.version}"))},
           {".": _spring(SPRING_BOTH)}, FIND_CORE_7),
    "s2": ({"pom.xml": _pom("app", deps=_dep(f"{SF}:spring-core", "6.2.10") + _dep(f"{SF}:spring-jcl", "6.2.10"))},
           {".": _spring(SPRING_BOTH)}, FIND_CORE_7),
    "s3a": ({"pom.xml": _pom("app", dm=BOM.format(v="6.2.10"), deps=_dep(f"{SF}:spring-core") + _dep(f"{SF}:spring-jcl"))},
            {".": _spring(SPRING_BOTH)}, FIND_CORE_7),
    "s3b": ({"pom.xml": _pom("app", props=PROP, dm=BOM.format(v="${spring.version}"),
                             deps=_dep(f"{SF}:spring-core") + _dep(f"{SF}:spring-jcl"))},
            {".": _spring(SPRING_BOTH)}, FIND_CORE_7),
    "s3c": ({"pom.xml": _pom("app", parent=COMPANY, relpath="", deps=_dep(f"{SF}:spring-core") + _dep(f"{SF}:spring-jcl"))},
            {".": _spring(SPRING_BOTH)}, FIND_CORE_7),
}


def run_case(name: str, base: Path) -> dict[str, str]:
    """Writes the case's tree under ``base`` and returns the digests of its inventory JSON, plan JSON and policy hash."""
    files, mods, findings = CASES[name]
    for rel, text in files.items():
        f = base / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    model = ResolvedModel(modules=[
        ModuleResolution(dir=d, group_id="com.example", artifact_id=d.replace("/", "-"), version="1.0.0",
                         dependencies=[ResolvedDep(group_id=ga.split(":")[0], artifact_id=ga.split(":")[1], version=v,
                                                   direct=direct, path=list(path)) for ga, v, direct, path in deps])
        for d, deps in mods.items()])
    cfg = types.SimpleNamespace(remediation=RemediationConfig())
    inv = build_inventory(base, findings, model)
    plan = P.plan_round(base, inv, cfg, Versions(), round=1, source_tree_hash="t" * 64)

    def digest(obj):
        return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    return {"inventory": digest(inv.to_dict()), "plan": digest(plan.to_dict()), "policy": P.policy_hash(cfg)[:16],
            "roots_key": str("roots" in inv.to_dict())}


EXPECTED: dict[str, dict[str, str]] = {
    "c_top_single": {"inventory": "30cc0e2215c7b727", "plan": "042274a8926617f5", "policy": "78f3730346627642",
                     "roots_key": "False"},
    "control-hint6": {"inventory": "9a0a20b7206b4b9e", "plan": "20b4492248ccfaa5", "policy": "78f3730346627642",
                      "roots_key": "False"},
    "d_top_aggregator": {"inventory": "4c438e51f5e56972", "plan": "e7a90441bf4573a8", "policy": "78f3730346627642",
                         "roots_key": "False"},
    "s1": {"inventory": "c61bd27a80a06a43", "plan": "44801c9477b5dad0", "policy": "78f3730346627642",
           "roots_key": "False"},
    "s2": {"inventory": "d177d53af76699eb", "plan": "38a644827ab57864", "policy": "78f3730346627642",
           "roots_key": "False"},
    "s3a": {"inventory": "303a54852718d9d6", "plan": "49c9570911da5b1a", "policy": "78f3730346627642",
            "roots_key": "False"},
    "s3b": {"inventory": "90567ac07e7ae1da", "plan": "4c9b55420b0a8d9a", "policy": "78f3730346627642",
            "roots_key": "False"},
    "s3c": {"inventory": "3dc4cb16582015d2", "plan": "a6c534963126d0f4", "policy": "78f3730346627642",
            "roots_key": "False"},
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_a_tree_with_a_top_pom_plans_as_before(tmp_path, name):
    got = run_case(name, tmp_path)
    assert got == EXPECTED[name]
