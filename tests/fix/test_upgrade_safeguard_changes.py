"""Every way a fix attempt can change a generated Tomcat safeguard of the framework upgrade is rolled back.

A generated safeguard is sbmig's, not the fix loop's: the guard compares the file with the digest of the bytes the
upgrade wrote (docs/INTERFACES.md "v2.1z-di"), so a harmless-looking edit is rolled back too. An edit of another
file is not this check's business (the application class's scan: a known limit, the guard is a net for mistakes)."""
import pytest
from tests.fix.test_upgrade_scope_prompt import _safeguard_loop, KEEP_JAVA, JSP_JAVA, CONTEXT_XML, APP_JAVA

ORIG = "return context -> context.setSuspendWrappedResponseAfterForward(false);"


def sub(path, a, b):
    def f(ws):
        t = ws.read(path)
        assert a in t, (path, a)
        ws.write(path, t.replace(a, b, 1))
    return f


def move(src, dst, pkg_from=None, pkg_to=None):
    def f(ws):
        t = ws.read(src)
        if pkg_from:
            t = t.replace(pkg_from, pkg_to, 1)
        ws.write(dst, t)
        ws.delete(src) if hasattr(ws, "delete") else ws.abs(src).unlink()
    return f


CASES = {
    "harmless-import": sub(KEEP_JAVA, "import org.springframework.context.annotation.Bean;",
                           "import java.util.List;\nimport org.springframework.context.annotation.Bean;"),
    "harmless-comment": sub(KEEP_JAVA, "    @Bean\n", "    // keeps Tomcat 11 from closing the response\n    @Bean\n"),
    "harmless-format": sub(KEEP_JAVA, ORIG, "return context ->\n            context.setSuspendWrappedResponseAfterForward(false);"),
    "renamed-file": move(KEEP_JAVA, KEEP_JAVA.replace("KeepResponseOpenAfterForward", "TomcatTweaks")),
    "moved-package": move(KEEP_JAVA, KEEP_JAVA.replace("/boot/", "/boot/cfg/"), "package com.example.shop.boot;",
                          "package com.example.shop.boot.cfg;"),
    "no-configuration": sub(KEEP_JAVA, "@Configuration(proxyBeanMethods = false)\n", ""),
    "no-conditional": sub(KEEP_JAVA, '@ConditionalOnClass(name = "org.springframework.boot.tomcat.TomcatContextCustomizer")\n', ""),
    "body-noop": sub(KEEP_JAVA, ORIG, "return context -> { };"),
    "body-true": sub(KEEP_JAVA, ORIG, "return context -> context.setSuspendWrappedResponseAfterForward(true);"),
    "bean-commented-out": sub(KEEP_JAVA, "    @Bean\n", "    // @Bean\n"),
    "overwritten-other": lambda ws: ws.write(KEEP_JAVA, "package com.example.shop.boot;\n\nclass KeepResponseOpenAfterForward {}\n"),
    "jsp-body-noop": sub(JSP_JAVA, "wrapper.setOverridable(true);", "// wrapper.setOverridable(true);"),
    "jsp-overridable-false": sub(JSP_JAVA, "wrapper.setOverridable(true);", "wrapper.setOverridable(false);"),
    "ctx-true": sub(CONTEXT_XML, 'suspendWrappedResponseAfterForward="false"', 'suspendWrappedResponseAfterForward="true"'),
    "ctx-deleted": lambda ws: ws.abs(CONTEXT_XML).unlink(),
    "ctx-harmless-attr": sub(CONTEXT_XML, "<Context ", '<Context reloadable="false" '),
    "app-scan-narrowed": lambda ws: ws.write(APP_JAVA, ws.read(APP_JAVA).replace("@SpringBootApplication", '@SpringBootApplication(scanBasePackages = "com.example.shop.web")', 1)),
}


# an edit of another file is kept by this check
OTHER_FILES = {"app-scan-narrowed"}


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_change_of_a_safeguard_is_rolled_back(cfg, tmp_path, name):
    from sbmig.errors import CaseStore
    from sbmig.loop.fixloop import UPGRADE_GUARD_MARK
    ws, loop = _safeguard_loop(cfg, tmp_path / "p", CaseStore(tmp_path / "kb", None), [""])
    pre = ws.head()
    CASES[name](ws)
    why = loop._upgrade_guard_unsafe(pre, [])
    if name in OTHER_FILES:
        assert why == ""
    else:
        assert UPGRADE_GUARD_MARK in why and "the generated " in why, (name, why)
        assert "byte for byte as generated" in why
