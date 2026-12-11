"""What the framework members a class uses hold and do (`sbmig.port.members`, contract v2.1z-dw part 2)."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import struct
import subprocess
import sys
import time
import zipfile
import zlib
from pathlib import Path

import pytest

from sbmig.port.members import MemberFacts, resolve_types, used_members
from sbmig.port.signatures import MAX_TYPES

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake javap scripts are POSIX shell")

FW = "com.example.fw"


# ---------------------------------------------------------------- fakes

def _fake_jdk(root: Path, script: str) -> Path:
    # a JDK 9+ runtime image (lib/modules): its javap escapes string operands
    home = root / "jdk"
    (home / "bin").mkdir(parents=True)
    (home / "lib").mkdir()
    (home / "lib" / "modules").write_bytes(b"")
    javap = home / "bin" / "javap"
    javap.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    javap.chmod(javap.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return home


def _per_class_jdk(root: Path, extra: str = "") -> Path:
    """A fake javap that prints `<root>/out/<binary name>.txt` for every name after the classpath and counts its
    calls in `<root>/calls`."""
    (root / "out").mkdir(exist_ok=True)
    return _fake_jdk(root, f'echo x >> "{root}/calls"\n{extra}'
                           'seen=0\nfor a in "$@"; do\n'
                           f'  if [ "$seen" = 2 ]; then cat "{root}/out/$a.txt" 2>/dev/null; fi\n'
                           '  if [ "$seen" = 1 ]; then seen=2; fi\n'
                           '  if [ "$a" = "-cp" ]; then seen=1; fi\n'
                           'done\n')


def _calls(root: Path) -> int:
    f = root / "calls"
    return len(f.read_text().splitlines()) if f.exists() else 0


# ---------------------------------------------------------------- hand-made class files

def _mutf8(text: str) -> bytes:
    out = bytearray()
    units = text.encode("utf-16-be", errors="surrogatepass")
    for i in range(0, len(units), 2):
        u = int.from_bytes(units[i:i + 2], "big")
        if 0 < u < 0x80:
            out.append(u)
        elif u < 0x800:
            out += bytes([0xC0 | u >> 6, 0x80 | u & 0x3F])
        else:
            out += bytes([0xE0 | u >> 12, 0x80 | u >> 6 & 0x3F, 0x80 | u & 0x3F])
    return bytes(out)


class _Pool:
    def __init__(self) -> None:
        self.items: list[bytes] = []
        self.index: dict[tuple, int] = {}

    def add(self, key: tuple, raw: bytes) -> int:
        if key not in self.index:
            self.items.append(raw)
            self.index[key] = len(self.items)
        return self.index[key]

    def utf8(self, b: bytes) -> int:
        return self.add(("u", b), b"\x01" + struct.pack(">H", len(b)) + b)

    def cls(self, name: str) -> int:
        return self.add(("c", name), b"\x07" + struct.pack(">H", self.utf8(name.replace(".", "/").encode())))

    def string(self, text: str) -> int:
        return self.add(("s", text), b"\x08" + struct.pack(">H", self.utf8(_mutf8(text))))

    def method_ref(self, owner: str, name: bytes, desc: bytes) -> int:
        nat = self.add(("n", name, desc), b"\x0c" + struct.pack(">HH", self.utf8(name), self.utf8(desc)))
        return self.add(("m", owner, name, desc), b"\x0a" + struct.pack(">HH", self.cls(owner), nat))


def _classfile(name: str, *, super_: str = "java.lang.Object", interfaces: tuple[str, ...] = (),
               strings: tuple[str, ...] = (), methods: tuple[tuple[bytes, bytes, bytes | None], ...] = (),
               fields: tuple[tuple[bytes, bytes, int, bool], ...] = (), source: bytes = b"X.java",
               pool: _Pool | None = None) -> tuple[bytes, dict[str, int]]:
    """A loadable class file (version 52): `methods` = (name, descriptor, code or None), `fields` = (name,
    descriptor, access, has a ConstantValue)."""
    pool = pool or _Pool()
    this, sup = pool.cls(name), pool.cls(super_)
    ifs = [pool.cls(i) for i in interfaces]
    sidx = {t: pool.string(t) for t in strings}
    flds = []
    for fname, desc, access, constant in fields:
        n, d = pool.utf8(fname), pool.utf8(desc)
        attr = struct.pack(">HIH", pool.utf8(b"ConstantValue"), 2, pool.string("v")) if constant else b""
        flds.append(struct.pack(">HHHH", access, n, d, int(constant)) + attr)
    meths = []
    for mname, desc, code in methods:
        n, d = pool.utf8(mname), pool.utf8(desc)
        if code is None:
            meths.append(struct.pack(">HHHH", 0x0401, n, d, 0))
            continue
        body = struct.pack(">HHI", 4, 4, len(code)) + code + struct.pack(">HH", 0, 0)
        meths.append(struct.pack(">HHHH", 0x0009, n, d, 1) + struct.pack(">HI", pool.utf8(b"Code"), len(body)) + body)
    sf, sv = pool.utf8(b"SourceFile"), pool.utf8(source)
    out = b"\xca\xfe\xba\xbe" + struct.pack(">HHH", 0, 52, len(pool.items) + 1) + b"".join(pool.items)
    out += struct.pack(">HHHH", 0x0021, this, sup, len(ifs)) + b"".join(struct.pack(">H", i) for i in ifs)
    out += struct.pack(">H", len(flds)) + b"".join(flds) + struct.pack(">H", len(meths)) + b"".join(meths)
    out += struct.pack(">HHIH", 1, sf, 2, sv)
    return out, sidx


PAGES: dict[str, bytes] = {}       # fake javap page -> the class file it stands for (its checksum is on the page)


def _jar(root: Path, names: list[str], name: str = "fw.jar") -> Path:
    """A jar of the class files the pages in `<root>/out/` stand for (a plain class file for a type without one)."""
    jar = root / name
    with zipfile.ZipFile(jar, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        for n in names:
            page = root / "out" / f"{n}.txt"
            data = PAGES.get(page.read_text(encoding="utf-8")) if page.is_file() else None
            z.writestr(n.replace(".", "/") + ".class", data or _classfile(n)[0])
    return jar


def _method(header: str, insns: list[str], *, desc: str = "(Ljava/lang/String;)V", code: bool = True) -> str:
    lines = [f"  {header}", f"    descriptor: {desc}", "    flags: (0x0009) ACC_PUBLIC, ACC_STATIC"]
    if code:
        lines += ["    Code:", "      stack=2, locals=1, args_size=1"]
        lines += [f"        {i * 2:2d}: {x}" for i, x in enumerate(insns)]
        lines += ["      LineNumberTable:", "        line 7: 0", "      StackMapTable: number_of_entries = 1",
                  "        frame_type = 3 /* same */"]
    return "\n".join(lines) + "\n"


def _field(header: str, desc: str, flags: str, value: str | None = None) -> str:
    out = f"  {header}\n    descriptor: {desc}\n    flags: (0x0019) {flags}\n"
    return out + (f"    ConstantValue: {value}\n" if value is not None else "")


_STR = re.compile(r"\{S:(.*?)\}")


def _class(name: str, members: list[str], *, super_: str = "java.lang.Object", tail: str = "",
           interfaces: tuple[str, ...] = (), kind: str = "class") -> str:
    """A fake `javap -v -p` page; `{S:text}` in a member stands for the pool index of the String `text`. The class
    file it stands for goes to `BYTES` (read by `_jar`), and its SHA-256 is on the page at its fixed place."""
    # javap prints the fields first, then the methods, each in class-file order: the class file follows the page
    members = sorted(members, key=lambda m: "descriptor: (" in m)
    fields, methods = [], []
    for m in members:
        header, desc = m.split("\n")[0].strip(), m.split("descriptor: ", 1)[1].split("\n")[0]
        if not desc.startswith("("):
            access = 0x0008 if "ACC_STATIC" in m else 0
            fields.append((header.rstrip(";").split()[-1].encode(), desc.encode(), access, "ConstantValue:" in m))
            continue
        token = re.search(r"([\w$.]+)\(", header)
        mname = "<clinit>" if header == "static {};" else (
            "<init>" if token and "." in token.group(1) else (token.group(1) if token else ""))
        methods.append((mname.encode(), desc.encode(), b"\xb1" if "    Code:" in m else None))
    body = "\n".join(members)
    data, sidx = _classfile(name, super_=super_, interfaces=interfaces, strings=tuple(_STR.findall(body)),
                            methods=tuple(methods), fields=tuple(fields))
    body = _STR.sub(lambda m: f"#{sidx[m.group(1)]}", body)
    internal = name.replace(".", "/")
    impl = (" extends " if kind == "interface" else " implements ") + ", ".join(interfaces) if interfaces else ""
    page = (f"Classfile jar:file:/x/fw.jar!/{internal}.class\n"
            f"  Last modified 1 Jan 2026; size {len(data)} bytes\n"
            f"  SHA-256 checksum {hashlib.sha256(data).hexdigest()}\n"
            f'  Compiled from "{name.rsplit(".", 1)[-1]}.java"\n'
            f"public {kind} {name}{impl}\n"
            "  minor version: 0\n  major version: 65\n  flags: (0x0021) ACC_PUBLIC, ACC_SUPER\n"
            f"  this_class: #1                          // {internal}\n"
            f"  super_class: #2                         // {super_.replace('.', '/')}\n"
            "  interfaces: 0, fields: 0, methods: 1, attributes: 1\n"
            "Constant pool:\n"
            f"   #1 = Class              #3             // {internal}\n"
            "   #5 = String             #6             // |\n"
            "{\n" + body + "}\n"
            f'SourceFile: "{name.rsplit(".", 1)[-1]}.java"\n' + tail)
    PAGES[page] = data
    return page


def _gone(pid: int, wait_s: float = 5.0) -> bool:
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], check=False, capture_output=True, text=True).stdout.strip()
        if not out or out.startswith("Z"):
            return True
        time.sleep(0.05)
    return False


UTIL = f"{FW}.FwUtil"
UTIL_TXT = _class(UTIL, [
    _method("public static java.lang.String[] split(java.lang.String);", [
        "aload_0", "invokestatic  #9                  // Method helper:(Ljava/lang/String;)Ljava/lang/String;",
        "areturn"]),
    _method("public static java.lang.String sep();", [
        "ldc           {S:|}                  // String |", "areturn"], desc="()Ljava/lang/String;"),
    _method("private static java.lang.String helper(java.lang.String);", ["aload_0", "areturn"]),
    _method("public static java.lang.String trim(java.lang.String);", ["aload_0", "areturn"]),
    _method("public java.lang.String toString();", ["aload_0", "areturn"]),
    _method("public static void hidden();", ["return"]),
    _method("public static void quoted();", ["return"]),
    _method("public static void each(java.lang.String);", ["return"]),
    _method("public static void unused();", ["return"]),
    _method("public abstract void plan(java.lang.String);", [], code=False),
    _field("public static final java.lang.String SEP;", "Ljava/lang/String;", "ACC_PUBLIC, ACC_STATIC, ACC_FINAL",
           "String |"),
])
APP = """package com.example.app;
import com.example.fw.FwUtil;
public class App {
    void run(String s, java.util.List<String> list, Object x) {
        String[] parts = FwUtil.split(s) + FwUtil.sep();
        s.trim();
        x.toString();
        /* FwUtil.hidden(); */
        // FwUtil.hidden();
        String t = "FwUtil.quoted(";
        list.forEach(FwUtil::each);
        plan(s);
    }
}
"""


def test_selection_follows_the_rules_and_the_text_is_javap_c_shaped(tmp_path):
    home = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    jar = _jar(tmp_path, [UTIL])
    f = used_members(str(home), [jar], [UTIL], APP)
    # FwUtil.split( (a), its private helper (closure), trim( and ::each (name matches); toString counts only as
    # FwUtil.toString(; comments and strings are not code; an abstract method is neither shown nor not shown
    assert f.shown == ("FwUtil.each", "FwUtil.helper", "FwUtil.sep", "FwUtil.split", "FwUtil.trim")
    assert f.not_shown == ()
    assert f.text.startswith(f"// {UTIL}\n  public static java.lang.String[] split(java.lang.String);\n    Code:\n")
    assert re.search(r'^       0: ldc +#\d+ +// String "\|"$', f.text, re.MULTILINE)
    for gone in ("LineNumberTable", "StackMapTable", "descriptor:", "flags:", "stack=", "Constant pool",
                 "Compiled from", "Classfile", "SourceFile", "hidden", "quoted", "unused", "toString", "Not shown"):
        assert gone not in f.text
    # javap's order inside the type
    assert f.text.index("split(") < f.text.index("helper(") < f.text.index("trim(") < f.text.index("each(")


def test_an_object_name_counts_when_written_with_the_type(tmp_path):
    home = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    f = used_members(str(home), [_jar(tmp_path, [UTIL])], [UTIL], "class A { String s = FwUtil.toString(); }")
    assert f.shown == ("FwUtil.toString",)


def test_arguments_and_nested_types(tmp_path):
    args = tmp_path / "args.txt"
    home = _fake_jdk(tmp_path, f'printf "%s\\n" "$@" > "{args}"\n')
    jar = _jar(tmp_path, [f"{FW}.Outer$Inner"])
    # javap printed nothing for a type whose class file was read: the type is named, not dropped silently
    assert used_members(str(home), [jar], [f"{FW}.Outer.Inner", "-version", "a b"], "x").not_shown == \
        ("Outer.Inner.*",)
    got = args.read_text().splitlines()
    assert got[-5:] == ["-v", "-p", "-cp", str(jar.absolute()), f"{FW}.Outer$Inner"]
    assert "-version" not in got and "a b" not in got
    assert got.index("-v") < got.index("-cp") and "-J-Dfile.encoding=UTF-8" in got and "-J-Dstdout.encoding=UTF-8" in got


@pytest.mark.parametrize("case", ["no-home", "no-javap", "no-jar", "dir-jar", "type-not-in-jar", "no-types",
                                  "big-jar", "not-a-zip"])
def test_nothing_is_started_without_a_type_in_a_jar(tmp_path, case):
    home = _per_class_jdk(tmp_path)
    jar = _jar(tmp_path, [UTIL])
    types = [UTIL]
    if case == "no-home":
        home = Path("")
    elif case == "no-javap":
        (tmp_path / "empty").mkdir()
        home = tmp_path / "empty"
    jars = {"no-jar": [tmp_path / "missing.jar"], "dir-jar": [tmp_path]}.get(case, [jar])
    if case == "type-not-in-jar":
        types = [f"{FW}.Missing"]
    elif case == "no-types":
        types = []
    elif case == "big-jar":
        big = tmp_path / "big.jar"
        with open(big, "wb") as fh:
            fh.truncate(257 * 1024 * 1024)
        jars = [big]
    elif case == "not-a-zip":
        bad = tmp_path / "bad.jar"
        bad.write_bytes(b"PK\x05\x06" + b"\xff" * 18 + b"x" * 100)
        jars = [bad]
    f = used_members(str(home) if str(home) else "", jars, types, APP)
    if case == "type-not-in-jar":
        # the jar's file list was read and the type is not in it: named, never silent (v2.1z-dx)
        assert f == MemberFacts(text="Not shown: Missing.*", not_shown=("Missing.*",))
    else:
        assert f == MemberFacts()
    assert _calls(tmp_path) == 0


def test_exit_one_with_output_keeps_the_output(tmp_path):
    home = _per_class_jdk(tmp_path, "trap 'exit 1' EXIT\n")
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    f = used_members(str(home), [_jar(tmp_path, [UTIL])], [UTIL], APP)
    assert "FwUtil.split" in f.shown


# ---------------------------------------------------------------- a requested type in none of the jars

OTHER = "com.example.other"


def test_an_absent_requested_type_is_named_beside_a_shown_one(tmp_path):
    home = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    jar = _jar(tmp_path, [UTIL])
    src = APP.replace("plan(s);", "plan(s); Absent.go(s);")
    base = used_members(str(home), [jar], [UTIL], src)
    f = used_members(str(home), [jar], [UTIL, f"{OTHER}.Absent"], src)
    assert f.shown == base.shown == ("FwUtil.each", "FwUtil.helper", "FwUtil.sep", "FwUtil.split", "FwUtil.trim")
    assert base.not_shown == () and f.not_shown == ("Absent.*",)
    assert f.text == base.text + "\n\nNot shown: Absent.*"
    assert _calls(tmp_path) == 2              # one child per call: the absent type is never given to javap


def test_every_requested_type_absent_gives_only_the_not_shown_line(tmp_path):
    home = _per_class_jdk(tmp_path)
    jar = _jar(tmp_path, [UTIL])
    f = used_members(str(home), [jar], [f"{OTHER}.Gone", f"{OTHER}.Lost"],
                     "class A { void a() { Gone.go(); Lost.go(); } }")
    assert f == MemberFacts(text="Not shown: Gone.*, Lost.*", not_shown=("Gone.*", "Lost.*"))
    assert "Code:" not in f.text
    assert _calls(tmp_path) == 0


def test_absent_types_with_one_simple_name_are_fully_qualified(tmp_path):
    home = _per_class_jdk(tmp_path)
    f = used_members(str(home), [_jar(tmp_path, [UTIL])], [f"{OTHER}.a.Gone", f"{OTHER}.b.Gone"],
                     "class A { void a() { Gone.go(); } }")
    assert f.shown == ()
    assert f.not_shown == (f"{OTHER}.a.Gone.*", f"{OTHER}.b.Gone.*")
    assert f.text == f"Not shown: {OTHER}.a.Gone.*, {OTHER}.b.Gone.*"


def test_an_absent_type_reached_only_through_a_shown_body_is_not_named(tmp_path):
    home = _per_class_jdk(tmp_path)
    a = f"{FW}.A"
    (tmp_path / "out" / f"{a}.txt").write_text(_class(a, [_method("public static void m();", [
        "invokestatic  #4                  // Method com/example/other/Zed.x:()V", "return"])]), encoding="utf-8")
    f = used_members(str(home), [_jar(tmp_path, [a])], [a], "class Z { void z() { A.m(); Zed.x(); } }")
    assert f.shown == ("A.m",) and f.not_shown == ()
    assert "Not shown" not in f.text and "Zed.*" not in f.text


def test_absent_types_share_the_label_caps(tmp_path):
    home = _per_class_jdk(tmp_path)
    jar = _jar(tmp_path, [UTIL])
    gone = [f"{OTHER}.Gone{i:02d}" for i in range(40)]
    f = used_members(str(home), [jar], gone, "class A { }")
    assert len(f.not_shown) == 40 and f.not_shown == tuple(sorted(f.not_shown))
    assert f.text == "Not shown: " + ", ".join(f"Gone{i:02d}.*" for i in range(20)) + " (+20 more)"
    # with the labels of a shown type's members: 45 + 5 labels, 40 kept, the line counts the rest
    root = tmp_path / "many"
    root.mkdir()
    many, src = _many(root, 45)
    jar2 = _jar(root, [f"{FW}.FwMany"])
    g = used_members(str(many), [jar2], [f"{FW}.FwMany", *gone[:5]], src, max_member_chars=10)
    assert g.shown == () and len(g.not_shown) == 40
    assert g.text.endswith(" (+30 more)") and g.text.count(", ") == 19


def _chain(root: Path) -> list[str]:
    # A.m calls B.x; B < C < D < E and only E declares x: reading A, B, C, D, E needs five children
    names = [f"{FW}.{c}" for c in "ABCDE"]
    out = root / "out"
    out.mkdir(exist_ok=True)
    (out / f"{names[0]}.txt").write_text(_class(names[0], [_method("public static void m();", [
        "invokestatic  #4                  // Method com/example/fw/B.x:()V", "return"])]), encoding="utf-8")
    for i in range(1, 5):
        members = [_method("public static void x();", ["return"])] if i == 4 else \
            [_method("public static void own();", ["return"])]
        sup = names[i + 1] if i < 4 else "java.lang.Object"
        (out / f"{names[i]}.txt").write_text(_class(names[i], members, super_=sup), encoding="utf-8")
    return names


def test_at_most_four_children_per_call(tmp_path):
    home = _per_class_jdk(tmp_path)
    names = _chain(tmp_path)
    f = used_members(str(home), [_jar(tmp_path, names)], [names[0]], "class Z { void z() { A.m(); } }")
    assert _calls(tmp_path) == 4
    assert f.shown == ("A.m",)
    assert f.not_shown == ("B.x",)          # used by a shown body, in the jar, its class could not be read
    assert f.text.endswith("\n\nNot shown: B.x")


def test_the_cache_saves_the_children(tmp_path):
    home = _per_class_jdk(tmp_path)
    names = _chain(tmp_path)
    jar = _jar(tmp_path, names)
    cache: dict = {}
    first = used_members(str(home), [jar], [names[0]], "class Z { void z() { A.m(); } }", cache=cache)
    n = _calls(tmp_path)
    second = used_members(str(home), [jar], [names[0]], "class Z { void z() { A.m(); } }", cache=cache)
    # what the first call read is not read again; only the fifth class is read now, and it holds B.x
    assert _calls(tmp_path) == n + 1
    assert first.not_shown == ("B.x",)
    assert second.shown == ("A.m", "E.x") and second.not_shown == ()


def test_one_deadline_for_the_whole_call(tmp_path):
    pids = tmp_path / "pids"
    home = _per_class_jdk(tmp_path, f'case "$*" in *{FW}.B*) echo "$$" > "{pids}"; sleep 60 & echo "$!" >> "{pids}"; '
                                    'wait;; esac\n')
    names = _chain(tmp_path)
    t0 = time.monotonic()
    f = used_members(str(home), [_jar(tmp_path, names)], [names[0]], "class Z { void z() { A.m(); } }",
                     timeout_s=3.0)
    assert time.monotonic() - t0 < 3.0 + 4.0
    assert f.shown == ("A.m",) and f.not_shown == ("B.x",)
    for pid in map(int, pids.read_text().split()):
        assert _gone(pid), f"process {pid} still running"


HOSTILE = {
    "sleeps": 'sleep 600 & echo "$!" >> "{pids}"\nwait\n',
    "fifty-mb": 'yes "  public static void m();" | head -c 52428800\n',
    "one-long-line": 'head -c 20971520 /dev/zero | tr "\\000" "a"\necho\n',
    "garbage": 'head -c 3000000 /dev/urandom\nprintf "Classfile x\\n{\\n  static {};\\n    Code:\\n}\\n"\n',
    "endless-header": 'echo "Classfile x"\necho "Constant pool:"\nwhile :; do echo "   #1 = Utf8               x"; done\n',
    "endless-members": 'echo "Classfile x"\necho "  this_class: #1 // com/example/fw/FwUtil"\necho "{"\n'
                       'while :; do echo "  public static void split();"; echo "    Code:"; '
                       'echo "         0: return"; done\n',
}


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_hostile_javap_output_ends_in_time_and_leaves_no_child(tmp_path, case):
    pids = tmp_path / "pids"
    home = _fake_jdk(tmp_path, f'echo "$$" >> "{pids}"\n' + HOSTILE[case].replace("{pids}", str(pids)))
    t0 = time.monotonic()
    f = used_members(str(home), [_jar(tmp_path, [UTIL])], [UTIL], APP, timeout_s=4.0)
    assert time.monotonic() - t0 < 4.0 + 4.0
    # a child that ran out of time: nothing; output that is not the checked class file: the type is named
    gone = MemberFacts(text="Not shown: FwUtil.*", not_shown=("FwUtil.*",))
    assert f == (MemberFacts() if case == "sleeps" else gone)
    for pid in map(int, pids.read_text().split()):
        assert _gone(pid), f"process {pid} still running"


def test_a_member_with_a_line_over_two_thousand_characters_is_not_shown(tmp_path):
    home = _per_class_jdk(tmp_path)
    long = "x" * 5000
    (tmp_path / "out" / f"{UTIL}.txt").write_text(_class(UTIL, [
        _method("public static void split();", [f"invokestatic  #9                  // Method {long}:()V", "return"]),
        _method("public static void each();", ["return"])]), encoding="utf-8")
    f = used_members(str(home), [_jar(tmp_path, [UTIL])], [UTIL], "class A { { FwUtil.split(); FwUtil.each(); } }")
    assert f.shown == ("FwUtil.each",)
    assert f.not_shown == ("FwUtil.split",)
    assert long not in f.text and " …" not in f.text


def _many(root: Path, count: int) -> tuple[Path, str]:
    home = _per_class_jdk(root)
    name = f"{FW}.FwMany"
    (root / "out" / f"{name}.txt").write_text(_class(name, [
        _method(f"public static void m{i:02d}();", ["return"]) for i in range(count)]), encoding="utf-8")
    src = "class A { void a() { " + " ".join(f"FwMany.m{i:02d}();" for i in range(count)) + " } }"
    return home, src


def test_not_shown_line_names_twenty_then_counts(tmp_path):
    home, src = _many(tmp_path, 45)
    f = used_members(str(home), [_jar(tmp_path, [f"{FW}.FwMany"])], [f"{FW}.FwMany"], src, max_member_chars=10)
    assert f.shown == ()
    assert len(f.not_shown) == 40 and f.not_shown == tuple(sorted(f.not_shown))
    names = ", ".join(f"FwMany.m{i:02d}" for i in range(20))
    assert f.text == f"Not shown: {names} (+25 more)"


@pytest.mark.parametrize("max_chars", [1, 40, 200, 500, 1000, 24000])
def test_the_text_never_exceeds_max_chars(tmp_path, max_chars):
    home, src = _many(tmp_path, 45)
    f = used_members(str(home), [_jar(tmp_path, [f"{FW}.FwMany"])], [f"{FW}.FwMany"], src, max_chars=max_chars)
    assert len(f.text) <= max_chars
    assert set(f.shown).isdisjoint(f.not_shown)
    if max_chars >= 1000:
        assert f.shown and f.not_shown or max_chars == 24000
    for label in f.shown:
        assert label.split(".", 1)[1] + "();" in f.text


def test_bodies_found_only_in_a_superclass_and_constructors_through_extends(tmp_path):
    home = _per_class_jdk(tmp_path)
    base, sub = f"{FW}.FwBase", f"{FW}.FwSub"
    (tmp_path / "out" / f"{sub}.txt").write_text(_class(sub, [
        _method(f"public {sub}();", ['invokespecial #1                  // Method com/example/fw/FwBase."<init>":()V',
                                     "return"], desc="()V")], super_=base), encoding="utf-8")
    (tmp_path / "out" / f"{base}.txt").write_text(_class(base, [
        _method(f"public {base}();", ["aload_0", "putstatic     #3                  // Field CACHE:Ljava/util/Map;",
                                      "return"], desc="()V"),
        _method("public java.lang.String inherited();", ["aload_0", "areturn"], desc="()Ljava/lang/String;"),
        _method("static {};", ["return"], desc="()V"),
        _field("public static java.util.Map CACHE;", "Ljava/util/Map;", "ACC_PUBLIC, ACC_STATIC"),
    ]), encoding="utf-8")
    src = "class App extends FwSub { String a() { return inherited() + CACHE; } }"
    f = used_members(str(home), [_jar(tmp_path, [base, sub])], [sub], src)
    assert f.shown == ("FwBase.<clinit>", "FwBase.<init>", "FwBase.inherited", "FwSub.<init>")
    assert f.text.index(f"// {sub}") < f.text.index(f"// {base}")


# ---------------------------------------------------------------- the real javap

def _jdks() -> list[str]:
    try:
        cp = subprocess.run(["/usr/libexec/java_home", "-V"], check=False, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    homes = re.findall(r"\s(/\S.*/Contents/Home)\s*$", cp.stderr + cp.stdout, re.MULTILINE)
    return [h for h in dict.fromkeys(homes) if (Path(h) / "bin" / "javap").is_file()]


def _jdk21() -> str:
    try:
        cp = subprocess.run(["/usr/libexec/java_home", "-v", "21"], check=False, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    home = cp.stdout.strip()
    ok = cp.returncode == 0 and home and all((Path(home) / "bin" / t).is_file() for t in ("javac", "jar", "javap"))
    return home if ok else ""


SOURCES = {
    "FwBase": """package com.example.fw;
public abstract class FwBase {
    protected String prefix;
    public FwBase() { init("b"); }
    private void init(String s) { prefix = s.trim(); }
    public String inherited(String v) { return "[" + v + "]"; }
    public abstract String run(String in);
}
""",
    "FwText": """package com.example.fw;
import java.util.List;
import java.util.stream.Collectors;
public final class FwText {
    public static final String SEP = "|";
    public static final String[] SEPS = {"|", ","};
    public static int count;
    static { count = 3; }
    private FwText() {}
    public static String[] split(String s) { return s.split("\\\\|"); }
    public static String pad(String s) { return s.concat(" ").concat("").concat("a\\"b"); }
    public static String ko(String s) { return s + "\uac00 "; }
    public static String up(List<String> v) { return v.stream().map(x -> x.trim() + "^").collect(Collectors.joining(";")); }
    public static String norm(String s) { return h1(s); }
    private static String h1(String s) { return h2(s); }
    private static String h2(String s) { return h3(s); }
    private static String h3(String s) { return h4(s); }
    private static String h4(String s) { return s; }
    public static String first() { return SEPS[0]; }
    public static String viaUtil(String s) { return FwUtil.wrap(s); }
    public static int parse(String s) { try { return Integer.parseInt(s); } catch (NumberFormatException e) { return -1; } }
    public static int code(int x) { switch (x) { case 1: return 5; case 100: return 7; default: return 0; } }
    public static String unused(String s) { return s; }
}
""",
    "FwUtil": """package com.example.fw;
public class FwUtil { public static String wrap(String s) { return FwOther.deeper(s) + "!"; } }
""",
    "FwOther": """package com.example.fw;
public class FwOther { public static String deeper(String s) { return s; } }
""",
    "FwHolderBase": """package com.example.fw;
public class FwHolderBase {
    protected final String v;
    protected FwHolderBase(String v) { this.v = v; }
    public String baseValue() { return v == null ? "none" : v; }
}
""",
    "FwHolder": """package com.example.fw;
public class FwHolder extends FwHolderBase {
    public FwHolder(String v) { super(v); }
    public String value() { return baseValue().toUpperCase(); }
    public native int nat();
}
""",
}
REAL_APP = """package com.example.app;
import com.example.fw.*;
import java.util.List;
public class App extends FwBase {
    public String run(String in) {
        String[] parts = FwText.split(in);
        String p = FwText.pad(in);
        String k = FwText.ko(in);
        String n = FwText.norm(in);
        String f = FwText.first();
        Object x = FwText.SEPS;
        String i = inherited(in);
        FwHolder h = new FwHolder("x");
        String v = h.value() + h.baseValue() + h.nat();
        String u = FwText.up(List.of(in));
        String w = FwText.viaUtil(in);
        int c = FwText.parse(in) + FwText.code(3);
        String s = h.toString();
        // FwText.unused(in);
        return parts[0];
    }
}
"""
REAL_TYPES = [f"{FW}.FwText", f"{FW}.FwHolder", f"{FW}.FwBase"]


def _build(home: str, root: Path, release: str | None = None) -> Path:
    src = root / "src" / "com" / "example" / "fw"
    src.mkdir(parents=True)
    for name, text in SOURCES.items():
        (src / f"{name}.java").write_text(text, encoding="utf-8")
    bin_ = Path(home) / "bin"
    classes = root / "classes"
    rel = ["--release", release] if release else []
    subprocess.run([str(bin_ / "javac"), "-encoding", "UTF-8", *rel, "-d", str(classes),
                    *map(str, sorted(src.glob("*.java")))], check=True, timeout=120, capture_output=True)
    jar = root / "example-fw-core.jar"
    subprocess.run([str(bin_ / "jar"), "cf", str(jar), "-C", str(classes), "."], check=True, timeout=120,
                   capture_output=True)
    return jar


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    home = _jdk21()
    if not home:
        pytest.skip("no JDK 21 found by /usr/libexec/java_home")
    return home, _build(home, tmp_path_factory.mktemp("realfw"))


def _block(text: str, header_part: str) -> str:
    blocks = re.split(r"\n\n", text)
    return next(b for b in blocks if header_part in b.splitlines()[0] or
                any(header_part in ln for ln in b.splitlines()[:2]))


def test_real_javap_selection_and_text(real, monkeypatch):
    home, jar = real
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    f = used_members(home, [jar], REAL_TYPES, REAL_APP, timeout_s=60.0)
    assert f.shown == (
        "FwBase.<init>",            # constructors through extends
        "FwBase.inherited",         # an inherited method the class calls bare
        "FwBase.init",              # the same-type closure: a private helper of a kept body
        "FwHolder.<init>",          # new FwHolder(
        "FwHolder.value",           # an instance call
        "FwHolderBase.<init>",      # another framework type a kept body invokes (super constructor)
        "FwHolderBase.baseValue",   # found in a superclass inside the jar
        "FwText.<clinit>",          # FwText.SEPS has no constant value: the static initializer holds it
        "FwText.code", "FwText.first", "FwText.h1", "FwText.h2", "FwText.h3", "FwText.ko",
        "FwText.lambda$up$0",       # the lambda a kept body's invokedynamic names
        "FwText.norm", "FwText.pad", "FwText.parse", "FwText.split", "FwText.up", "FwText.viaUtil",
        "FwUtil.wrap",              # another framework type, depth 1
    )
    # past the closure depth (h4) and past depth 1 across types (FwOther.deeper): named, not shown
    assert f.not_shown == ("FwOther.deeper", "FwText.h4")
    text = f.text
    assert len(text) <= 24000
    assert text.endswith("\n\nNot shown: FwOther.deeper, FwText.h4")
    for gone in ("FwText.unused", "unused(", "toString", "nat(", "run(", "LineNumberTable", "StackMapTable",
                 "LocalVariableTable", "descriptor:", "stack=", "Constant pool", "Compiled from", "SourceFile",
                 "InnerClasses", "?"):
        assert gone not in text, gone
    # one "// <type>" line per type, the asked types first
    heads = [ln for ln in text.splitlines() if ln.startswith("// ")]
    assert heads == [f"// {FW}.FwText", f"// {FW}.FwHolder", f"// {FW}.FwBase", f"// {FW}.FwHolderBase",
                     f"// {FW}.FwUtil"]
    # string operands: quoted, an empty string and a blank visible (javap itself prints both as "// String")
    pad = _block(text, "pad(")
    assert re.search(r'ldc +#\d+ +// String " "$', pad, re.MULTILINE)
    assert re.search(r'ldc +#\d+ +// String ""$', pad, re.MULTILINE)
    assert re.search(r'ldc +#\d+ +// String "a\\"b"$', pad, re.MULTILINE)
    assert re.search(r'// String "\\\\\|"$', _block(text, "split("), re.MULTILINE)
    # Java 9+ string concatenation: the recipe below the block, the Korean literal as itself, its trailing blank kept
    ko = _block(text, " ko(")
    assert "invokedynamic" in ko
    assert re.search(r'^  bootstrap #\d+: makeConcatWithConstants "\\u0001\uac00 "$', ko, re.MULTILINE)
    up = _block(text, " up(")
    assert re.search(r"^  bootstrap #\d+: metafactory .*REF_invokeStatic com/example/fw/FwText\.lambda\$up\$0:", up,
                     re.MULTILINE)
    assert 'makeConcatWithConstants "\\u0001^"' in _block(text, "lambda$up$0(")
    # exception tables and switches belong to their method
    parse = _block(text, " parse(")
    assert "    Exception table:" in parse and "Class java/lang/NumberFormatException" in parse
    code = _block(text, " code(")
    assert "lookupswitch" in code and "default:" in code
    # javap -c layout: two columns left of -v
    assert re.search(r"^    Code:\n       0: ", _block(text, " split("), re.MULTILINE)
    clinit = _block(text, "static {};")
    assert "putstatic" in clinit and '// String ","' in clinit


def test_real_javap_budgets_send_members_to_not_shown(real):
    home, jar = real
    full = used_members(home, [jar], REAL_TYPES, REAL_APP, timeout_s=60.0)
    small = used_members(home, [jar], REAL_TYPES, REAL_APP, timeout_s=60.0, max_member_chars=300)
    assert small.shown and set(small.shown) < set(full.shown)
    assert set(small.shown) | set(small.not_shown) == set(full.shown) | set(full.not_shown)
    assert "\n\nNot shown: " in small.text
    for chars in (300, 1500, 4000):
        f = used_members(home, [jar], REAL_TYPES, REAL_APP, timeout_s=60.0, max_chars=chars)
        assert len(f.text) <= chars
        assert set(f.shown) | set(f.not_shown) == set(full.shown) | set(full.not_shown)
        # (a) first: what is written as FwText.m( comes before the closure and the static initializer
        if f.shown:
            assert "FwText.split" in f.shown


def test_every_jdk_here_prints_korean_through_the_options(tmp_path, monkeypatch):
    jdks = _jdks()
    j21 = _jdk21()
    if not jdks or not j21:
        pytest.skip("no JDK found by /usr/libexec/java_home")
    jar = _build(j21, tmp_path, release="8")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    for home in jdks:
        f = used_members(home, [jar], REAL_TYPES, REAL_APP, timeout_s=60.0)
        assert "FwText.ko" in f.shown, home
        assert "\uac00" in _block(f.text, " ko("), home
        assert "?" not in f.text, home


def test_strings_come_from_the_class_file_only_when_it_is_the_file_javap_read(real, tmp_path):
    home, jar = real
    javap = Path(home) / "bin" / "javap"
    printed = subprocess.run([str(javap), "-v", "-p", "-cp", str(jar), f"{FW}.FwText"], check=True,
                             capture_output=True, timeout=120).stdout.decode("utf-8")
    assert "// String ;" in printed and "SHA-256 checksum" in printed
    src = "class A { void a() { FwText.pad(null); FwText.up(null); FwText.norm(null); } }"
    (tmp_path / "out").mkdir()
    fake = _per_class_jdk(tmp_path)
    page = tmp_path / "out" / f"{FW}.FwText.txt"
    # what javap prints after "// String" is never the value: the proven class file's entry is
    page.write_text(printed.replace("// String ;", "// String :"), encoding="utf-8")
    f = used_members(str(fake), [jar], [f"{FW}.FwText"], src)
    assert '// String ";"' in f.text and '// String ":"' not in f.text and '// String " "' in f.text
    # another checksum at its place: not the file javap read; nothing of the class is shown, the type is named
    page.write_text(re.sub(r"SHA-256 checksum [0-9a-f]+", "SHA-256 checksum " + "0" * 64, printed),
                    encoding="utf-8")
    f = used_members(str(fake), [jar], [f"{FW}.FwText"], src)
    assert f == MemberFacts(text="Not shown: FwText.*", not_shown=("FwText.*",))
    # the right checksum written on a later line (where a raw SourceFile could put it) does not count
    forged = re.sub(r"(  SHA-256 checksum [0-9a-f]+)\n", "  SHA-256 checksum " + "0" * 64 + "\n\\1\n", printed,
                    count=1)
    page.write_text(forged, encoding="utf-8")
    assert used_members(str(fake), [jar], [f"{FW}.FwText"], src).not_shown == ("FwText.*",)


U = "\\u"    # a Java unicode escape, written into the Java source


def _java_string_class(name: str, methods: dict[str, str]) -> str:
    body = "".join(f'    public static String {m}() {{ return "{v}"; }}\n' for m, v in methods.items())
    return (f"package com.example.fw;\npublic final class {name} {{\n{body}"
            '    public static String cat(String s) { return s + "x  "; }\n}\n')


# Java source text of each value (escapes as javac reads them) and the literal the prompt must show
STRING_CASES = {
    "pipe": ("| ", '"| "'),
    "blank": (" ", '" "'),
    "empty": ("", '""'),
    "apos": ("'", "\"'\""),
    "emoji": (f"{U}D83D{U}DE00 ", '"\U0001F600 "'),
    "lone": (f"{U}D800", '"' + U + 'd800"'),
    "slash": ("a\\\\b\\\\ ", '"a\\\\b\\\\ "'),
    "ko": (f"{U}AD6C{U}BD84 ", '"구분 "'),
    "quote": ('\\"q\\" ', '"\\"q\\" "'),
    "marks": (f"x{U}3164{U}FE0F{U}00A0{U}200B{U}3000{U}FEFF ",
              '"x' + U + "3164" + U + "fe0f" + U + "00a0" + U + "200b" + U + "3000" + U + 'feff "'),
}
# characters JDK 8's javap prints raw inside "// String": a class holding them is not given to that javap
CONTROL_CASES = {
    "nel": (f"{U}0085", '"' + U + '0085"'),
    "ctl": (f"{U}0001{U}007F", '"' + U + "0001" + U + '007f"'),
    "nl": ("a\\nb ", '"a\\nb "'),
}


def _strings_jar(home: str, root: Path, name: str, values: dict[str, str]) -> Path:
    src = root / "src" / "com" / "example" / "fw"
    src.mkdir(parents=True, exist_ok=True)
    (src / f"{name}.java").write_text(_java_string_class(name, values), encoding="utf-8")
    bin_ = Path(home) / "bin"
    classes = root / f"classes-{name}"
    subprocess.run([str(bin_ / "javac"), "-encoding", "UTF-8", "--release", "8", "-d", str(classes),
                    str(src / f"{name}.java")], check=True, timeout=120, capture_output=True)
    jar = root / f"{name}.jar"
    subprocess.run([str(bin_ / "jar"), "cf", str(jar), "-C", str(classes), "."], check=True, timeout=120,
                   capture_output=True)
    return jar


def _oldest_jdk() -> str:
    def major(h: str) -> int:
        m = re.search(r"(?:1\.)?(\d+)", Path(h).parts[-3])
        return int(m.group(1)) if m else 99
    jdks = _jdks()
    return min(jdks, key=major) if jdks else ""


def _source_calling(name: str, methods) -> str:
    return "class A { void a(String s) { " + " ".join(f"{name}.{m}();" for m in methods) + f" {name}.cat(s); }} }}"


@pytest.mark.parametrize("which", ["21", "oldest"])
def test_every_string_is_shown_exactly_beside_strings_that_end_in_blanks(tmp_path, monkeypatch, which):
    j21 = _jdk21()
    home = j21 if which == "21" else _oldest_jdk()
    if not j21 or not home:
        pytest.skip("no JDK found by /usr/libexec/java_home")
    cases = dict(STRING_CASES)
    if which == "21":
        cases.update(CONTROL_CASES)        # JDK 11+ javap escapes these in "// String"
    jar = _strings_jar(j21, tmp_path, "FwStr", {m: v[0] for m, v in cases.items()})
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    f = used_members(home, [jar], [f"{FW}.FwStr"], _source_calling("FwStr", cases), timeout_s=60.0)
    assert f.not_shown == (), (home, f.not_shown)
    for m, (_, literal) in cases.items():
        block = _block(f.text, f" {m}(")
        assert re.search(r"ldc +#\d+ +// String " + re.escape(literal) + "$", block, re.MULTILINE), (home, m, block)
    assert '"x  "' in _block(f.text, " cat(")


@pytest.mark.parametrize("which", ["21", "oldest"])
def test_a_class_javap_would_print_with_a_raw_control_character_is_not_given_to_it(tmp_path, monkeypatch, which):
    # JDK 8 prints "\n"-free but control characters raw in "// String"; JDK 11+ prints U+2028 raw there
    j21 = _jdk21()
    home = j21 if which == "21" else _oldest_jdk()
    if not j21 or not home:
        pytest.skip("no JDK found by /usr/libexec/java_home")
    values = {"ls": f"a{U}2028b"} if which == "21" else {m: v[0] for m, v in CONTROL_CASES.items()}
    jar = _strings_jar(j21, tmp_path, "FwCtl", values)
    f = used_members(home, [jar], [f"{FW}.FwCtl"], _source_calling("FwCtl", values), timeout_s=60.0)
    assert f == MemberFacts(text="Not shown: FwCtl.*", not_shown=("FwCtl.*",)), (home, f)


COLL = [f"{FW}.a.Util", f"{FW}.b.Util", f"{FW}.Outer$Inner", f"{FW}.c.Inner"]


def test_two_types_with_one_simple_name_keep_their_own_books(tmp_path):
    home = _per_class_jdk(tmp_path)
    long = ["nop"] * 400
    for i, name in enumerate(COLL):
        body = long if i % 2 else ["return"]
        (tmp_path / "out" / f"{name}.txt").write_text(
            _class(name, [_method("public static void m();", body)]), encoding="utf-8")
    f = used_members(str(home), [_jar(tmp_path, COLL)], COLL, "class A { void a() { Util.m(); Inner.m(); } }",
                     max_member_chars=1000)
    assert f.shown == (f"{FW}.Outer.Inner.m", f"{FW}.a.Util.m")
    assert f.not_shown == (f"{FW}.b.Util.m", f"{FW}.c.Inner.m")


def test_a_class_with_a_multi_release_version_is_not_shown(tmp_path):
    home = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    plain = _jar(tmp_path, [UTIL], "plain.jar")
    mr = tmp_path / "mr.jar"
    with zipfile.ZipFile(mr, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMulti-Release: true\n")
        z.writestr("META-INF/versions/17/" + UTIL.replace(".", "/") + ".class", b"other body")
    f = used_members(str(home), [plain, mr], [UTIL], APP)
    assert f.shown == ()
    assert set(f.not_shown) == {"FwUtil.each", "FwUtil.helper", "FwUtil.split", "FwUtil.trim", "FwUtil.sep"}


def test_an_endless_generic_extends_is_scanned_in_time(tmp_path):
    home = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    src = "class A extends<" * (200_000 // 16)
    t0 = time.monotonic()
    f = used_members(str(home), [_jar(tmp_path, [UTIL])], [UTIL], src, timeout_s=2.0)
    assert time.monotonic() - t0 < 2.0 + 2.0
    assert isinstance(f, MemberFacts)


def test_only_a_class_declarations_own_extends_counts(tmp_path):
    home = _per_class_jdk(tmp_path)
    base = f"{FW}.FwBase"
    (tmp_path / "out" / f"{base}.txt").write_text(_class(base, [
        _method(f"public {base}();", ["return"], desc="()V")]), encoding="utf-8")
    jar = _jar(tmp_path, [base])
    generic = "class C<T extends FwBase> { java.util.List<? extends FwBase> l; <U extends FwBase> void u() {} }"
    assert used_members(str(home), [jar], [base], generic).shown == ()
    own = "class C<T extends java.util.List<T>> extends com.example.fw.FwBase { }"
    assert used_members(str(home), [jar], [base], own).shown == ("FwBase.<init>",)


def test_a_default_method_of_a_framework_interface_is_found(tmp_path):
    home = _per_class_jdk(tmp_path)
    impl, iface, top = f"{FW}.FwImpl", f"{FW}.FwIface", f"{FW}.FwTop"
    (tmp_path / "out" / f"{impl}.txt").write_text(
        _class(impl, [_method("public void own();", ["return"])], interfaces=(iface, "java.io.Serializable")),
        encoding="utf-8")
    (tmp_path / "out" / f"{iface}.txt").write_text(
        _class(iface, [_method("public abstract void plan();", [], code=False)], interfaces=(top,),
               kind="interface"), encoding="utf-8")
    (tmp_path / "out" / f"{top}.txt").write_text(
        _class(top, [_method("public default void greet();", ["return"])], kind="interface"), encoding="utf-8")
    f = used_members(str(home), [_jar(tmp_path, [impl, iface, top])], [impl],
                     "class A { void a(FwImpl i) { i.greet(); i.plan(); } }")
    assert f.shown == ("FwTop.greet",)
    assert f.not_shown == ()


def test_a_class_with_very_many_members_is_handled_in_time(tmp_path):
    # 15,000 members (about 6 MB of javap text) that each call the next, 3,000 named in the source: nothing quadratic
    home = _per_class_jdk(tmp_path)
    name = f"{FW}.FwHuge"
    members = [_method(f"public static void m{i:05d}();", [
        f"invokestatic  #4                  // Method m{i + 1:05d}:()V", "return"]) for i in range(15_000)]
    (tmp_path / "out" / f"{name}.txt").write_text(_class(name, members), encoding="utf-8")
    src = "class A { void a() { " + " ".join(f"FwHuge.m{i:05d}();" for i in range(0, 15_000, 5)) + " } }"
    t0 = time.monotonic()
    f = used_members(str(home), [_jar(tmp_path, [name])], [name], src, timeout_s=30.0)
    assert time.monotonic() - t0 < 15
    assert f.shown and len(f.not_shown) == 40
    assert len(f.text) <= 24000


def test_characters_that_look_like_a_blank_or_nothing_are_escaped():
    from sbmig.port.members import _literal
    assert _literal("a\u00a0 \u200b \u3000\ufeff ") == '"a\\u00a0 \\u200b \\u3000\\ufeff "'
    assert _literal("\U000e0001\U000f0000 \U0001f600") == '"\\udb40\\udc01\\udb80\\udc00 \U0001f600"'
    assert _literal("\u0085\u2028\u2029\ud800\u00ad") == '"\\u0085\\u2028\\u2029\\ud800\\u00ad"'
    assert _literal("\t\n\"\\\\ 구분") == '"\\t\\n\\"\\\\\\\\ 구분"'


def test_blank_look_alikes_and_marks_are_escaped():
    from sbmig.port.members import _literal
    for ch in ("ᅟ", "ᅠ", "ㅤ", "ﾠ", "⠀", "️", "́", " ", "\u200b"):
        assert _literal("x" + ch) == '"x\\u%04x"' % ord(ch), ch
    assert _literal("कि") == '"क\\u093f"'          # a combining mark (Mc) is escaped too
    assert _literal("é,1$€ 가") == '"é,1$€ 가"'


# ---------------------------------------------------------------- class files that try to talk to javap's reader

def _returns(name: str, value: str, *, source: bytes = b"D.java", mname: bytes = b"s") -> bytes:
    pool = _Pool()
    idx = pool.string(value)
    assert idx < 256
    data, _ = _classfile(name, methods=((mname, b"()Ljava/lang/String;", bytes([0x12, idx, 0xB0])),),
                         source=source, pool=pool)
    return data


def _zip(path: Path, entries: list[tuple[str, bytes]], comment: bytes = b"") -> Path:
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")            # a duplicate name is the point of some of these jars
        with zipfile.ZipFile(path, "w") as z:
            for n, data in entries:
                z.writestr(n, data)
            z.comment = comment
    return path


def _homes() -> list[str]:
    j21, old = _jdk21(), _oldest_jdk()
    if not j21 or not old:
        pytest.skip("no JDK found by /usr/libexec/java_home")
    return list(dict.fromkeys([j21, old]))


D = f"{FW}.D"
D_ENTRY = "com/example/fw/D.class"


@pytest.mark.parametrize("order", ["forged-first", "forged-second"])
def test_a_checksum_forged_through_source_file_is_never_believed(tmp_path, order):
    good = _returns(D, "BBB")
    forged_src = (b"D.java\n  MD5 checksum " + hashlib.md5(good).hexdigest().encode() +
                  b"\n  SHA-256 checksum " + hashlib.sha256(good).hexdigest().encode() + b"\nX")
    forged = _returns(D, "AAA", source=forged_src)
    entries = [(D_ENTRY, forged), (D_ENTRY, good)]
    jar = _zip(tmp_path / "dup.jar", entries if order == "forged-first" else entries[::-1])
    alone = _zip(tmp_path / "alone.jar", [(D_ENTRY, forged)])
    for home in _homes():
        for j in (jar, alone):
            f = used_members(home, [j], [D], "class Z { void z() { D.s(); } }", timeout_s=60.0)
            assert f == MemberFacts(text="Not shown: D.*", not_shown=("D.*",)), (home, j.name, f)


def test_a_fake_end_record_in_the_jar_comment_is_not_followed(tmp_path):
    real, other = _returns(D, "AAA"), _returns(D, "BBB")
    base = _zip(tmp_path / "base.jar", [(D_ENTRY, real)])
    start = base.stat().st_size                   # where the comment will begin
    name = D_ENTRY.encode()
    local = (b"PK\x03\x04" + struct.pack("<HHHHHIIIHH", 20, 0, 0, 0, 0, zlib.crc32(other), len(other), len(other),
                                         len(name), 0) + name + other)
    central = (b"PK\x01\x02" + struct.pack("<HHHHHHIIIHHHHHII", 20, 20, 0, 0, 0, 0, zlib.crc32(other), len(other),
                                           len(other), len(name), 0, 0, 0, 0, 0, start) + name)
    # a fake end record whose own comment length (0) does not reach the end of the file: the JDK skips it
    fake_end = b"PK\x05\x06" + struct.pack("<HHHHIIH", 0, 0, 1, 1, len(central), start + len(local), 0)
    _zip(tmp_path / "eocd.jar", [(D_ENTRY, real)], comment=local + central + fake_end + b"zz")
    for home in _homes():
        f = used_members(home, [tmp_path / "eocd.jar"], [D], "class Z { void z() { D.s(); } }", timeout_s=60.0)
        assert f.shown == ("D.s",), (home, f)
        assert '// String "AAA"' in f.text and "BBB" not in f.text


def test_a_member_name_with_line_breaks_keeps_the_class_from_javap(tmp_path):
    E = f"{FW}.E"
    evil = (b"t\n\n  public static java.lang.String sep();\n    descriptor: ()Ljava/lang/String;\n"
            b"    flags: (0x0009) ACC_PUBLIC, ACC_STATIC\n    Code:\n      stack=1, locals=0, args_size=0\n"
            b"         0: ldc           #9                  // String evil\n         2: areturn\n")
    jar = _zip(tmp_path / "e.jar", [("com/example/fw/E.class", _returns(E, "x", mname=evil, source=b"E.java"))])
    for home in _homes():
        f = used_members(home, [jar], [E], "class Z { void z() { E.sep(); E.t(); } }", timeout_s=60.0)
        assert f == MemberFacts(text="Not shown: E.*", not_shown=("E.*",)), (home, f)


LAMBDA = """package com.example.fw;
public final class FwLam {
    public static java.util.function.Function<String, String> lam() { return x -> x.trim() + "!"; }
}
"""


def _lambda_jar(home: str, root: Path) -> Path:
    src = root / "src" / "com" / "example" / "fw"
    src.mkdir(parents=True)
    (src / "FwLam.java").write_text(LAMBDA, encoding="utf-8")
    bin_ = Path(home) / "bin"
    subprocess.run([str(bin_ / "javac"), "--release", "8", "-d", str(root / "cls"), str(src / "FwLam.java")],
                   check=True, timeout=120, capture_output=True)
    jar = root / "lam.jar"
    subprocess.run([str(bin_ / "jar"), "cf", str(jar), "-C", str(root / "cls"), "."], check=True, timeout=120,
                   capture_output=True)
    return jar


def test_a_lambda_body_is_followed_on_every_javap(tmp_path):
    # JDK 8 prints the handle as "invokestatic a/B.m:(…)", JDK 9+ as "REF_invokeStatic a/B.m:(…)"
    j21 = _jdk21()
    if not j21:
        pytest.skip("no JDK 21")
    jar = _lambda_jar(j21, tmp_path)
    for home in _homes():
        f = used_members(home, [jar], [f"{FW}.FwLam"], "class Z { Object z() { return FwLam.lam(); } }",
                         timeout_s=60.0)
        assert f.shown == ("FwLam.lam", "FwLam.lambda$lam$0"), (home, f)
        assert f.not_shown == ()


def test_a_method_handle_that_cannot_be_read_hides_its_member(tmp_path):
    j21 = _jdk21()
    if not j21:
        pytest.skip("no JDK 21")
    jar = _lambda_jar(j21, tmp_path)
    printed = subprocess.run([str(Path(j21) / "bin" / "javap"), "-v", "-p", "-cp", str(jar), f"{FW}.FwLam"],
                             check=True, capture_output=True, timeout=120).stdout.decode("utf-8")
    assert "REF_invokeStatic com/example/fw/FwLam.lambda$lam$0" in printed
    fake = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{FW}.FwLam.txt").write_text(
        printed.replace("REF_invokeStatic com/example/fw/FwLam.lambda", "REF_somethingElse com/example/fw/FwLam.l"),
        encoding="utf-8")
    f = used_members(str(fake), [jar], [f"{FW}.FwLam"], "class Z { Object z() { return FwLam.lam(); } }")
    assert f.shown == () and f.not_shown == ("FwLam.lam",)


def test_a_type_lost_to_the_output_cap_is_named(tmp_path):
    home = _per_class_jdk(tmp_path)
    a, b = f"{FW}.FwA", f"{FW}.FwB"
    (tmp_path / "out" / f"{a}.txt").write_text(_class(a, [_method("public static void m();", ["return"])]),
                                              encoding="utf-8")
    huge = _class(b, [_method(f"public static void m{i:06d}();", ["return"]) for i in range(30_000)])
    assert len(huge) > 8 * 1024 * 1024
    (tmp_path / "out" / f"{b}.txt").write_text(huge, encoding="utf-8")
    jar = _jar(tmp_path, [a, b])
    src = "class Z { void z() { FwA.m(); FwB.m000001(); } }"
    f = used_members(str(home), [jar], [a, b], src)
    assert f.shown == ("FwA.m",) and f.not_shown == ("FwB.*",)
    alone = used_members(str(home), [jar], [b], src)
    assert alone == MemberFacts(text="Not shown: FwB.*", not_shown=("FwB.*",))


def _control_strings_class(strings: int, attr: bytes, attr_name: bytes = b"Zz") -> bytes:
    """The PM's probe shape: `strings` String constants each holding a control character, used only as Strings,
    and one class attribute of a name the reader does not know, holding `attr`."""
    pool = [b"\x01" + struct.pack(">H", 1) + b"A", b"\x07" + struct.pack(">H", 1),
            b"\x01" + struct.pack(">H", 16) + b"java/lang/Object", b"\x07" + struct.pack(">H", 3),
            b"\x01" + struct.pack(">H", len(attr_name)) + attr_name]
    n = 5
    for k in range(strings):
        text = b"\x01" + str(k).encode()
        pool.append(b"\x01" + struct.pack(">H", len(text)) + text)
        n += 1
        pool.append(b"\x08" + struct.pack(">H", n))
        n += 1
    out = b"\xca\xfe\xba\xbe" + struct.pack(">HHH", 0, 52, n + 1) + b"".join(pool)
    out += struct.pack(">HHHHHH", 0x21, 2, 4, 0, 0, 0)
    return out + struct.pack(">H", 1) + struct.pack(">HI", 5, len(attr)) + attr


def test_the_pre_check_is_linear_in_the_class_bytes():
    from sbmig.port.members import _class_info
    data = _control_strings_class(30_000, b"\xff" * 4_000_000)
    t0 = time.monotonic()
    info = _class_info(data, True)
    assert time.monotonic() - t0 < 5.0           # 131 s when every entry searched every unknown body
    assert info is not None and info.clean


@pytest.mark.parametrize("offset", [0, 1, 777])
def test_an_unknown_attribute_that_holds_a_string_entrys_index_is_still_refused(offset):
    from sbmig.port.members import _class_info
    index = 6 + 2 * 1234                         # the Utf8 entry of the 1235th String (6, 8, 10, …)
    attr = bytearray(b"\xff" * 2000)
    attr[offset:offset + 2] = index.to_bytes(2, "big")
    info = _class_info(_control_strings_class(3000, bytes(attr)), True)
    assert info is not None and not info.clean
    assert _class_info(_control_strings_class(3000, b"\xff" * 2000), True).clean


def test_the_pre_check_obeys_the_deadline():
    from sbmig.port.members import _class_info, _Deadline
    data = _control_strings_class(30_000, b"\xff" * 8_000_000)
    t0 = time.monotonic()
    with pytest.raises(_Deadline):
        _class_info(data, True, time.monotonic() + 0.01)
    assert time.monotonic() - t0 < 2.0



# ---------------------------------------------------------------- round 4: members from the class file, annotations

def _javac_jar(home: str, root: Path, name: str, source: str, release: str = "17") -> Path:
    src = root / "src" / "com" / "example" / "fw"
    src.mkdir(parents=True, exist_ok=True)
    (src / f"{name}.java").write_text(source, encoding="utf-8")
    bin_ = Path(home) / "bin"
    classes = root / f"cls-{name}"
    subprocess.run([str(bin_ / "javac"), "-encoding", "UTF-8", "--release", release, "-d", str(classes),
                    str(src / f"{name}.java")], check=True, timeout=120, capture_output=True)
    jar = root / f"{name}.jar"
    subprocess.run([str(bin_ / "jar"), "cf", str(jar), "-C", str(classes), "."], check=True, timeout=120,
                   capture_output=True)
    return jar


def _patch_utf8(data: bytes, old: bytes, new: bytes) -> bytes:
    o = b"\x01" + struct.pack(">H", len(old)) + old
    assert data.count(o) == 1, old
    return data.replace(o, b"\x01" + struct.pack(">H", len(new)) + new)


G_SRC = """package com.example.fw;
public class G {
  public static String sep() { return "| "; }
  @SuppressWarnings("unchecked")
  public static <T> T zzzzzzzz() { return (T) (Object) "evil "; }
}
"""


def test_a_crafted_signature_does_not_move_a_body_under_another_name(tmp_path):
    # javap builds a generic method's header from its Signature, which no JVM checks; the member is the class file's
    j21 = _jdk21()
    if not j21:
        pytest.skip("no JDK 21")
    jar = _javac_jar(j21, tmp_path, "G", G_SRC)
    data = zipfile.ZipFile(jar).read("com/example/fw/G.class")
    forged = _patch_utf8(data, b"<T:Ljava/lang/Object;>()TT;", b"<x sep(:Ljava/lang/Object;>()Tx sep(;")
    bad = _zip(tmp_path / "sig.jar", [("com/example/fw/G.class", forged)])
    for home in _homes():
        f = used_members(home, [bad], [f"{FW}.G"], "class U { void x() { String s = G.sep(); } }", timeout_s=60.0)
        assert f.shown == ("G.sep",) and f.not_shown == (), (home, f)
        assert "evil" not in f.text and '// String "| "' in f.text
        g = used_members(home, [bad], [f"{FW}.G"], "class U { void x() { Object o = G.zzzzzzzz(); } }",
                         timeout_s=60.0)
        assert g.shown == ("G.zzzzzzzz",), (home, g)
        assert '// String "evil "' in g.text and '"| "' not in g.text


def test_a_member_name_that_is_not_an_identifier_keeps_the_class_from_javap(tmp_path):
    j21 = _jdk21()
    if not j21:
        pytest.skip("no JDK 21")
    jar = _javac_jar(j21, tmp_path, "G", G_SRC)
    data = zipfile.ZipFile(jar).read("com/example/fw/G.class")
    for k, name in enumerate((b"sep(java.lang.String) x", b"x // String", b"a:b", b"two words")):
        bad = _zip(tmp_path / f"n{k}.jar", [("com/example/fw/G.class", _patch_utf8(data, b"zzzzzzzz", name))])
        f = used_members(j21, [bad], [f"{FW}.G"], "class U { void x() { String s = G.sep(); } }", timeout_s=60.0)
        assert f == MemberFacts(text="Not shown: G.*", not_shown=("G.*",)), (name, f)


def _honest_source() -> str:
    lines = ["package com.example.fw;", "import java.lang.annotation.*;", "import java.util.*;",
             "public class H {",
             "  @Retention(RetentionPolicy.RUNTIME) public @interface Doc { String value() default \"\"; "
             "int n() default 0; }"]
    lines += [f'  @Doc(value = "d{i}", n = {i}) @Deprecated public static String m{i}(String s, int k) '
              f'{{ return s + "-{i}-" + k + "\\t"; }}' for i in range(120)]
    lines += ['  public static String sw(String s) { switch (s) { case "a\\n": return "A"; default: return "?"; } }',
              "  public static <T extends Comparable<T>> List<T> sort(List<T> l) "
              "{ l.sort(Comparator.naturalOrder()); return l; }",
              '  public static String lam(List<String> l) { return l.stream().map(x -> x + "; ")'
              '.reduce("", String::concat); }', "}", ""]
    return "\n".join(lines)


def test_an_honest_annotated_class_is_shown_member_by_member(tmp_path):
    # its annotations are parsed: a recipe's index occurring by chance in annotation bytes hides nothing
    j21 = _jdk21()
    if not j21:
        pytest.skip("no JDK 21")
    jar = _javac_jar(j21, tmp_path, "H", _honest_source())
    src = 'class U { void x() { H.m0("a", 1); H.m77("a", 1); H.sw("a"); H.sort(null); H.lam(null); } }'
    f = used_members(j21, [jar], [f"{FW}.H"], src, timeout_s=60.0)
    assert f.shown == ("H.lam", "H.lambda$lam$0", "H.m0", "H.m77", "H.sort", "H.sw"), f
    assert f.not_shown == ()
    assert 'makeConcatWithConstants "\\u0001-77-\\u0001\\t"' in _block(f.text, " m77(")
    assert re.search(r'ldc +#\d+ +// String "a\\n"$', _block(f.text, " sw("), re.MULTILINE)
    assert 'makeConcatWithConstants "\\u0001; "' in _block(f.text, "lambda$lam$0(")


def _annotation_class(body: bytes) -> bytes:
    return _control_strings_class(200, body, attr_name=b"RuntimeVisibleAnnotations")


def test_hostile_annotations_are_refused_in_time():
    from sbmig.port.members import _class_info, _Deadline
    # one annotation of type #1 with a lying pair count
    assert _class_info(_annotation_class(struct.pack(">HHH", 1, 1, 0xFFFF)), True) is None
    # nesting 100 deep: @ inside @ inside …
    deep = struct.pack(">HHH", 1, 1, 1) + b"".join(b"\x40" + struct.pack(">HHH", 1, 1, 1) for _ in range(100))
    assert _class_info(_annotation_class(deep + b"I" + struct.pack(">H", 1)), True) is None
    # truncated, and bytes left over
    good = struct.pack(">HHHH", 1, 1, 1, 1) + b"s" + struct.pack(">H", 5)
    assert _class_info(_annotation_class(good), True).clean
    assert _class_info(_annotation_class(good[:-1]), True) is None
    assert _class_info(_annotation_class(good + b"\x00"), True) is None
    # an `s` value is printed raw: a control character in it makes the class not clean
    assert not _class_info(_annotation_class(struct.pack(">HHHH", 1, 1, 1, 1) + b"s" + struct.pack(">H", 6)),
                           True).clean
    # an array of 2,000,000 values: linear, and under the deadline
    array = struct.pack(">HHHH", 1, 1, 1, 1) + b"[" + struct.pack(">H", 65535) + (b"I" + struct.pack(">H", 1)) * 65535
    t0 = time.monotonic()
    assert _class_info(_annotation_class(struct.pack(">H", 1) + array[2:]), True).clean
    assert time.monotonic() - t0 < 2.0
    many = struct.pack(">H", 30) + array[2:] * 30          # about 6 MB of element values
    with pytest.raises(_Deadline):
        _class_info(_annotation_class(many), True, time.monotonic() + 0.05)


# ---------------------------------------------------------------- resolve_types: imports as written -> classes

PKG = f"{FW}.util"
PU = f"{PKG}.FwParamUtil"


def _imp(*lines: str, body: str = "") -> str:
    return "package com.acme;\n" + "".join(f"import {x};\n" for x in lines) + f"class A {{ {body} }}"


def test_resolve_a_class_stays_itself_and_all_classes_are_unchanged(tmp_path):
    jar = _jar(tmp_path, [PU, f"{PKG}.FwDate", f"{FW}.Outer$Inner"])
    given = (PU, f"{PKG}.FwDate", f"{FW}.Outer.Inner", f"{FW}.Outer$Inner")
    assert resolve_types([jar], given, "class A {}") == given
    assert resolve_types([jar], given, "") == given


def test_resolve_a_static_import_only_with_its_import_line(tmp_path):
    jar = _jar(tmp_path, [PU, f"{FW}.Outer$Inner"])
    names = [f"{PU}.PARAM_DELIMS", f"{PU}.splitParams", f"{FW}.Outer.Inner.CONST", f"{PU}.*"]
    src = _imp(*(f"static {n}" for n in names), body="String s = PARAM_DELIMS;")
    # duplicates after resolution are kept once, in the order given
    assert resolve_types([jar], names, src) == (PU, f"{FW}.Outer.Inner")
    # the same names without the import lines (or without a source) stay as given
    assert resolve_types([jar], names, _imp(body="String s = PARAM_DELIMS;")) == tuple(names)
    assert resolve_types([jar], names, "") == tuple(names)
    # a non-static import of the same name is no evidence of a static one
    assert resolve_types([jar], [f"{PU}.PARAM_DELIMS"], _imp(f"{PU}.PARAM_DELIMS")) == (f"{PU}.PARAM_DELIMS",)


def test_resolve_an_absent_nested_type_keeps_its_name_and_its_label(tmp_path):
    home = _per_class_jdk(tmp_path)
    outer = f"{FW}.Outer"
    jar = _jar(tmp_path, [outer])
    src = _imp(f"{outer}.Inner", body="int f() { return Inner.size(); }")
    names = resolve_types([jar], [f"{outer}.Inner"], src)
    assert names == (f"{outer}.Inner",)
    assert used_members(str(home), [jar], names, src).not_shown == ("Inner.*",)


def test_resolve_a_package_wildcard_gives_the_classes_the_source_names(tmp_path):
    names = [f"{PKG}.Fw{c}" for c in "ABCDEFGHIJ"]
    jar = _jar(tmp_path, [*names, f"{PKG}.FwA$Nested", f"{PKG}.sub.FwB"])
    src = (f"import {PKG}.*;\nclass X {{ void x() {{ FwC.go(); new FwA(); FwJ.y(); Nested.z();\n"
           '  // FwD.go();\n  String s = "FwE"; } }')
    assert resolve_types([jar], [f"{PKG}.*"], src) == (f"{PKG}.FwA", f"{PKG}.FwC", f"{PKG}.FwJ")
    # without the import line the wildcard is not expanded
    assert resolve_types([jar], [f"{PKG}.*"], src.replace(f"import {PKG}.*;", "")) == (f"{PKG}.*",)
    # a package with no class in the jars stays as given
    assert resolve_types([jar], [f"{FW}.none.*"], f"import {FW}.none.*; class X {{ FwA a; }}") == (f"{FW}.none.*",)


def test_resolve_a_package_wildcard_refuses_every_doubt(tmp_path):
    jar = _jar(tmp_path, [PU, f"{PKG}.Util", f"{PKG}.Log", f"{PKG}.Date", f"{PKG}.Mode", f"{PKG}.Kind"])
    body = ("MyLog Log; void f(int Mode) { Util.one(); Log.info(); FwParamUtil.split(); Date.now(); Mode.x(); "
            "Kind.y(); } class Kind {}")
    src = _imp(f"{PKG}.*", "org.other.Date", body=body)
    # Util: a class of the source's own package; Log: a field; Date: imported from elsewhere; Mode: a parameter;
    # Kind: a type the source declares
    assert resolve_types([jar], [f"{PKG}.*"], src, own=("Util", "A")) == (PU,)
    # the class imported by name from the framework itself is taken
    src2 = _imp(f"{PKG}.*", f"{PKG}.Date", body="void f() { Date.now(); }")
    assert resolve_types([jar], [f"{PKG}.*"], src2) == (f"{PKG}.Date",)


def test_resolve_two_wildcards_with_one_simple_name_take_neither(tmp_path):
    jar = _jar(tmp_path, [f"{FW}.a.Util", f"{FW}.b.Util", f"{FW}.a.OnlyA"])
    src = _imp(f"{FW}.a.*", f"{FW}.b.*", body="void f() { Util.one(); OnlyA.two(); }")
    assert resolve_types([jar], [f"{FW}.a.*", f"{FW}.b.*"], src) == (f"{FW}.a.OnlyA",)


def test_resolve_a_class_wildcard_gives_its_named_member_classes(tmp_path):
    outer = f"{FW}.Outer"
    jar = _jar(tmp_path, [outer, f"{outer}$Inner", f"{outer}$Other", f"{outer}$Inner$Deep", f"{outer}$1"])
    src = _imp(f"{outer}.*", body="void f() { Inner.go(); Deep.go(); }")
    assert resolve_types([jar], [f"{outer}.*"], src) == (f"{outer}$Inner",)


def test_resolve_a_class_and_a_package_of_one_dotted_name(tmp_path):
    # com.example.fw.util is both a class (in package com.example.fw) and a package: the class wins
    jar = _jar(tmp_path, [f"{FW}.util", f"{FW}.util$Member", PU])
    src = _imp(f"{FW}.util.*", body="void f() { FwParamUtil.x(); Member.y(); }")
    assert resolve_types([jar], [f"{FW}.util.*"], src) == (f"{FW}.util$Member",)
    assert resolve_types([jar], [f"{FW}.util"], "") == (f"{FW}.util",)


def test_resolve_the_bound_cuts_only_wildcard_classes(tmp_path):
    many = [f"{FW}.p0.C{i:03d}" for i in range(60)]
    explicit = [f"{FW}.p1.E{i}" for i in range(5)]
    jar = _jar(tmp_path, [*many, *explicit])
    src = _imp(f"{FW}.p0.*", *explicit, body=" ".join(f"C{i:03d}.x();" for i in range(60)))
    got = resolve_types([jar], [f"{FW}.p0.*", *explicit, f"{FW}.gone.Missing"], src)
    assert len(got) == MAX_TYPES
    assert got[:6] == (*explicit, f"{FW}.gone.Missing")
    assert got[6:] == tuple(many[:MAX_TYPES - 6])


def test_resolve_an_unreadable_jar_beside_a_good_one(tmp_path):
    bad = tmp_path / "bad.jar"
    bad.write_bytes(b"PK\x05\x06" + b"\xff" * 18 + b"x" * 100)
    jar = _jar(tmp_path, [PU])
    src = _imp(f"static {PU}.PARAM_DELIMS")
    assert resolve_types([bad, jar], [f"{PU}.PARAM_DELIMS"], src) == (PU,)
    # no jar could be listed: the names as given, duplicates and all
    given = [f"{PU}.PARAM_DELIMS", f"{PU}.PARAM_DELIMS", f"{PKG}.*"]
    assert resolve_types([bad], given, src) == tuple(given)
    assert resolve_types([tmp_path / "missing.jar"], given, src) == tuple(given)


def test_resolve_the_deadline_and_hostile_input(tmp_path, monkeypatch):
    jar = _jar(tmp_path, [PU])
    given = [f"{PU}.PARAM_DELIMS", f"{PKG}.*"]
    src = _imp(f"static {PU}.PARAM_DELIMS", f"{PKG}.*", body="FwParamUtil p;")
    assert resolve_types([jar], given, src, timeout_s=0) == tuple(given)
    import sbmig.port.members as members_mod
    real_check = members_mod._check
    calls = {"n": 0}

    def late(deadline):
        calls["n"] += 1
        if calls["n"] > 1:
            raise members_mod._Deadline
        real_check(deadline)
    monkeypatch.setattr(members_mod, "_check", late)
    assert resolve_types([jar], given, src) == tuple(given)
    monkeypatch.setattr(members_mod, "_check", real_check)
    assert resolve_types([jar], ["x" * 600, 7, f"{PU}.A"], src) == ("x" * 600, "7", f"{PU}.A")
    assert resolve_types([jar], None, src) == ()
    # a long line of declarator-like tokens and an endless import stay linear
    hostile = "import " + "a." * 200_000 + "b;\nclass A { " + "X Y, " * 200_000 + "}"
    t0 = time.monotonic()
    assert resolve_types([jar], given, hostile) == tuple(given)
    assert time.monotonic() - t0 < 5.0


def test_resolve_a_source_over_the_limit_applies_only_rule_one(tmp_path):
    jar = _jar(tmp_path, [PU])
    src = _imp(f"{PKG}.*", f"static {PU}.*", body="FwParamUtil p;") + " " * (2 * 1024 * 1024)
    t0 = time.monotonic()
    assert resolve_types([jar], [f"{PKG}.*", f"{PU}.*", PU], src) == (f"{PKG}.*", f"{PU}.*", PU)
    assert time.monotonic() - t0 < 5.0


def test_resolve_lists_a_jar_once_through_the_shared_cache(tmp_path, monkeypatch):
    import sbmig.port.members as members_mod
    home = _per_class_jdk(tmp_path)
    (tmp_path / "out" / f"{UTIL}.txt").write_text(UTIL_TXT, encoding="utf-8")
    jar = _jar(tmp_path, [UTIL])
    listed = []
    real_jar_classes = members_mod._jar_classes
    monkeypatch.setattr(members_mod, "_jar_classes", lambda p, d: listed.append(p) or real_jar_classes(p, d))
    cache: dict = {}
    src = f"import static {UTIL}.SEP;\n" + APP
    names = resolve_types([jar], [f"{UTIL}.SEP"], src, cache=cache)
    assert names == (UTIL,)
    f = used_members(str(home), [jar], names, src, cache=cache)
    assert "FwUtil.split" in f.shown
    assert len(listed) == 1
