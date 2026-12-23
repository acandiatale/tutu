"""v2.1z-ex part S: which jar files of the project may go because the build takes the library from the repository
(`sbmig.restructure.jar_cleanup`): candidates, decision, scope edits, the check of the rebuilt artifacts, the record.

No Maven: the dependency trees are the text `dependency:tree` prints, the artifacts are small zips."""
from __future__ import annotations

import hashlib
import io
import posixpath
import zipfile
from pathlib import Path

import pytest

from sbmig.analyze import packaged as pk
from sbmig.build.deptree import parse_tree
from sbmig.core.models import JarCoordinate
from sbmig.restructure import jar_cleanup as jc

GA = "org.example.pub:pub-text"
LIB = "src/main/webapp/WEB-INF/lib/"


def jar_bytes(ga: str = GA, version: str = "1.0", props: bool = True, body: str = "") -> bytes:
    g, a = ga.split(":")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        # a fixed entry time: a file is found by its content, so two calls must give the same bytes
        z.writestr(zipfile.ZipInfo("org/example/X.class"), f"{ga}:{version}:{body}")
        if props:
            z.writestr(zipfile.ZipInfo(f"META-INF/maven/{g}/{a}/pom.properties"),
                       f"groupId={g}\nartifactId={a}\nversion={version}\n")
    return buf.getvalue()


def write(p: Path, data) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


def zipped(p: Path, entries: dict[str, bytes]) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return write(p, buf.getvalue())


def pom(aid: str, deps: str = "", *, managed: str = "", parent: str = "", packaging: str = "war", extra: str = "") -> str:
    par = (f"<parent><groupId>com.example</groupId><artifactId>{parent}</artifactId><version>1</version></parent>"
           if parent else "")
    man = f"<dependencyManagement><dependencies>{managed}</dependencies></dependencyManagement>" if managed else ""
    return (f"<project>\n  {par}<groupId>com.example</groupId><artifactId>{aid}</artifactId><version>1</version>"
            f"<packaging>{packaging}</packaging>\n  {man}<dependencies>{deps}</dependencies>{extra}\n</project>\n")


def dep(ga: str = GA, scope: str = "", version: str = "2.0", more: str = "") -> str:
    g, a = ga.split(":")
    return (f"\n    <dependency>\n      <groupId>{g}</groupId>\n      <artifactId>{a}</artifactId>\n"
            + (f"      <version>{version}</version>\n" if version else "") + more
            + (f"      <scope>{scope}</scope>\n" if scope else "") + "    </dependency>\n  ")


class World:
    """A project folder, a local Maven repository and what `plan` needs of both."""

    def __init__(self, tmp_path: Path):
        self.root, self.repo = tmp_path / "project", tmp_path / "repo"
        self.keys: dict[str, str] = {}
        self.parents: dict[str, str] = {}
        self.files: list[jc.JarFile] = []
        self.tree = ""
        self.repositories = jc.FileRepositories()
        self.remote, self.questions = False, []                    # what a remote repository answers, what it was asked

    def pom(self, rel: str, text: str, key: str, parent: str = "") -> World:
        write(self.root / rel, text)
        self.keys[rel] = key
        if parent:
            self.parents[rel] = parent
        return self

    def publish(self, ga: str = GA, version: str = "2.0", data: bytes | None = None, origin: str | None = "central",
                classifier: str = "") -> bytes:
        """A jar in the local repository; `origin`: the repository id Maven noted beside it, None = no note."""
        g, a = ga.split(":")
        data = data if data is not None else jar_bytes(ga, version)
        name = f"{a}-{version}" + (f"-{classifier}" if classifier else "") + ".jar"
        folder = self.repo / g.replace(".", "/") / a / version
        write(folder / name, data)
        if origin is not None:
            write(folder / "_remote.repositories", f"#NOTE\n#Wed Dec 23\n{name}>{origin}=\n{name[:-4]}.pom>{origin}=\n")
        return data

    def bundle(self, path: str, data: bytes, ga: str = GA, version: str = "1.0", upload: str | None = None,
               **kw) -> jc.JarFile:
        write(self.root / path, data)
        g, _, a = ga.partition(":")
        kw.setdefault("source", "pom_properties")
        j = JarCoordinate(path=upload or path, sha1=hashlib.sha1(data).hexdigest(), group_id=g, artifact_id=a,
                          version=version, **kw)
        dirs = {posixpath.dirname(p) for p in self.keys}
        f = jc.find_files(self.root, [path], [j], lambda _r, listed: listed, dirs)[0]
        self.files.append(f)
        return f

    def chain(self, rel: str) -> list[str]:
        out = [rel]
        while out[-1] in self.parents:
            out.append(self.parents[out[-1]])
        return out

    def artifacts(self) -> list[pk.ArtifactJars]:
        return pk.artifact_jars(self.root, pk.module_infos(self.root, self.keys), pk.Caps())

    @property
    def local(self) -> jc.LocalJars:
        return jc.LocalJars(self.repo)

    @property
    def bundled(self) -> set[str]:
        return {f.sha256 for f in self.files}

    def plan(self) -> jc.Plan:
        return jc.plan(self.files, [], root=self.root, libs=jc.module_libs(parse_tree(self.tree), self.keys),
                       artifacts=self.artifacts(), chain_of=self.chain, local=self.local, bundled=self.bundled,
                       copies=self.copies(), repositories=self.repositories, ask=self.asked)

    def asked(self, lib: jc.Lib) -> str:
        self.questions.append(f"{lib.ga}:{lib.version}")
        return self.remote if isinstance(self.remote, str) else "found" if self.remote else "absent"

    def copies(self) -> list[jc.Copy]:
        dirs = {posixpath.dirname(p) for p in self.keys}
        jars = [p.relative_to(self.root).as_posix() for p in self.root.rglob("*.jar") if "target" not in p.parts]
        return jc.tree_copies(self.root, jars, dirs)

    def edit(self, plan: jc.Plan) -> list[str]:
        return jc.apply_scope_edits(self.root, [e for r in plan.rows for e in r.edits], self.chain)


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def single(w: World, scope: str = "provided", tree_scope: str = "", **bundle) -> jc.JarFile:
    """One WAR module whose WEB-INF/lib holds version 1.0 and whose pom declares version 2.0."""
    w.pom("pom.xml", pom("app", dep(scope=scope)), "com.example:app")
    w.publish()
    old = jar_bytes(version="1.0")
    f = w.bundle(LIB + "pub-text-1.0.jar", old, **bundle)
    zipped(w.root / "target/app-1.war", {"WEB-INF/lib/pub-text-1.0.jar": old, "WEB-INF/web.xml": b"<web-app/>"})
    w.tree = f"com.example:app:war:1\n\\- {GA}:jar:2.0:{tree_scope or scope or 'compile'}\n"
    return f


# ------------------------------------------------------------------------------------------------ S3 candidates
def test_a_listed_jar_is_found_by_content_where_it_is_now(world):
    data = jar_bytes()
    world.keys = {"pom.xml": "a:a", "back/pom.xml": "a:b"}
    write(world.root / "back/lib/x.jar", data)
    write(world.root / "other.jar", b"not listed")
    j = JarCoordinate(path="old/x.jar", sha1=hashlib.sha1(data).hexdigest())
    files = jc.find_files(world.root, ["back/lib/x.jar", "other.jar", "gone.jar"], [j], lambda r, listed: listed,
                          {"", "back"})
    assert [(f.path, f.upload_path, f.module) for f in files] == [("back/lib/x.jar", "old/x.jar", "back")]


@pytest.mark.parametrize("case, why", [
    ({}, ""),
    ({"source": "manifest"}, "no-coordinates"),
    ({"source": "unknown", "ga": ""}, "no-coordinates"),
    ({"system": True}, "system"),
    ({"pom": "<exclude>pub-text-1.0.jar</exclude>"}, "named-in-pom"),
    ({"pom": "<!-- pub-text-1.0.jar -->\n<exclude>pub-text-1.0.jar</exclude><!-- x -->"}, "named-in-pom"),
    ({"pom": "<exclude>PUB-Text-1.0.JAR</exclude>"}, "named-in-pom"),                     # one file on a Windows disk
    ({"system_as": "SRC/main/webapp/WEB-INF/lib/pub-text-1.0.JAR"}, "system"),
    ({"pom": "<arg><![CDATA[<!-- pub-text-1.0.jar -->]]></arg>"}, "named-in-pom"),        # text, not a comment
    ({"pom": "<!-- was here:\n pub-text-1.0.jar --><a/>"}, ""),                            # only a comment names it
    ({"path": "src/main/webapp/applet/pub-text-1.0.jar"}, "web-content"),
    ({"path": "back/keep/pub-text-1.0.jar", "upload": "src/main/webapp/applet/pub-text-1.0.jar"}, "web-content"),
    ({"path": "src/main/resources/static/pub-text-1.0.jar"}, "web-content"),
    ({"restorable": False}, "not-restorable"),
])
def test_never_a_candidate(world, case, why):
    world.pom("pom.xml", pom("app"), "com.example:app")
    path = case.get("path", LIB + "pub-text-1.0.jar")
    f = world.bundle(path, jar_bytes(), ga=case.get("ga", GA), upload=case.get("upload"),
                     source=case.get("source", "pom_properties"))
    roots = jc.web_roots(world.root, ["pom.xml"], ["src/main/webapp/WEB-INF/web.xml"])
    assert jc.never_reason(f, system={case.get("system_as", path)} if {"system", "system_as"} & set(case) else set(), pom_texts=[case.get("pom", "")],
                           roots=roots, restorable=case.get("restorable", True)) == why


def test_a_web_folder_is_known_by_its_web_inf(world):
    assert "web" in jc.web_roots(world.root, [], ["web/WEB-INF/web.xml", "docs/readme.txt"])


REPO_JAR = "order/repo/org/example/pub-text/1.0/pub-text-1.0.jar"


def repo_pom(url: str, tag: str = "repository", rid: str = "project-repo", more: str = "") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<project xmlns="http://maven.apache.org/POM/4.0.0">{more}'
            f"<{tag[:-1]}ies><{tag}><id>{rid}</id><url>{url}</url></{tag}></{tag[:-1]}ies></project>")


@pytest.mark.parametrize("url, folder", [
    ("file://${project.basedir}/repo", "order/repo"),
    ("file:///${basedir}/repo/", "order/repo"),
    ("file:${pom.basedir}/../shared/repo", "shared/repo"),
    ("FILE://${project.basedir}\\repo", "order/repo"),
    ("${project.baseUri}/my%20repo", "order/my repo"),
    ("file:repo", "order/repo"),
    ("file://./repo", "order/repo"),
    ("file://../repo", "repo"),
    ("${where}/repo", "order/libs/repo"),
])
def test_the_folder_of_a_file_repository_is_read_from_its_url(url, folder):
    more = "<properties><where>file://${project.basedir}/libs</where></properties>"
    got = jc.file_repositories([("order/pom.xml", repo_pom(url, more=more))])
    assert (got.folders, got.ids, got.named) == ({folder}, {"project-repo"}, True)
    assert got.holds(f"{folder}/any/name.jar") and not got.holds(LIB + "pub-text-1.0.jar")


@pytest.mark.parametrize("url", ["file:///opt/repo", "file://${user.dir}/repo", "${company.repo}", "file:C:\\r\\${x}"])
def test_an_unresolved_address_keeps_what_lies_as_a_repository(url):
    got = jc.file_repositories([("pom.xml", repo_pom(url))])
    assert got.named and got.ids == {"project-repo"}
    assert got.holds(REPO_JAR) and got.holds("r/g/a/1.0-SNAPSHOT/a-1.0-20261201.101010-1.jar")
    assert got.holds("r/g/a/1.0/a-1.0-jdk15.jar")
    assert not got.holds(LIB + "pub-text-1.0.jar") and not got.holds("g/a/2.0/a-1.0.jar") and not got.holds("")


def test_repositories_of_profiles_plugins_and_inherited_poms_count():
    prof = f"<project><profiles><profile>{repo_pom('file:repo').split('<project xmlns=')[1].split('>', 1)[1]}"
    prof = prof.replace("</project>", "</profile></profiles></project>")
    assert jc.file_repositories([("pom.xml", prof)]).folders == {"repo"}
    assert jc.file_repositories([("pom.xml", repo_pom("file:repo", "pluginRepository"))]).folders == {"repo"}
    # the parent's ${project.basedir} is the child's folder in the child: the layout answers there
    assert jc.file_repositories([("pom.xml", repo_pom("file://${project.basedir}/repo"))]).holds(REPO_JAR)
    # a value two poms write differently is not guessed; a pom that cannot be read may name anything
    two = [("a/pom.xml", "<project><properties><d>x</d></properties></project>"),
           ("b/pom.xml", "<project><properties><d>y</d></properties></project>"), ("c/pom.xml", repo_pom("file:${d}"))]
    assert jc.file_repositories(two).folders == set() and jc.file_repositories(two).holds(REPO_JAR)
    assert jc.file_repositories([("pom.xml", "<project><repo")]).holds(REPO_JAR)


@pytest.mark.parametrize("url", ["https://nexus.example.invalid/repo", "http://${host}/repo"])
def test_a_remote_repository_of_a_pom_protects_nothing(url):
    got = jc.file_repositories([("pom.xml", repo_pom(url))])
    assert got == jc.FileRepositories() and not got.holds(REPO_JAR)


@pytest.mark.parametrize("path, upload, source, why", [
    (REPO_JAR, None, "pom_properties", "project-repository"),
    (REPO_JAR, None, "unknown", "project-repository"),                            # also without coordinates
    ("app-back/keep/pub-text-1.0.jar", REPO_JAR, "pom_properties", "project-repository"),
    (LIB + "pub-text-1.0.jar", None, "pom_properties", ""),
])
def test_a_file_of_a_repository_folder_is_never_a_candidate(world, path, upload, source, why):
    world.pom("pom.xml", pom("app"), "com.example:app")
    f = world.bundle(path, jar_bytes(), upload=upload, source=source)
    repos = jc.file_repositories([("order/pom.xml", repo_pom("file://${project.basedir}/repo"))])
    assert jc.never_reason(f, system=set(), pom_texts=[], roots=set(), restorable=True, repositories=repos) == why
    assert jc.kept_row(f, "project-repository").get("upload_path") == upload


@pytest.mark.parametrize("path", [".mvn/wrapper/maven-wrapper.jar", "svc/.mvn/x.jar", "gradle/wrapper/gradle-wrapper.jar",
                                  "svc/gradle/wrapper/gradle-wrapper.jar"])
def test_the_jar_of_a_build_tool_wrapper_is_no_candidate(world, path):
    write(world.root / path, jar_bytes())
    j = JarCoordinate(path=path, sha1=hashlib.sha1(jar_bytes()).hexdigest(), group_id="org.example",
                      artifact_id="pub-text", version="1.0", source="pom_properties")
    assert jc.find_files(world.root, [path], [j], lambda _r, listed: listed, {""}) == []


# ------------------------------------------------------------------------------------------------ the only copy
@pytest.mark.parametrize("origin, ids, asked", [
    ("central", set(), False),
    ("company-mirror", {"project-repo"}, False),       # the company shape: the id is the one of the settings mirror
    ("", set(), True),                                 # mvn install:install-file
    ("project-repo", {"project-repo"}, True),
    ("project\\ repo", {"project repo"}, True),        # a properties file escapes the blank
    (None, set(), True),                               # no note at all
])
def test_a_library_of_no_known_remote_origin_is_asked_for(world, origin, ids, asked):
    single(world, scope="")
    world.publish(origin=origin)
    if origin is None:
        (world.repo / "org/example/pub/pub-text/2.0/_remote.repositories").unlink()
    world.repositories.ids = ids
    p = world.plan()
    assert [k["why"] for k in p.kept] == (["only-copy"] if asked else [])
    assert world.questions == ([f"{GA}:2.0"] if asked else []) and bool(p.rows) is not asked
    if asked:
        for state in ("unreadable", "anything else"):
            world.remote = state                        # no answer is not "no repository has it"
            assert [k["why"] for k in world.plan().kept] == ["repository-not-asked"]
    world.remote = True                                 # another machine can fetch it: removable as before
    assert len(world.plan().rows) == 1


@pytest.mark.parametrize("path, origin, why", [
    ("repo/org/example/pub/pub-text/1.0/pub-text-1.0.jar", "central", "project-repository"),
    (LIB + "pub-text-1.0.jar", "central", ""), (LIB + "pub-text-1.0.jar", "project-repo", "repository-not-asked"),
    (LIB + "pub-text-1.0.jar", "", "repository-not-asked")])
def test_a_plan_without_the_answers_of_the_step_errs_on_the_side_of_the_file(world, path, origin, why):
    single(world, scope="")                                         # the poms are read, nobody can be asked
    world.publish(origin=origin)
    world.files.clear()
    world.bundle(path, jar_bytes(version="1.0"))
    text = (world.root / "pom.xml").read_text().replace("<dependencies>", "<repositories><repository><id>project-repo</id>"
                                                        "<url>file:repo</url></repository></repositories><dependencies>", 1)
    write(world.root / "pom.xml", text)
    p = jc.plan(world.files, [], root=world.root, libs=jc.module_libs(parse_tree(world.tree), world.keys),
                artifacts=world.artifacts(), chain_of=world.chain, local=world.local, bundled=world.bundled,
                copies=world.copies())
    assert [k["why"] for k in p.kept] == ([why] if why else []) and len(p.rows) == (0 if why else 1)


def test_the_origin_is_read_for_the_file_the_build_takes(world):
    folder = world.repo / "org/example/pub/pub-text"
    write(folder / "1.0-SNAPSHOT/_remote.repositories",
          "pub-text-1.0-20261201.101010-3.jar>nexus=\r\npub-text-1.0-SNAPSHOT.jar>=\r\npub-text-1.0-SNAPSHOT.pom>other=\r\n")
    write(folder / "2.0/_remote.repositories", "pub-text-2.0.jar>=\npub-text-2.0-jdk15.jar>nexus=\npub-text-2.0.pom>central=\n")
    got = {(v, c): world.local.origins(jc.Lib(GA, v, "compile", c)) for v, c in
           (("1.0-SNAPSHOT", ""), ("1.0-20261201.101010-3", ""), ("2.0", ""), ("2.0", "jdk15"), ("3.0", ""), ("../2.0", ""))}
    assert got == {("1.0-SNAPSHOT", ""): {"nexus", ""}, ("1.0-20261201.101010-3", ""): {"nexus", ""}, ("2.0", ""): {""},
                   ("2.0", "jdk15"): {"nexus"}, ("3.0", ""): set(), ("../2.0", ""): set()}


# ------------------------------------------------------------------------------------------------ S5 decision
def test_a_compile_library_replaces_the_file_without_an_edit(world):
    single(world, scope="")
    p = world.plan()
    assert [(r.file.path, r.lib.version, r.needs, r.edits) for r in p.rows] == [
        (LIB + "pub-text-1.0.jar", "2.0", ["target/app-1.war"], ())]
    assert p.kept == []


@pytest.mark.parametrize("tree", ["com.example:app:war:1\n", f"com.example:app:war:1\n\\- {GA}:jar:2.0:test\n",
                                  f"com.example:app:war:1\n\\- {GA}:jar:2.0:system\n",
                                  f"com.example:app:war:1\n\\- {GA}:jar:jdk15:2.0:compile\n",
                                  f"com.example:app:war:1\n\\- {GA}:pom:2.0:compile\n"])
def test_what_the_build_does_not_take_is_kept(world, tree):
    single(world, scope="")
    world.tree = tree
    p = world.plan()
    assert p.rows == [] and [k["why"] for k in p.kept] == ["not-resolved"]


def test_a_classifier_matches_only_the_same_classifier(world):
    world.remote = True
    single(world, scope="")
    data = jar_bytes(body="jdk15")
    world.files.clear()
    world.bundle(LIB + "pub-text-1.0-jdk15.jar", data)
    assert [k["why"] for k in world.plan().kept] == ["not-resolved"]
    world.tree = f"com.example:app:war:1\n\\- {GA}:jar:jdk15:2.0:compile\n"
    assert len(world.plan().rows) == 1


def test_a_module_of_the_project_is_not_a_repository_library(world):
    single(world, scope="")
    world.pom("text/pom.xml", pom("pub-text"), GA)
    world.tree += f"{GA}:jar:2.0\n"
    assert [k["why"] for k in world.plan().kept] == ["not-resolved"]


# ------------------------------------------------------------------------------------------------ used in another way
WAR = "target/app-1.war"


def put(w: World, path: str, inner: str, art: str = WAR, *, upload: str | None = None) -> None:
    """One WAR module that resolves the library; the file at `path` is in `art` at `inner` ("" = nothing packages it)."""
    single(w, scope="")
    w.files.clear()
    (w.root / LIB / "pub-text-1.0.jar").unlink()
    old = jar_bytes()
    w.bundle(path, old, upload=upload)
    zipped(w.root / WAR, {"WEB-INF/web.xml": b"x"})
    if inner:
        zipped(w.root / art, {"WEB-INF/web.xml": b"x", inner: old} if art == WAR else {inner: old})


@pytest.mark.parametrize("path, inner, art, why", [
    ("src/main/resources/plugins/pub-text-1.0.jar", "WEB-INF/classes/plugins/pub-text-1.0.jar", WAR, "packaged-elsewhere"),
    ("src/main/webapp/WEB-INF/agent/pub-text-1.0.jar", "WEB-INF/agent/pub-text-1.0.jar", WAR, "packaged-elsewhere"),
    (LIB + "ext/pub-text-1.0.jar", "WEB-INF/lib/ext/pub-text-1.0.jar", WAR, "packaged-elsewhere"),
    ("tools/lib/pub-text-1.0.jar", "tools/lib/pub-text-1.0.jar", "target/app-tools.zip", "packaged-elsewhere"),
    (LIB + "pub-text-1.0.jar", "app/WEB-INF/lib/pub-text-1.0.jar", "target/app-dist.zip", "packaged-elsewhere"),
    ("src/main/resources/x/pub-text-1.0.jar", "x/pub-text-1.0.jar", "target/app-1-plain.jar", "packaged-elsewhere"),
    ("lib/pub-text-1.0.jar", "", "", "not-packaged"),
    ("src/main/webapp/WEB-INF/agent/pub-text-1.0.jar", "", "", "not-packaged"),
    ("dev/pub-text-1.0.jar", "WEB-INF/lib/pub-text-1.0.jar", WAR, ""),                      # a build step copies it there
    ("dev/pub-text-1.0.jar", "WEB-INF/lib-provided/pub-text-1.0.jar", WAR, ""),
    (LIB + "pub-text-1.0.jar", "", "", ""),
])
def test_only_a_file_used_as_a_library_of_the_application_may_go(world, path, inner, art, why):
    put(world, path, inner, art)
    p = world.plan()
    assert [(k["path"], k["why"]) for k in p.kept] == ([(path, why)] if why else [])
    assert [r.needs for r in p.rows] == ([] if why else [[WAR]])


def test_a_moved_file_is_judged_by_the_place_it_was_uploaded_to(world):
    put(world, "carried/pub-text-1.0.jar", "", upload="WebContent/WEB-INF/lib/pub-text-1.0.jar")
    assert len(world.plan().rows) == 1


def test_a_moved_file_that_stays_is_recorded_with_its_uploaded_place(world):
    put(world, "app-back/lib/pub-text-1.0.jar", "", upload="tools/lib/pub-text-1.0.jar")
    assert world.plan().kept == [{"path": "app-back/lib/pub-text-1.0.jar", "ga": GA, "why": "not-packaged",
                                  "upload_path": "tools/lib/pub-text-1.0.jar"}]


def test_a_library_that_is_also_in_a_distribution_stays(world):
    single(world, scope="")
    zipped(world.root / "target/app-dist.zip", {"lib/pub-text-1.0.jar": jar_bytes()})
    assert [k["why"] for k in world.plan().kept] == ["packaged-elsewhere"]


def test_a_script_folder_with_the_same_bytes_as_the_web_library_stays(world):
    f = single(world, scope="")                                 # the copy in the WAR is the one of WEB-INF/lib
    world.bundle("tools/lib/pub-text-1.0.jar", jar_bytes())
    p = world.plan()
    assert [r.file.path for r in p.rows] == [f.path]
    assert [(k["path"], k["why"]) for k in p.kept] == [("tools/lib/pub-text-1.0.jar", "not-packaged")]


@pytest.mark.parametrize("scope", ["", "provided"])
def test_a_jar_in_the_lib_folder_of_an_ear_stays(world, scope):
    world.pom("web/pom.xml", pom("web", dep(scope=scope)), "com.example:web")
    world.pom("ear/pom.xml", pom("ear", packaging="ear"), "com.example:ear")
    lib = world.publish()
    world.bundle("ear/src/main/application/lib/pub-text-1.0.jar", jar_bytes())
    where = "WEB-INF/lib-provided/" if scope else "WEB-INF/lib/"
    inner = zipped(world.root / "web/target/web-1.war", {f"{where}pub-text-2.0.jar": lib}).read_bytes()
    zipped(world.root / "ear/target/ear-1.ear", {"web.war": inner, "lib/pub-text-1.0.jar": jar_bytes()})
    world.tree = f"com.example:web:war:1\n\\- {GA}:jar:2.0:{scope or 'compile'}\ncom.example:ear:ear:1\n"
    p = world.plan()
    assert p.rows == [] and [k["why"] for k in p.kept] == ["packaged-elsewhere"]


def split(w: World, back_scope: str) -> None:
    """The split layout: the file stays in back's web folder, only the Boot executable is deployable."""
    w.pom("back/pom.xml", pom("back", dep(scope=back_scope), packaging="jar"), "com.example:back")
    w.pom("boot/pom.xml", pom("boot", packaging="jar"), "com.example:boot")
    w.publish()
    w.bundle("back/" + LIB + "pub-text-1.0.jar", jar_bytes(), upload=LIB + "pub-text-1.0.jar")
    zipped(w.root / "back/target/back-1.jar", {"a.class": b"x"})
    zipped(w.root / "boot/target/boot-1.jar", {"BOOT-INF/classes/a.class": b"x"})
    boot = f"|  \\- {GA}:jar:2.0:compile\n" if back_scope != "provided" else ""
    w.tree = (f"com.example:back:jar:1\n\\- {GA}:jar:2.0:{back_scope or 'compile'}\n"
              f"com.example:boot:jar:1\n+- com.example:back:jar:1:compile\n{boot}\\- a:b:jar:1:compile\n")


def test_an_unpackaged_web_inf_lib_file_needs_every_deployable_that_uses_its_module(world):
    split(world, "")
    p = world.plan()
    assert [(r.needs, r.edits) for r in p.rows] == [(["boot/target/boot-1.jar"], ())]


def test_a_provided_scope_of_the_module_behind_the_deployable_is_edited_there(world):
    split(world, "provided")
    p = world.plan()
    assert [r.edits for r in p.rows] == [(jc.ScopeEdit("back/pom.xml", GA),)]


# ------------------------------------------------------------------------------------------------ S6 provided
def test_provided_loses_its_scope_and_nothing_else_of_the_pom_changes(world):
    single(world)
    p = world.plan()
    before = (world.root / "pom.xml").read_text()
    assert world.edit(p) == ["pom.xml"]
    assert (world.root / "pom.xml").read_text() == before.replace("      <scope>provided</scope>\n", "")


@pytest.mark.parametrize("own", ["", "provided"])
def test_a_management_entry_is_never_edited_the_module_says_compile_instead(world, own):
    # other modules read the management entry too; the as-is scope restore may have copied it into the module
    single(world)
    world.pom("pom.xml", pom("app", dep(version="", scope=own), parent="top"), "com.example:app", parent="top/pom.xml")
    world.pom("top/pom.xml", pom("top", managed=dep(scope="provided"), packaging="pom"), "com.example:top")
    top = (world.root / "top/pom.xml").read_bytes()
    p = world.plan()
    assert p.rows[0].edits == (jc.ScopeEdit("pom.xml", GA, scope="compile"),)
    assert world.edit(p) == ["pom.xml"] and (world.root / "top/pom.xml").read_bytes() == top
    text = (world.root / "pom.xml").read_text()
    assert text.count("<scope>compile</scope>") == 1 and "provided" not in text
    assert jc.record("done", removed=p.rows)["removed"][0]["scope_edit"] == "pom.xml"


def test_a_scope_an_outside_parent_manages_is_overridden_in_the_module(world):
    single(world)
    world.pom("pom.xml", pom("app", dep(version="")), "com.example:app")
    assert world.plan().rows[0].edits == (jc.ScopeEdit("pom.xml", GA, scope="compile"),)


def test_the_nearest_management_entry_counts(world):
    single(world)
    world.pom("pom.xml", pom("app", dep(scope="provided"), managed=dep(), parent="top"), "com.example:app",
              parent="top/pom.xml")
    world.pom("top/pom.xml", pom("top", managed=dep(scope="provided"), packaging="pom"), "com.example:top")
    assert world.plan().rows[0].edits == (jc.ScopeEdit("pom.xml", GA),)


def test_a_declaration_above_the_module_is_not_edited(world):
    single(world)
    world.pom("pom.xml", pom("app", parent="top"), "com.example:app", parent="top/pom.xml")
    world.pom("top/pom.xml", pom("top", dep(scope="provided"), packaging="pom"), "com.example:top")
    assert [k["why"] for k in world.plan().kept] == ["provided-not-editable"]


def test_property_coordinates_and_scope_are_read(world):
    single(world)
    text = pom("app", dep("${g}:pub-text", scope="${s}"), extra="<properties><g>org.example.pub</g><s>provided</s></properties>")
    world.pom("pom.xml", text, "com.example:app")
    p = world.plan()
    world.edit(p)
    assert "${s}" not in (world.root / "pom.xml").read_text()


@pytest.mark.parametrize("deps, managed, extra", [
    ("", "", ""),                                                       # the scope comes from outside the tree
    (dep(scope="${unknown}", version=""), dep(scope="provided"), ""),
    (dep(scope="provided") + dep(scope="provided"), "", ""),
    (dep(scope="provided"), "", f"<profiles><profile><id>p</id><dependencies>{dep()}</dependencies></profile></profiles>"),
    (dep(scope="${unknown}"), "", ""),
])
def test_a_scope_whose_declaration_is_not_unique_keeps_the_file(world, deps, managed, extra):
    single(world)
    world.pom("pom.xml", pom("app", deps, managed=managed, extra=extra), "com.example:app")
    p = world.plan()
    assert p.rows == [] and [k["why"] for k in p.kept] == ["provided-not-editable"]


@pytest.mark.parametrize("ga, kw", [
    ("javax.servlet:servlet-api", {}), ("org.apache.tomcat:tomcat-juli", {}),
    (GA, {"provides": ["javax.servlet", "javax.servlet.http"]}), (GA, {"scope": "provided"}),
])
def test_a_container_api_stays_provided(world, ga, kw):
    a = ga.split(":")[1]
    world.pom("pom.xml", pom("app", dep(ga, scope="provided")), "com.example:app")
    old = jar_bytes(ga)
    world.bundle(f"{LIB}{a}-1.0.jar", old, ga=ga, **kw)
    zipped(world.root / "target/app-1.war", {f"WEB-INF/lib/{a}-1.0.jar": old})
    world.tree = f"com.example:app:war:1\n\\- {ga}:jar:2.0:provided\n"
    p = world.plan()
    assert p.rows == [] and [k["why"] for k in p.kept] == ["provided-not-editable"]


def test_a_boot_jar_that_already_holds_the_provided_library_needs_no_edit(world):
    single(world)
    world.pom("pom.xml", pom("app", dep(scope="provided"), packaging="jar"), "com.example:app")
    (world.root / "target/app-1.war").unlink()
    zipped(world.root / "target/app-1.jar", {"BOOT-INF/lib/pub-text-2.0.jar": world.publish()})
    assert [r.edits for r in world.plan().rows] == [()]


def test_a_library_in_lib_provided_only_still_needs_the_edit(world):
    single(world)
    zipped(world.root / "target/app-1.war", {"WEB-INF/lib/pub-text-1.0.jar": jar_bytes(),
                                             "WEB-INF/lib-provided/pub-text-2.0.jar": world.publish()})
    assert len(world.plan().rows[0].edits) == 1


CORE = "org.example.pub:pub-core"


def carried(w: World, carrier_file: bool) -> None:
    """pub-core comes with pub-text, which the pom declares provided: Maven makes both provided."""
    single(w)
    if not carrier_file:
        w.files.clear()
    old = jar_bytes(CORE)
    w.publish(CORE)
    w.bundle(LIB + "pub-core-1.0.jar", old, ga=CORE)
    zipped(w.root / "target/app-1.war", {"WEB-INF/lib/pub-text-1.0.jar": jar_bytes(), "WEB-INF/lib/pub-core-1.0.jar": old})
    w.tree = f"com.example:app:war:1\n\\- {GA}:jar:2.0:provided\n   \\- {CORE}:jar:2.0:provided\n"


def test_a_transitive_provided_library_goes_along_with_the_edit_of_its_direct_dependency(world):
    carried(world, True)
    p = world.plan()
    edit = jc.ScopeEdit("pom.xml", GA)
    assert {r.file.ga: r.edits for r in p.rows} == {GA: (edit,), CORE: (edit,)} and p.kept == []
    assert len(jc.with_shared_edits([p.rows[0]], p.rows)) == 2                     # and goes back with it
    before = (world.root / "pom.xml").read_text()
    assert world.edit(p) == ["pom.xml"]
    assert (world.root / "pom.xml").read_text() == before.replace("      <scope>provided</scope>\n", "")
    assert {r["scope_edit"] for r in jc.record("done", removed=p.rows)["removed"]} == {"pom.xml"}


def test_a_transitive_provided_library_alone_gets_no_edit(world):
    carried(world, False)                                     # nobody edits its direct dependency
    p = world.plan()
    assert p.rows == [] and [k["why"] for k in p.kept] == ["provided-not-editable"]


def test_a_transitive_library_a_management_entry_makes_provided_stays(world):
    # the edit of its direct dependency would not reach it, and must not be put back because of it
    carried(world, True)
    world.pom("pom.xml", pom("app", dep(scope="provided"), managed=dep(CORE, scope="provided")), "com.example:app")
    p = world.plan()
    assert [r.file.ga for r in p.rows] == [GA] and [(k["ga"], k["why"]) for k in p.kept] == [(CORE, "provided-not-editable")]


def test_files_that_share_an_edit_go_back_together(world):
    f = single(world)
    world.bundle("old/WEB-INF/lib/pub-text-1.0.jar", (world.root / f.path).read_bytes())
    p = world.plan()
    assert len(p.rows) == 2 and p.rows[0].edits == p.rows[1].edits
    assert len(jc.with_shared_edits([p.rows[0]], p.rows)) == 2


# ------------------------------------------------------------------------------------------------ is it that library?
@pytest.mark.parametrize("name, source, own, why", [
    ("pub-text-1.0.jar", "pom_properties", None, ""),
    ("pub-text.jar", "pom_properties", None, ""),
    ("text-lib.jar", "pom_properties", None, "name-not-usual"),
    ("pub-text-1.1.jar", "pom_properties", None, "name-not-usual"),
    ("text-lib.jar", "sha1_lookup", None, "name-not-usual"),      # the answer may be about a classifier jar
    ("text-lib.jar", "name_lookup", None, ""),                    # the analysis compared the content
    ("text-lib.jar", "pom_properties", "same", ""),
    ("pub-text-1.0.jar", "pom_properties", "other", "content-differs"),
    ("text-lib.jar", "pom_properties", "other", "content-differs"),
    ("text-lib.jar", "name_lookup", "other", "content-differs"),
])
def test_a_file_goes_only_when_it_is_the_plain_artifact(world, name, source, own, why):
    single(world, scope="")
    world.files.clear()
    (world.root / LIB / "pub-text-1.0.jar").unlink()
    world.bundle(LIB + name, jar_bytes(), source=source)
    if own:
        world.publish(version="1.0", data=jar_bytes(body="" if own == "same" else "patched"))
    p = world.plan()
    assert [k["why"] for k in p.kept] == ([why] if why else []) and len(p.rows) == (0 if why else 1)


def test_a_classifier_jar_is_compared_with_the_classifier_jar(world):
    world.remote = True
    single(world, scope="")
    world.files.clear()
    data = jar_bytes(body="jdk15")
    world.bundle(LIB + "pub-text-1.0-jdk15.jar", data)
    world.tree = f"com.example:app:war:1\n\\- {GA}:jar:jdk15:2.0:compile\n"
    folder = world.repo / "org/example/pub/pub-text/1.0"
    write(folder / "pub-text-1.0-jdk15.jar", data)
    write(folder / "pub-text-1.0.jar", jar_bytes())
    assert len(world.plan().rows) == 1
    write(folder / "pub-text-1.0-jdk15.jar", jar_bytes(body="patched"))
    assert [k["why"] for k in world.plan().kept] == ["content-differs"]


# ------------------------------------------------------------------------------------------------ several modules
def two_wars(w: World, admin_file: bool = True) -> None:
    """Two WAR modules ship the same bytes; only web's build resolves the library."""
    old = jar_bytes()
    w.pom("web/pom.xml", pom("web", dep()), "com.example:web")
    w.pom("admin/pom.xml", pom("admin"), "com.example:admin")
    w.publish()
    for m in ("web", "admin"):
        if m == "web" or admin_file:
            w.bundle(f"{m}/{LIB}pub-text-1.0.jar", old)
        zipped(w.root / f"{m}/target/{m}-1.war", {"WEB-INF/lib/pub-text-1.0.jar": old})
    w.tree = f"com.example:web:war:1\n\\- {GA}:jar:2.0:compile\ncom.example:admin:war:1\n"


def test_the_same_file_in_two_modules_is_judged_per_module(world):
    two_wars(world)
    p = world.plan()
    assert [(r.file.path, r.needs) for r in p.rows] == [(f"web/{LIB}pub-text-1.0.jar", ["web/target/web-1.war"])]
    assert [(k["path"], k["why"]) for k in p.kept] == [(f"admin/{LIB}pub-text-1.0.jar", "not-resolved")]
    copies = world.copies()
    zipped(world.root / "web/target/web-1.war", {"WEB-INF/lib/pub-text-2.0.jar": world.publish()})
    assert jc.failed(p.rows, world.artifacts(), world.local, world.bundled, copies) == []     # admin's copy is admin's


def test_a_copy_no_other_file_explains_is_the_files_own(world):
    two_wars(world, admin_file=False)                      # admin's WAR takes the file from web's folder
    assert world.plan().rows == [] and [k["why"] for k in world.plan().kept] == ["not-resolved"]


def test_two_files_of_one_module_both_count_as_the_holder(world):
    f = single(world, scope="")
    write(world.root / "lib/copy.jar", (world.root / f.path).read_bytes())
    p = world.plan()
    assert [r.needs for r in p.rows] == [["target/app-1.war"]]
    assert len(jc.failed(p.rows, world.artifacts(), world.local, world.bundled, world.copies())) == 1


def test_a_file_that_would_need_two_poms_edited_stays(world):
    old = jar_bytes()
    for m in ("web", "admin"):
        world.pom(f"{m}/pom.xml", pom(m, dep(scope="provided")), f"com.example:{m}")
        zipped(world.root / f"{m}/target/{m}-1.war", {"WEB-INF/lib/pub-text-1.0.jar": old})
    world.publish()
    world.bundle("lib/pub-text-1.0.jar", old)
    world.tree = "".join(f"com.example:{m}:war:1\n\\- {GA}:jar:2.0:provided\n" for m in ("web", "admin"))
    assert [k["why"] for k in world.plan().kept] == ["provided-not-editable"]


def guard(w: World, rows, before) -> tuple[list[str], list[str]]:
    names, back = jc.changed_elsewhere(rows, before, w.artifacts())
    return names, [r.file.path for r in back]


def test_an_artifact_no_file_needs_must_keep_its_libraries(world):
    two_wars(world)
    p, before = world.plan(), world.artifacts()
    old, admin_war = jar_bytes(), world.root / "admin/target/admin-1.war"
    zipped(world.root / "web/target/web-1.war", {"WEB-INF/lib/pub-text-2.0.jar": b"x"})
    assert guard(world, p.rows, before) == ([], [])
    kept = {"WEB-INF/lib/pub-text-1.0.jar": old}
    zipped(admin_war, {**kept, "WEB-INF/x/y.jar": b"x"})
    assert guard(world, p.rows, before) == ([], [])                                     # not a library folder
    for extra in ("WEB-INF/lib/z.jar", "WEB-INF/lib-provided/z.jar"):
        # nothing ties the change to a file: every file goes back
        zipped(admin_war, {**kept, extra: b"x"})
        assert guard(world, p.rows, before) == (["admin/target/admin-1.war"], [f"web/{LIB}pub-text-1.0.jar"])


def test_an_unpackaged_twin_does_not_hide_a_lost_library(world):
    """admin's WAR copies web's folder, and an unpackaged folder of admin holds the same bytes: the copy looks like
    that file's, but it goes with web's file."""
    two_wars(world, admin_file=False)
    write(world.root / "admin/dev-lib/pub-text-1.0.jar", jar_bytes())
    other = world.bundle(f"web/{LIB}pub-csv-1.0.jar", jar_bytes("org.example.pub:pub-csv"), ga="org.example.pub:pub-csv")
    world.publish("org.example.pub:pub-csv")
    world.tree = world.tree.replace("com.example:admin", "\\- org.example.pub:pub-csv:jar:2.0:compile\ncom.example:admin", 1)
    p, before = world.plan(), world.artifacts()
    assert {r.file.path for r in p.rows} == {f"web/{LIB}pub-text-1.0.jar", other.path}
    zipped(world.root / "web/target/web-1.war", {"WEB-INF/lib/pub-text-2.0.jar": b"x"})
    zipped(world.root / "admin/target/admin-1.war", {"WEB-INF/web.xml": b"x"})
    want = (["admin/target/admin-1.war"], [f"web/{LIB}pub-text-1.0.jar"])              # not the file of another library
    assert guard(world, p.rows, before) == want
    # also when another removed file needs that WAR
    next(r for r in p.rows if r.file is other).needs.append("admin/target/admin-1.war")
    assert guard(world, p.rows, before) == want


def test_a_changed_artifact_takes_the_scope_edits_back(world):
    two_wars(world)
    p, before = world.plan(), world.artifacts()
    edited = jc.Planned(world.files[1], p.rows[0].lib, ["web/target/web-1.war"], (jc.ScopeEdit("web/pom.xml", GA),))
    zipped(world.root / "admin/target/admin-1.war", {"WEB-INF/lib/pub-text-1.0.jar": jar_bytes(),
                                                     "WEB-INF/lib/z.jar": b"x"})
    assert guard(world, [p.rows[0], edited], before)[1] == [edited.file.path]


OLD, NEW = {"WEB-INF/lib/pub-text-1.0.jar": "1.0"}, {"WEB-INF/lib/pub-text-2.0.jar": "2.0"}
OTHER = {"lib/other.jar": "other"}


@pytest.mark.parametrize("art, had, has, back", [
    ("target/app-tools.zip", OTHER, {}, True),                        # a jar that is no copy of the removed file
    ("target/app-tools.zip", OTHER, None, True),                      # the whole archive is gone
    ("target/app-tools.zip", OTHER, {"lib/other.jar": "changed"}, False),      # a rebuilt jar at the same place
    ("target/app-tools.zip", {}, None, False),                        # held no jar
    ("target/app-tools.zip", {}, OTHER, False),                       # nothing was lost
    ("target/app-1.ear", {"lib/a.jar": "a", "b.jar": "b"}, {"b.jar": "b"}, True),
    ("target/app-1-plain.jar", {"x/a.jar": "a"}, {}, True),
    (WAR, {**OLD, "WEB-INF/agent/a.jar": "a"}, NEW, True),            # the WAR the removed file needs
    (WAR, {**OLD, "WEB-INF/lib/a.jar": "a"}, NEW, True),
    (WAR, {**OLD, "WEB-INF/lib-provided/a.jar": "a"}, {**NEW, "WEB-INF/lib/a.jar": "a"}, False),   # a lifted scope
    (WAR, OLD, NEW, False),
])
def test_a_jar_lost_in_any_artifact_takes_the_files_back(world, art, had, has, back):
    f = single(world, scope="")
    p = world.plan()
    zipped(world.root / art, {k: v.encode() if v != "1.0" else jar_bytes() for k, v in had.items()})
    before = world.artifacts()
    zipped(world.root / WAR, {k: world.publish() for k in NEW})
    if has is None:
        (world.root / art).unlink()
    else:
        zipped(world.root / art, {k: v.encode() if v != "2.0" else world.publish() for k, v in has.items()})
    assert guard(world, p.rows, before) == (([art], [f.path]) if back else ([], []))


def test_a_library_of_another_version_in_the_library_folder_is_not_lost(world):
    csv = "org.example.pub:pub-csv"
    single(world, scope="")
    p = world.plan()
    zipped(world.root / WAR, {"WEB-INF/lib/pub-text-1.0.jar": jar_bytes(), "WEB-INF/lib/pub-csv-1.0.jar": jar_bytes(csv)})
    before = world.artifacts()
    zipped(world.root / WAR, {"WEB-INF/lib/pub-text-2.0.jar": world.publish(),
                              "WEB-INF/lib/pub-csv-1.1.jar": jar_bytes(csv, "1.1")})
    assert guard(world, p.rows, before) == ([], [])


def test_an_archive_with_the_build_time_in_its_name_is_the_same_archive(world):
    single(world, scope="")
    p = world.plan()
    zipped(world.root / "target/app-20260101-0900.zip", {"lib/other.jar": b"x"})
    before = world.artifacts()
    zipped(world.root / WAR, {k: world.publish() for k in NEW})
    (world.root / "target/app-20260101-0900.zip").unlink()
    zipped(world.root / "target/app-20260101-0903.zip", {"lib/other.jar": b"x"})
    assert guard(world, p.rows, before) == ([], [])


# ------------------------------------------------------------------------------------------------ S7 the check
def check(w: World, entries: dict[str, bytes]) -> tuple[list[jc.Planned], list[jc.Planned]]:
    p = w.plan()
    zipped(w.root / "target/app-1.war", entries)
    return p.rows, jc.failed(p.rows, w.artifacts(), w.local, w.bundled, w.copies())


def test_confirmed_with_the_measured_version(world):
    single(world)
    newer = world.publish(version="2.1")                # what Maven really took after the edit
    rows, bad = check(world, {"WEB-INF/lib/pub-text-2.1.jar": newer})
    assert bad == [] and rows[0].version == "2.1" and rows[0].artifacts == ["target/app-1.war"]


@pytest.mark.parametrize("entries", [
    {},                                                                                    # the library is missing
    {"WEB-INF/lib-provided/pub-text-2.0.jar": "2.0"},                                      # not where Tomcat reads
    {"WEB-INF/lib/pub-text-2.0.jar": "2.0", "WEB-INF/old/pub-text-1.0.jar": "1.0"},        # a copy is left
    {"WEB-INF/lib/pub-text-0.9.jar": "0.9"},                                               # another bundled file
])
def test_not_confirmed(world, entries):
    single(world)
    world.publish(version="0.9")
    world.files.append(world.bundle("lib/pub-text-0.9.jar", jar_bytes(version="0.9"), version="0.9"))
    rows, bad = check(world, {k: jar_bytes(version=v) for k, v in entries.items()})
    assert rows[0] in bad


def test_a_file_equal_to_the_repository_jar_is_the_library_once(world):
    single(world, scope="")
    same = world.publish()
    world.files.clear()
    world.bundle(LIB + "pub-text-2.0.jar", same, version="2.0")
    zipped(world.root / "target/app-1.war", {"WEB-INF/lib/pub-text-2.0.jar": same})
    assert check(world, {"WEB-INF/lib/pub-text-2.0.jar": same})[1] == []
    assert len(check(world, {"WEB-INF/lib/pub-text-2.0.jar": same, "WEB-INF/x/pub-text-2.0.jar": same})[1]) == 1


# ------------------------------------------------------------------------------------------------ the artifact reader
def test_the_reader_lists_nested_jars_and_the_wars_inside_an_ear(tmp_path):
    write(tmp_path / "pom.xml", pom("app", packaging="ear"))
    old = jar_bytes()
    inner = zipped(tmp_path / "w.war", {"WEB-INF/lib/a.jar": old, "WEB-INF/lib/broken.jar": b"no zip"}).read_bytes()
    zipped(tmp_path / "target/app-1.ear", {"web.war": inner, "lib/b.jar": old})
    zipped(tmp_path / "target/app-1-exec.jar", {"BOOT-INF/lib/a.jar": old})
    write(tmp_path / "target/leftover.zip", b"no zip")
    arts = {a.artifact: a for a in pk.artifact_jars(tmp_path, pk.module_infos(tmp_path, ["pom.xml"]), pk.Caps())}
    assert {k: v.deployable for k, v in arts.items()} == {
        "target/app-1.ear": False, "target/app-1.ear!web.war": True, "target/app-1-exec.jar": True}
    assert [(e.path, e.keys, bool(e.sha256)) for e in arts["target/app-1.ear!web.war"].jars] == [
        ("WEB-INF/lib/a.jar", (GA,), True), ("WEB-INF/lib/broken.jar", (), True)]


def test_the_reader_raises_for_a_main_artifact_it_cannot_read(tmp_path):
    write(tmp_path / "pom.xml", pom("app"))
    write(tmp_path / "target/app-1.war", b"no zip")
    with pytest.raises(pk.ArchiveError):
        pk.artifact_jars(tmp_path, pk.module_infos(tmp_path, ["pom.xml"]), pk.Caps())


# ------------------------------------------------------------------------------------------------ S8 record
def test_the_record_has_the_agreed_shape_and_no_file_twice(world):
    f = single(world)
    rows = world.plan().rows
    rec = jc.record("done", removed=rows, kept=[{"path": "b", "ga": "", "why": "system"}, {"path": "a", "ga": "", "why": "x"},
                                                {"path": "b", "ga": "", "why": "not-confirmed"}])
    assert list(rec) == ["state", "why", "removed", "kept"]
    assert rec["removed"] == [{"path": f.path, "upload_path": f.path, "ga": GA, "file_version": "1.0", "version": "2.0",
                               "module": "", "artifacts": [], "scope_edit": "pom.xml"}]
    assert [k["path"] for k in rec["kept"]] == ["a", "b"]
