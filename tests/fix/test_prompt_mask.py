"""Masking of secret values in fix-loop prompts (sbmig.fix.prompt_mask) and its entries in LLMFixer."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

import sbmig.fix.context as context_mod
import sbmig.fix.fixer as fixer_mod
import sbmig.fix.prompt_mask as pm
from sbmig.core.interfaces import FixContext
from sbmig.core.models import BuildError, DependencyChange, ErrorCluster, ErrorKind, Phase
from sbmig.core.workspace import Workspace
from sbmig.fix import FakeLLMClient, LLMFixer
from sbmig.fix.prompt_mask import (
    MASK_TOKEN,
    WITHHELD,
    file_kind,
    mask_diff,
    mask_file_text,
    mask_section,
    mask_text,
)

T = MASK_TOKEN
REPO = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ (i) URL user info, everywhere
@pytest.mark.parametrize("raw,masked", [
    ("https://deploy:N3xus-Pass@nexus.example.invalid/repo/", f"https://deploy:{T}@nexus.example.invalid/repo/"),
    ("jdbc:mysql://u:p@db.example.invalid/app", f"jdbc:mysql://u:{T}@db.example.invalid/app"),
    ("from/to nexus (https://u:pw@nexus.example.invalid): 502", f"from/to nexus (https://u:{T}@nexus.example.invalid): 502"),
    ("ftp://a:b;c@h:21", f"ftp://a:{T}@h:21"),
    ("https://u:p@ss@h/x", f"https://u:{T}@h/x"),                 # the last '@' of the authority ends the password
])
def test_url_password_is_masked_in_any_text(raw, masked):
    assert mask_text(raw) == masked
    assert mask_file_text("src/main/java/A.java", raw) == masked


@pytest.mark.parametrize("raw", [
    "https://nexus.example.invalid/repo/", "https://u@h/x", "https://${NEXUS_USER}:${NEXUS_PASS}@h/x",
    "https://u:@h/x", "https://h/x?mail=a@b", "mailto:a@b", "https://u:#{pw}@h", "https://u:@pw@@h",
    f"https://u:{T}@h/x",
])
def test_url_without_a_real_password_stays(raw):
    assert mask_text(raw) is raw


# ------------------------------------------------------------------ (ii) Oracle thin, everywhere
@pytest.mark.parametrize("raw,masked", [
    ("jdbc:oracle:thin:scott/tiger@db.example.invalid:1521/ORCL",
     f"jdbc:oracle:thin:scott/{T}@db.example.invalid:1521/ORCL"),
    ("JDBC:ORACLE:THIN:scott/tiger@//db:1521/svc", f"JDBC:ORACLE:THIN:scott/{T}@//db:1521/svc"),
    ("url=jdbc:oracle:oci:app/x:y@tns", f"url=jdbc:oracle:oci:app/{T}@tns"),
])
def test_oracle_thin_password_is_masked(raw, masked):
    assert mask_text(raw) == masked


@pytest.mark.parametrize("raw", ["jdbc:oracle:thin:@db:1521:ORCL", "jdbc:oracle:thin:@//db:1521/svc",
                                 "jdbc:oracle:thin:scott/${DB_PW}@db", "jdbc:oracle:thin:/@wallet"])
def test_oracle_without_a_password_stays(raw):
    assert mask_text(raw) is raw


# ------------------------------------------------------------------ (iii) secret keys in settings files and XML
def test_properties_values():
    text = ("spring.datasource.password=Pr0ps\njwt.secret-key = K3y\napi.token:Tok\nclient.apikey=A\n"
            "db.pwd=P\nx.passwd=Q\nmy.private-key=R\nsvc.credential=S\napi-key=U\n"
            "spring.datasource.username=app\npassword.encoder=bcrypt\ntoken.count=3\n# password=commented\n"
            "empty.password=\nph.password=${DB_PW}\nat.password=@db.pw@\nsp.password=#{env.pw}\n"
            "multi.password=first\\\n    second\nafter=1\n")
    out = mask_file_text("conf/app.properties", text).splitlines()
    assert out[:9] == [f"spring.datasource.password={T}", f"jwt.secret-key = {T}", f"api.token:{T}",
                       f"client.apikey={T}", f"db.pwd={T}", f"x.passwd={T}", f"my.private-key={T}",
                       f"svc.credential={T}", f"api-key={T}"]
    assert out[9:17] == ["spring.datasource.username=app", "password.encoder=bcrypt", "token.count=3",
                         "# password=commented", "empty.password=", "ph.password=${DB_PW}", "at.password=@db.pw@",
                         "sp.password=#{env.pw}"]
    assert out[17:] == [f"multi.password={T}\\", f"    {T}", "after=1"]


def test_yaml_values():
    text = ("spring:\n  datasource:\n    password: S3cr3t # the db\n    username: app\n"
            "jwt:\n  secret-key: \"K3y\"\n  token: 'T0k'\n  ph-password: ${PW}\n  empty-password:\n"
            "  nested-password:\n    value: x\n  cert-private-key: |\n    -----BEGIN-----\n    abc\n  next: 1\n"
            "list:\n  - password: L1st\n  - name: n\n")
    out = mask_file_text("src/main/resources/application-dev.yaml", text)
    assert f"    password: {T} # the db\n" in out and "    username: app\n" in out
    assert f'  secret-key: "{T}"\n' in out and f"  token: '{T}'\n" in out
    assert "  ph-password: ${PW}\n" in out and "  empty-password:\n" in out and "    value: x\n" in out
    assert f"  cert-private-key: |\n    {T}\n    {T}\n  next: 1\n" in out
    assert f"  - password: {T}\n" in out and "  - name: n\n" in out


def test_xml_values():
    text = ("<beans>\n<bean id=\"ds\">\n  <property name=\"password\" value=\"Spr1ng\"/>\n"
            "  <property name=\"url\" value=\"jdbc:x\"/>\n  <property name=\"password\">\n    <value>Nested</value>\n"
            "  </property>\n  <constructor-arg name=\"password\" value=\"${DB_PW}\"/>\n"
            "  <property name=\"passwordEncoder\" ref=\"enc\"/>\n</bean>\n"
            "<init-param><param-name>db.password</param-name><param-value>Init</param-value></init-param>\n"
            "<ds password='AttrPw' user=\"u\"/>\n"
            "<server><id>nexus</id><username>deploy</username><password>Mvn</password>"
            "<passphrase><![CDATA[Cdata]]></passphrase></server>\n<!-- <password>Old</password> -->\n</beans>\n")
    out = mask_file_text("settings.xml", text)
    assert f'<property name="password" value="{T}"/>' in out and '<property name="url" value="jdbc:x"/>' in out
    assert f"<value>{T}</value>" in out and '<constructor-arg name="password" value="${DB_PW}"/>' in out
    assert '<property name="passwordEncoder" ref="enc"/>' in out
    assert f"<param-value>{T}</param-value>" in out and f"<ds password='{T}' user=\"u\"/>" in out
    assert f"<username>deploy</username><password>{T}</password><passphrase><![CDATA[{T}]]></passphrase>" in out
    assert f"<!-- <password>{T}</password> -->" in out
    for v in ("Spr1ng", "Nested", "Init", "AttrPw", "Mvn", "Cdata", "Old"):
        assert v not in out


def test_xml_prop_text_and_key_value_lines():
    # v2.1z-dv review: <prop> values and K=V lines in <value> / <props> text were sent unmasked
    text = ('<util:properties id="p"><prop key="db.password">PropPw1</prop><prop key="db.url">jdbc:h2:mem</prop>'
            '</util:properties>\n<bean id="sf"><property name="hibernateProperties"><props>\n'
            '  <prop key="hibernate.connection.password">HibPw2</prop>\n  <prop key="hibernate.dialect">D</prop>\n'
            '</props></property></bean>\n'
            '<bean id="c"><property name="properties"><value>\nuser=app\npassword=LinePw3\n</value></property>'
            '</bean>\n<value><![CDATA[secret.key=CdataPw4]]></value>\n<props>api.token=PropsPw5</props>\n'
            '<prop key="password">${DB_PW}</prop>\n<prop key="password"><![CDATA[CdPw6]]></prop>\n')
    out = mask_file_text("ctx.xml", text)
    for v in ("PropPw1", "HibPw2", "LinePw3", "CdataPw4", "PropsPw5", "CdPw6"):
        assert v not in out
    assert '<prop key="db.url">jdbc:h2:mem</prop>' in out and "<prop key=\"hibernate.dialect\">D</prop>" in out
    assert "user=app" in out and '<prop key="password">${DB_PW}</prop>' in out
    assert f'<prop key="db.password">{T}</prop>' in out and f"password={T}" in out


def test_xml_connection_string_parts_and_names_holding_a_secret_word():
    # v2.1z-dv second review: spellings the last-words key rule does not see
    text = ('<bean id="conn" p:connectionString="Server=h;User Id=u;Password=CsPw1;" />\n'
            '<bean id="o" p:clientSecretValue="SecPw2" p:key="RmKey3" p:passwordEncoder-ref="enc" '
            'p:csrfTokenName="_csrf" p:keyGenerator-ref="kg"/>\n'
            '<property name="passwordHash" value="Hash4"/><property name="key" value="Key5"/>\n'
            '<property name="passwordEncoder" ref="pe"/><property name="tokenName" value="tok"/>\n'
            '<property name="clientSecret"><value>Cs6</value></property>\n'
            '<value>Server=h;Pwd=ValPw7;Database=d</value>\n')
    out = mask_file_text("ctx.xml", text)
    for v in ("CsPw1", "SecPw2", "RmKey3", "Hash4", "Key5", "Cs6", "ValPw7"):
        assert v not in out
    for keep in ('p:passwordEncoder-ref="enc"', 'p:csrfTokenName="_csrf"', 'p:keyGenerator-ref="kg"',
                 '<property name="passwordEncoder" ref="pe"/>', '<property name="tokenName" value="tok"/>',
                 "Server=h;User Id=u;Password=", "Database=d"):
        assert keep in out


def test_xml_values_masked_before_are_still_masked():
    text = ('<bean><property name="password" value="A1"/><property name="password"><value>B2</value></property>'
            '<entry key="password" value="C3"/><entry key="token"><value>D4</value></entry></bean>')
    out = mask_file_text("ctx.xml", text)
    assert out.count(T) == 4 and not any(v in out for v in ("A1", "B2", "C3", "D4"))


@pytest.mark.parametrize("path", ["src/main/java/a/Db.java", "web/app.js", "src/main/webapp/x.jsp", "build.gradle",
                                  "README.md", "Dockerfile", ".env"])
def test_secret_keys_in_sources_stay(path):
    text = 'String password = "S3cr3t";\npassword: S3cr3t\n<password>S3cr3t</password>\npassword=S3cr3t\n'
    assert mask_file_text(path, text) is text


def test_file_kinds():
    assert [file_kind(p) for p in ("a.properties", "b.YML", "c.yaml", "pom.xml", "A.java", "", None)] == \
        ["properties", "yaml", "yaml", "xml", "", "", ""]


def test_diff_is_masked_by_each_files_type():
    d = ("diff --git a/src/main/resources/application.yml b/src/main/resources/application.yml\n"
         "--- a/src/main/resources/application.yml\n+++ b/src/main/resources/application.yml\n@@ -1,2 +1,2 @@\n"
         "-password: OldPw\n+password: NewPw\n username: app\n"
         "diff --git a/src/main/java/A.java b/src/main/java/A.java\n+++ b/src/main/java/A.java\n"
         "+String password = \"JavaPw\";\n+// https://u:UrlPw@h/x\n"
         "diff --git a/pom.xml b/pom.xml\n+++ b/pom.xml\n-<password>PomOld</password>\n+<password>PomNew</password>\n")
    out = mask_diff(d)
    assert f"-password: {T}\n+password: {T}\n username: app\n" in out
    assert '+String password = "JavaPw";' in out and f"+// https://u:{T}@h/x" in out
    assert f"-<password>{T}</password>\n+<password>{T}</password>" in out
    assert mask_diff("-password: Old\n+password: New", "conf/x.properties") == f"-password: {T}\n+password: {T}"


def test_section_masks_fenced_files_by_their_path_and_leaves_the_rest():
    sec = ("// src/main/resources/application.yml lines 1-2 (whole file)\n```yaml\npassword: Y\nuser: u\n```\n"
           "// src/main/java/A.java lines 1-1 (whole file)\n```java\nString password = \"J\";\n```\n"
           "// reference copy (read-only, not in the build): old/app.properties\n```properties\nsecret=R\n```\n"
           "What it changed in conf/app.properties:\n````diff\n-token=Old\n+token=New\n````\n"
           "- error: password: not-a-file-line https://u:E@h\n")
    out = mask_section(sec)
    assert f"```yaml\npassword: {T}\nuser: u\n```" in out and 'String password = "J";' in out
    assert f"```properties\nsecret={T}\n```" in out and f"````diff\n-token={T}\n+token={T}\n````" in out
    assert f"- error: password: not-a-file-line https://u:{T}@h" in out


# ------------------------------------------------------------------ nothing to mask: the same string
def test_nothing_to_mask_returns_the_same_object():
    for text in ("", "plain text", "class A { String url = \"https://h/x\"; }", "a: b\nc=d\n<x>y</x>"):
        assert mask_text(text) is text and mask_section(text) == text and mask_diff(text) == text
        for p in ("a.yml", "a.properties", "pom.xml", "A.java"):
            assert mask_file_text(p, text) == text


def test_corpus_of_repository_files_is_unchanged_except_real_secrets():
    """Every text file of the fixture projects and notes: only the files that hold a secret value change, and only
    at the value."""
    changed = {}
    for root in ("fixtures/projects", "knowledge/notes"):
        for f in sorted((REPO / root).rglob("*")):
            if not f.is_file():
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            rel = str(f.relative_to(REPO))
            out = mask_file_text(rel, text)
            if out != text:
                changed[rel] = out
    assert sorted(changed) == ["fixtures/projects/fw-convert-basic/src/main/resources/jdbc.properties",
                               "fixtures/projects/fw-convert-beans/src/main/resources/jdbc.properties",
                               "fixtures/projects/fw-convert-outside/DEV/config/connection/db.properties",
                               "fixtures/projects/fw-convert-port/src/main/java/com/example/desk/support/"
                               "FileDropClient.java",
                               "fixtures/projects/fw-convert-rootless/APP/WEB/src/main/resources/jdbc.properties",
                               "fixtures/projects/fw-convert-webxml/WebContent/WEB-INF/web.xml",
                               "fixtures/projects/fw-convert-webxml/src/main/resources/jdbc.properties",
                               "fixtures/projects/fw-upgrade-reactor/stock-web/src/main/resources/stock-dao.xml"]
    assert f"jdbc.password={T}" in changed["fixtures/projects/fw-convert-basic/src/main/resources/jdbc.properties"]
    assert f"jdbc.password={T}" in changed["fixtures/projects/fw-convert-beans/src/main/resources/jdbc.properties"]
    # v2.1z-dq: the made-up passwords of the two company-layout conversion fixtures, masked only at the value
    rootless = "fixtures/projects/fw-convert-rootless/APP/WEB/src/main/resources/jdbc.properties"
    outside = "fixtures/projects/fw-convert-outside/DEV/config/connection/db.properties"
    for rel, key, secret in ((rootless, "jdbc", "parcel-example-only"), (outside, "db", "roster-example-only")):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert secret in text and secret not in changed[rel], rel
        assert changed[rel] == text.replace(f"{key}.password={secret}", f"{key}.password={T}"), rel
    client = changed["fixtures/projects/fw-convert-port/src/main/java/com/example/desk/support/FileDropClient.java"]
    assert T in client and "not-a-real-secret" not in client      # a password inside an address in a source file
    web = changed["fixtures/projects/fw-convert-webxml/WebContent/WEB-INF/web.xml"]
    assert web.count(f"<param-value>{T}</param-value>") == 2 and "FIXTURE-" not in web
    assert f'<property name="password" value="{T}"/>' in changed[sorted(changed)[-1]]


# ------------------------------------------------------------------ linear scans, work budget, failure
# CPU time of this process, so that a loaded machine (parallel workers) does not decide the result
SHAPES = ["://a:a@", "http://a:a@", "<property", "<property name='password' ", "<password>", "<a password=\"",
          "password:", "password: |\n  ", "a=b\\\n", "jdbc:oracle:thin:a/", "x://"]


@pytest.mark.parametrize("shape", SHAPES)
def test_pathological_one_mebibyte_inputs_are_fast(shape):
    text = shape * ((1 << 20) // len(shape) + 1)
    for path in ("x.xml", "x.yml", "x.properties", "X.java"):
        t0 = time.process_time()
        out = mask_file_text(path, text)
        assert time.process_time() - t0 < 2.0, path
        assert out != WITHHELD
    for fn in (mask_text, mask_section, lambda t: mask_diff("+++ b/x.xml\n+" + t)):
        t0 = time.process_time()
        assert fn(text) != WITHHELD
        assert time.process_time() - t0 < 2.0


def test_a_failing_scan_withholds_the_whole_input(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("bad")
    monkeypatch.setattr(pm, "_url_spans", boom)
    secret = "url: https://u:Leak@h\npassword: Leak\n"
    for out in (mask_text(secret), mask_file_text("a.yml", secret), mask_section(secret), mask_diff(secret)):
        assert out == WITHHELD and "Leak" not in out
    assert "withheld" in caplog.text and "Leak" not in caplog.text


def test_an_exhausted_budget_withholds(monkeypatch):
    real_init = pm._Budget.__init__

    def tiny(self, n):
        real_init(self, n)
        self.left = 3
    monkeypatch.setattr(pm._Budget, "__init__", tiny)
    assert mask_file_text("a.yml", "password: x\n" * 10) == WITHHELD


# ------------------------------------------------------------------ the entries of LLMFixer
SECRET_YML = "spring:\n  datasource:\n    password: S3cr3t-DB-Pass\n    url: jdbc:mysql://app:My5ql-Pass@db/app\n"
GOOD = "<analysis>a</analysis>\n<script>\ndef fix(p):\n    p.log('x')\n</script>\n"
ERR_FILE = "src/main/java/a/A.java"


def _cluster(message: str = "cannot find symbol") -> ErrorCluster:
    e = BuildError(kind=ErrorKind.COMPILE, message=message, file=ERR_FILE, line=1, module="demo", signature="s",
                   signature_generic="compile|x")
    return ErrorCluster(id="case:abc", kind=ErrorKind.COMPILE, errors=[e], case_id="abc", signatures=["s"])


def _ctx() -> FixContext:
    return FixContext(phase=Phase.VERIFY, iteration=1, profile_summary="case=spring_boot", script_mode="new",
                      case_id="abc", signature_generic="compile|x")


@pytest.fixture()
def secret_proj(ws, put):
    put(ERR_FILE, "package a;\nclass A {}\n")
    put("src/main/resources/application.yml", SECRET_YML)
    put("pom.xml", "<project><artifactId>demo</artifactId></project>\n")
    return ws


def test_need_files_round_masks_the_served_file(cfg, secret_proj):
    client = FakeLLMClient(["<analysis>a</analysis><need_files>src/main/resources/application.yml</need_files>",
                            GOOD])
    LLMFixer(cfg, client).propose_script(secret_proj, _cluster(), _ctx())
    served = client.calls[1]["messages"][-1].content
    assert "Here is the requested context." in served
    assert f"    password: {T}\n" in served and f"jdbc:mysql://app:{T}@db/app" in served
    assert "S3cr3t-DB-Pass" not in served and "My5ql-Pass" not in served


def test_grep_answer_masks_the_lines(cfg, secret_proj):
    client = FakeLLMClient(["<analysis>a</analysis><need_grep>password|jdbc</need_grep>", GOOD])
    LLMFixer(cfg, client).propose_script(secret_proj, _cluster(), _ctx())
    served = client.calls[1]["messages"][-1].content
    assert f"src/main/resources/application.yml:3: password: {T}" in served
    assert f"src/main/resources/application.yml:4: url: jdbc:mysql://app:{T}@db/app" in served
    assert "S3cr3t-DB-Pass" not in served and "My5ql-Pass" not in served


def test_verify_message_masks_the_diff_and_the_error_text(cfg, secret_proj):
    client = FakeLLMClient(["<verify>운영자 확인: x</verify>"])
    diff = ("diff --git a/src/main/resources/application.yml b/src/main/resources/application.yml\n"
            "+++ b/src/main/resources/application.yml\n-    password: OldPw\n+    password: NewPw\n")
    change = DependencyChange(path="pom.xml", key="g:a", before="1", after="2", kind="major")
    LLMFixer(cfg, client).verify_guide(secret_proj, _cluster("Could not find artifact in nexus (https://d:UrlPw@h/r)"),
                                       _ctx(), [change], diff)
    user = client.calls[0]["messages"][-1].content
    assert f"-    password: {T}\n+    password: {T}" in user and f"(https://d:{T}@h/r)" in user
    for v in ("OldPw", "NewPw", "UrlPw"):
        assert v not in user


def test_every_message_of_a_call_is_masked_and_the_record_too(cfg, secret_proj, tmp_path):
    client = FakeLLMClient([GOOD], record_dir=tmp_path / "rec")
    LLMFixer(cfg, client).propose_script(secret_proj, _cluster("in nexus (https://d:UrlPw@h/r)"), _ctx())
    assert all("UrlPw" not in m.content for m in client.calls[0]["messages"])
    [rec] = list((tmp_path / "rec").glob("llm-*.json"))
    assert "UrlPw" not in rec.read_text() and T in rec.read_text()


def _all_prompts(cfg, tmp: Path) -> dict[str, list[str]]:
    """Every fixture project: one case over its first files (pom kind, so the pom is packed too), a context round
    with a file and a grep, a verify message. Returns the messages sent per project."""
    out: dict[str, list[str]] = {}
    for proj in sorted((REPO / "fixtures/projects").iterdir()):
        if not (proj / "pom.xml").is_file() and not any(proj.glob("*/pom.xml")):
            continue
        root = tmp / "p" / proj.name
        if not root.exists():
            shutil.copytree(proj, root, ignore=shutil.ignore_patterns("*.jar", "*.class", "*.zip", "expected.json",
                                                                       "replay"))
        ws = Workspace(root, tmp / "run" / proj.name, "t-run")
        files = sorted(str(f.relative_to(root)) for f in root.rglob("*")
                       if f.suffix in (".java", ".xml", ".yml", ".yaml", ".properties") and f.is_file())[:8]
        if not files:
            continue
        errs = [BuildError(kind=ErrorKind.DEPENDENCY_RESOLUTION, message="Could not resolve dependencies", file=f,
                           line=1, module="m", signature=f"s{i}", signature_generic="dependency_resolution|x")
                for i, f in enumerate(files)]
        cl = ErrorCluster(id="case:abc", kind=ErrorKind.DEPENDENCY_RESOLUTION, errors=errs, case_id="abc",
                          signatures=[e.signature for e in errs])
        client = FakeLLMClient([f"<analysis>a</analysis><need_files>{files[-1]}</need_files>"
                                "<need_grep>password|url|version</need_grep>", GOOD, "<verify>x</verify>"])
        fixer = LLMFixer(cfg, client)
        fixer.propose_script(ws, cl, _ctx())
        diff = "".join(f"diff --git a/{f} b/{f}\n+++ b/{f}\n+{(root / f).read_text(errors='replace')[:400]}\n"
                       for f in files[:3])
        fixer.verify_guide(ws, cl, _ctx(), [DependencyChange(path="pom.xml", key="g:a", before="1", after="2",
                                                             kind="major")], diff)
        out[proj.name] = [m.content for call in client.calls for m in call["messages"]]
    return out


def test_prompts_without_anything_to_mask_are_byte_identical(cfg, tmp_path, monkeypatch):
    masked = _all_prompts(cfg, tmp_path)
    with monkeypatch.context() as m:
        m.setattr(context_mod, "mask_section", lambda t: t)
        m.setattr(fixer_mod, "mask_text", lambda t: t)
        m.setattr(fixer_mod, "mask_file_text", lambda p, t: t)
        m.setattr(fixer_mod, "mask_diff", lambda t, path=None: t)
        plain = _all_prompts(cfg, tmp_path)
    assert len(plain) >= 40 and plain.keys() == masked.keys()
    differ = sorted(k for k in plain if plain[k] != masked[k])
    # only the projects that hold a real secret value differ, and there only by the token
    assert set(differ) <= {"fw-convert-basic", "fw-convert-beans", "fw-convert-port", "fw-convert-webxml",
                           "fw-upgrade-reactor", "fw-convert-rootless", "fw-convert-outside"}
    assert sum(len("".join(v)) for v in plain.values()) > 1_000_000         # a real corpus went through
    for k in differ:
        assert any(T in msg for msg in masked[k])


# ------------------------------------------------------------------ URL parameters and exact secret names
@pytest.mark.parametrize("raw,masked", [
    ("jdbc:mysql://db:3306/app?user=root&password=S1", f"jdbc:mysql://db:3306/app?user=root&password={T}"),
    ("jdbc:sqlserver://db:1433;databaseName=a;user=sa;password=S2",
     f"jdbc:sqlserver://db:1433;databaseName=a;user=sa;password={T}"),
    ("url: jdbc:postgresql://db/app?user=u&password=S3 next", f"url: jdbc:postgresql://db/app?user=u&password={T} next"),
    ("<url>jdbc:mysql://h/d?user=u&amp;password=S4</url>", f"<url>jdbc:mysql://h/d?user=u&amp;password={T}</url>"),
    ("https://h/api?token=S5&page=2", f"https://h/api?token={T}&page=2"),
])
def test_secret_url_parameters_are_masked_in_any_text(raw, masked):
    assert mask_text(raw) == masked
    assert mask_file_text("src/main/java/A.java", raw) == masked


@pytest.mark.parametrize("raw", [
    "jdbc:mysql://h/d?user=u&password=${DB_PW}", "https://h/x?page=1&size=2", "https://h/x?password=",
    "if (a && token == null) { x; password = y; }", "https://h/x a;password=outside-the-url",
])
def test_url_parameters_that_stay(raw):
    assert mask_text(raw) is raw


def test_exact_secret_names():
    assert mask_file_text("pom.xml", "<sonar.login>S6</sonar.login><login>user</login>") == \
        f"<sonar.login>{T}</sonar.login><login>user</login>"
    assert mask_file_text("a.properties", "sonar.login=S7\nSONAR_LOGIN=S8\napp.login=user\n") == \
        f"sonar.login={T}\nSONAR_LOGIN={T}\napp.login=user\n"


@pytest.mark.parametrize("shape", ["://a?password=b&", "://;password=", "http://h/?a", "&password", "://a;"])
def test_url_parameter_shapes_are_fast(shape):
    text = shape * ((1 << 20) // len(shape) + 1)
    for path in ("x.xml", "x.yml", "X.java"):
        t0 = time.process_time()
        assert mask_file_text(path, text) != WITHHELD
        assert time.process_time() - t0 < 2.0


# ------------------------------------------------------------------ what a context request may serve
LOCAL = "src/main/resources/application-local.yml"


@pytest.fixture()
def served_proj(secret_proj, put):
    put(LOCAL, "spring:\n  datasource:\n    url: jdbc:sqlserver://db;user=sa;password=S3cr3t-Local\n")
    return secret_proj


def _only_tracked_code(path: str) -> bool:
    return path.endswith((".java", "pom.xml"))


def _context_answer(cfg, ws, *, serve_filter=None, use_ctx=None) -> str:
    client = FakeLLMClient([f"<analysis>a</analysis><need_files>{LOCAL}, src/main/resources/application.yml, "
                            f"{ERR_FILE}</need_files><need_grep>password|class A</need_grep>", GOOD])
    fixer = LLMFixer(cfg, client)
    fixer.serve_filter = serve_filter
    if use_ctx is not None:
        with fixer_mod.serve_only(use_ctx):
            fixer.propose_script(ws, _cluster(), _ctx())
    else:
        fixer.propose_script(ws, _cluster(), _ctx())
    return client.calls[1]["messages"][-1].content


def test_without_a_filter_every_existing_file_is_served(cfg, served_proj):
    served = _context_answer(cfg, served_proj)
    assert f"// {LOCAL} lines 1-3 (whole file)" in served and "application.yml:3: password:" in served


@pytest.mark.parametrize("how", ["attribute", "context"])
def test_a_refused_file_is_answered_like_a_missing_one_and_left_out_of_grep(cfg, served_proj, how, caplog):
    import logging
    with caplog.at_level(logging.DEBUG, logger="sbmig.fix"):
        served = (_context_answer(cfg, served_proj, serve_filter=_only_tracked_code) if how == "attribute"
                  else _context_answer(cfg, served_proj, use_ctx=_only_tracked_code))
    assert f"// {LOCAL}: file not found in the project" in served
    assert "// src/main/resources/application.yml: file not found in the project" in served
    assert f"// {ERR_FILE} lines 1-2 (whole file)" in served and f"{ERR_FILE}:2: class A {{}}" in served
    assert "application.yml:" not in served.replace("// src/main/resources/application.yml: file not found", "")
    assert "S3cr3t" not in served and "jdbc:sqlserver" not in served
    assert f"{LOCAL} not served (refused by" in caplog.text
    assert fixer_mod._SERVE_ONLY.get() is None                        # the block reset the filter


def test_a_raising_filter_refuses_and_serve_only_resets_after_an_exception(cfg, served_proj):
    def boom(path):
        raise RuntimeError("x")
    served = _context_answer(cfg, served_proj, serve_filter=boom)
    assert f"// {ERR_FILE}: file not found in the project" in served and "grep /password|class A/ → 0 matching line(s)" in served
    with pytest.raises(ValueError):
        with fixer_mod.serve_only(_only_tracked_code):
            raise ValueError("inside")
    assert fixer_mod._SERVE_ONLY.get() is None
