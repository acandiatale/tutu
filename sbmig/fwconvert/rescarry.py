"""사내 규정 전환에서 원본의 classpath 폴더에 있는 그 밖의 파일을 결과 프로젝트의 같은 classpath 경로로 옮기는 모듈.
옮기지 않은 파일은 이유와 함께 행으로 남긴다.

Contract: docs/INTERFACES.md "v2.1z-ec" (the PM's contract `CONTRACT-EC.md`, decisions D1 to D9). Called once by
``ctxcarry._Carry.run`` after the bean definition files and the properties files a bean names were carried, with
the same tree walk (``ctxcarry._Tree``), the same ``used`` set and the same rows. Reads only the source tree; the
bytes go into ``ContextCarry.files`` as ``CarriedBytes`` (held once, ``text`` empty: no reader of a context file's
``text`` exists, ``pipeline._write_exact`` writes ``data``).

Classpath roots of this step (D1): the three shapes of ``_Tree`` (``…/src/main/resources``, ``…WEB-INF/classes``, a
``src`` folder without ``main``), found from every regular file the walk kept, where a ``src`` folder counts only
when it is a Java source folder of the class carry's plan (``OwnCarry.source_roots``; without a plan, a folder that
holds a ``.java`` file). ``_Tree``'s own roots are not changed. A backup-like root (``naming.backup_like``) is not read
when another root exists, one ``backup`` row each with its count of regular files (D2). A folder the walk does not
enter by its name (``inventory.SKIP_DIRS``) inside a root is one ``skipped-folder`` row (R3), unless the name is one
of Maven's default excludes (S3). Placement order (R5):
every file of a root that holds no ``.class`` file before any file of a build-output root; inside each group shallow
classpath paths first, then by path.

Order of decisions for one file: accounted by another part (carried already, a reached bean file or an unreached one
with its ``not-declared`` row, a file the properties carry handled, ``accounted`` of the pipeline, the datasource
step's files, a ``web.xml``, ``.class`` / ``.jar``, a ``.java`` file the class carry judged) = no row; a name of
Maven's default resource excludes (a file name, or a folder name on the path; knowledge) = no row (S3); a file at a
datasource file's classpath path in another folder = no row with the same bytes, else ``datasource-copy`` (S2); any
other accounted classpath path is taken at EVERY root, so a copy elsewhere is never carried and gets no row (R1); a
``.java`` file in one of the class carry's source folders it did not judge = ``limit``, which happens only past its
candidate cap (``owncarry.JAVA_CAP``; a source folder at the project root included, S4); a link, a non-regular entry or a
name that is not UTF-8 = ``unreadable``; the bytes of a datasource password file = ``datasource-copy`` (R2); a SQL
mapper or its configuration by content = ``mapper``; an excluded name = ``excluded``; over the per-file cap =
``too-large``; the target taken (case ignored, also a file / folder clash, also a package folder or class file of a
Java file of the result module, R6) = no row when it holds the same bytes from another source, else ``collision``;
the count or byte cap reached = ``limit`` (and every later file); unreadable at read time = ``unreadable``; a file
that defines a key the datasource settings took a secret from (``DatasourceScan.secret_keys``, read as Java properties
from the bytes about to be carried, so within the carry's own size limit) = ``datasource-copy`` (S1). At most
``max_resource_rows`` rows per reason. Last, a file the project's own build copies into the classes from a folder
that is no classpath folder is a ``build-copy:not-on-classpath`` row (v2.1z-fy, ``buildcopy``); exact numbers in ``ContextCarry.left_counts``. No content enters a row: paths
only (masked by ``ctxcarry._shown``)."""
from __future__ import annotations

import fnmatch
import os
import posixpath
import re
from collections.abc import Callable
from typing import Any

from .carry import KIND_BUILD_COPY, KIND_RESOURCE, CarriedBytes
from .naming import backup_like

# 이보다 작은 파일은 비밀번호 키를 찾을 때 늘 properties 형식으로 읽는다. 큰 파일은 키 이름이 바이트에 있을 때만 읽는다
PARSE_ALWAYS_BYTES = 1024 * 1024
# 컴파일하는 파일과 다른 부분이 맡는 파일의 확장자. 행 없이 건너뛴다
_SKIP_EXTS = (".java", ".class", ".jar")


def _glob(pattern: str) -> re.Pattern[str]:
    """옮기지 않을 파일을 정한 패턴을 대소문자를 무시하는 정규식으로 바꾼다.
    ``*``는 폴더 하나 안에서, ``**``는 하위 폴더까지 맞고, ``?``는 한 문자에 맞는다."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE)


def name_match(pattern: str, name: str) -> bool:
    """이름 하나를 ``*``(아무 글자)와 ``?``(글자 하나)만 쓰는 패턴에 맞춘다. 정규식을 만들지 않는다.

    The usual two-pointer wildcard match with one remembered star: at most ``len(pattern) * len(name)`` steps, and
    the patterns are knowledge values a few characters long. No character of project text becomes a pattern."""
    p = n = 0
    star, mark = -1, 0
    while n < len(name):
        if p < len(pattern) and pattern[p] in ("?", name[n]):
            p += 1
            n += 1
        elif p < len(pattern) and pattern[p] == "*":
            star, mark = p, n
            p += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            n = mark
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


def printable(rel: str) -> str:
    """행에 쓸 경로를 반환한다. UTF-8이 아닌 이름의 바이트는 역슬래시 표기로 바꾼다."""
    try:
        rel.encode("utf-8")
        return rel
    except UnicodeEncodeError:
        return rel.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def _ancestors(path: str) -> list[str]:
    """경로의 상위 폴더를 가까운 것부터 반환한다."""
    out = []
    d = posixpath.dirname(path)
    while d:
        out.append(d)
        d = posixpath.dirname(d)
    return out


class _Step:
    """그 밖의 파일 옮기기 한 번의 상태를 담는 클래스."""

    def __init__(self, carry: Any) -> None:
        """빈 설정 옮기기의 상태(``carry``)를 이어받는다. 파일 목록, 규칙, 이미 차지한 경로, 결과를 함께 쓴다."""
        self.c = carry
        self.tree = carry.tree
        self.rules = carry.rules
        self.result = carry.result
        self.excluded = [(p, _glob(p)) for p in self.rules.res_excluded if p]
        self.exact: dict[str, int] = {}

    # ---- 행 -------------------------------------------------------------------------------

    def row(self, why: str, name: str, file: str, ref: str = "", kind: str = KIND_RESOURCE) -> None:
        """옮기지 않은 파일을 이유(``why``)와 함께 행으로 남긴다.
        행은 이유마다 상한까지만 남기고, 전체 개수는 빠짐없이 센다."""
        key = f"{kind}:{why}"
        self.exact[key] = self.exact.get(key, 0) + 1
        if self.exact[key] <= self.rules.max_resource_rows:
            self.c.row(kind, printable(name), why, file=printable(file), ref=printable(ref))

    # ---- classpath 폴더 ----------------------------------------------------------------------

    def roots(self, entries: list[tuple[str, str]]) -> list[str]:
        """원본에서 classpath 루트가 되는 폴더를 찾는다. 이 폴더 아래의 파일만 옮기기 대상이다.
        ``src/main/resources``, ``WEB-INF/classes``, 그리고 자바 소스 폴더로 쓰는 ``src``가 해당한다.
        폴더가 겹칠 때 안쪽 폴더를 먼저 고르도록 긴 경로부터 반환한다. 없으면 빈 목록이고 옮길 파일이 없다."""
        parents: set[str] = set()
        for rel, state in entries:
            if state == "regular":
                parents.update(_ancestors(rel))
        # 이름 때문에 들어가지 않은 폴더도 그 위 폴더가 있다는 근거다
        for d in self.tree.pruned:
            parents.update(_ancestors(d + "/x"))
        plan = getattr(self.c.own, "source_roots", None)
        sources = None if plan is None else {str(r).strip("/") for r in plan}
        java_dirs: set[str] | None = None
        if sources is None:
            java_dirs = set()
            for rel, state in entries:
                if state == "regular" and rel.endswith(".java"):
                    java_dirs.update(_ancestors(rel))
        roots = []
        for d in parents:
            if d in ("src/main/resources", "WEB-INF/classes") or d.endswith(("/src/main/resources",
                                                                              "/WEB-INF/classes")):
                roots.append(d)
            elif posixpath.basename(d) == "src" and d + "/main" not in parents:
                # 자바 소스 폴더인 src만 classpath 폴더다. 화면 빌드의 src는 아니다
                if (sources is not None and d in sources) or (java_dirs is not None and d in java_dirs):
                    roots.append(d)
        return sorted(roots, key=lambda r: (-len(r), r))

    # ---- 실행 -----------------------------------------------------------------------------

    def run(self) -> None:
        """classpath 폴더의 파일을 하나씩 보고, 결과 프로젝트의 같은 classpath 경로로 옮기거나 이유를 행으로 남긴다.
        클래스, 빈 설정, DB 연결처럼 다른 단계가 맡은 파일은 건너뛴다.
        빌드 결과물 폴더보다 소스 폴더의 파일을 먼저 옮긴다. 같은 경로가 겹치면 소스 쪽이 남는다."""
        c, tree, rules = self.c, self.tree, self.rules
        entries = [(f, "regular") for f in tree.files] + list(tree.others)
        roots = self.roots(entries)

        def root_of(rel: str) -> str | None:
            return next((r for r in roots if rel.startswith(r + "/")), None)

        words = tree.backup_words
        backup = {r for r in roots if backup_like(r, words)}
        skipped = backup if len(backup) < len(roots) else set()
        placed: list[tuple[str, str, str, str]] = []     # (원본, 상태, 폴더, classpath 경로)
        held_by_skipped: dict[str, int] = {}
        for rel, state in entries:
            r = root_of(rel)
            if r is None:
                continue
            if r in skipped:
                if state == "regular":
                    held_by_skipped[r] = held_by_skipped.get(r, 0) + 1
                continue
            placed.append((rel, state, r, rel[len(r) + 1:]))
        for r in sorted(skipped):
            # 백업 폴더가 아닌 classpath 폴더가 있으니 백업 폴더는 읽지 않는다. 폴더마다 행 하나다. 수는 일반 파일만 센다
            self.row("backup", r, r, str(held_by_skipped.get(r, 0)))
        for d in tree.pruned:
            r = root_of(d)
            if r is not None and r not in skipped and not self._maven_out(d[len(r) + 1:], folder=True):
                # 이름 때문에 들어가지 않은 폴더다. 그 안의 파일은 보지 않았으므로 폴더 하나에 행 하나다
                self.row("skipped-folder", d[len(r) + 1:], d)
        # 빌드 결과물이 아닌 폴더의 파일을 모두 먼저 놓는다. 그 안에서는 얕은 classpath 경로부터, 다음은 경로 순서다
        output_roots = {r for rel, _s, r, _cp in placed if rel.endswith(".class")}
        placed.sort(key=lambda x: (x[2] in output_roots, x[3].count("/"), x[3].lower(), x[0]))

        sources = c.result.sources
        ds = c.ds
        ds_files = {str(x) for x in (getattr(ds.info, "source", ""), getattr(ds, "bean_file", ""),
                                     *(getattr(ds, "password_files", None) or [])) if x}
        own = c.own
        java_known = getattr(own, "java_sources", None)
        java_roots = [str(x).strip("/") for x in (getattr(own, "source_roots", None) or [])]
        # 다른 부분이 맡은 파일. 이 파일의 classpath 경로는 모든 classpath 폴더에서 맡은 것이다
        taken_by_others = (set(sources.values()) | set(c.files) | c.prop_seen | set(c.accounted) | ds_files
                           | set(tree.web_xmls) | set(tree.irregular_web_xmls) | c.unreached_beans)

        def accounted(rel: str) -> bool:
            low = rel.lower()
            if rel in taken_by_others or low.endswith((".class", ".jar")):
                return True
            if low.endswith(".java"):
                # 클래스 옮기기가 옮겼거나 행으로 남긴 자바 파일만 맡은 것이다. 모르면 예전처럼 맡은 것으로 본다
                return java_known is None or rel in java_known
            return False

        accounted_cps = {cp.lower() for rel, _s, _r, cp in placed if accounted(rel)}
        held = self._held()
        dirs: dict[str, str] = {}
        for low, (_s, _d, path) in held.items():
            for a in _ancestors(low):
                dirs.setdefault(a, path)
        self._classes(held, dirs)
        # DB 접속 설정을 가져온 비밀번호 파일의 크기와 바이트. 같은 바이트의 파일은 이름이 달라도 옮기지 않는다
        pw: dict[int, list[bytes]] = {}
        for f in getattr(ds, "password_files", None) or []:
            data = self._read(tree.path(str(f)))
            if data is not None:
                pw.setdefault(len(data), []).append(data)
        # DB 접속 설정 파일의 classpath 경로와 그 바이트. 다른 폴더에서 같은 경로에 있는 다른 바이트의 파일은 행으로 남긴다
        ds_cps: dict[str, list[bytes | None]] = {}
        for rel, _s, _r, cp in placed:
            if rel in ds_files:
                ds_cps.setdefault(cp.lower(), []).append(self._read(tree.path(rel)))
        # 비밀번호나 인증 정보를 가져온 properties 키의 이름. 이 키를 정의한 파일은 옮기지 않는다
        secret_keys = [str(k) for k in (getattr(ds, "secret_keys", None) or []) if str(k)]
        from .owncarry import JAVA_CAP
        java_capped = java_known is not None and len(java_known) >= JAVA_CAP

        count = total = 0
        full = False
        for rel, state, _root, cp in placed:
            low = rel.lower()
            if accounted(rel) or self._maven_out(cp):
                continue
            if cp.lower() in ds_cps:
                # DB 접속 설정 파일과 classpath 경로가 같은 다른 폴더의 파일이다. 바이트가 같으면 행 없이 둔다
                same = state == "regular" and self._read(tree.path(rel)) in ds_cps[cp.lower()]
                if not same:
                    self.row("datasource-copy", cp, rel)
                continue
            if cp.lower() in accounted_cps:
                continue
            if low.endswith(".java") and java_capped and any(
                    not r or rel.startswith(r + "/") for r in java_roots):
                # 클래스 옮기기의 소스 폴더에 있지만 판단하지 않은 자바 파일이다. 후보 수 한도(JAVA_CAP)를 넘은 경우만 있다
                # 소스 폴더가 프로젝트 루트("")여도 한도를 넘지 않았으면 그 밖의 자바 파일은 classpath 파일이다
                self.row("limit", cp, rel)
                continue
            if printable(rel) != rel or state != "regular":
                self.row("unreadable", cp, rel)
                continue
            path = tree.path(rel)
            try:
                size = os.lstat(path).st_size
            except OSError:
                self.row("unreadable", cp, rel)
                continue
            if size in pw and self._read(path) in pw[size]:
                self.row("datasource-copy", cp, rel)
                continue
            if low.endswith(rules.mapper_exts):
                from .ctxcarry import SNIFF_BYTES, _read_capped
                head = _read_capped(path, SNIFF_BYTES, head=True)
                if head is None:
                    self.row("unreadable", cp, rel)
                    continue
                if self._mapper(head):
                    self.row("mapper", cp, rel)
                    continue
            hit = next((p for p, rx in self.excluded if rx.match(cp)), None)
            if hit is not None:
                self.row("excluded", cp, rel, hit)
                continue
            if size > rules.max_resource:
                self.row("too-large", cp, rel)
                continue
            out = posixpath.join(c.res_dir, cp)
            out_low = out.lower()
            if out_low in held:
                src, data, where = held[out_low]
                if src is not None and data is not None and len(data) == size and self._read(path) == data:
                    continue
                self.row("collision", cp, rel, src or where)
                continue
            clash = next((held[a][2] for a in _ancestors(out_low) if a in held), None) or dirs.get(out_low)
            if clash is not None:
                self.row("collision", cp, rel, clash)
                continue
            if full or count >= rules.max_resources or total + size > rules.max_resources_bytes:
                full = True
                self.row("limit", cp, rel)
                continue
            data = self._read(path)
            if data is None:
                self.row("unreadable", cp, rel)
                continue
            if secret_keys and self._defines(data, secret_keys):
                # 비밀번호를 가져온 키를 정의한 파일이다. 이름과 폴더와 값이 달라도 옮기지 않는다
                self.row("datasource-copy", cp, rel)
                continue
            count += 1
            total += len(data)
            # 프로젝트의 파일이므로 바이트를 그대로 옮긴다. 값은 어떤 행에도 쓰지 않는다
            c.result.files.append(CarriedBytes(path=out, text="", data=data))
            sources[out] = rel
            c.result.resources.append(out)
            c.used.add(out)
            held[out_low] = (rel, data, out)
            for a in _ancestors(out_low):
                dirs.setdefault(a, out)
            base = posixpath.basename(cp).lower()
            if any(fnmatch.fnmatchcase(base, g.lower()) for g in rules.res_logging if g):
                c.result.logging.append(cp)
        if count:
            # 옮긴 파일이 없으면 개수 키를 두지 않는다. 읽는 쪽은 없는 키를 0으로 본다
            c.result.counts["resources"] = count
        self._build_copies(lambda rel: accounted(rel) or root_of(rel) is not None)
        c.result.left_counts.update(self.exact)

    def _build_copies(self, handled: Callable[[str], bool]) -> None:
        """원본의 빌드가 classpath 폴더 밖에서 클래스 폴더로 복사하던 파일을 행으로 남긴다. 옮기지는 않는다.
        다른 부분이 옮겼거나 이미 행으로 남긴 파일(``handled``)과 테스트 소스는 뺀다.

        Contract: docs/INTERFACES.md "v2.1z-fy" part D. Name = the classpath path the build gives the file, file = its
        path in the tree, ref = the pom that copies it."""
        from .buildcopy import copied_into_classes
        from .owncarry import POM_MAX_BYTES
        poms = [f for f in self.tree.files if posixpath.basename(f) == "pom.xml"]
        named = {r.file for r in self.c.rows}
        for rel, cp, pom in copied_into_classes(self.c.root, poms, self.rules.max_entries, POM_MAX_BYTES):
            low = rel.lower()
            if (handled(rel) or printable(rel) in named or low.endswith(".java") or low.startswith("src/test/")
                    or "/src/test/" in low or self._maven_out(cp)):
                continue
            self.row("not-on-classpath", cp, rel, pom, kind=KIND_BUILD_COPY)

    def _held(self) -> dict[str, tuple[str | None, bytes | None, str]]:
        """결과에 이미 있는 경로를 반환한다. 대소문자를 가리지 않는 키와 (원본, 바이트, 결과 경로)다."""
        c = self.c
        held: dict[str, tuple[str | None, bytes | None, str]] = {}
        for f in c.result.files:
            data = getattr(f, "data", None)
            held[f.path.lower()] = (c.result.sources.get(f.path), data if isinstance(data, bytes) else None, f.path)
        for u in c.used:
            held.setdefault(u.lower(), (None, None, u))
        return held

    def _classes(self, held: dict[str, tuple[str | None, bytes | None, str]], dirs: dict[str, str]) -> None:
        """결과 모듈의 자바 파일이 classpath에 만드는 패키지 폴더와 클래스 파일을 차지한 경로로 더한다.
        빌드하면 생길 클래스 파일과 같은 경로로 원본 파일을 옮기지 않게 한다.

        The module's classpath is its resources and its classes (D: R6): a package folder of a Java file of the
        result module (carried or generated, ``used``) is a folder there and its ``.class`` file a file, so a
        carried file at such a path, or one whose folder is such a class file, is a ``collision``."""
        c = self.c
        java = c.res_dir[:-len("src/main/resources")] + "src/main/java/"
        paths = set(c.used) | set((getattr(c.own, "carried", None) or {}).values())
        for p in sorted(paths):
            if not p.startswith(java) or not p.endswith(".java"):
                continue
            rel = p[len(java):]
            cls = posixpath.join(c.res_dir, rel[:-len(".java")] + ".class").lower()
            held.setdefault(cls, (None, None, p))
            for a in _ancestors(cls):
                dirs.setdefault(a, p)

    def _maven_out(self, cp: str, folder: bool = False) -> bool:
        """Maven의 리소스 복사가 기본으로 빼는 이름이면 True를 반환한다. ``folder``면 ``cp``가 폴더 경로다."""
        parts = cp.split("/")
        folders = parts if folder else parts[:-1]
        if any(p in self.rules.maven_folders for p in folders):
            return True
        return not folder and any(name_match(pat, parts[-1]) for pat in self.rules.maven_names if pat)

    @staticmethod
    def _defines(data: bytes, keys: list[str]) -> bool:
        """properties 형식으로 읽은 파일이 ``keys`` 가운데 하나를 정의하면 True를 반환한다. 값은 보지 않는다.

        ``datasource.parse_properties`` reads the bytes as Java does (``\\uXXXX`` and other escapes in a key, an
        escaped separator, a key continued over lines with a trailing backslash). A file under ``PARSE_ALWAYS_BYTES``
        (1 MB) is always parsed; a larger one is parsed only when the key's plain name occurs in its bytes, so a file
        over 1 MB whose key is written with an escape or a continuation is not found (it is still capped by the
        carry's per-file limit)."""
        if len(data) >= PARSE_ALWAYS_BYTES and not any(k.encode("utf-8", "replace") in data for k in keys):
            return False
        from .datasource import _decode, parse_properties
        defined = parse_properties(_decode(data))
        return any(k in defined for k in keys)

    def _read(self, path: Any) -> bytes | None:
        """파일을 크기 상한까지 읽는다. 더 크거나 읽지 못하면 None이다."""
        from .ctxcarry import _read_capped
        return _read_capped(path, self.rules.max_resource)

    def _mapper(self, head: bytes) -> bool:
        """앞부분이 SQL mapper 파일이나 그 설정 파일이면 True를 반환한다. 루트 요소 이름과 DOCTYPE으로 본다."""
        from .ctxcarry import _prolog_end, root_name
        if root_name(head) in self.rules.mapper_roots:
            return True
        prolog = _prolog_end(head)
        doctype = (prolog[1] if prolog is not None else b"").lower()
        return bool(doctype) and any(w.encode("utf-8", "replace") in doctype for w in self.rules.mapper_words)


def carry_resources(carry: Any) -> None:
    """classpath 폴더의 그 밖의 파일을 옮길 내용과 행을 ``carry.result``에 더한다. 예외를 던지지 않는다.
    실패하면 ``errors``에 한 줄을 남기고 그때까지 정한 것만 남긴다."""
    try:
        _Step(carry).run()
    except Exception as e:  # noqa: BLE001 - 프로젝트 파일 때문에 전환 전체를 멈추지 않는다
        carry.result.errors.append(f"carry: the other classpath files stopped ({e.__class__.__name__})")
