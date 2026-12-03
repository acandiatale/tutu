"""The class on a failing source line and the library that provides it (docs/INTERFACES.md "v2.1z-dd"): the full
names and imported simple names on the line, API and project classes left out; a declared dependency's jar in the
local repository, read with the bounded archive reader; the bundled-jar inventory."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from sbmig.build.class_provider import (bundled_provider, class_refers, declared_provider, is_api_class,
                                        jar_has_class, line_classes, missing_javax_packages)
from sbmig.core.models import GAV, JarCoordinate

SRC = """package com.x;

import org.springframework.boot.web.servlet.FilterRegistrationBean;
import com.vendor.url.RewriteFilter;
import com.x.web.OwnFilter;

class R {
    Object a = new FilterRegistrationBean<>(new com.opensymphony.module.sitemesh.filter.PageFilter());
    Object b = new FilterRegistrationBean<>(new RewriteFilter()); // new com.other.Commented()
    Object c = new FilterRegistrationBean<>(new OwnFilter("com.str.InString"));
    Object d = new FilterRegistrationBean<>(new jakarta.servlet.Filter() {});
}
"""


def _jar(path: Path, *entries: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for e in entries:
            zf.writestr(e, b"\xca\xfe")
    path.write_bytes(buf.getvalue())
    return path


def test_line_classes_full_names_first_then_imports_without_platform_or_project_classes():
    """Only java. / javax. / jakarta. are skipped by name: Spring's FilterRegistrationBean is a candidate too (the
    evidence decides the owner, see `class_refers`)."""
    own = lambda fq: fq.startswith("com.x.")  # noqa: E731
    frb = "org.springframework.boot.web.servlet.FilterRegistrationBean"
    assert line_classes(SRC, 8, own=own) == ["com.opensymphony.module.sitemesh.filter.PageFilter", frb]
    assert line_classes(SRC, 9, own=own) == [frb, "com.vendor.url.RewriteFilter"]   # the comment is not read
    assert line_classes(SRC, 10, own=own) == [frb]                    # project class; the string is not read
    assert line_classes(SRC, 11, own=own) == [frb]                    # jakarta API
    assert line_classes(SRC, 99) == [] and line_classes("", 1) == []
    assert is_api_class("org.springframework.boot.web.servlet.FilterRegistrationBean") and is_api_class("javax.x.Y")


def test_jar_has_class_reads_entries_and_nested_classes(tmp_path):
    jar = _jar(tmp_path / "a.jar", "com/v/Outer.class", "com/v/Outer$Inner.class")
    assert jar_has_class(jar, "com.v.Outer") is True
    assert jar_has_class(jar, "com.v.Outer.Inner") is True
    assert jar_has_class(jar, "com.v.Other") is False
    bad = tmp_path / "bad.jar"
    bad.write_bytes(b"not a zip")
    assert jar_has_class(bad, "com.v.Outer") is None
    assert jar_has_class(tmp_path / "missing.jar", "com.v.Outer") is None


def test_declared_provider_finds_the_jar_that_holds_the_class(tmp_path):
    repo = tmp_path / "m2"
    _jar(repo / "org/a/lib-a/1.0/lib-a-1.0.jar", "org/a/A.class")
    _jar(repo / "opensymphony/sitemesh/2.4.2/sitemesh-2.4.2.jar", "com/opensymphony/module/sitemesh/filter/PageFilter.class")
    _jar(repo / "org/c/lib-c/3.0/lib-c-3.0.jar", "org/c/C.class")
    deps = [GAV(group_id="org.a", artifact_id="lib-a", version="1.0"),
            GAV(group_id="opensymphony", artifact_id="sitemesh", version="2.4.2"),
            GAV(group_id="org.c", artifact_id="lib-c")]                                # no version: the repo's versions
    g = declared_provider(repo, deps, "com.opensymphony.module.sitemesh.filter.PageFilter")
    assert g is not None and g.coordinates == "opensymphony:sitemesh:2.4.2"
    c = declared_provider(repo, deps, "org.c.C")
    assert c is not None and c.coordinates == "org.c:lib-c:3.0"
    assert declared_provider(repo, deps, "org.none.X") is None
    assert declared_provider(None, deps, "org.a.A") is None
    pom_only = [GAV(group_id="org.a", artifact_id="lib-a", version="1.0", type="pom")]
    assert declared_provider(repo, pom_only, "org.a.A") is None


def test_bundled_provider_uses_the_inventory_and_checks_the_jar(tmp_path):
    _jar(tmp_path / "WEB-INF/lib/sitemesh-2.4.2.jar", "com/opensymphony/module/sitemesh/filter/PageFilter.class")
    j = JarCoordinate(path="WEB-INF/lib/sitemesh-2.4.2.jar", group_id="opensymphony", artifact_id="sitemesh",
                      version="2.4.2", provides=["com.opensymphony.module.sitemesh.filter"])
    assert bundled_provider(tmp_path, [j], "com.opensymphony.module.sitemesh.filter.PageFilter") is j
    assert bundled_provider(tmp_path, [j], "com.opensymphony.module.sitemesh.filter.Missing") is None   # not in the jar
    outside = j.model_copy(update={"path": "../elsewhere/sitemesh-2.4.2.jar"})
    assert bundled_provider(tmp_path, [outside], "com.opensymphony.module.sitemesh.filter.PageFilter") is None


def _class_jar(path: Path, entries: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    path.write_bytes(buf.getvalue())
    return path


def test_class_refers_reads_one_entry_for_the_package_text(tmp_path):
    jar = _class_jar(tmp_path / "a.jar", {"com/v/Old.class": b"\xca\xfe..javax/servlet/Filter..",
                                          "com/v/New.class": b"\xca\xfe..jakarta/servlet/Filter.."})
    refers = tuple(missing_javax_packages("cannot access javax.servlet.Filter"))
    assert refers == (b"javax/servlet/",)
    assert class_refers(jar, "com.v.Old", refers) is True
    assert class_refers(jar, "com.v.New", refers) is False
    assert class_refers(jar, "com.v.Missing", refers) is False
    assert class_refers(tmp_path / "none.jar", "com.v.Old", refers) is None
    assert missing_javax_packages("cannot find symbol") == []


def test_declared_provider_with_evidence_skips_a_jar_that_does_not_refer_to_the_package(tmp_path):
    repo = tmp_path / "m2"
    _class_jar(repo / "org/new/lib/2.0/lib-2.0.jar", {"com/v/F.class": b"jakarta/servlet/"})
    _class_jar(repo / "org/old/lib/1.0/lib-1.0.jar", {"com/v/F.class": b"javax/servlet/"})
    deps = [GAV(group_id="org.new", artifact_id="lib", version="2.0"),
            GAV(group_id="org.old", artifact_id="lib", version="1.0")]
    assert declared_provider(repo, deps, "com.v.F").coordinates == "org.new:lib:2.0"           # no evidence asked
    assert declared_provider(repo, deps, "com.v.F", (b"javax/servlet/",)).coordinates == "org.old:lib:1.0"


def _class_file(name: str, super_name: str) -> bytes:
    """A minimal class file: `name extends super_name`, no members."""
    import struct

    def utf8(s: str) -> bytes:
        b = s.encode()
        return b"\x01" + struct.pack(">H", len(b)) + b
    cp = utf8(name) + b"\x07" + struct.pack(">H", 1) + utf8(super_name) + b"\x07" + struct.pack(">H", 3)
    return (b"\xca\xfe\xba\xbe" + struct.pack(">HHH", 0, 52, 5) + cp
            + struct.pack(">HHHHHHH", 0x21, 2, 4, 0, 0, 0, 0))


def test_a_thin_subclass_is_judged_by_its_supertypes_in_the_same_jar(tmp_path):
    """SiteMesh 2's PageFilter extends SiteMeshFilter and names no javax type itself."""
    from sbmig.build.class_provider import supertypes
    sub = _class_file("com/v/PageFilter", "com/v/SiteMeshFilter")
    assert supertypes(sub) == ["com/v/SiteMeshFilter"] and supertypes(b"junk") == []
    jar = _class_jar(tmp_path / "s.jar", {"com/v/PageFilter.class": sub,
                                          "com/v/SiteMeshFilter.class": b"\xca\xfe..javax/servlet/Filter.."})
    assert class_refers(jar, "com.v.PageFilter", (b"javax/servlet/",)) is True
    jakarta = _class_jar(tmp_path / "j.jar", {"com/v/PageFilter.class": sub,
                                              "com/v/SiteMeshFilter.class": b"\xca\xfe..jakarta/servlet/Filter.."})
    assert class_refers(jakarta, "com.v.PageFilter", (b"javax/servlet/",)) is False
