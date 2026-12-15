"""carry_context and mask_secrets: section 4 of docs/INTERFACES.md "v2.1z-do" (properties files a carried XML file
names, moved WEB-INF files, message bundles, carried byte for byte, no value in any row)."""
from __future__ import annotations

from pathlib import Path

from tests.fwconvert.ctxcarry_helpers import (
    RES,
    assert_only,
    assert_parses,
    beans,
    out,
    paths,
    rows,
    run,
    web_xml,
    write,
)

CTX = "src/main/resources/applicationContext.xml"
WEB = "src/main/webapp/WEB-INF/web.xml"


def _project(tmp_path: Path, body: str, extra: dict) -> bytes:
    files = {WEB: web_xml(), CTX: beans(body), **extra}
    write(tmp_path, files)
    return files[CTX].encode()


def test_placeholder_locations_list_classpath_star_missing_and_ignored(tmp_path):
    orig = _project(tmp_path, """
  <context:property-placeholder location="classpath:a.properties, classpath*:b.properties,classpath:gone.properties"/>
  <context:property-placeholder location="classpath:optional.properties" ignore-resource-not-found="true"/>
  <util:properties id="flags" location="classpath:conf/flags.properties"/>
  <bean class="org.springframework.beans.factory.config.PropertyPlaceholderConfigurer">
    <property name="locations">
      <list>
        <value>classpath:c.properties</value>
        <value>classpath:conf/${env}.properties</value>
      </list>
    </property>
  </bean>
""", {"src/main/resources/a.properties": "a=1\n", "src/main/resources/b.properties": "b=2\n",
      "src/main/resources/c.properties": "c=3\n", "src/main/resources/conf/flags.properties": "f=on\n",
      "src/main/resources/conf/dev.properties": "x=1\n", "src/main/resources/conf/prod.properties": "x=2\n"})
    r = run(tmp_path)
    assert paths(r) == sorted([f"{RES}/applicationContext.xml", f"{RES}/a.properties", f"{RES}/b.properties",
                               f"{RES}/c.properties", f"{RES}/conf/flags.properties", f"{RES}/conf/dev.properties",
                               f"{RES}/conf/prod.properties"])
    # an optional file (ignore-resource-not-found) leaves no row
    assert rows(r) == [("property", "file-missing", "classpath:gone.properties")]
    assert r.counts["properties"] == 6
    # classpath files keep their path, so no location is rewritten
    assert out(r, f"{RES}/applicationContext.xml") == orig


def test_webinf_properties_move_and_their_locations_become_classpath(tmp_path):
    orig = _project(tmp_path, """
  <context:property-placeholder location="/WEB-INF/config/app.properties,classpath:cp.properties"/>
  <bean class="org.springframework.context.support.PropertySourcesPlaceholderConfigurer">
    <property name="location" value="WEB-INF/config/other.properties"/>
  </bean>
  <bean class="org.springframework.beans.factory.config.PropertiesFactoryBean">
    <property name="locations"><list><value>/WEB-INF/config/${env}-x.properties</value></list></property>
  </bean>
""", {"src/main/webapp/WEB-INF/config/app.properties": "a=1\n",
      "src/main/webapp/WEB-INF/config/other.properties": "o=1\n",
      "src/main/webapp/WEB-INF/config/dev-x.properties": "d=1\n",
      "src/main/resources/cp.properties": "c=1\n"})
    r = run(tmp_path, taken={f"{RES}/config/other.properties"})
    copy = out(r, f"{RES}/applicationContext.xml")
    assert_only(orig, copy, replaced={
        "/WEB-INF/config/app.properties": "classpath:config/app.properties",
        'value="WEB-INF/config/other.properties"': 'value="classpath:config/webinf-other.properties"',
        "/WEB-INF/config/${env}-x.properties": "classpath:config/${env}-x.properties"})
    assert f"{RES}/config/webinf-other.properties" in paths(r)
    assert f"{RES}/config/dev-x.properties" in paths(r)
    assert_parses(r)


def test_message_bundles_with_locales(tmp_path):
    orig = _project(tmp_path, """
  <bean id="messageSource" class="org.springframework.context.support.ResourceBundleMessageSource">
    <property name="basenames" value="messages,i18n.labels"/>
  </bean>
  <bean id="reloadable" class="org.springframework.context.support.ReloadableResourceBundleMessageSource">
    <property name="basename" value="/WEB-INF/msg/errors"/>
  </bean>
  <bean id="missing" class="org.springframework.context.support.ResourceBundleMessageSource"
        p:basename="nothing"/>
  <bean id="missing2" class="org.springframework.context.support.ResourceBundleMessageSource">
    <property name="basename" value="absent"/>
  </bean>
""", {"src/main/resources/messages.properties": "m=1\n",
      "src/main/resources/messages_ko.properties": "m=2\n",
      "src/main/resources/messages_en_US.properties": "m=3\n",
      "src/main/resources/messagesExtra.properties": "not=bundle\n",
      "src/main/resources/i18n/labels.properties": "l=1\n",
      "src/main/webapp/WEB-INF/msg/errors.properties": "e=1\n",
      "src/main/webapp/WEB-INF/msg/errors_ko.properties": "e=2\n"})
    r = run(tmp_path)
    # a file of the classpath folder no bean names is carried by the step for the other classpath files (v2.1z-ec)
    assert r.resources == [f"{RES}/messagesExtra.properties"]
    got = [p for p in paths(r) if p.endswith(".properties") and p not in r.resources]
    assert got == sorted(f"{RES}/{x}" for x in ("messages.properties", "messages_ko.properties",
                                                 "messages_en_US.properties", "i18n/labels.properties",
                                                 "msg/errors.properties", "msg/errors_ko.properties"))
    assert_only(orig, out(r, f"{RES}/applicationContext.xml"),
                replaced={'value="/WEB-INF/msg/errors"': 'value="classpath:msg/errors"'})
    # a basename in a p: attribute is not read; only <property> elements are
    assert rows(r) == [("property", "file-missing", "absent")]


def test_carried_properties_files_are_byte_identical_and_no_value_stands_in_a_row(tmp_path):
    raw = ("# shop settings\r\n"
           "shop.name=Caf\xe9 \\u00e9\r\n"
           "db.password=hunter2\r\n"
           "DB_PASSWORD : also-secret\r\n"
           "app.token=abc\\\r\n"
           "    def\r\n"
           "remote.url=https://user:pw@host.example/x\r\n"
           "jdbc.url=jdbc:oracle:thin:scott/tiger@db:1521:x\r\n").encode("latin-1")
    korean = "greeting=안녕하세요\nmail.password=비밀값\n".encode("cp949")
    _project(tmp_path, """
  <context:property-placeholder location="classpath:app.properties,classpath:ko.properties,classpath:gone.properties"/>
  <util:properties id="u" location="https://user:pw@host.example/p.properties"/>
""", {"src/main/resources/app.properties": raw, "src/main/resources/ko.properties": korean})
    r = run(tmp_path)
    assert out(r, f"{RES}/app.properties") == raw
    assert out(r, f"{RES}/ko.properties") == korean
    assert rows(r) == [("property", "file-missing", "classpath:gone.properties"),
                       ("property", "file-missing", "(name withheld)")]
    text = repr(r.rows) + repr(r.errors) + repr(r.imports) + repr(r.counts)
    for value in ("hunter2", "also-secret", "abc", "tiger", "user:pw", "Caf", "안녕", "비밀"):
        assert value not in text
