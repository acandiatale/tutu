"""Fixture corpus sanity: metadata schema (incl. the asserted `expect` block), poms parse, encodings, and
(integration) each fixture builds as-is with its documented JDK; fixtures/libs/install.sh works."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Literal

import pytest
import yaml
from lxml import etree
from pydantic import BaseModel, ConfigDict, Field, field_validator

from sbmig.core.config import load_config
from sbmig.core.models import BlockReason, CaseType

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "fixtures" / "projects"
LIBS = REPO / "fixtures" / "libs"
NS = {"m": "http://maven.apache.org/POM/4.0.0"}
JVM = "/Users/acandiatale/Library/Java/JavaVirtualMachines"

JDK_HOMES = {
    "8": os.environ.get("JAVA8_HOME", f"{JVM}/corretto-1.8.0_362/Contents/Home"),
    "11": os.environ.get("JAVA11_HOME", f"{JVM}/azul-11.0.18/Contents/Home"),
    "18": os.environ.get("JAVA18_HOME", f"{JVM}/corretto-18.0.2/Contents/Home"),
    "21": os.environ.get("JAVA21_HOME", f"{JVM}/corretto-21.0.1/Contents/Home"),
}

HAPPY = ["pure-java", "servlet-tomcat", "spring5-xml", "boot2", "boot3", "msa"]
SCENARIOS = ["boot2-javax-lib", "boot2-javax-lib-optional", "euckr-legacy", "enforcer-java8-werror",
             "missing-artifact", "msa-shared-lib", "boot2-cloud-legacy", "boot2-method-rename", "boot2-hystrix-command",
             "multi-module-merge", "legacy-external-config", "java6-legacy", "multi-module-conflict", "legacy-ibatis",
             "legacy-role-parents", "company-boot-single", "company-spring5-web", "company-servlet-jsp",
             "boot2-rewrite-excluded", "boot2-qlrm-javax", "servlet-webxml-legacy", "servlet-nonstandard-dirs",
             "boot2-fix-failures", "ear-sibling-poms", "servlet-war-overlay", "spring5-security-batch", "ant-webapp",
             "sibling-aggregator-dup", "legacy-external-parent", "filtered-binary-resources",
             "spring5-legacy-startup",                   # v2.1x: the legacy Spring context at conversion time
             "rootless-unlisted-module",                 # 2026-11-02: a lone aggregator beside an unlisted, unlinked pom
             "rootless-parent-linked-module",            # v2.1z-fl: the same tree, the unlisted pom inherits from APP: joined
             "rootless-profile-modules",                 # v2.1z-em: no root pom, APP lists its modules only inside profiles
             "rootless-profile-active",                  # v2.1z-em: `dev` activeByDefault, `always` active
             "hollow-reactor",                          # v2.1z-c: the poms' roots hold no sources (DEV/ + STATIC/ do)
             "servlet-javax-grid",                      # v2.1z-e: a vendor javax library whose -jakarta build is found and applied
             "boot-stray-pom-copy",                     # v2.1z-h: a stray copy of a Boot module in shop-boot/bin (ignored at intake)
             "webapp-bundled-jar",                      # v2.1z-i: an undeclared vendor jar in WEB-INF/lib, wired by sbmig-bundled
             "boot-asis-parent-unpublished",            # v2.1z-ag: the as-is version of the company parent is in no repository
             "adf-jdev",                                # v2.1z-d: an Oracle ADF (JDeveloper) workspace — recognised, sized, stopped
             "fw-direct", "fw-parent", "fw-transitive",  # v2.1z-ak: framework projects, reduced scope jdk-jakarta
             "fw-transitive-note",                       # v2.1z-ak: framework only transitive + transitive: note → full
             "fw-build-error",                           # v2.1z-aw: framework project, the build fails after the conversion
             "fw-pom-ms949",                             # v2.1z-ay: framework project, pom saved as MS949 under a UTF-8 header
             "company-boot-wrap",                        # v2.1z-bf: single-module Boot app, boot_single_module: wrap
             "fw-convert-basic",                         # v2.1z-cl: framework project, framework.mode convert
             "fw-convert-webxml",                        # v2.1z-dm: the same conversion with a web.xml that declares things
             "fw-convert-beans",                         # v2.1z-do: the conversion carries own classes, libraries, beans
             "fw-convert-port",                          # v2.1z-dp: the LLM rewrites the classes left for the framework
             "fw-convert-rootless",                      # v2.1z-dq: the conversion on the company layout, names from APP/pom.xml
             "fw-convert-outside",                       # v2.1z-dq: no service XML / SQL file (forced), sources in DEV/src
             "fw-upgrade-basic",                         # v2.1z-cn: framework project, framework.mode upgrade
             "fw-upgrade-reactor",                       # v2.1z-cn: the upgrade way on a reactor (U3, U5, U7, U14)
             "fw-upgrade-rootless",                      # v2.1z-co: the upgrade way, no root pom (APP/pom.xml)
             "fw-upgrade-profile-modules",               # v2.1z-em: fw-upgrade-rootless, APP lists its modules only in profiles
             "versions-tidy",                            # v2.1z-cq: the version tidy after the build ends partial
             "boot2-multi-nocompile",                    # v2.1z-cr: a reactor that does not compile on JDK 21 (ladder)
             "rootless-eclipse-war",                     # v2.1z-cv: the as-is WAR packaged files no result artifact holds
             "company-eclipse-war",                      # v2.1z-cw: the same project on the company layout, carried whole
             "struts1-webapp",                           # v2.1z-cz: a Struts 1 WAR — recognised, sized, refused at intake
             "struts1-wired",                            # v2.1z-ee: web.xml runs Struts 1, no Struts code of its own — refused
             "company-outside-sources",                  # v2.1z-da: a WAR module built from ../../DEV, normalised first
             "company-outside-sources-undone",           # v2.1z-da: the same with a second jar: the proof fails, undone
             "company-outside-exploded",                 # v2.1z-es: the same build through an exploded web folder
             "company-outside-uncompiled",               # v2.1z-eu: the same shape, the sources do not compile here
             "company-jar-exploded",                     # v2.1z-ew: a jar module, its source folder written as text
             "jdk-tools-jar",                            # v2.1z-fi: the JDK's tools.jar by the path of a developer PC
             "servlet-sitemesh",                         # v2.1z-dd: a web.xml filter's javax library, found from the line
             "servlet-forward-pages",                    # v2.1z-dg: a servlet builds its JSP paths from "/WEB-INF/pages"
             "servlet-jsp-mapping",                      # v2.1z-dh: the project's own servlet is mapped to *.jsp
             "fw-upgrade-decorated",                     # v2.1z-di: the upgrade way with a page decorator and a *.jsp servlet
             "fw-upgrade-txmanagers",                    # v2.1z-dt: two transaction managers, the declaration kept
             "fw-floor-refused",                         # v2.1z-dn: framework below the supported version, refused at analysis
             "fw-floor-refused-convert",                 # v2.1z-dn: the same in mode convert, refused at intake
             "fw-floor-refused-profile",                 # v2.1z-dn: mode convert, a profile doubt, refused after one capture
             "fw-upgrade-beanjava",                      # v2.1z-dv: the upgrade way, then XML beans as Java configuration
             "fw-convert-beanjava",                      # v2.1z-dv: the conversion way, then XML beans as Java configuration
             "spring-xml-beanjava",                      # v2.1z-dv: the full migration, then XML beans as Java configuration
             "spring-xml-beanjava-scan",                 # v2.1z-fj: component scans, aspects and an alias move by rule
             "fw-upgrade-eclipse",                       # v2.1z-ea: the upgrade way on a pom that sets sourceDirectory
             "fw-convert-pom-only",                      # v2.1z-ef: the conversion; APP/BATCH holds only its pom (left out)
             "fw-upgrade-outside-sources",               # v2.1z-es: company-outside-sources as a framework project, upgraded
             "fw-upgrade-bundled-libs"]                  # v2.1z-ex: jar files in WEB-INF/lib, two of them in the repository
NAMES = HAPPY + SCENARIOS
# the fixtures whose replay holds answers of the XML-beans-to-Java step: every *-beanjava one, and the layout fixture
BEANJAVA_FIXTURES = {n for n in NAMES if n.endswith("-beanjava")} | {"fw-upgrade-eclipse", "spring-xml-beanjava-scan"}
CP949_FIXTURES = {"euckr-legacy"}
POM_MS949_FIXTURES = {"fw-pom-ms949"}     # v2.1z-ay: pom.xml saved as MS949 under a UTF-8 declaration
ANT_FIXTURES = {"ant-webapp"}            # v2.1j: build.xml, no pom.xml — the intake synthesizes pom.xml

# (fixture, sub-directory to build, JDK, needs) — mirrors the README of each fixture.
# needs: "libs" = legacy-web-lib installed (tail repo), "ghost" = ghost-lib tail repo, "ms949" = platform encoding,
# "fails" = the as-is Maven build fails by design (v2.1z-i: a jar the IDE build saw, no pom declares) — asserted to fail;
# "noparent" = the as-is parent version is in no repository (v2.1z-ag) — asserted to fail on parent resolution;
# "pdev" = built with -Pdev (v2.1z-em: the modules are listed only inside profiles)
BUILD_MATRIX = [
    ("pure-java", ".", "8", ""),
    ("servlet-tomcat", ".", "8", ""),
    ("spring5-xml", ".", "8", ""),
    ("boot2", ".", "11", ""),
    ("boot3", ".", "21", ""),
    ("msa", "order-service", "11", ""),
    ("msa", "user-service", "21", ""),
    ("multi-module-merge", ".", "11", ""),
    ("legacy-role-parents", ".", "11", ""),
    ("boot2-javax-lib", ".", "11", "libs"),
    ("boot2-javax-lib-optional", ".", "11", "libs"),
    ("euckr-legacy", ".", "8", "ms949"),
    ("enforcer-java8-werror", ".", "8", ""),
    ("missing-artifact", ".", "8", "ghost"),
    ("msa-shared-lib", ".", "18", ""),
    ("boot2-cloud-legacy", ".", "11", ""),
    ("boot2-method-rename", ".", "11", "libs"),
    ("boot2-fix-failures", ".", "11", "libs"),
    ("ear-sibling-poms", "APP/BATCH", "11", ""),           # no root pom: each module builds on its own
    ("servlet-war-overlay", ".", "11", "libs"),
    ("boot2-hystrix-command", ".", "11", ""),
    ("legacy-external-config", ".", "8", ""),
    ("java6-legacy", ".", "8", ""),
    ("multi-module-conflict", ".", "11", ""),
    ("legacy-ibatis", ".", "8", ""),
    ("company-boot-single", ".", "11", ""),
    ("company-boot-wrap", ".", "11", ""),               # v2.1z-bf: the company-boot-single sources before the split
    ("company-spring5-web", ".", "11", ""),
    ("company-servlet-jsp", ".", "8", ""),
    ("boot2-rewrite-excluded", ".", "11", ""),
    ("boot2-qlrm-javax", ".", "11", ""),
    ("servlet-webxml-legacy", ".", "8", ""),
    ("servlet-nonstandard-dirs", ".", "8", ""),
    ("spring5-security-batch", ".", "8", ""),          # round 10: Security 5.7 + Batch 4 + sun.misc Base64, 0 LLM
    ("ant-webapp", ".", "8", "ant"),                   # v2.1j: Ant, no pom.xml; stub jars → no as-is build here
    ("sibling-aggregator-dup", "APP", "8", ""),        # v2.1k: no root pom; APP aggregates ../DEV, ./EAR, ./BATCH
    ("legacy-external-parent", ".", "21", "libs"),    # v2.1l: as-is parent = fixtures/libs/legacy-parent (install.sh first)
    ("filtered-binary-resources", ".", "21", ""),     # v2.1m: filtered resources with a webfont + an unknown .dmdb binary
    ("spring5-legacy-startup", ".", "8", "ms949"),    # v2.1x: Spring 5 XML web app — contextConfigLocation, EUC-KR XML, JNDI, *.do, MS949 sources
    ("rootless-unlisted-module", "APP", "8", ""),      # 2026-11-02: sibling-aggregator-dup + an unlisted APP/TOOLS pom (left out)
    ("rootless-parent-linked-module", "APP", "8", ""),  # v2.1z-fl: APP/TOOLS inherits from APP/pom.xml: joined
    ("rootless-profile-modules", "APP", "8", "pdev"),  # v2.1z-em: APP lists its modules only in profiles: built with -Pdev
    ("rootless-profile-active", "APP", "8", "pdev"),   # v2.1z-em: `always` switches the default `dev` off
    ("hollow-reactor", ".", "8", ""),                  # v2.1z-c: a WAR pom with nothing to compile — the sources sit in DEV/
    ("servlet-javax-grid", ".", "8", "libs"),          # v2.1z-e: grid8 1.0.6 (javax) from fixtures/libs; 2.0.5-jakarta is applied by sbmig
    ("boot-stray-pom-copy", ".", "11", ""),           # v2.1z-h: Boot 2.7 aggregator + shop-boot; shop-boot/bin is a stray copy
    ("webapp-bundled-jar", ".", "11", "fails"),       # v2.1z-i: WEB-INF/lib/acme-seed-1.0.jar is declared by no pom → the
                                                      # as-is Maven build fails by design (`package com.acme.seed does not exist`)
    ("boot-asis-parent-unpublished", ".", "11", "noparent"),   # v2.1z-ag: the parent version exists nowhere → the
                                                      # as-is build fails by design (`Non-resolvable parent POM`)
    ("adf-jdev", "APP", "8", ""),                      # v2.1z-d: APP packages the JDeveloper / ADF workspace in DEV/s10 (nothing to compile)
    ("fw-direct", ".", "8", "libs+ms949"),             # v2.1z-ak: example-fw-core / -web / -parent from fixtures/libs/example-fw;
                                                      # fw-direct has one MS949 source (NoticeText.java)
    ("fw-parent", ".", "8", "libs"),
    ("fw-transitive", ".", "8", "libs"),
    ("fw-transitive-note", ".", "8", "libs"),
    ("fw-build-error", ".", "8", "libs"),              # v2.1z-aw: builds on Java 8; System.runFinalizersOnExit is gone in 21
    ("fw-pom-ms949", ".", "8", "libs"),                # v2.1z-ay: Maven builds the MS949 pom under its UTF-8 header
    ("fw-convert-basic", ".", "8", "convert"),         # v2.1z-cl: the stand-in framework has no activity classes; the
                                                      # conversion never builds the as-is tree (no as-is build here)
    ("fw-convert-webxml", ".", "8", "convert"),        # v2.1z-dm: fw-convert-basic + web.xml declarations (same reason)
    ("fw-convert-beans", ".", "8", "convert"),         # v2.1z-do: fw-convert-basic + own classes and beans (same reason)
    ("fw-convert-port", ".", "8", "convert"),          # v2.1z-dp: own classes on the framework, rewritten by the LLM (same reason)
    ("fw-convert-rootless", "APP", "21", "libs"),      # v2.1z-dq: no activity class of the project: builds as uploaded
    ("fw-convert-outside", "APP", "21", "libs"),       # v2.1z-dq: APP/WEB compiles ../../DEV/src (FwStrings / FwResult only)
    ("fw-upgrade-basic", ".", "8", "libs"),            # v2.1z-cn: classic war on example-fw-core 1.0.0 (javax, Spring 5.3)
    ("fw-upgrade-reactor", ".", "8", "libs"),          # v2.1z-cn: parent pom + jar module + war module on example-fw-core 1.0.0
    ("fw-upgrade-rootless", "APP", "8", "libs"),       # v2.1z-co: no root pom; APP aggregates BATCH, WEB, EAR
    ("fw-upgrade-profile-modules", "APP", "8", "libs+pdev"),   # v2.1z-em: the same, modules only in APP's profiles
    ("versions-tidy", ".", "11", ""),                  # v2.1z-cq: Boot 2.7 reactor with pins above the Boot 4.1 BOM
    ("boot2-multi-nocompile", ".", "8", ""),           # v2.1z-cr: sun.misc.BASE64Encoder in domain: builds on 8 only
    ("rootless-eclipse-war", "APP", "8", ""),          # v2.1z-cv: no root pom; APP aggregates ../DEV (Eclipse-layout WAR)
    ("company-eclipse-war", "APP", "8", ""),           # v2.1z-cw: rootless-eclipse-war under made-up names
    ("struts1-webapp", ".", "8", ""),                  # v2.1z-cz: Struts 1.3.10 WAR on Java 8 (refused at intake)
    ("struts1-wired", ".", "8", ""),                   # v2.1z-ee: two WARs, ActionServlet registered, no Struts code
    ("company-outside-sources", "APP", "8", ""),       # v2.1z-da: APP/WEB compiles and copies ../../DEV
    ("company-outside-sources-undone", "APP", "8", ""),   # v2.1z-da: the same plus a second jar beside the WAR
    ("company-outside-exploded", "APP", "8", ""),      # v2.1z-es: antrun fills an exploded folder, own war execution
    ("company-jar-exploded", "APP", "8", "fails"),    # v2.1z-ew: DEV/lib/example-stamp-1.0.jar, as in the next one
    ("jdk-tools-jar", ".", "8", "fails"),              # v2.1z-fi: Maven refuses the D:/ systemPath (missing on Windows)
    ("company-outside-uncompiled", "APP", "8", "fails"),   # v2.1z-eu: DEV/lib/example-stamp-1.0.jar is declared by no
                                                      # pom → the as-is build fails by design (`package com.example.stamp`)
    ("servlet-sitemesh", ".", "8", ""),                # v2.1z-dd: opensymphony:sitemesh 2.4.2 from Maven Central
    ("servlet-forward-pages", ".", "8", ""),           # v2.1z-dg: VIEWS/ copied to WEB-INF/pages by <targetPath>
    ("servlet-jsp-mapping", ".", "8", ""),             # v2.1z-dh: a project servlet on *.jsp
    ("fw-upgrade-decorated", ".", "8", "libs"),        # v2.1z-di: fw-upgrade-basic + a page decorator + a *.jsp servlet
    ("fw-upgrade-txmanagers", ".", "8", "libs"),       # v2.1z-dt: two transaction managers and a tx:annotation-driven
    ("fw-floor-refused", ".", "8", "libs"),            # v2.1z-dn: example-fw-core 1.0.0, below the supported version
    ("fw-floor-refused-convert", ".", "8", "libs"),    # v2.1z-dn: the same plus a service XML (mode convert)
    ("fw-floor-refused-profile", ".", "8", "libs"),    # v2.1z-dn: the same with ${fw.version} and an inactive profile
    ("fw-upgrade-beanjava", ".", "8", "libs"),         # v2.1z-dv: classic war on example-fw-core 1.0.0 with own beans
    ("fw-convert-beanjava", ".", "8", "convert"),      # v2.1z-dv: the stand-in framework has no activity classes (as above)
    ("spring-xml-beanjava", ".", "8", ""),             # v2.1z-dv: Spring 5 war (WebContent), root context + two bean files
    ("spring-xml-beanjava-scan", ".", "8", ""),        # v2.1z-fj: Spring 5 war, component scans, an aspect, an alias
    ("fw-upgrade-eclipse", "APP", "8", "libs"),        # v2.1z-ea: no root pom, DEV war with sourceDirectory src
    ("fw-convert-pom-only", "DEV", "8", "libs"),       # v2.1z-ef: DEV war with sourceDirectory src (APP/BATCH builds nothing)
    ("fw-upgrade-outside-sources", "APP", "8", "libs"),   # v2.1z-es: APP/WEB compiles and copies ../../DEV
    ("fw-upgrade-bundled-libs", ".", "8", "libs+fails"),   # v2.1z-ex: WEB-INF/lib/commons-csv-1.8.jar is declared by no pom
]
# v2.1z-ak: framework projects in the reduced scope jdk-jakarta — no restructure, no structure review, no LLM answer
# needed (no replay/ dir); their sbmig.e2e.yml sets `framework` besides llm / kb
FRAMEWORK_REDUCED = {"fw-direct", "fw-parent", "fw-transitive", "fw-build-error", "fw-pom-ms949",
                     "fw-upgrade-basic", "fw-upgrade-reactor",   # v2.1z-cn: the reduced plan + transform.framework_upgrade
                     "fw-upgrade-rootless", "fw-upgrade-decorated", "fw-upgrade-txmanagers",
                     "fw-upgrade-beanjava", "fw-upgrade-eclipse", "fw-upgrade-profile-modules",
                     "fw-upgrade-outside-sources", "fw-upgrade-bundled-libs"}
# v2.1z-bi: framework.fix_loop defaults to true; these fixtures pin the conversion-only run with fix_loop: false
FRAMEWORK_OVERRIDES = {"fw-direct": {"artifacts", "fix_loop"}, "fw-parent": {"artifacts", "fix_loop"},
                       "fw-build-error": {"artifacts", "fix_loop"}, "fw-pom-ms949": {"artifacts", "fix_loop"},
                       "fw-transitive": {"artifacts", "recipe_sets", "fix_loop"},             # + servlet_jakarta_10
                       "fw-transitive-note": {"artifacts", "transitive", "fix_loop"}}
# v2.1z-dn: framework projects below the supported framework version: refused before any LLM call (no replay/ dir)
# v2.1z-ee: fixtures refused at intake that keep no replay folder (the run never asks the LLM)
NO_REPLAY = {"struts1-wired"}
FLOOR_OVERRIDES = {"fw-floor-refused": {"framework": {"artifacts", "min_supported_version"}},
                   "fw-floor-refused-convert": {"framework": {"artifacts", "mode", "min_supported_version"}},
                   "fw-floor-refused-profile": {"framework": {"artifacts", "mode", "min_supported_version"}}}
# v2.1z-cl: framework projects handled the conversion way (framework.mode convert): the override names the framework,
# the mode and the company layout with role parents; post_checks name files of the generated project
# (`<project>-boot|domain|service|store/…`), which the as-is tree does not have
CONVERT_OVERRIDES = {n: {"framework": {"artifacts", "mode"},
                         "layout": {"module_dir", "boot_module", "comp_module", "front_module", "boot_as_is"},
                         "artifacts": {"boot_parent", "comp_parent"}} for n in ("fw-convert-basic", "fw-convert-webxml",
                                                                                 "fw-convert-beans", "fw-convert-port",
                                                                                 "fw-convert-rootless",
                                                                                 "fw-convert-outside",
                                                                                 "fw-convert-beanjava",
                                                                                 "fw-convert-pom-only")}
# v2.1z-dp: fw-convert-beans stays the comparison without the LLM step (convert.port: false); fw-convert-port runs it
# with the default
CONVERT_OVERRIDES["fw-convert-beans"]["convert"] = {"port"}
# v2.1z-dq: fw-convert-outside has no framework file and the fixture runner passes no --framework-mode: force always
CONVERT_OVERRIDES["fw-convert-outside"]["convert"] = {"force"}
CONVERT_OVERRIDES["fw-convert-pom-only"]["convert"] = {"force"}          # v2.1z-ef: no framework file either
CONVERT_PORT = {"fw-convert-basic": True, "fw-convert-webxml": True, "fw-convert-beans": False, "fw-convert-port": True,
                "fw-convert-rootless": True, "fw-convert-outside": True, "fw-convert-beanjava": True,
                "fw-convert-pom-only": True}
CONVERT_FORCE = {"fw-convert-outside": "always", "fw-convert-pom-only": "always"}           # every other conversion fixture keeps the default `chosen`
# the generated project's name (camelCase of the root artifactId; v2.1z-dq: of the top pom APP/pom.xml without one)
CONVERT_PROJECTS = {"fw-convert-basic": "shopApp", "fw-convert-webxml": "shopApp", "fw-convert-beans": "shopApp",
                    "fw-convert-port": "deskApp", "fw-convert-rootless": "parcelApp", "fw-convert-outside": "rosterApp",
                    "fw-convert-beanjava": "tripApp", "fw-convert-pom-only": "memoWeb"}
# v2.1z-dq: no pom at the upload root: the names come from this top pom
CONVERT_TOP_POMS = {"fw-convert-rootless": "APP/pom.xml", "fw-convert-outside": "APP/pom.xml"}
# v2.1z-cn: framework projects handled the upgrade way (framework.mode upgrade): the override names the framework, the
# mode and the namespace base; post_checks may name the files the upgrade writes at intake
UPGRADE_OVERRIDES = {n: {"framework": {"artifacts", "mode"}, "upgrade": {"min_version", "xmlns_base"}}
                     for n in ("fw-upgrade-basic", "fw-upgrade-reactor", "fw-upgrade-rootless", "fw-upgrade-decorated",
                               "fw-upgrade-txmanagers", "fw-upgrade-beanjava", "fw-upgrade-eclipse",
                               "fw-upgrade-profile-modules", "fw-upgrade-outside-sources",
                               "fw-upgrade-bundled-libs")}
# v2.1z-fj: what the restructure and the bean step write for this fixture (its post_checks read those files)
BEAN_STEP_GENERATED = {"spring-xml-beanjava-scan": re.compile(
    r"module/boot-jar/src/main/(?:java/com/example/museum/(?:Application|\w+BeanConfig(?:Aliases)?)\.java|"
    r"resources/legacy-config/museum-servlet\.xml)"),
    # a context file that held only a component-scan: the configuration class is written by the bean step
    "company-spring5-web": re.compile(r"shop-boot/src/main/java/com/example/shop/\w+BeanConfig\.java")}
UPGRADE_GENERATED = {"fw-upgrade-beanjava": re.compile(r"src/main/java/com/example/ledger/(?:boot/\w+|\w+Application)\.java"),
                     "fw-upgrade-eclipse": re.compile(r"DEV/(?:src/com/example/ledger/(?:boot/\w+|\w+Application)\.java|"
                                                      r"src/main/resources/(?:applicationContext|action-servlet)\.xml|"
                                                      r"WebContent/META-INF/context\.xml)"),
                     "fw-upgrade-basic": re.compile(r"src/main/(?:resources/application\.properties|"
                                                    r"java/com/example/shop/(?:boot/\w+|\w+Application)\.java)"),
                     "fw-upgrade-reactor": re.compile(r"stock-web/src/main/(?:resources/(?:application\.properties|"
                                                      r"report-servlet\.xml)|java/com/example/stock/(?:boot/\w+|\w+Application)\.java)"),
                     "fw-upgrade-rootless": re.compile(r"APP/WEB/src/main/(?:resources/application\.properties|"
                                                       r"java/com/example/ledger/(?:boot/\w+|\w+Application)\.java)"),
                     "fw-upgrade-profile-modules": re.compile(r"APP/WEB/src/main/(?:resources/application\.properties|"
                                                              r"java/com/example/ledger/(?:boot/\w+|\w+Application)\.java)"),
                     # v2.1z-di: the Tomcat safeguards and the WAR's context.xml
                     "fw-upgrade-decorated": re.compile(r"src/main/(?:resources/application\.properties|"
                                                        r"java/com/example/shop/(?:boot/\w+|\w+Application)\.java|"
                                                        r"webapp/META-INF/context\.xml)"),
                     # v2.1z-es: the application class, and the files the layout normalisation moved from DEV/
                     "fw-upgrade-outside-sources": re.compile(r"APP/WEB/src/main/(?:java/com/example/claims/(?:(?:boot|web)/)?"
                                                              r"\w+\.java|resources/applicationContext\.xml)"),
                     # v2.1z-ex: the copy of example-stamp-1.0.jar that `sbmig-bundled` declares
                     "fw-upgrade-bundled-libs": re.compile(r"lib/example-stamp-1\.0\.jar"),
                     # v2.1z-dt: the application class and the properties with the exclusion line
                     "fw-upgrade-txmanagers": re.compile(r"src/main/(?:resources/application\.properties|"
                                                         r"java/com/example/ledger/(?:boot/\w+|\w+Application)\.java)")}
REQUIRED_KEYS = {
    "case_type": str, "java_version": (str, type(None)), "spring_boot_version": (str, type(None)),
    "spring_version": (str, type(None)), "packaging": str, "libraries": list,
    "optional_artifacts_in_use": list, "main_classes": list,
}
README_BUILD = re.compile(r"mvn -q -DskipTests( -D\S+)* package")
ANT_README_BUILD = re.compile(r"ant( -\S+)* \w+")


# ------------------------------------------------------------------------------------- expected.json schema
class BlockedExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: BlockReason
    artifact: str | None = Field(default=None, pattern=r"^[\w.\-]+:[\w.\-]+$")
    owner_class: str | None = None
    phase: str | None = None


class FileCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    encoding: str = "utf-8"
    contains: str | None = None
    not_contains: str | None = None

    @field_validator("encoding")
    @classmethod
    def _known(cls, v: str) -> str:
        "".encode(v)   # LookupError for unknown codecs
        return v


class PomParentCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    group_id: str | None = None
    artifact_id: str | None = None
    version: str | None = None


class PomDepsCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    artifacts: list[str]


class PomDepsVersionCheck(PomDepsCheck):
    """`pom_dependency_versioned`: declared with a `<version>`, equal to `version` when given (v2.1z-ak)."""
    version: str | None = None


class PomPackagingCheck(BaseModel):
    """`pom_packaging`: the pom's `<packaging>` (absent = jar)."""
    model_config = ConfigDict(extra="forbid")
    path: str
    packaging: Literal["jar", "war", "pom"]


class PomModulesCheck(BaseModel):
    """`pom_module_list`: the exact top-level `<modules>` list (in order unless `any_order`)."""
    model_config = ConfigDict(extra="forbid")
    path: str
    modules: list[str]
    any_order: bool = False


class PathCheck(BaseModel):
    """`file_exists` / `file_absent`: a path (glob allowed) in the *migrated* tree."""
    model_config = ConfigDict(extra="forbid")
    path: str


class FileSameCheck(BaseModel):
    """`file_same_as` (2026-10-23): every file matching `path` in the migrated tree is byte-equal to the as-is
    fixture file `source` (binaries survive the restructure and resource filtering)."""
    model_config = ConfigDict(extra="forbid")
    path: str
    source: str


class ArchiveCheck(BaseModel):
    """`archive_entries` (v2.1z-ak): a built jar / war in the migrated tree; entry-name regexes (full match)."""
    model_config = ConfigDict(extra="forbid")
    path: str
    present: list[str] = Field(default_factory=list)
    absent: list[str] = Field(default_factory=list)

    @field_validator("present", "absent")
    @classmethod
    def _patterns(cls, v: list[str]) -> list[str]:
        for pat in v:
            re.compile(pat)
        return v


class PostCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_decodes_as: FileCheck | None = None
    file_contains: FileCheck | None = None
    file_exists: PathCheck | None = None
    file_absent: PathCheck | None = None
    pom_parent: PomParentCheck | None = None
    pom_dependency_absent: PomDepsCheck | None = None
    pom_dependency_present: PomDepsCheck | None = None
    pom_dependency_unversioned: PomDepsCheck | None = None    # declared without <version> (parent-managed)
    pom_dependency_versioned: PomDepsVersionCheck | None = None   # declared with a <version> (= `version` if given)
    pom_packaging: PomPackagingCheck | None = None
    pom_module_list: PomModulesCheck | None = None
    file_same_as: FileSameCheck | None = None
    archive_entries: ArchiveCheck | None = None


class AdvisoryExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9.\-]*$")
    library: str | None = None
    status: str | None = None
    policy: Literal["guide", "recipe", "off"] | None = None
    recipe_source: Literal["plan", "advisory", "none"] | None = None
    outcome: Literal["replaced", "still-present", "unknown"] | None = None
    replacement: str | None = None
    usage: dict | None = None          # v2.1z-eg: the finding's usage record, compared whole


class HandoverExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes_min: int | None = Field(default=None, ge=0)
    carried_over_min: int | None = Field(default=None, ge=0)
    carried_over_max: int | None = Field(default=None, ge=0)
    parent_before: str | None = None
    parent_after: str | None = None
    java_before: str | None = None
    java_after: str | None = None
    spring_boot_before: str | None = None
    spring_boot_after: str | None = None
    from_here_contains: list[str] = Field(default_factory=list)
    removed_contains: list[str] = Field(default_factory=list)
    added_contains: list[str] = Field(default_factory=list)

    @field_validator("from_here_contains")
    @classmethod
    def _patterns(cls, v: list[str]) -> list[str]:
        for p in v:
            if p.startswith("regex:"):
                re.compile(p[len("regex:"):])
        return v

    @field_validator("removed_contains", "added_contains")
    @classmethod
    def _gavs(cls, v: list[str]) -> list[str]:
        for ga in v:
            assert re.fullmatch(r"[\w.\-]+:[\w.\-]+(:[\w.\-]+)?", ga), ga
        return v


class KBRecipeExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipe: str = Field(pattern=r"^[A-Za-z][\w.]*$")
    options: dict[str, str | int | bool] = Field(default_factory=dict)
    name: str | None = None


class KBExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dir: str = Field(pattern=r"^out/[\w.\-/]+$")
    after: str | None = None                       # v2 reuse scenario: continues the KB this fixture filled
    candidates_min: int | None = Field(default=None, ge=0)
    harvest_candidates_min: int | None = Field(default=None, ge=0)
    recipes: list[KBRecipeExpect] = Field(default_factory=list)
    may_be_empty: bool = False                     # v2.1z-d: a run that stops at analyze (exit 3) writes no KB — the dir may be missing


class PropertiesExpect(BaseModel):
    """Round 8 externalized-config inventory (`scripts/e2e.py evaluate_properties`)."""
    model_config = ConfigDict(extra="forbid")
    external_min: int | None = Field(default=None, ge=0)
    external: list[str] = Field(default_factory=list)
    absent: list[str] = Field(default_factory=list)
    external_in: dict[str, list[str]] = Field(default_factory=dict)   # MSA: service name → its external keys
    written: list[str] = Field(default_factory=list)
    placeholder_file_contains: list[str] = Field(default_factory=list)


class ErrorCaseRecordExpect(BaseModel):
    """One wanted `ErrorCaseRecord` (scripts/e2e.py `evaluate_error_cases`): listed fields must all match one record."""
    model_config = ConfigDict(extra="forbid")
    file: str | None = None
    status: str | None = None
    fix_method: str | None = None
    targeted: bool | None = None
    change_kind: str | None = None
    replace_rule_candidate: bool | None = None
    replace_pairs: list[dict[str, str]] = Field(default_factory=list)
    attempts_min: int | None = Field(default=None, ge=0)
    attempt_outcomes: list[str] = Field(default_factory=list)
    failure_reason: str | None = None
    block_reason: str | None = None

    @field_validator("file", "status", "fix_method", "change_kind", "failure_reason", "block_reason")
    @classmethod
    def _pattern(cls, v: str | None) -> str | None:
        if v and v.startswith("regex:"):
            re.compile(v[len("regex:"):])
        return v


class ErrorCasesExpect(BaseModel):
    """2026-10-23: one record per build error of the run, failures included (`report.error_cases`)."""
    model_config = ConfigDict(extra="forbid")
    min: int | None = Field(default=None, ge=0)
    status: dict[Literal["resolved", "resolved_indirectly", "blocked", "unresolved", "not_visible"], int] = \
        Field(default_factory=dict)
    status_min: dict[Literal["resolved", "resolved_indirectly", "blocked", "unresolved", "not_visible"], int] = \
        Field(default_factory=dict)
    records: list[ErrorCaseRecordExpect] = Field(default_factory=list)
    run_files: list[Literal["error_cases.jsonl", "fix_attempts.jsonl", "error_cases.csv"]] = Field(default_factory=list)
    kb_errors_min: int | None = Field(default=None, ge=0)
    kb_attempts_min: int | None = Field(default=None, ge=0)
    kb_cases_min: int | None = Field(default=None, ge=0)        # case catalog files (2026-10-23)


Mode = Literal["new", "augment", "reuse"]
CaseRef = str                                       # a 10-hex case id or an L2 signature


class ScriptCaseExpect(BaseModel):
    """v2: one case's script attempts in the run (scripts/e2e.py `evaluate_scripts`)."""
    model_config = ConfigDict(extra="forbid")
    case: str | None = Field(default=None, pattern=r"^[0-9a-f]{10}$")
    l2: str | None = None
    modes: list[Mode] | None = None
    outcomes: list[str] = Field(default_factory=list)
    versions: list[int] | None = None
    llm_calls: int | None = Field(default=None, ge=0)


class StoredScriptExpect(BaseModel):
    """v2: `<kb>/scripts/<case_id>/v<N>.meta.json` (+ `v<N>.py`)."""
    model_config = ConfigDict(extra="forbid")
    case: str | None = Field(default=None, pattern=r"^[0-9a-f]{10}$")
    l2: str | None = None
    version: int = Field(ge=1)
    parent: int | None = None
    status: Literal["active", "retired", "quarantined"] | None = None
    successes_min: int | None = Field(default=None, ge=0)
    successes_max: int | None = Field(default=None, ge=0)
    failures_min: int | None = Field(default=None, ge=0)
    failures_max: int | None = Field(default=None, ge=0)
    partials_min: int | None = Field(default=None, ge=0)
    success_projects_min: int | None = Field(default=None, ge=0)
    last_outcome: str | None = None
    code_contains: list[str] = Field(default_factory=list)


class ScriptsExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dir: str | None = Field(default=None, pattern=r"^out/[\w.\-/]+$")
    attempts: dict[Mode, int] = Field(default_factory=dict)
    attempts_min: dict[Mode, int] = Field(default_factory=dict)
    attempts_max: dict[Mode, int] = Field(default_factory=dict)
    reuse_without_llm: bool = False
    cases: list[ScriptCaseExpect] = Field(default_factory=list)
    stored: list[StoredScriptExpect] = Field(default_factory=list)
    versions: dict[CaseRef, int] = Field(default_factory=dict)


class StructureReviewExpect(BaseModel):
    """v2: report.structure_review (scripts/e2e.py `evaluate_structure_review`)."""
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["ok", "issues", "failed", "skipped"] | list[Literal["ok", "issues", "failed", "skipped"]] | None \
        = None
    critical: int | None = Field(default=None, ge=0)
    critical_min: int | None = Field(default=None, ge=0)
    critical_max: int | None = Field(default=None, ge=0)
    warnings_min: int | None = Field(default=None, ge=0)
    warnings_max: int | None = Field(default=None, ge=0)
    issues_contain: list[str] = Field(default_factory=list)
    issues_not_contain: list[str] = Field(default_factory=list)      # v2.1y (E-M5): none may match (same syntax)
    sbmig_check: bool | None = None
    script_status: Literal["ok", "error", "timeout", "rejected", "none"] | None = None
    committed: bool | None = None
    reverted: bool | None = None
    changed_files: list[str] = Field(default_factory=list)
    llm_calls_max: int | None = Field(default=None, ge=0)

    @field_validator("issues_contain", "issues_not_contain")
    @classmethod
    def _patterns(cls, v: list[str]) -> list[str]:
        for pat in v:
            if pat.startswith("regex:"):
                re.compile(pat[len("regex:"):])
        return v


EntryStatus = Literal["open", "pom-verify", "resolved", "blocked", "unresolved", "note"]


class ErrorEntryCaseExpect(BaseModel):
    """v2.1: one case of the run's error list (scripts/e2e.py `evaluate_error_entries` → `cases`)."""
    model_config = ConfigDict(extra="forbid")
    case: str | None = Field(default=None, pattern=r"^[0-9a-f]{10}$")
    l2: str | None = None
    entries_min: int | None = Field(default=None, ge=0)
    status: EntryStatus | None = None
    sources: list[str] | None = None                 # exact sequence of the case's tries (llm-new, kb-script, sbmig-jakarta …)
    sources_contain: list[str] = Field(default_factory=list)
    results: list[str] = Field(default_factory=list)
    versions: list[int] | None = None
    applied: str | None = None
    llm_calls: int | None = Field(default=None, ge=0)
    resolved: str | None = None
    script: str | None = None


class ErrorEntryRecordExpect(BaseModel):
    """v2.1: one wanted ErrorEntry (`records`)."""
    model_config = ConfigDict(extra="forbid")
    file: str | None = None
    status: EntryStatus | None = None
    seen: str | None = None
    tries_min: int | None = Field(default=None, ge=0)
    sources: list[str] | None = None
    results: list[str] = Field(default_factory=list)


class ErrorEntriesExpect(BaseModel):
    """v2.1 (2026-10-27): the run's error list, report.error_entries (scripts/e2e.py `evaluate_error_entries`)."""
    model_config = ConfigDict(extra="forbid")
    min: int | None = Field(default=None, ge=0)
    max: int | None = Field(default=None, ge=0)
    status: dict[EntryStatus, int] = Field(default_factory=dict)
    status_min: dict[EntryStatus, int] = Field(default_factory=dict)
    status_max: dict[EntryStatus, int] = Field(default_factory=dict)
    open_max: int | None = Field(default=None, ge=0)
    seen: dict[str, int] = Field(default_factory=dict)
    seen_min: dict[str, int] = Field(default_factory=dict)
    cases: list[ErrorEntryCaseExpect] = Field(default_factory=list)
    records: list[ErrorEntryRecordExpect] = Field(default_factory=list)
    run_files: list[Literal["errors.jsonl", "errors.md"]] = Field(default_factory=list)
    kb_errors_min: int | None = Field(default=None, ge=0)
    kb_tries_min: int | None = Field(default=None, ge=0)
    kb_cases_min: int | None = Field(default=None, ge=0)


class PackagingMissingExpect(BaseModel):
    """v2.1z-cv: one entry of `report.packaging.missing` (every named field equal; `path` may be `regex:`)."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["class", "resource", "page", "descriptor", "deliverable"] | None = None
    path: str | None = None
    module: str | None = None
    source: str | None = None
    artifact: str | None = None


class PackagingExpect(BaseModel):
    """v2.1z-cv: report.packaging (scripts/e2e.py `evaluate_packaging`); state `absent` = no record."""
    model_config = ConfigDict(extra="forbid")
    state: Literal["ok", "missing", "unknown", "skipped", "absent"] | None = None
    why: str | None = None
    counts: dict[Literal["class", "resource", "page", "descriptor", "deliverable"],
                 # v2.1z-dv: `accounted` = an as-is entry whose file the bean step deleted (moved to Java)
                 dict[Literal["asis", "found", "missing", "accounted"], int]] = Field(default_factory=dict)
    missing_contains: list[PackagingMissingExpect] = Field(default_factory=list)
    missing_absent: list[PackagingMissingExpect] = Field(default_factory=list)
    evidence_contains: list[str] = Field(default_factory=list)
    artifacts_min: dict[Literal["asis", "result"], int] = Field(default_factory=dict)


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    success: bool
    exit_code: Literal[0, 2, 3]
    max_llm_calls: int | None = Field(default=None, ge=0)
    max_duration_s: float | None = Field(default=None, gt=0)
    blocked: list[BlockedExpect] | None = None
    flags: list[str] = Field(default_factory=list)
    forbidden_flags: list[str] = Field(default_factory=list)
    optional_bumped: list[str] = Field(default_factory=list)
    unresolved_max: int | None = Field(default=None, ge=0)
    journal_events: list[dict[str, str | int | bool | None | list[str]]] = Field(default_factory=list)   # list = equal
    journal_events_absent: list[dict[str, str | int | bool | None | list[str]]] = Field(default_factory=list)
    journal_sequence: list[dict[str, str | int | bool | None | list[str]]] = Field(default_factory=list)   # in order
    phases: dict[str, Literal["ok", "FAIL", "skipped", "absent"]] = Field(default_factory=dict)
    post_checks: list[PostCheck] = Field(default_factory=list)
    advisories: list[AdvisoryExpect] = Field(default_factory=list)
    advisories_exact: bool = False
    advisories_absent: list[str] = Field(default_factory=list)
    handover: HandoverExpect | None = None
    followups_contains: list[str] = Field(default_factory=list)
    kb: KBExpect | None = None
    properties: PropertiesExpect | None = None
    error_cases: ErrorCasesExpect | None = None
    error_entries: ErrorEntriesExpect | None = None             # v2.1 (servlet-javax-grid: the `sbmig-jakarta` try)
    structure_review: StructureReviewExpect | None = None       # v2 (flow-v2)
    scripts: ScriptsExpect | None = None                         # v2 (flow-v2)
    packaging: PackagingExpect | None = None                     # v2.1z-cv: the packaging check

    @field_validator("flags", "forbidden_flags", "optional_bumped", "followups_contains")
    @classmethod
    def _patterns(cls, v: list[str]) -> list[str]:
        for p in v:
            if p.startswith("regex:"):
                re.compile(p[len("regex:"):])
        return v


class Expected(BaseModel):
    model_config = ConfigDict(extra="allow")       # services, libraries_modules, source_encoding … are informational
    case_type: str
    java_version: str | None
    spring_boot_version: str | None
    spring_version: str | None
    packaging: Literal["jar", "war", "pom"]
    libraries: list[str]
    optional_artifacts_in_use: list[str]
    main_classes: list[str]
    catalog: list[str] = Field(default_factory=list)
    requires_libs: list[str] = Field(default_factory=list)
    requires_absent: list[str] = Field(default_factory=list)
    expect: Expect


# ------------------------------------------------------------------------------------- helpers
def _expected(name: str) -> dict:
    return json.loads((FIXTURES / name / "expected.json").read_text(encoding="utf-8"))


# v2.1z-es: a pom that is commented out whole on purpose (the run leaves it out); the readers below skip it
UNREADABLE_POMS = {"company-outside-exploded": {"APP/BATCH/pom.xml"}, "company-jar-exploded": {"APP/BATCH/pom.xml"}}


def _poms(name: str) -> list[Path]:
    skip = {FIXTURES / name / rel for rel in UNREADABLE_POMS.get(name, ())}
    return sorted(p for p in (FIXTURES / name).rglob("pom.xml") if "target" not in p.parts and p not in skip)


def test_unreadable_poms_are_there_and_do_not_parse():
    for name, rels in UNREADABLE_POMS.items():
        for rel in rels:
            assert (FIXTURES / name / rel).is_file(), (name, rel)
            with pytest.raises(etree.XMLSyntaxError):
                etree.parse(str(FIXTURES / name / rel))


def _pom_tree(pom: Path):
    """lxml root of a fixture pom; a pom whose bytes do not match its declaration (v2.1z-ay) is read like sbmig does."""
    from sbmig.analyze.pom_parser import pom_encoding, xml_without_declaration
    raw = pom.read_bytes()
    return etree.fromstring(xml_without_declaration(raw.decode(pom_encoding(raw))).encode("utf-8"))


def _declared_deps(pom: Path) -> set[str]:
    root = _pom_tree(pom)
    out = set()
    for dep in root.findall(".//m:dependencies/m:dependency", NS):
        g, a = dep.findtext("m:groupId", namespaces=NS), dep.findtext("m:artifactId", namespaces=NS)
        out.add(f"{g}:{a}")
    return out


def _effective_cfg(name: str):
    extra = FIXTURES / name / "sbmig.e2e.yml"
    paths = [REPO / "config" / "artifacts.local-e2e.yml"] + ([extra] if extra.exists() else [])
    return load_config(*paths, repo_root=REPO)


# ------------------------------------------------------------------------------------- unit checks
def test_all_fixtures_present():
    assert sorted(p.name for p in FIXTURES.iterdir() if p.is_dir()) == sorted(NAMES)
    assert (FIXTURES / "README.md").exists()
    readme = (FIXTURES / "README.md").read_text(encoding="utf-8")
    for name in NAMES:
        assert f"`{name}`" in readme, f"{name} missing from fixtures/projects/README.md"


@pytest.mark.parametrize("name", NAMES)
def test_expected_json_schema(name: str):
    exp = _expected(name)
    model = Expected.model_validate(exp)
    for key, typ in REQUIRED_KEYS.items():
        assert isinstance(exp[key], typ), f"{name}: {key} has wrong type"
    assert exp["case_type"] in {c.value for c in CaseType} - {"unknown"}
    assert all(isinstance(x, str) and x for x in exp["libraries"])
    for ga in exp["optional_artifacts_in_use"]:
        assert ga.count(":") == 1, ga
    declared = set().union(*(_declared_deps(p) for p in _poms(name)))
    assert set(exp["optional_artifacts_in_use"]) <= declared, f"{name}: optional artifact not declared in a pom"
    for fqcn in exp["main_classes"]:
        rel = fqcn.replace(".", "/") + ".java"
        assert list((FIXTURES / name).rglob(rel)), f"{name}: main class {fqcn} not found"
    e = model.expect
    assert e.success == (e.exit_code == 0), f"{name}: success and exit_code disagree"
    if e.blocked:
        assert not e.success, f"{name}: blocked items but success expected"
    for b in e.blocked or []:
        if b.artifact:
            assert b.artifact in declared, f"{name}: blocked artifact {b.artifact} is not declared in a pom"
    for gav in model.requires_libs + model.requires_absent:
        assert gav.count(":") == 2, gav


@pytest.mark.parametrize("name", NAMES)
def test_poms_parse_and_readme(name: str):
    poms = _poms(name)
    assert poms or name in ANT_FIXTURES
    assert not (name in ANT_FIXTURES and poms), f"{name}: an Ant fixture has no pom.xml (the intake writes it)"
    for pom in poms:
        root = _pom_tree(pom) if name in POM_MS949_FIXTURES else etree.parse(str(pom)).getroot()
        assert root.tag == "{http://maven.apache.org/POM/4.0.0}project"
        assert root.findtext("m:artifactId", namespaces=NS)
    readme = (FIXTURES / name / "README.md").read_text(encoding="utf-8")
    assert (ANT_README_BUILD if name in ANT_FIXTURES else README_BUILD).search(readme) and "JAVA_HOME=" in readme, \
        f"{name}: README lacks the as-is build command"
    java_files = list((FIXTURES / name).rglob("*.java"))
    limit = 10 if name in SCENARIOS else 12       # scenario fixtures: ≤ 10 Java files
    # v2.1z-do: the carry of a project's own code needs a project's worth of classes behind its XML beans
    limit = {"fw-convert-beans": 30}.get(name, limit)
    assert 0 < len(java_files) <= limit, f"{name}: {len(java_files)} java files"
    assert not list((FIXTURES / name).rglob("target")), f"{name}: stray target/ directory"


@pytest.mark.parametrize("name", NAMES)
def test_post_check_paths_exist_in_fixture(name: str):
    """Every post_check names a file that exists in the as-is fixture (layout-independent `**` globs) — except
    `module/<comp-jar|boot-jar>/pom.xml`, which the restructure phase creates (single jar → comp-jar + boot-jar), and
    the `application.properties` that receives the externalized-config placeholders (round 8: boot-jar; round 9: an
    MSA service's own `<service>/src/main/resources/application.properties`). Company-layout fixtures (round 9c,
    COMPANY_OVERRIDES): a path inside a role module the restructure creates (`<name>-boot|back|front/…`) must name an
    as-is file by its basename — except the module poms and the generated `*Application.java`."""
    aid = COMPANY_NAMES.get(name, "shop")
    roles = re.compile(rf"(?:{re.escape(aid)})-(?:boot|back|front)/(.+)") if name in COMPANY_OVERRIDES else None
    generated = re.compile(rf"{re.escape(CONVERT_PROJECTS[name])}-(?:boot|domain|service|store)/.+") \
        if name in CONVERT_PROJECTS else None
    for check in Expected.model_validate(_expected(name)).expect.post_checks:
        for kind, spec in check.model_dump(exclude_none=True).items():
            if kind in ("file_exists", "file_absent", "archive_entries"):   # the migrated tree / its build output
                continue
            if generated and generated.fullmatch(spec["path"]):
                continue                  # v2.1z-cl: a file of the generated project, written at intake
            if generated and spec["path"] == "pom.xml" and name in CONVERT_TOP_POMS:
                assert not (FIXTURES / name / "pom.xml").exists(), name
                continue                  # v2.1z-dq: no as-is root pom; the generated project's root pom
            if name in UPGRADE_GENERATED and UPGRADE_GENERATED[name].fullmatch(spec["path"]):
                continue                  # v2.1z-cn: written by the framework upgrade at intake
            if name in BEAN_STEP_GENERATED and BEAN_STEP_GENERATED[name].fullmatch(spec["path"]):
                continue                  # v2.1z-fj
            if kind == "file_same_as":
                assert (FIXTURES / name / spec["source"]).is_file(), f"{name}: file_same_as source {spec['source']}"
                if roles and roles.fullmatch(spec["path"]):
                    continue              # v2.1z-cw: a copy under another name (the declared context) names its source
            m = roles.fullmatch(spec["path"]) if roles and not (FIXTURES / name / spec["path"]).exists() else None
            if m:
                base = m.group(1).rsplit("/", 1)[-1]
                # generated by the restructure: module poms, the Application, WebXmlRegistrations (2026-10-23) and the
                # boot application.properties that receives web.xml's session-timeout
                # and the class that keeps the embedded Tomcat's response open after a forward (v2.1z-dd), and the
                # one that lets a project servlet take *.jsp (v2.1z-dh)
                if base not in ("pom.xml", "*Application.java", "WebXmlRegistrations.java", "application.properties",
                                "KeepResponseOpenAfterForward.java", "JspServletMappingForProject.java"):
                    assert list((FIXTURES / name).rglob(base)), f"{name}: {kind} {spec['path']}: no as-is {base}"
                continue
            if spec["path"] == "pom.xml" and {"aggregator-generated", "pom-synthesized"} & set(Expected.model_validate(
                    _expected(name)).expect.flags):
                continue                  # 2026-10-23: the root pom is generated at intake (sibling poms, no root);
                                          # v2.1j: synthesized from build.xml (Ant)
            if spec["path"].startswith("../"):
                # the run directory's files beside the migrated project/ (v2.1z-co: the delivered patch and diff view)
                assert spec["path"] in ("../report.md", "../errors.md", "../changes.patch", "../codediff/index.json",
                                        "../upgrade/items.json", "../logs/removed-jars.json",
                                        "../convert/carry.json", "../convert/queue.json",
                                        "../convert/summary.json", "../report.json", "../journal.jsonl",
                                        "../sbmig.log", "../beanjava/record.json"), spec["path"]
                continue
            if re.fullmatch(r"module/(comp|boot)-jar/pom\.xml", spec["path"]):
                assert (FIXTURES / name / "pom.xml").exists()
                continue
            if re.fullmatch(r"(module/boot-jar|[\w.\-]+)/src/main/resources/application\.properties", spec["path"]) and \
                    (_expected(name).get("expect") or {}).get("properties"):
                continue                  # placeholder target: boot-jar, or an MSA service's own file (round 9)
            hits = list((FIXTURES / name).glob(spec["path"]))
            assert hits, f"{name}: {kind} path {spec['path']} matches nothing in the as-is fixture"
            if kind == "file_decodes_as" and spec.get("contains"):
                for h in hits:                   # the as-is file already satisfies the check
                    assert spec["contains"] in h.read_bytes().decode(spec["encoding"])


@pytest.mark.parametrize("name", sorted(CP949_FIXTURES))
def test_cp949_sources_are_not_utf8(name: str):
    files = list((FIXTURES / name).rglob("*.java"))
    assert files
    korean = re.compile(r"[가-힣]")
    for f in files:
        raw = f.read_bytes()
        with pytest.raises(UnicodeDecodeError):
            raw.decode("utf-8")
        text = raw.decode("cp949")
        assert korean.search(text), f"{f.name}: no Korean text"
    pom = (FIXTURES / name / "pom.xml").read_text(encoding="utf-8")
    assert "<project.build.sourceEncoding>" not in pom and "<encoding>" not in pom
    assert "안녕하세요" in (FIXTURES / name / "src/main/java/com/example/greeting/Greeting.java").read_bytes() \
        .decode("cp949")


@pytest.mark.parametrize("name", sorted(POM_MS949_FIXTURES))
def test_ms949_pom_under_a_utf8_declaration(name: str):
    """v2.1z-ay: the pom says UTF-8, its Korean text is MS949 (within EUC-KR); a strict XML reader refuses it."""
    raw = (FIXTURES / name / "pom.xml").read_bytes()
    assert raw.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")
    assert raw.decode("cp949") == raw.decode("euc_kr")
    text = raw.decode("cp949")
    assert "<name>인사말 모듈</name>" in text and "<!-- 인사말 모듈:" in text and "<description>사내 프레임워크" in text
    with pytest.raises(etree.XMLSyntaxError):
        etree.fromstring(raw)


# v2.1x: spring5-legacy-startup keeps ONE package in MS949 (com/example/shop/notice/*.java) next to UTF-8 sources — the
# restructure must write project.build.sourceEncoding for it (D-M7); every other source of the corpus is UTF-8
MIXED_ENCODING_FILES = {"spring5-legacy-startup": "com/example/shop/notice/",
                        "fw-direct": "com/example/fwapp/web/NoticeText.java"}     # v2.1z-ak: MS949, no sourceEncoding


@pytest.mark.parametrize("name", [n for n in NAMES if n not in CP949_FIXTURES])
def test_other_sources_are_utf8(name: str):
    skip = MIXED_ENCODING_FILES.get(name, "")
    for f in (FIXTURES / name).rglob("*.java"):
        if skip and skip in f.as_posix():
            f.read_bytes().decode("cp949")
            continue
        f.read_bytes().decode("utf-8")


def test_base_config_has_exactly_8_optionals():
    cfg = load_config(REPO / "config" / "artifacts.local-e2e.yml", repo_root=REPO)
    assert len(cfg.artifacts.optional) == 8
    assert "com.company.legacy:legacy-web-lib" not in {s.key for s in cfg.artifacts.optional}


# v2.1z-cv: fixtures that set the packaging check's mode (boot3: `always`, so a standard layout is compared too)
PACKAGING_OVERRIDES = {"boot3": "always"}
OVERRIDES = {   # fixture → (top-level keys of its sbmig.e2e.yml besides llm / kb, legacy-web-lib version)
    "boot2-javax-lib-optional": ({"artifacts"}, "2.0.0"),
    "boot2-method-rename": ({"artifacts"}, "3.0.0"),
    "boot2-fix-failures": ({"artifacts"}, "3.0.0"),
}
# 2026-10-22: openrewrite.exclusions only — directories the recipes must not see (E13 / E14 cases)
REWRITE_ONLY_OVERRIDES = {"boot2-rewrite-excluded": {"**/vendor/**", "**/repository/**"}}
# round 9c: company-layout fixtures — the override sets the company layout keys back (config/artifacts.local-e2e.yml
# pins the pre-9c layout for the older fixtures) and adds the role parents (artifacts.boot_parent / comp_parent)
COMPANY_OVERRIDES = {name: {"layout": {"module_dir", "boot_module", "comp_module", "front_module", "boot_as_is"},
                            "artifacts": {"boot_parent", "comp_parent"}}
                     for name in ("legacy-role-parents", "company-boot-single", "company-spring5-web",
                                  "company-servlet-jsp", "servlet-webxml-legacy", "servlet-nonstandard-dirs",
                                  "ear-sibling-poms", "servlet-war-overlay", "ant-webapp", "sibling-aggregator-dup",
                                  "legacy-external-parent", "filtered-binary-resources", "spring5-legacy-startup",
                                  "rootless-unlisted-module", "rootless-parent-linked-module",
                                  "rootless-profile-modules", "rootless-profile-active",
                                  "hollow-reactor", "adf-jdev",
                                  "servlet-javax-grid", "boot-stray-pom-copy", "webapp-bundled-jar",
                                  "boot-asis-parent-unpublished", "company-boot-wrap", "versions-tidy",
                                  "boot2-multi-nocompile", "company-eclipse-war", "struts1-webapp", "struts1-wired",
                                  "company-outside-sources", "company-outside-exploded",
                                  "company-outside-sources-undone", "servlet-sitemesh", "servlet-forward-pages",
                                  "servlet-jsp-mapping", "company-outside-uncompiled",
                                  "company-jar-exploded")}
# v2.1z-bf: the wrap variant keeps the earlier treatment of a single-module Boot app (the default is split)
COMPANY_OVERRIDES["company-boot-wrap"]["layout"] = COMPANY_OVERRIDES["company-boot-wrap"]["layout"] | {"boot_single_module"}
NON_DEFAULT_LAYOUT = {("company-boot-wrap", "boot_single_module"): "wrap"}
# v2.1j: no sha1 lookup on Maven Central during e2e; v2.1z-aj: Ant is refused by default, the fixture switches the synthesis on
COMPANY_OVERRIDES["ant-webapp"]["intake"] = {"ant_to_maven", "jar_lookup"}
COMPANY_OVERRIDES["legacy-external-parent"]["artifacts"] = {"boot_parent", "comp_parent", "optional"}   # v2.1n trigger

COMPANY_NAMES = {"servlet-webxml-legacy": "legacy", "servlet-nonstandard-dirs": "ndirs", "ear-sibling-poms": "portal",
                 "servlet-war-overlay": "board", "ant-webapp": "ant-webapp",   # root artifactId (= `{name}`) when
                 "sibling-aggregator-dup": "dup", "legacy-external-parent": "extparent",      # it is not `shop`
                 "filtered-binary-resources": "binres", "rootless-unlisted-module": "dup",
                 "rootless-parent-linked-module": "dup", "hollow-reactor": "hollow",
                 "rootless-profile-modules": "profmods-web",      # the generated aggregator takes the WAR's artifactId
                 "rootless-profile-active": "profmods-web",
                 "adf-jdev": "adf-web",       # the generated aggregator takes the WAR's artifactId
                 "servlet-javax-grid": "gridapp", "webapp-bundled-jar": "vault", "versions-tidy": "notes",
                 "boot2-multi-nocompile": "billing-parent", "company-eclipse-war": "tally",
                 "struts1-webapp": "notice-board", "struts1-wired": "order-desk",
                 "company-outside-sources": "billing", "company-outside-sources-undone": "billing",
                 "company-outside-exploded": "shop", "company-outside-uncompiled": "desk-web",
                 "company-jar-exploded": "shop",
                 "servlet-sitemesh": "gallery", "servlet-forward-pages": "pagesite",
                 "servlet-jsp-mapping": "jspsite"}
# v2 reuse scenario (2026-10-26): pure-java stores the JAXB fix script, java6-legacy runs it again without an LLM call
SHARED_KB = {"pure-java": "out/e2e/kb-jaxb", "java6-legacy": "out/e2e/kb-jaxb"}
LLM_KB = {"llm", "kb"}                              # v2: every fixture replays its LLM answers into its own KB
# v2.1z-dv: fixtures whose run would reach the step that rewrites XML bean definitions as Java configuration with
# something to ask; they switch it off (`beanjava: {enabled: false}`) so that they keep showing the run without it
BEANJAVA_OFF = {"company-eclipse-war", "rootless-eclipse-war", "company-outside-sources", "company-outside-exploded",
                "company-jar-exploded", "fw-convert-beans",
                "fw-convert-outside", "fw-convert-port", "fw-convert-rootless", "fw-upgrade-basic",
                "fw-upgrade-decorated", "fw-upgrade-reactor", "fw-upgrade-rootless", "fw-upgrade-txmanagers",
                "spring5-legacy-startup", "spring5-xml", "fw-convert-pom-only", "fw-upgrade-profile-modules",
                "fw-upgrade-outside-sources", "fw-upgrade-bundled-libs"}


def _plain_keys(name: str) -> set[str]:
    """The keys of a fixture's sbmig.e2e.yml that every override test leaves aside: llm, kb, the beanjava pin and the
    normalisation's limit (v2.1z-fb: 0 in the fixture whose single lost jar must put everything back)."""
    return LLM_KB | ({"beanjava"} if name in BEANJAVA_OFF else set()) \
        | ({"normalize"} if name == "company-outside-sources-undone" else set())
# v2.1z-e: fixtures that switch the jakarta build discovery off (their local libs hold jakarta builds the `sbmig-jakarta`
# pre-try would apply; they keep the "LLM declines → BLOCKED external_javax_api" path under test)
DISCOVERY_OFF_OVERRIDES = {"boot2-javax-lib"}


def test_fixture_config_override_keeps_8_optionals():
    from sbmig.core.config import LayoutConfig

    overrides = sorted(p.parent.name for p in FIXTURES.glob("*/sbmig.e2e.yml"))
    assert overrides == sorted(NAMES)                                   # v2: every fixture has its llm / kb block
    company = LayoutConfig()                                       # the company layout = the code defaults
    for name, keys in COMPANY_OVERRIDES.items():
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert {k: set(v) for k, v in raw.items() if k not in _plain_keys(name)} == keys, name
        cfg = _effective_cfg(name)
        for key in keys["layout"]:
            want = NON_DEFAULT_LAYOUT.get((name, key), getattr(company, key))
            assert getattr(cfg.layout, key) == want, (name, key)
        assert cfg.layout.module_path("boot", "shop") == "shop-boot", name
        assert cfg.artifacts.mandatory_target == "root", name
        assert cfg.artifacts.role_parents and len(cfg.artifacts.optional) == 8, name
        assert cfg.artifacts.boot_parent.key == cfg.artifacts.parent.key          # local stand-in: the same parent
        assert cfg.artifacts.comp_parent.key == cfg.artifacts.parent.key
        named = FIXTURES / name / "pom.xml"
        if name in ANT_FIXTURES:                   # v2.1j: `{name}` = the build.xml project name (synthesized pom)
            assert etree.parse(str(FIXTURES / name / "build.xml")).getroot().get("name") == COMPANY_NAMES[name]
            continue
        if not named.exists():                     # no root pom (ear-sibling-poms, sibling-aggregator-dup): `{name}`
            from sbmig.analyze.aggregator import plan_aggregator
            from sbmig.analyze.analyzer import PathView

            plan = plan_aggregator(PathView(FIXTURES / name))  # the intake aggregator's name (EAR, `-ear` dropped)
            assert plan is not None and plan.name == COMPANY_NAMES[name], name
            continue
        assert etree.parse(str(named)).getroot().findtext("m:artifactId", namespaces=NS) == \
            COMPANY_NAMES.get(name, "shop")
    base = load_config(REPO / "config" / "artifacts.local-e2e.yml", repo_root=REPO).layout
    assert (base.module_dir, base.boot_module, base.front_module, base.boot_as_is) == ("module", "boot-jar", None, "layout")
    from sbmig.core.config import OpenRewriteConfig

    for name, extra in REWRITE_ONLY_OVERRIDES.items():
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert set(raw) - LLM_KB == {"openrewrite"} and set(raw["openrewrite"]) == {"exclusions"}, name
        cfg = _effective_cfg(name)
        assert len(cfg.artifacts.optional) == 8, name
        excl = cfg.openrewrite.exclusions
        assert set(OpenRewriteConfig().exclusions) <= set(excl), name   # lists replace: the defaults are repeated
        assert extra <= set(excl), name
    for name, (top, legacy_version) in OVERRIDES.items():
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert set(raw) - LLM_KB == top and set(raw["artifacts"]) == {"optional"}, name
        cfg = _effective_cfg(name)
        keys = {s.key: s.version for s in cfg.artifacts.optional}
        assert len(cfg.artifacts.optional) == 8, name
        assert keys["com.company.legacy:legacy-web-lib"] == legacy_version, name
        assert "org.slf4j:slf4j-api" not in keys, name
    first, *rest = (yaml.safe_load((FIXTURES / n / "sbmig.e2e.yml").read_text(encoding="utf-8"))["artifacts"]["optional"]
                    for n in OVERRIDES)
    for other in rest:                                                               # same list, other version
        assert [dict(x, version=None) for x in first] == [dict(x, version=None) for x in other]
    for name in DISCOVERY_OFF_OVERRIDES:
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert set(raw) - LLM_KB == {"libraries"} and raw["libraries"] == {"discover_jakarta_builds": False}, name
        cfg = _effective_cfg(name)
        assert cfg.libraries.discover_jakarta_builds is False and len(cfg.artifacts.optional) == 8, name
    for name, keys in FRAMEWORK_OVERRIDES.items():                  # v2.1z-ak: `framework` only, besides llm / kb
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        extra = {"report"} if name in POM_MS949_FIXTURES else set()  # v2.1z-ay: its report is the Korean guide
        assert set(raw) - LLM_KB == {"framework"} | extra and set(raw["framework"]) == keys, name
        cfg = _effective_cfg(name)
        assert cfg.framework.enabled and cfg.framework.matches("com.example.fw", "example-fw-core"), name
        assert len(cfg.artifacts.optional) == 8, name
    forms = {tuple(yaml.safe_load((FIXTURES / n / "sbmig.e2e.yml").read_text(encoding="utf-8"))["framework"]["artifacts"])
             for n in FRAMEWORK_OVERRIDES}
    assert {("example-fw-core",), ("com.example.fw:example-fw-core",)} <= forms     # both pattern forms are exercised
    assert _effective_cfg("fw-transitive-note").framework.transitive == "note"
    assert all(_effective_cfg(n).framework.transitive == "apply" for n in FRAMEWORK_REDUCED)
    assert all(_effective_cfg(n).framework.fix_loop is False for n in FRAMEWORK_OVERRIDES)
    company = LayoutConfig()
    for name, keys in CONVERT_OVERRIDES.items():                    # v2.1z-cl: the conversion way
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert {k: set(v) for k, v in raw.items() if k not in _plain_keys(name)} == keys, name
        cfg = _effective_cfg(name)
        assert cfg.framework.mode == "convert" and cfg.convert.enabled, name
        assert cfg.convert.port is CONVERT_PORT[name], name
        assert cfg.convert.force == CONVERT_FORCE.get(name, "chosen") and cfg.convert.carry_own, name
        assert cfg.framework.matches("com.example.fw", "example-fw-core") and cfg.framework.display_name() == "Example"
        assert all(v == "" for v in cfg.convert.versions.values()), name     # looked up in the repository set
        for key in keys["layout"]:
            assert getattr(cfg.layout, key) == getattr(company, key), (name, key)
        assert cfg.artifacts.role_parents and len(cfg.artifacts.optional) == 8, name
        assert cfg.artifacts.boot_parent.key == cfg.artifacts.comp_parent.key == cfg.artifacts.parent.key, name
    for name, keys in UPGRADE_OVERRIDES.items():                    # v2.1z-cn: the upgrade way
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert {k: set(v) for k, v in raw.items() if k not in _plain_keys(name)} == keys, name
        cfg = _effective_cfg(name)
        assert cfg.framework.mode == "upgrade" and cfg.upgrade.available(), name
        assert cfg.framework.matches("com.example.fw", "example-fw-core") and cfg.framework.display_name() == "Example"
        assert cfg.upgrade.version == "" and all(v == "" for v in cfg.upgrade.versions.values()), name
        assert cfg.upgrade.min_version == "2.0.0", name                   # the stand-in's Boot line starts there
        assert cfg.upgrade.xmlns_base.startswith("http://www.example.invalid/"), name
        assert len(cfg.artifacts.optional) == 8, name
    for name, keys in FLOOR_OVERRIDES.items():                      # v2.1z-dn: the framework floor
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert {k: set(v) for k, v in raw.items() if k not in LLM_KB} == keys, name
        cfg = _effective_cfg(name)
        assert cfg.framework.min_supported_version == "2" and cfg.framework.display_name() == "Example", name
        assert cfg.framework.mode == ("convert" if "mode" in keys["framework"] else "upgrade"), name
        assert not cfg.upgrade.available(), name                     # the default way runs as reduced
        assert len(cfg.artifacts.optional) == 8, name
    for name, mode in PACKAGING_OVERRIDES.items():                  # v2.1z-cv: the packaging check's mode only
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert set(raw) - LLM_KB == {"packaging_check"} and raw["packaging_check"] == {"mode": mode}, name
        assert _effective_cfg(name).packaging_check.mode == mode, name
    plain = set(NAMES) - set(OVERRIDES) - set(COMPANY_OVERRIDES) - set(REWRITE_ONLY_OVERRIDES) - DISCOVERY_OFF_OVERRIDES \
        - set(FRAMEWORK_OVERRIDES) - set(CONVERT_OVERRIDES) - set(UPGRADE_OVERRIDES) - set(PACKAGING_OVERRIDES) \
        - set(FLOOR_OVERRIDES)
    for name in plain:                                              # nothing but the replayed LLM and the own KB
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        assert set(raw) - (_plain_keys(name) - LLM_KB) == LLM_KB, name
        assert len(_effective_cfg(name).artifacts.optional) == 8, name
    for name in NAMES:                                              # v2.1z-dv: the step's switch, pinned or default
        raw = yaml.safe_load((FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8"))
        text = (FIXTURES / name / "sbmig.e2e.yml").read_text(encoding="utf-8")
        if name in BEANJAVA_OFF:
            assert raw["beanjava"] == {"enabled": False} and "this fixture shows the run without it" in text, name
        else:
            assert "beanjava" not in raw, name
        assert _effective_cfg(name).beanjava.enabled is (name not in BEANJAVA_OFF), name


@pytest.mark.parametrize("name", NAMES)
def test_v2_replayed_llm_into_its_own_kb(name: str):
    """v2 (2026-10-26): every fixture replays its LLM answers (`replay/llm-NNN.json`) with the fake provider and writes
    its KB under out/ — its own `out/e2e/kb-<fixture>`, except the reuse pair that shares one (`kb.after`) — the same dir
    its `expect.kb` reads (scripts/e2e.py clears it before the run). Never the repo's kb/ or kb-v2/."""
    cfg = _effective_cfg(name)
    assert cfg.llm.provider == "fake"
    assert cfg.llm.base_url == f"replay:fixtures/projects/{name}/replay"
    assert cfg.resolve_path(cfg.llm.base_url[len("replay:"):]) == FIXTURES / name / "replay"
    exp = Expected.model_validate(_expected(name)).expect
    assert exp.kb is not None and cfg.kb.dir == exp.kb.dir == SHARED_KB.get(name, f"out/e2e/kb-{name}")
    assert cfg.kb_dir.resolve() not in ((REPO / "kb").resolve(), (REPO / "kb-v2").resolve())
    assert (exp.kb.after is not None) == (name == "java6-legacy")
    # v2.1z-d: a fixture that stops at analyze or intake (exit 3: adf-jdev, struts1-webapp, struts1-wired) never reaches the structure
    # review — no block to assert;
    # v2.1z-ak: a reduced-scope framework run plans no review at all (asserted by journal_events_absent instead)
    assert exp.scripts is not None and (exp.structure_review is not None or exp.exit_code == 3
                                        or name in FRAMEWORK_REDUCED)
    if name in FRAMEWORK_REDUCED:
        assert exp.structure_review is None and {"event": "structure_review"} in exp.journal_events_absent, name


def _replay(name: str) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((FIXTURES / name / "replay").glob("llm-*.json"))]


# a build-error case id is sha1(L2)[:10]; a completion case of an end-of-life library is eol-<library>-<sha1(L2)[:10]>
CASE_ID = r"(?:eol-[a-z0-9-]+-)?[0-9a-f]{10}"
CASE_MATCH = re.compile(rf"^case: (?:{CASE_ID}|\(\?:{CASE_ID}(?:\|{CASE_ID})+\))$")


@pytest.mark.parametrize("name", NAMES)
def test_v2_replay_entries_are_valid_answers(name: str):
    """llm-001 answers the structure review (one call, a readable `<review>`; a `<script>` only for critical issues);
    every other entry answers fix-script requests of the case(s) its `match` names (`case: <sha1(L2)[:10]>`) with
    `<analysis>` + a `<script>` that passes sbmig's static check — or, deliberately, only an `<analysis>` (no fix)."""
    from sbmig.fix.script_protocol import parse_script_response
    from sbmig.review.parse import parse_review_answer
    from sbmig.script import check_script

    entries = _replay(name)
    # v2.1z-dv: answers of the step that rewrites XML bean definitions as Java configuration (fixtures *-beanjava)
    bean = [e for e in entries if e.get("replay_role") == "beanjava"]
    for e in bean:
        _check_beanjava_answer(name, e)
    entries = [e for e in entries if e.get("replay_role") != "beanjava"]
    assert bool(bean) == (name in BEANJAVA_FIXTURES), name
    # v2.1z-ak: no review planned, the build passes after the recipes; v2.1z-aw: no fix loop either: no answer
    # v2.1z-dn: refused at intake or analysis before any LLM call: no answer either
    if name in FRAMEWORK_REDUCED or name in FLOOR_OVERRIDES:
        assert not entries and Expected.model_validate(_expected(name)).expect.max_llm_calls == len(bean), name
        return
    # v2.1z-ee: refused at intake with no answer kept for `intake.struts1_policy: continue`
    if name in NO_REPLAY:
        exp = Expected.model_validate(_expected(name)).expect
        assert not entries and exp.exit_code == 3 and exp.max_llm_calls == 0, name
        return
    assert entries and entries[0]["replay_role"] == "structure_review" and "match" not in entries[0]
    rv = parse_review_answer(entries[0]["response"])
    assert rv.ok and entries[0]["note"], name
    assert bool(rv.script) == bool(rv.critical), name                   # a script only for critical issues
    if rv.script:
        assert check_script(rv.script) == [], name
    for e in entries[1:]:
        if e["replay_role"] == "port":                # v2.1z-dp: answers of the port step (fixture fw-convert-port)
            _check_port_answer(name, e)
            continue
        assert e["replay_role"] == "fix" and CASE_MATCH.match(e["match"]) and e["note"], (name, e.get("match"))
        parsed = parse_script_response(e["response"])
        assert parsed.analysis and not parsed.warnings, (name, e["match"])
        if parsed.code:
            assert check_script(parsed.code) == [], (name, e["match"])
        else:
            assert "<script>" not in e["response"], (name, e["match"])


# v2.1z-dp: a port answer is matched by the first line of the port step's user message
PORT_MATCH = re.compile(r"^\^port: (?:[a-z]\w*\\\.)+[A-Z]\w*\$$")
PORT_FILE = re.compile(r'<file path="([^"]+)">\n(.*?)\n</file>', re.S)


def _check_port_answer(name: str, e: dict) -> None:
    """One replayed answer of the port step: `^port: <FQN>$`, a note, and either only `<blocked>` or the class file
    at its package path (helper files at theirs) with no framework import; at most 8 assumption lines."""
    assert name in PORT_FIXTURES and PORT_MATCH.match(e["match"]) and e["note"], (name, e.get("match"))
    fqn = e["match"][len("^port: "):-1].replace("\\.", ".")
    text = e["response"]
    if text.lstrip().startswith("<blocked>"):
        assert text.strip().endswith("</blocked>") and "<file" not in text and "\n" not in text.strip(), e["match"]
        return
    files = dict(PORT_FILE.findall(text))
    assert fqn.replace(".", "/") + ".java" in files and len(files) <= 9, (e["match"], sorted(files))
    for path, body in files.items():
        pkg = re.search(r"^package ([\w.]+);", body, re.M)
        assert pkg and path == pkg.group(1).replace(".", "/") + "/" + path.rsplit("/", 1)[-1], path
        assert re.search(rf"\b(?:class|interface|enum|record) {re.escape(path.rsplit('/', 1)[-1][:-5])}\b", body), path
        assert "javax." not in body and "__SBMIG_MASKED_SECRET__" not in body, path
    m = re.search(r"<assumptions>\n(.*?)\n</assumptions>", text, re.S)
    lines = m.group(1).splitlines() if m else []
    assert len(lines) <= 8 and all(0 < len(x) <= 300 for x in lines), e["match"]


PORT_FIXTURES = {"fw-convert-port", "fw-convert-outside"}
BEANJAVA_MATCH = re.compile(r"^\^beanjava: [\w/-]+(?:\\\.[\w-]+)*\\\.xml\$$")


def _check_beanjava_answer(name: str, e: dict) -> None:
    """v2.1z-dv: a beanjava answer names its XML file in `match` (`^beanjava: <escaped path>$`, the first line of the
    step's question) and is one or two fenced Java files, the first the `<Stem>BeanConfig` class with `@Configuration`,
    in the format `sbmig.beanjava.answer.parse_answer` reads."""
    from sbmig.beanjava.answer import parse_answer
    from sbmig.beanjava.model import XmlFile

    assert name in BEANJAVA_FIXTURES and BEANJAVA_MATCH.match(e["match"]) and e["note"], (name, e.get("match"))
    xml = e["match"][len("^beanjava: "):-1].replace("\\.", ".")
    assert any((FIXTURES / name).rglob(xml.rsplit("/", 1)[-1])), xml
    ans = parse_answer(e["response"], XmlFile(path=xml, app="", module=""))
    assert ans.status == "ok" and 1 <= len(ans.files) <= 2, (name, e["match"], ans.reason)
    main, body = next(iter(ans.files.items()))
    assert main.endswith("BeanConfig.java") and "@Configuration" in body, (name, main)
    for path, text in ans.files.items():
        pkg = re.search(r"^package ([\w.]+);", text, re.M)
        assert pkg and path.endswith("/" + pkg.group(1).replace(".", "/") + "/" + path.rsplit("/", 1)[-1]), path
        assert "@ImportResource" not in text and "@ComponentScan" not in text and "javax.servlet" not in text, path


def test_port_replay_shapes():
    """v2.1z-dp: fw-convert-port's replay holds the shapes its README names, in the order the step asks them: one
    answer per class, two for the class whose first answer still imports the framework and for the class whose first
    answer does not compile (served in file order), one `<blocked>`, one `<registration>`, one helper file."""
    entries = _replay("fw-convert-port")[1:]
    by = {}
    for e in entries:
        by.setdefault(e["match"], []).append(e["response"])
    fq = lambda n: "^port: " + n.replace(".", "\\.") + "$"                       # noqa: E731
    mask, status, invoice = (by[fq("com.example.desk." + n)] for n in ("service.MaskingService",
                                                                      "support.StatusReporter",
                                                                      "support.InvoiceNumberer"))
    assert len(mask) == 1 and 'path="com/example/desk/service/TextMask.java"' in mask[0]
    assert mask[0].count("\n", mask[0].index("<assumptions>"), mask[0].index("</assumptions>")) == 3
    assert len(status) == 2 and "import com.example.fw.core.FwResult;" in status[0] and "com.example.fw" not in status[1]
    assert len(invoice) == 2 and ".padStart(" in invoice[0] and ".padStart(" not in invoice[1]
    assert by[fq("com.example.desk.support.AuditBridge")][0].startswith("<blocked>")
    assert "<registration>" in by[fq("com.example.desk.web.LoginCheckHook")][0]
    for cls in ("support/AuditReport", "web/MaskedUserResolver"):          # never asked: no answer for them
        assert not any(cls.replace("/", "\\.") in m for m in by), cls
    src = FIXTURES / "fw-convert-port" / "src/main/java/com/example/desk"
    assert "import javax.servlet.http.HttpServletRequest;" in (src / "web/MaskedUserResolver.java").read_text()
    assert "com.example.fw" not in (src / "support/AuditReport.java").read_text()


def test_convert_top_pom_fixtures():
    """v2.1z-dq: the two conversion fixtures without a root pom: the upload root holds no pom.xml, APP/pom.xml is the one
    top pom (it aggregates WEB) and its groupId / artifactId give the generated project's names; fw-convert-rootless
    holds framework files (a service XML, a SQL file), fw-convert-outside none at all."""
    from sbmig.analyze.aggregator import top_poms
    from sbmig.analyze.analyzer import PathView

    for name, top in CONVERT_TOP_POMS.items():
        d = FIXTURES / name
        assert not (d / "pom.xml").exists(), name
        assert [tp.path for tp in top_poms(PathView(d))] == [top], name
        root = etree.parse(str(d / top)).getroot()
        assert [m.text for m in root.iterfind("m:modules/m:module", NS)] == ["WEB"], name
        gid, aid = root.findtext("m:groupId", namespaces=NS), root.findtext("m:artifactId", namespaces=NS)
        project = CONVERT_PROJECTS[name]
        assert aid.split("-")[0] + "App" == project and gid == "com.example." + aid.split("-")[0], name
        assert {"top pom " + top} == {e["names_from"] for e in Expected.model_validate(_expected(name)).expect
                                      .journal_events if e.get("event") == "framework_converted"}, name
        for f in ("DB/01-schema.sql", "STATIC/index.html", "STATIC/css/common.css"):
            assert (d / f).is_file(), (name, f)
    framework_files = lambda d: [p for p in d.rglob("*") if p.name.endswith(("-service.xml", ".example_sql"))]  # noqa
    assert len(framework_files(FIXTURES / "fw-convert-rootless")) == 2
    assert framework_files(FIXTURES / "fw-convert-outside") == []
    assert "example-fw-core" in (FIXTURES / "fw-convert-outside/APP/WEB/pom.xml").read_text(encoding="utf-8")


def test_convert_pom_only_fixture():
    """v2.1z-ef: no pom at the upload root; DEV/pom.xml (war, `sourceDirectory` src, one class) and APP/BATCH/pom.xml,
    whose folder holds only the pom, an Eclipse `.project` and an empty source folder with a `.gitkeep`. The BATCH pom
    is left out of the top poms (never touched), so the conversion takes its names from DEV/pom.xml."""
    from sbmig.analyze.aggregator import plan_aggregator, pom_only_left_out, top_poms
    from sbmig.analyze.analyzer import PathView
    from sbmig.loop.convert import read_names

    d = FIXTURES / "fw-convert-pom-only"
    ws = PathView(d)
    assert not (d / "pom.xml").exists()
    batch = sorted(p.relative_to(d / "APP/BATCH").as_posix() for p in (d / "APP/BATCH").rglob("*") if p.is_file())
    assert batch == [".project", "pom.xml", "src/main/java/.gitkeep"]
    assert [t.path for t in top_poms(ws)] == ["DEV/pom.xml"] and pom_only_left_out(ws) == ["APP/BATCH/pom.xml"]
    names, problem, source = read_names(ws)
    assert (names.group_id, names.artifact_id, problem, source) == ("com.example.memo", "memo-web", "",
                                                                    "top pom DEV/pom.xml")
    plan = plan_aggregator(ws)
    assert plan.modules == ["DEV"] and plan.pom_only == ["APP/BATCH/pom.xml"] and plan.excluded == []
    assert "<sourceDirectory>src</sourceDirectory>" in (d / "DEV/pom.xml").read_text(encoding="utf-8")
    exp = Expected.model_validate(_expected("fw-convert-pom-only")).expect
    assert {"top pom DEV/pom.xml"} == {e["names_from"] for e in exp.journal_events
                                       if e.get("event") == "framework_converted"}
    assert [e["poms"] for e in exp.journal_events if e.get("event") == "pom_only_left_out"] == [["APP/BATCH/pom.xml"]]


def test_outside_replay_shapes():
    """v2.1z-dq: fw-convert-outside's port answers: exactly the two classes of DEV/src that import the framework, one
    answer each, both clean; the six other classes and the backup copy are never asked. The backup NameUtil under
    DEV/backup/src differs from the DEV/src one the compiler execution builds: the WAR module compiles DEV/src, so no
    folder is inferred and the backup is never looked at (expected.json pins that no row and no file names it)."""
    src = FIXTURES / "fw-convert-outside" / "DEV/src"
    users = sorted(p.relative_to(src).with_suffix("").as_posix().replace("/", ".") for p in src.rglob("*.java")
                   if "import com.example.fw." in p.read_text(encoding="utf-8"))
    assert users == ["com.example.roster.support.BadgePrinter", "com.example.roster.support.HealthProbe"]
    assert len(list(src.rglob("*.java"))) - len(users) >= 5
    entries = _replay("fw-convert-outside")[1:]
    fq = lambda n: "^port: " + n.replace(".", "\\.") + "$"                       # noqa: E731
    assert sorted(e["match"] for e in entries) == sorted(fq(u) for u in users)
    for e in entries:
        assert "com.example.fw" not in e["response"] and "<blocked>" not in e["response"], e["match"]
    pom = (FIXTURES / "fw-convert-outside/APP/WEB/pom.xml").read_text(encoding="utf-8")
    assert "<compileSourceRoot>${DIR_SRC}</compileSourceRoot>" in pom and "<DIR_SRC>${DIR_DEV}/src</DIR_SRC>" in pom
    backup = FIXTURES / "fw-convert-outside/DEV/backup/src/com/example/roster/util/NameUtil.java"
    real = src / "com/example/roster/util/NameUtil.java"
    assert backup.read_bytes() != real.read_bytes() and "OLD-BACKUP" in backup.read_text(encoding="utf-8")
    assert "package com.example.roster.util;" in backup.read_text(encoding="utf-8")


def _run_script(code: str, root: Path, errors: list[dict]):
    from sbmig.script import ScriptRunner

    class _WS:
        pass

    ws = _WS()
    ws.root = root
    cfg = load_config(REPO / "config" / "artifacts.local-e2e.yml", repo_root=REPO)
    return ScriptRunner(cfg).run(ws, code, errors=errors)


def _fix_codes(name: str, case: str) -> list[str]:
    from sbmig.fix.script_protocol import parse_script_response

    return [parse_script_response(e["response"]).code for e in _replay(name)[1:] if case in e["match"]]


CLIENT_IP_L2 = "compile|cannot_find_symbol|com.company.legacy.web.LegacyRequestHelper.clientIp"   # signature rules 2
CLIENT_IP_CASE = "21175ead2d"          # sha1(CLIENT_IP_L2)[:10]; rules 1 had "compile|cannot_find_symbol|clientIp" = 8bb4fd4a4a


def _client_ip_errors(root: Path) -> list[dict]:
    out = []
    for rel in ("src/main/java/com/example/members/web/ClientIpFilter.java",
                "src/main/java/com/example/members/web/MemberController.java"):
        rows = (root / rel).read_text(encoding="utf-8").split("\n")
        line = next(i + 1 for i, r in enumerate(rows) if "LegacyRequestHelper.clientIp(" in r)
        out.append({"file": rel, "line": line, "message": "cannot find symbol", "kind": "compile",
                    "symbol": "method clientIp(HttpServletRequest)", "signature_generic": CLIENT_IP_L2})
    return out


def test_method_rename_script_renames_every_call_site(tmp_path: Path):
    """boot2-method-rename: one script for the case renames the call on every reported line of both files (a case =
    one L2 across files: one LLM call) and leaves the "member-api.clientIp" constant alone."""
    import hashlib

    assert hashlib.sha1(CLIENT_IP_L2.encode()).hexdigest()[:10] == CLIENT_IP_CASE
    name = "boot2-method-rename"
    root = tmp_path / name
    shutil.copytree(FIXTURES / name, root)
    (code,) = _fix_codes(name, CLIENT_IP_CASE)
    res = _run_script(code, root, _client_ip_errors(root))
    assert res.status == "ok" and len(res.changed_files) == 2, res
    for rel in ("ClientIpFilter.java", "MemberController.java"):
        text = (root / "src/main/java/com/example/members/web" / rel).read_text(encoding="utf-8")
        assert "LegacyRequestHelper.remoteClientIp(" in text and "LegacyRequestHelper.clientIp(" not in text
    assert '"member-api.clientIp"' in (root / "src/main/java/com/example/members/web/ClientIpFilter.java").read_text()
    again = _run_script(code, root, _client_ip_errors_after(root))
    assert again.status == "ok" and again.changed_files == []           # idempotent


def _client_ip_errors_after(root: Path) -> list[dict]:
    return [{"file": "src/main/java/com/example/members/web/ClientIpFilter.java", "line": 1, "kind": "compile",
             "message": "cannot find symbol", "signature_generic": CLIENT_IP_L2}]


def test_fix_failures_replay_v1_too_narrow_v2_augments(tmp_path: Path):
    """boot2-fix-failures (augment scenario): v1 (new) is an exact replace written for `clientIp(request)`, so only
    ClientIpFilter changes (partial); v2 (augment of v1) renames the call on every reported line — both files."""
    name = "boot2-fix-failures"
    v1, v2 = _fix_codes(name, CLIENT_IP_CASE)
    assert v1 != v2 and "LegacyRequestHelper.clientIp(request)" in v1
    for code, changed in ((v1, 1), (v2, 2)):
        root = tmp_path / f"run-{changed}"
        shutil.copytree(FIXTURES / name, root)
        res = _run_script(code, root, _client_ip_errors(root))
        assert res.status == "ok" and len(res.changed_files) == changed, res
    exp = Expected.model_validate(_expected(name)).expect
    case = next(c for c in exp.scripts.cases if c.l2 == CLIENT_IP_L2)
    assert case.modes == ["new", "augment"] and case.versions == [1, 2]
    assert [s.parent for s in exp.scripts.stored] == [None, 1]


def test_multi_module_conflict_script_patches_the_kept_copy(tmp_path: Path):
    """multi-module-conflict: the script adds farewell(String) — the method only the dropped `web` copy had — to the
    kept Shared.java; a copy that has it already stays as it is (here: the as-is tree holds both copies)."""
    name = "multi-module-conflict"
    rel = "src/main/java/com/example/shop/shared/Shared.java"
    root = tmp_path / name
    shutil.copytree(FIXTURES / name, root)
    (code,) = _fix_codes(name, "72b586c8d0")           # sha1("compile|cannot_find_symbol|farewell")[:10]
    res = _run_script(code, root, [])
    assert res.status == "ok" and res.changed_files == [f"core/{rel}"], res
    kept = (root / "core" / rel).read_text(encoding="utf-8")
    assert "public static String farewell(String name)" in kept and "public static String greet(String name)" in kept
    assert (root / "web" / rel).read_bytes() == (FIXTURES / name / "web" / rel).read_bytes()


def test_reuse_pair_shares_the_jaxb_case():
    """The reuse scenario: pure-java's JAXB case (L2 `compile|package_does_not_exist|jakarta.xml.bind`) is answered by
    a script; java6-legacy has no answer for it — its expectation is a reuse of the stored version without an LLM call."""
    jaxb = "7a52b1cea8"
    assert _fix_codes("pure-java", jaxb) and not _fix_codes("java6-legacy", jaxb)
    exp = Expected.model_validate(_expected("java6-legacy")).expect
    assert exp.kb.after == "pure-java" and exp.scripts.reuse_without_llm and exp.scripts.attempts["reuse"] == 1
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("sbmig_e2e_order", REPO / "scripts" / "e2e.py")
    e2e = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = e2e                                        # dataclasses resolve their module
    spec.loader.exec_module(e2e)
    order = e2e.discover_fixtures()
    assert order.index("pure-java") < order.index("java6-legacy")       # the KB is filled before it is reused


def test_optional_artifacts_cover_config():
    used: dict[str, set[str]] = {}
    for name in NAMES:
        optional = {s.key for s in _effective_cfg(name).artifacts.optional}
        for ga in _expected(name)["optional_artifacts_in_use"]:
            assert ga in optional, f"{name}: {ga} is not an optional artifact in its effective e2e config"
            used.setdefault(ga, set()).add(name)
    fixtures_with_optional = {n for names in used.values() for n in names}
    assert len(fixtures_with_optional) >= 3
    for ga in ("org.apache.commons:commons-lang3", "com.google.guava:guava", "org.projectlombok:lombok",
               "com.fasterxml.jackson.core:jackson-databind", "commons-io:commons-io",
               "com.company.legacy:legacy-web-lib"):
        assert ga in used, f"{ga} not exercised by any fixture"


@pytest.mark.parametrize("variant", ["boot2-javax-lib-optional", "boot2-method-rename", "boot2-fix-failures"])
def test_javax_lib_variants_share_sources(variant: str):
    """The variants differ from boot2-javax-lib only in their sbmig.e2e.yml (optional legacy-web-lib version) and
    their replayed LLM answers (replay/)."""
    a, b = FIXTURES / "boot2-javax-lib", FIXTURES / variant

    def sources(d: Path) -> list[str]:
        return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()
                      and p.relative_to(d).parts[0] != "replay" and p.name != "sbmig.e2e.yml")
    assert sources(a) == sources(b)
    for rel in sources(a):
        if rel.endswith((".java", ".xml", ".yml")):
            assert (a / rel).read_bytes() == (b / rel).read_bytes(), rel
    src = (a / "src/main/java/com/example/members/web/MemberController.java").read_text(encoding="utf-8")
    assert "new LegacyRequestHelper(http)" in src and "LegacyRequestHelper.clientIp(http)" in src
    assert "import javax.servlet.http.HttpServletRequest;" in src


def test_framework_fixtures_share_their_trees():
    """v2.1z-ak: fw-transitive-note is the fw-transitive tree (only sbmig.e2e.yml / expected.json / README / replay
    differ); fw-parent has fw-direct's Java sources and JSP. Every fw fixture has a javax JSP and javax servlet code."""
    def tree(d: Path, sub: str = "") -> dict[str, bytes]:
        return {p.relative_to(d).as_posix(): p.read_bytes() for p in (d / sub).rglob("*") if p.is_file()
                and p.relative_to(d).parts[0] not in ("replay",)
                and p.name not in ("sbmig.e2e.yml", "expected.json", "README.md")}
    assert tree(FIXTURES / "fw-transitive") == tree(FIXTURES / "fw-transitive-note")
    direct, parent = tree(FIXTURES / "fw-direct", "src/main/java"), tree(FIXTURES / "fw-parent", "src/main/java")
    ms949 = "src/main/java/com/example/fwapp/web/NoticeText.java"     # fw-direct only: the MS949 source
    assert ms949 in direct and ms949 not in parent
    assert parent and {k: v for k, v in direct.items() if k != ms949} == parent
    raw = (FIXTURES / "fw-direct" / ms949).read_bytes()
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")
    text = raw.decode("cp949")
    assert '"안녕하세요, 공지사항입니다"' in text and "// 긴급 공지" in text and "enum 등급" in text
    assert "import javax.servlet.http.HttpServletRequest;" in text and "fromRequest(HttpServletRequest req)" in text
    # the expected result: the same MS949 bytes with only the import moved to jakarta (compared byte for byte)
    want = (FIXTURES / "fw-direct" / "expected-migrated" / "NoticeText.java.ms949").read_bytes()
    assert want == raw.replace(b"import javax.servlet.http.", b"import jakarta.servlet.http.")
    pom = (FIXTURES / "fw-direct" / "pom.xml").read_text(encoding="utf-8")
    assert "<project.build.sourceEncoding>" not in pom and "<encoding>" not in pom
    assert _effective_cfg("fw-transitive").framework.recipe_sets == ["jdk21", "jakarta", "servlet_jakarta_10"]
    for name in set(FRAMEWORK_OVERRIDES) - {"fw-build-error", "fw-pom-ms949"}:   # plain jars without servlet
        jsp = (FIXTURES / name / "src/main/webapp/index.jsp").read_text(encoding="utf-8")
        assert 'import="javax.servlet.http.HttpSession"' in jsp and "javax.servlet.http.Cookie[]" in jsp, name
        declared = _declared_deps(FIXTURES / name / "pom.xml")
        assert "javax.servlet:javax.servlet-api" in declared, name
        assert ("com.example.fw:example-fw-core" in declared) == (name == "fw-direct"), name
        assert ("com.example.fw:example-fw-web" in declared) == name.startswith("fw-transitive"), name
    parent = etree.parse(str(FIXTURES / "fw-parent" / "pom.xml")).getroot().find("m:parent", NS)
    assert parent is not None and parent.findtext("m:artifactId", namespaces=NS) == "example-fw-parent"


def test_required_libs_exist_in_fixtures_libs():
    versions = {}
    for pom in LIBS.glob("legacy-web-lib/v*/pom.xml"):
        root = etree.parse(str(pom)).getroot()
        g, a, v = (root.findtext(f"m:{t}", namespaces=NS) for t in ("groupId", "artifactId", "version"))
        assert pom.parent.name == f"v{v}"
        versions[f"{g}:{a}:{v}"] = pom
    assert set(versions) == {f"com.company.legacy:legacy-web-lib:{v}" for v in ("1.0.0", "2.0.0", "3.0.0")}
    for pom in LIBS.glob("legacy-base-web/v*/pom.xml"):        # 2026-10-23: the WAR that servlet-war-overlay overlays
        root = etree.parse(str(pom)).getroot()
        g, a, v = (root.findtext(f"m:{t}", namespaces=NS) for t in ("groupId", "artifactId", "version"))
        assert pom.parent.name == f"v{v}" and root.findtext("m:packaging", namespaces=NS) == "war"
        versions[f"{g}:{a}:{v}"] = pom
    assert "install_lib \"$LIBS/legacy-base-web/v1.0.0\"" in (LIBS / "install.sh").read_text(encoding="utf-8")
    for pom in LIBS.glob("example-fw/*/v*/pom.xml"):           # v2.1z-ak: the framework stand-in (jar, jar, pom)
        root = etree.parse(str(pom)).getroot()
        g, a, v = (root.findtext(f"m:{t}", namespaces=NS) for t in ("groupId", "artifactId", "version"))
        assert pom.parent.name == f"v{v}" and pom.parent.parent.name == a and g == "com.example.fw"
        assert f'install_lib "$LIBS/example-fw/{a}/v{v}"' in (LIBS / "install.sh").read_text(encoding="utf-8")
        versions[f"{g}:{a}:{v}"] = pom
    # 1.0.0 = the classic line; 2.0.0 = the stand-in for the framework's Spring Boot line (docs/FW-UPGRADE.md)
    assert {k for k in versions if k.startswith("com.example.fw:")} == {
        f"com.example.fw:example-fw-{x}:{v}" for x in ("core", "web", "parent") for v in ("1.0.0", "2.0.0")}
    for src in LIBS.glob("example-fw/*/v1.0.0/**/*.java"):       # no javax / jakarta in the classic line's API
        assert not re.search(r"\b(javax|jakarta)\.", src.read_text(encoding="utf-8")), src
    for name in NAMES:
        for gav in _expected(name).get("requires_libs", []):
            assert gav in versions, f"{name}: {gav} has no source under fixtures/libs"
    v1 = (LIBS / "legacy-web-lib/v1.0.0/src/main/java/com/company/legacy/web/LegacyRequestHelper.java").read_text()
    v2 = (LIBS / "legacy-web-lib/v2.0.0/src/main/java/com/company/legacy/web/LegacyRequestHelper.java").read_text()
    v3 = (LIBS / "legacy-web-lib/v3.0.0/src/main/java/com/company/legacy/web/LegacyRequestHelper.java").read_text()
    assert "import javax.servlet.http.HttpServletRequest;" in v1
    assert "import jakarta.servlet.http.HttpServletRequest;" in v2
    assert "import jakarta.servlet.http.HttpServletRequest;" in v3
    for src in (v1, v2, v3):
        assert "public LegacyRequestHelper(HttpServletRequest request)" in src
        assert "public String requestKey()" in src and "public boolean isAjax()" in src
    for src in (v1, v2):
        assert "public static String clientIp(HttpServletRequest req)" in src
    # 3.0.0: clientIp renamed to remoteClientIp (static + instance), no alias left behind
    assert "public static String remoteClientIp(HttpServletRequest req)" in v3 and "public String remoteClientIp()" in v3
    assert not re.search(r"\bString clientIp\(", v3)
    masking = [(LIBS / f"legacy-web-lib/v{v}/src/main/java/com/company/legacy/web/MaskingUtils.java").read_bytes()
               for v in ("2.0.0", "3.0.0")]
    assert masking[0] == masking[1]
    assert "legacy-web-lib/v3.0.0" in (LIBS / "install.sh").read_text()
    assert os.access(LIBS / "install.sh", os.X_OK) and os.access(LIBS / "ghost-lib/make-repo.sh", os.X_OK)
    assert "ghost-lib" not in (LIBS / "install.sh").read_text()   # must never be installed


def test_build_matrix_matches_fixtures():
    assert {n for n, _, _, _ in BUILD_MATRIX} == set(NAMES)


# ------------------------------------------------------------------------------------- integration
def _mvn() -> str:
    mvn = shutil.which("mvn") or ("/opt/homebrew/bin/mvn" if Path("/opt/homebrew/bin/mvn").exists() else None)
    if not mvn:
        pytest.skip("mvn not on PATH")
    return mvn


def _java_home(jdk: str) -> str:
    jh = JDK_HOMES[jdk]
    if not Path(jh, "bin", "java").exists():
        pytest.skip(f"JDK {jdk} not found at {jh} (set JAVA{jdk}_HOME)")
    return jh


@pytest.fixture(scope="session")
def libs_repo(tmp_path_factory) -> Path:
    """fixtures/libs installed into a throwaway local repository (used as a tail repo or full local repo)."""
    _mvn()
    _java_home("8")
    _java_home("21")
    repo = tmp_path_factory.mktemp("libs-repo")
    cp = subprocess.run(["bash", str(LIBS / "install.sh"), str(repo)], check=False, capture_output=True, text=True, timeout=900)
    assert cp.returncode == 0, cp.stdout[-3000:] + cp.stderr[-3000:]
    return repo


@pytest.fixture(scope="session")
def ghost_repo(tmp_path_factory) -> Path:
    _java_home("8")
    repo = tmp_path_factory.mktemp("ghost-repo")
    cp = subprocess.run(["bash", str(LIBS / "ghost-lib" / "make-repo.sh"), str(repo)], check=False, capture_output=True,
                        text=True, timeout=300)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    return repo


def _build(src: Path, jdk: str, extra_args: list[str] = (), extra_env: dict | None = None,
           goal: str = "package") -> subprocess.CompletedProcess:
    env = {**os.environ, "JAVA_HOME": _java_home(jdk), **(extra_env or {})}
    return subprocess.run([_mvn(), "-q", "-B", "-DskipTests", *extra_args, goal], check=False, cwd=src, env=env,
                          capture_output=True, text=True, timeout=900)


def _ghost_cleanup():
    """A failed resolution leaves *.lastUpdated markers in ~/.m2 — remove them (never a real jar)."""
    d = Path.home() / ".m2/repository/com/company/nonexistent/ghost-lib/1.2.3"
    if d.exists() and not list(d.glob("*.jar")):
        shutil.rmtree(d.parents[1], ignore_errors=True)


@pytest.mark.integration
@pytest.mark.parametrize("name,subdir,jdk,needs", BUILD_MATRIX,
                         ids=[f"{n}-{d}-jdk{j}".replace("-.-", "-") for n, d, j, _ in BUILD_MATRIX])
def test_fixture_builds_as_is(name: str, subdir: str, jdk: str, needs: str, tmp_path: Path, request):
    if needs == "ant":
        pytest.skip(f"{name}: Ant project without pom.xml and with stub jars — no as-is Maven build")
    if needs == "convert":
        pytest.skip(f"{name}: the stand-in framework has no activity classes — no as-is Maven build")
    _mvn()
    _java_home(jdk)
    src = tmp_path / name
    shutil.copytree(FIXTURES / name, src, ignore=shutil.ignore_patterns("target"))
    args: list[str] = []
    env: dict = {}
    if "libs" in needs.split("+"):
        args.append(f"-Dmaven.repo.local.tail={request.getfixturevalue('libs_repo')}")
    elif needs == "ghost":
        args.append(f"-Dmaven.repo.local.tail={request.getfixturevalue('ghost_repo')}")
    if "ms949" in needs.split("+"):
        env["JAVA_TOOL_OPTIONS"] = "-Dfile.encoding=MS949"
    if "pdev" in needs.split("+"):   # v2.1z-em: the modules are listed only inside the profiles of APP/pom.xml
        args.append("-Pdev")
    t0 = time.monotonic()
    cp = _build(src / subdir, jdk, args, env)
    if needs == "noparent":          # v2.1z-ag: the parent version exists in no repository
        assert cp.returncode != 0 and "Non-resolvable parent POM" in cp.stdout + cp.stderr, cp.stdout[-4000:]
        return
    if "fails" in needs.split("+"):             # v2.1z-i: the undeclared WEB-INF/lib jar is not on Maven's compile classpath
        print(f"\nAS-IS {name}/{subdir} JDK {jdk}: FAILS as designed {time.monotonic() - t0:.1f}s")
        assert cp.returncode != 0, f"{name}: the as-is build must fail (the bundled jar is declared by no pom)"
        missing = {"company-outside-uncompiled": "com.example.stamp",
                   "company-jar-exploded": "com.example.stamp",
                   "fw-upgrade-bundled-libs": "org.apache.commons.csv"}.get(name, "com.acme.seed")
        assert f"package {missing} does not exist" in cp.stdout + cp.stderr, cp.stdout[-4000:]
        return
    print(f"\nAS-IS {name}/{subdir} JDK {jdk}: {'PASS' if cp.returncode == 0 else 'FAIL'} "
          f"{time.monotonic() - t0:.1f}s")
    assert cp.returncode == 0, f"{name}/{subdir} failed on JDK {jdk}:\n{cp.stdout[-4000:]}\n{cp.stderr[-2000:]}"
    targets = [src / subdir / "target"] + [p for p in (src / subdir).glob("*/target")]
    # a pom may write its archive below its target folder (company-outside-exploded: `target/ear/shop.war`); the
    # libraries of an exploded web folder are no artifact of the build
    built = [j for t in targets if t.is_dir() for j in t.rglob("*")
             if j.suffix in (".jar", ".war", ".ear") and j.is_file() and "WEB-INF" not in j.relative_to(t).parts]
    assert built, "no artifact produced"
    if needs == "ghost":
        assert not list((Path.home() / ".m2/repository/com/company/nonexistent").rglob("*.jar"))


@pytest.mark.integration
def test_install_libs_into_temp_repo_and_boot2_javax_lib_resolves(libs_repo: Path, tmp_path: Path):
    base = libs_repo / "com/company/legacy/legacy-web-lib"
    for v in ("1.0.0", "2.0.0", "3.0.0"):
        assert (base / v / f"legacy-web-lib-{v}.jar").exists() and (base / v / f"legacy-web-lib-{v}.pom").exists()
    import zipfile
    with zipfile.ZipFile(base / "1.0.0/legacy-web-lib-1.0.0.jar") as z:
        major = int.from_bytes(z.read("com/company/legacy/web/LegacyRequestHelper.class")[6:8], "big")
    assert major == 52                                    # Java 8
    for v in ("2.0.0", "3.0.0"):
        with zipfile.ZipFile(base / f"{v}/legacy-web-lib-{v}.jar") as z:
            cls = z.read("com/company/legacy/web/LegacyRequestHelper.class")
        assert int.from_bytes(cls[6:8], "big") == 61      # Java 17
        assert (b"remoteClientIp" in cls) == (v == "3.0.0")
    # idempotent: a second install into the same repo succeeds
    cp = subprocess.run(["bash", str(LIBS / "install.sh"), str(libs_repo)], check=False, capture_output=True, text=True,
                        timeout=900)
    assert cp.returncode == 0, cp.stderr
    # boot2-javax-lib resolves legacy-web-lib from that repo *as its only local repository*
    src = tmp_path / "boot2-javax-lib"
    shutil.copytree(FIXTURES / "boot2-javax-lib", src)
    cp = _build(src, "11", [f"-Dmaven.repo.local={libs_repo}"])
    assert cp.returncode == 0, cp.stdout[-4000:] + cp.stderr[-2000:]
    assert list((src / "target").glob("member-api-*.jar"))


@pytest.mark.integration
def test_missing_artifact_unresolvable_without_ghost_repo(tmp_path: Path):
    src = tmp_path / "missing-artifact"
    shutil.copytree(FIXTURES / "missing-artifact", src)
    try:
        cp = _build(src, "8")
    finally:
        _ghost_cleanup()
    assert cp.returncode != 0
    out = cp.stdout + cp.stderr
    assert "com.company.nonexistent:ghost-lib:jar:1.2.3" in out
    assert "Could not find artifact" in out or "was not found in" in out


@pytest.mark.integration
def test_euckr_fails_with_utf8_platform_encoding(tmp_path: Path):
    src = tmp_path / "euckr-legacy"
    shutil.copytree(FIXTURES / "euckr-legacy", src)
    cp = _build(src, "8", extra_env={"JAVA_TOOL_OPTIONS": "-Dfile.encoding=UTF-8"})
    assert cp.returncode != 0 and "unmappable character" in cp.stdout + cp.stderr


def test_legacy_external_config_inventory_matches_expected():
    """Round 8: the analyzer's externalized-config verdicts for the fixture equal its expected.json `externalized`."""
    from sbmig.analyze import analyze_project
    from sbmig.analyze.analyzer import PathView

    exp = _expected("legacy-external-config")["externalized"]
    prof = analyze_project(PathView(FIXTURES / "legacy-external-config"), _effective_cfg("legacy-external-config"))
    by = {f.key: f.status for f in prof.properties.findings}
    assert sorted(k for k, s in by.items() if s == "external") == sorted(exp["external"])
    assert sorted(k for k, s in by.items() if s == "defined") == sorted(exp["defined"])


def test_ant_fixture_switches_the_pom_synthesis_on(tmp_path):
    """v2.1z-aj: Ant projects are refused by default; the `ant-webapp` fixture sets `intake.ant_to_maven: true`, so its
    intake still synthesizes the pom.xml (here with the real synthesizer, no jar lookup, a fake Maven)."""
    import shutil

    from sbmig.core.models import Phase
    from sbmig.core.workspace import Workspace
    from sbmig.loop import Orchestrator

    from ..loop.fakes import FakeBuildRunner

    assert load_config(REPO / "config" / "artifacts.local-e2e.yml", repo_root=REPO).intake.ant_to_maven is False
    cfg = _effective_cfg("ant-webapp")
    assert cfg.intake.ant_to_maven is True
    src = tmp_path / "ant-webapp"
    shutil.copytree(FIXTURES / "ant-webapp", src)
    ws = Workspace.from_input(src, tmp_path / "out", run_id="t-ant-fixture")
    ws.git_init()
    orch = Orchestrator(cfg, ws, build_runner=FakeBuildRunner(ws))
    orch._capture_effective = lambda report: None
    report = orch.run(stop_after=Phase.INTAKE)
    assert "pom-synthesized" in report.flags and "aborted" not in report.flags, report.manual_followups
    assert ws.exists("pom.xml") and report.pom_synthesis is not None and report.pom_synthesis.ok
