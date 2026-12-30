"""Small class files and jars for tests: no JDK and no real library needed."""
from __future__ import annotations

import io
import struct
import zipfile


def class_bytes(name: str, sup: str = "java/lang/Object", interfaces: tuple[str, ...] = (), *,
                methods: tuple[str, ...] = (), refs: tuple[str, ...] = (), strings: tuple[str, ...] = ()) -> bytes:
    """A class file with the given supertypes, abstract methods (descriptors), class constants and string constants."""
    pool: list[bytes] = []

    def add(b: bytes) -> int:
        pool.append(b)
        return len(pool)

    def utf8(s: str) -> int:
        b = s.encode()
        return add(b"\x01" + struct.pack(">H", len(b)) + b)

    def cls(s: str) -> int:
        return add(b"\x07" + struct.pack(">H", utf8(s)))

    this, parent = cls(name), cls(sup)
    ifs = [cls(i) for i in interfaces]
    for r in refs:
        cls(r)
    for s in strings:
        add(b"\x08" + struct.pack(">H", utf8(s)))
    ms = [struct.pack(">HHHH", 0x0401, utf8(f"m{i}"), utf8(d), 0) for i, d in enumerate(methods)]
    return (b"\xca\xfe\xba\xbe" + struct.pack(">HHH", 0, 52, len(pool) + 1) + b"".join(pool)
            + struct.pack(">HHHH", 0x0421, this, parent, len(ifs)) + b"".join(struct.pack(">H", i) for i in ifs)
            + struct.pack(">HH", 0, len(ms)) + b"".join(ms) + struct.pack(">H", 0))


def jar_bytes(classes: dict[str, bytes]) -> bytes:
    """A jar with one entry per internal class name (a name with a dot is written as it is)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in classes.items():
            z.writestr(n if "." in n else f"{n}.class", b)
    return buf.getvalue()


HTTP_SERVLET = "javax/servlet/http/HttpServlet"
REQ = "javax/servlet/http/HttpServletRequest"
PKG = "com/example/lib"


def vendor_jar(**extra: bytes) -> bytes:
    """`example-lib.jar`: a servlet, a subclass of it, a filter, a utility taking a request, a handler and a plain class."""
    c = {f"{PKG}/VendorServlet": class_bytes(f"{PKG}/VendorServlet", HTTP_SERVLET),
         f"{PKG}/ChildServlet": class_bytes(f"{PKG}/ChildServlet", f"{PKG}/VendorServlet"),
         f"{PKG}/VendorFilter": class_bytes(f"{PKG}/VendorFilter", interfaces=("javax/servlet/Filter",)),
         f"{PKG}/VendorUtil": class_bytes(f"{PKG}/VendorUtil", methods=(f"(L{REQ};)Ljava/lang/String;",)),
         f"{PKG}/VendorHandler": class_bytes(f"{PKG}/VendorHandler", methods=(f"(L{REQ};)V",)),
         f"{PKG}/Plain": class_bytes(f"{PKG}/Plain")}
    c.update(extra)
    return jar_bytes(c)


def util_jar() -> bytes:
    """A jar that only refers to a moved package: nothing in it extends or implements a moved type."""
    return jar_bytes({f"{PKG}/VendorUtil": class_bytes(f"{PKG}/VendorUtil", methods=(f"(L{REQ};)V",))})


def system_pom(*paths: str) -> str:
    """A pom that declares each path as a `system` dependency."""
    deps = "".join(f"<dependency><groupId>com.example</groupId><artifactId>j{i}</artifactId><version>1</version>"
                   f"<scope>system</scope><systemPath>${{project.basedir}}/{p}</systemPath></dependency>"
                   for i, p in enumerate(paths))
    return ('<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
            "<groupId>com.example</groupId><artifactId>demo</artifactId><version>1</version><packaging>war</packaging>"
            f"<dependencies>{deps}</dependencies></project>")
