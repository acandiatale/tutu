"""수정 스크립트가 쓰는 도우미 API ``p``(``FixHelper``)를 제공하는 모듈.
스크립트 프로세스(``sbmig.script.harness``) 안에서 실행되고, 프로젝트 폴더 안의 파일만 다룬다.

Path guard: `\\` and `/` are both accepted, results use `/`. Refused: absolute paths, drive letters, `..`
leaving the folder, anything under `.git/`, writes into Maven build output (`target/` beside a pom.xml,
`sbmig.core.workspace.is_build_output_path`), writes under a `.mvn/` folder at any depth (`under_mvn`: the builds of
a run never read it, so a change there cannot change the build) and any path whose real location (symlinks) is outside the
project. A refusal is reported even when the script catches it: a refused path is a script bug the next
attempt must see.

Files are read in their detected encoding (`build.encoding_candidates`, same detection as the workspace) with
`\\n` line ends. The API table the LLM sees is `_API_ROWS` / `helper_api_doc`, not these docstrings.

Why only the project folder: scripts are stored in the KB and run again on other projects without a person
checking them. `write` keeps the original encoding, line ends and BOM, so a diff shows only the intended
change.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Optional

from sbmig.core.workspace import (
    DEFAULT_ENCODING_CANDIDATES,
    _java_unicode_escape,
    detect_encoding,
    is_build_output_path,
)

from .check import ALLOWED_IMPORTS, REFUSED_MODULES, REFUSED_NAMES

MAX_LOG_LINE_CHARS = 1000                 # p.log 한 줄의 최대 길이. 넘으면 자른다
_SKIP_DIRS = (".git", "node_modules")     # 목록에서 뺀다. Maven 빌드 출력은 별도 규칙으로 뺀다
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
# 원래 인코딩에 없는 문자를 \uXXXX로 써도 되는 파일. 두 형식 모두 이 이스케이프를 읽는다
_ESCAPED_SUFFIXES = (".java", ".properties")


class PathRefused(Exception):
    """fix 스크립트가 다룰 수 없는 경로를 지정했을 때 던지는 예외."""


# 프로젝트의 .mvn 폴더에 쓰기를 거부하는 이유. sbmig의 빌드는 그 폴더도 프로젝트의 Maven 설정 파일도 읽지 않는다
MVN_WRITE_REFUSAL = ("the builds of this run do not read the project's .mvn/ folder (maven.config, jvm.config, "
                     "extensions.xml, settings files): a change there cannot change the build; change a pom or the "
                     "sources, or decline")


def under_mvn(rel: str) -> bool:
    """경로의 한 단계가 ``.mvn``이면 True를 반환한다. 대소문자와 이름 끝의 점, 공백은 무시한다.
    Windows는 이름 끝의 점과 공백을 지우므로 ``.mvn.``도 ``.mvn`` 폴더에 쓴다.

    The one test every LLM write path shares (helper API, `<edits>` check). `a.mvn`, `x.mvn.xml`, `.mvnw`,
    `.mvn2`, `.mvn.bak` are not `.mvn`; `.mvn..` and `.MVN. ` are."""
    return any(_is_mvn_name(part) for part in str(rel).replace("\\", "/").split("/"))


def _is_mvn_name(name: str) -> bool:
    """이름 하나가 ``.mvn`` 폴더를 가리키는지 반환한다. 끝의 점과 공백을 지우고 대소문자를 무시해 비교한다."""
    return name.rstrip(". ").lower() == ".mvn"


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """glob 패턴을 정규식으로 바꾼다.
    ``**`` 폴더는 0개 이상의 폴더에 맞는다. ``*``, ``?``, ``[…]``는 경로 한 단계 안에서만 맞는다.
    fnmatch는 ``*``가 ``/``까지 넘어간다. 그래서 직접 변환한다.

    `**/*.java` matches `A.java` at the root too; `**` at the end = everything below. Case-sensitive, matches
    hidden names."""
    segments = pattern.split("/")
    out: list[str] = []
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        if seg == "**":
            out.append(".*" if last else "(?:.*/)?")
            continue
        out.append(_segment_regex(seg))
        if not last:
            out.append("/")
    return re.compile("".join(out))


def _segment_regex(seg: str) -> str:
    """glob 패턴에서 ``/`` 사이의 한 단계를 정규식으로 바꾼다. 어떤 기호도 ``/``를 넘어 맞지 않는다.
    닫히지 않은 ``[``는 일반 문자로 본다."""
    out: list[str] = []
    i = 0
    while i < len(seg):
        c = seg[i]
        if c == "*":
            while i + 1 < len(seg) and seg[i + 1] == "*":
                i += 1
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = seg.find("]", i + 2 if seg[i + 1:i + 2] in ("!", "^") else i + 1)
            if j < 0:
                out.append(re.escape(c))
            else:
                body = seg[i + 1:j]
                neg = body[:1] in ("!", "^")
                body = body[1:] if neg else body
                out.append("[" + ("^/" if neg else "") + body.replace("\\", "\\\\") + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def _inside(path: Path, root: Path) -> bool:
    """``path``가 ``root``와 같거나 그 아래에 있는지 반환한다.
    Windows처럼 대소문자를 구분하지 않는 OS면 대소문자를 무시한다. 두 경로는 resolve된 값이어야 한다."""
    a, b = os.path.normcase(str(path)), os.path.normcase(str(root))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:                    # Windows에서 드라이브가 다른 경우
        return False


def _newline_of(raw: bytes) -> str:
    """파일의 줄끝 형식을 반환한다. 줄끝의 절반 이상이 CRLF면 CRLF로 본다."""
    crlf = raw.count(b"\r\n")
    return "\r\n" if crlf and crlf * 2 >= raw.count(b"\n") else "\n"


class FixHelper:
    """fix 스크립트가 프로젝트 폴더에서 할 수 있는 작업을 모은 클래스.
    스크립트는 공개 멤버만 쓸 수 있다. 정적 검사가 ``_``로 시작하는 이름을 막는다.

    So the script cannot reach `_root` or the PomEditor behind `p.pom()`."""

    def __init__(self, root: str | Path, *, errors: Iterable[dict[str, Any]] = (),
                 encoding_candidates: Optional[Iterable[str]] = None, log_lines: int = 200,
                 journal_path: Optional[str | Path] = None):
        self._root = Path(root).resolve()
        self._cands = tuple(encoding_candidates or ()) or DEFAULT_ENCODING_CANDIDATES
        self._log_cap = max(1, int(log_lines))
        self._log: list[str] = []
        self._dropped = 0
        self._changed: dict[str, None] = {}          # 바뀐 파일의 상대 경로. 바뀐 순서를 지킨다
        self._refusals: list[str] = []
        self._listing: Optional[list[str]] = None    # 파일 목록 캐시. 파일이 생기거나 없어지면 비운다
        self._encodings: dict[str, str] = {}         # 상대 경로별로 읽거나 쓸 때 쓴 인코딩
        # 줄마다 flush한다. 시간 초과로 종료돼도 ScriptRunner가 변경 내역을 알 수 있다. _close()가 닫는다
        self._journal = open(journal_path, "a", encoding="utf-8") if journal_path else None   # noqa: SIM115
        self.errors: list[dict[str, Any]] = [dict(e) for e in errors]

    # ------------------------------------------------------------------ 하네스 쪽 기록
    def _close(self) -> None:
        if self._journal is not None:
            self._journal.close()
            self._journal = None

    def _event(self, **kv: Any) -> None:
        """저널에 한 줄 기록하고 바로 flush한다. 시간 초과로 종료된 프로세스도 이 기록은 남긴다."""
        if self._journal is not None:
            self._journal.write(json.dumps(kv, ensure_ascii=False) + "\n")
            self._journal.flush()

    def _mark(self, rel: str) -> None:
        if rel not in self._changed:
            self._changed[rel] = None
            self._event(changed=rel)

    def _refuse(self, path: Any, why: str) -> PathRefused:
        msg = f"path {path!r} refused: {why}"
        self._refusals.append(msg)
        return PathRefused(msg)

    def _path(self, path: Any, *, write: bool = False) -> tuple[str, Path]:
        """경로를 검사하고 (상대 posix 경로, 절대 경로)를 반환한다.
        심볼릭 링크를 풀어 실제 위치도 다시 검사한다. 허용되지 않는 경로면 PathRefused를 던진다."""
        if not isinstance(path, str):
            raise TypeError(f"path must be a str, got {type(path).__name__}")
        s = path.strip().replace("\\", "/")
        if not s:
            raise self._refuse(path, "empty path")
        if "\0" in s:
            raise self._refuse(path, "NUL character")
        if s.startswith("/") or _DRIVE_RE.match(s) or ":" in s:
            raise self._refuse(path, "absolute paths and drive letters are not allowed; "
                                     "use a path relative to the project folder")
        rel = posixpath.normpath(s)
        if rel == ".":
            raise self._refuse(path, "the project folder itself")
        if rel == ".." or rel.startswith("../"):
            raise self._refuse(path, "it leaves the project folder")
        self._check_rel(path, rel, write)
        full = self._root.joinpath(*rel.split("/"))
        # 링크를 타고 프로젝트 밖에 쓰지 않도록 실제 위치를 검사한다
        real = full.resolve()
        if not _inside(real, self._root):
            raise self._refuse(path, "it resolves outside the project folder (symlink)")
        real_rel = Path(os.path.relpath(real, self._root)).as_posix()
        if real_rel != rel:
            if real_rel == ".":
                raise self._refuse(path, "it resolves to the project folder itself")
            self._check_rel(path, real_rel, write)
        return rel, full

    def _check_rel(self, path: Any, rel: str, write: bool) -> None:
        """``.git`` 아래 경로를 거부한다. 쓰기면 Maven 빌드 출력과 ``.mvn`` 폴더 아래 경로도 거부한다.
        빌드 출력은 다음 ``mvn clean``이 지우고, ``.mvn`` 폴더는 이 실행의 빌드가 읽지 않는다. 고쳐도 소용이 없다."""
        if any(part.lower() == ".git" for part in rel.split("/")):
            raise self._refuse(path, "files under .git/ are off limits")
        if write and under_mvn(rel):
            raise self._refuse(path, MVN_WRITE_REFUSAL)
        if write and is_build_output_path(rel, self._root):
            raise self._refuse(path, "it is Maven build output (target/); change the sources instead")

    def _refuse_mvn_inside(self, path: Any, full: Path) -> None:
        """지우거나 옮길 폴더 안 어딘가에 ``.mvn`` 폴더가 있으면 PathRefused를 던진다. 링크는 따라가지 않는다."""
        if not full.is_dir() or full.is_symlink():
            return
        for _top, dirs, _files in os.walk(full):
            if any(_is_mvn_name(d) for d in dirs):
                raise self._refuse(path, f"the folder holds a .mvn/ folder; {MVN_WRITE_REFUSAL}")

    def _file(self, path: Any) -> tuple[str, Path]:
        """있는 파일의 경로만 허용한다. 폴더면 IsADirectoryError를, 없으면 FileNotFoundError를 던진다."""
        rel, full = self._path(path)
        if full.is_dir():
            raise IsADirectoryError(f"{rel!r} is a folder")
        if not full.is_file():
            raise FileNotFoundError(f"no such file: {rel!r}")
        return rel, full

    def _encoding_for(self, rel: str, full: Path) -> str:
        """파일을 읽고 쓸 인코딩을 정한다.
        지금은 ASCII뿐이라 utf-8로 보여도, 앞서 cp949 같은 인코딩으로 읽은 파일이면 그 인코딩을 유지한다."""
        enc = detect_encoding(full, self._cands)
        seen = self._encodings.get(rel)
        if enc == "utf-8" and seen not in (None, "utf-8", "utf-8-sig"):
            enc = seen
        return enc

    def _walk(self, base: Path, rel_dir: str) -> Iterator[str]:
        """``base`` 아래 파일의 프로젝트 기준 경로를 차례로 반환한다.
        심볼릭 링크는 따라가지 않는다. ``.git``, ``node_modules``, 빌드 출력 ``target``은 건너뛴다.
        ``rel_dir``은 ``base``의 프로젝트 기준 경로다."""
        try:
            entries = sorted(os.scandir(base), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            try:
                if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                    continue              # 링크와 junction은 목록에서 뺀다. 프로젝트 밖을 가리킬 수 있다
                rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
                if e.is_dir():
                    if e.name in _SKIP_DIRS or (e.name == "target" and is_build_output_path(rel, self._root)):
                        continue
                    yield from self._walk(Path(e.path), rel)
                elif e.is_file():
                    yield rel
            except OSError:
                continue

    def _all_files(self) -> list[str]:
        if self._listing is None:
            self._listing = sorted(self._walk(self._root, ""))
        return self._listing

    # ------------------------------------------------------------------ 스크립트용 API
    def files(self, glob: str = "**/*") -> list[str]:
        """``glob``에 맞는 프로젝트 파일의 상대 경로를 정렬해 반환한다.
        ``.git/``, ``node_modules/``, Maven 빌드 출력은 제외한다. 프로젝트 밖을 가리키는 패턴은 PathRefused를 던진다."""
        if not isinstance(glob, str):
            raise TypeError(f"glob must be a str, got {type(glob).__name__}")
        pat = glob.strip().replace("\\", "/")
        while pat.startswith("./"):
            pat = pat[2:]
        if pat.startswith(("/", "../")) or _DRIVE_RE.match(pat) or pat == ".." or "/../" in pat:
            raise self._refuse(glob, "glob patterns are relative to the project folder")
        if not pat or pat == ".":
            pat = "**/*"
        if pat.endswith("/"):
            pat += "**"
        rx = _glob_regex(pat)
        return [f for f in self._all_files() if rx.fullmatch(f)]

    def exists(self, path: str) -> bool:
        """파일이나 폴더가 있는지 반환한다. 허용되지 않는 경로면 PathRefused를 던진다."""
        return self._path(path)[1].exists()

    def read(self, path: str) -> str:
        """감지한 인코딩으로 파일을 읽어 텍스트를 반환한다.
        줄끝은 LF로 바꿔 반환한다. 쓸 때 원래 CRLF를 되살린다."""
        rel, full = self._file(path)
        enc = self._encoding_for(rel, full)
        self._encodings[rel] = enc
        text = full.read_bytes().decode(enc, errors="replace")
        return text.replace("\r\n", "\n")

    def write(self, path: str, text: str) -> bool:
        """파일 내용을 바꾸거나 새 파일을 만든다.
        기존 파일은 인코딩, 줄끝, BOM을 유지한다. 새 파일은 UTF-8, LF로 만든다.
        디스크의 바이트가 바뀌면 True를 반환한다."""
        if not isinstance(text, str):
            raise TypeError(f"text must be a str, got {type(text).__name__}")
        rel, full = self._path(path, write=True)
        if full.is_dir():
            raise IsADirectoryError(f"{rel!r} is a folder")
        text = text.replace("\r\n", "\n")
        old: Optional[bytes] = None
        if full.is_file():
            old = full.read_bytes()
            enc = self._encoding_for(rel, full)
            if _newline_of(old) == "\r\n":
                text = text.replace("\n", "\r\n")
        else:
            enc = "utf-8"
        data = self._encode(rel, text, enc)
        if old is not None and data == old:
            return False
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data)
        if old is None:
            self._listing = None
        self._mark(rel)
        return True

    def _encode(self, rel: str, text: str, enc: str) -> bytes:
        """텍스트를 바이트로 인코딩한다.
        그 인코딩으로 표현할 수 없는 문자가 있으면 .java, .properties는 유니코드 이스케이프로 쓴다.
        그 밖의 파일은 UTF-8로 쓰고 로그를 남긴다."""
        try:
            data = text.encode(enc)
        except UnicodeEncodeError:
            if rel.endswith(_ESCAPED_SUFFIXES):
                data = _java_unicode_escape(text, enc).encode(enc)
            else:
                self.log(f"{rel}: text not representable in {enc}, written as UTF-8")
                enc = "utf-8"
                data = text.encode(enc)
        except LookupError:
            enc = "utf-8"
            data = text.encode(enc)
        self._encodings[rel] = enc
        return data

    def replace(self, path: str, old: str, new: str, count: int = -1) -> int:
        """파일 하나에서 문자열을 글자 그대로 찾아 바꾸고, 바꾼 횟수를 반환한다.
        ``read``가 반환하는 LF 줄끝 텍스트를 기준으로 찾는다. ``old``가 비어 있으면 ValueError를 던진다."""
        if not isinstance(old, str) or not isinstance(new, str):
            raise TypeError("old and new must be str")
        if not old:
            raise ValueError("old must not be empty")
        text = self.read(path)
        n = text.count(old) if count is None or count < 0 else min(text.count(old), count)
        if n:
            self.write(path, text.replace(old, new, -1 if count is None else count))
        return n

    def sub(self, path: str, pattern: Any, repl: Any, count: int = 0, flags: int = 0) -> int:
        """파일 하나에 ``re.subn``을 적용하고 바꾼 횟수를 반환한다. 패턴이 컴파일돼 있으면 ``flags``는 무시한다."""
        text = self.read(path)
        if isinstance(pattern, re.Pattern):
            new, n = pattern.subn(repl, text, count=count)
        else:
            new, n = re.subn(pattern, repl, text, count=count, flags=flags)
        if n and new != text:
            self.write(path, new)
        return n

    def create(self, path: str, text: str = "") -> bool:
        """새 파일을 UTF-8, LF 줄끝으로 만든다. 파일이 이미 있으면 FileExistsError를 던진다."""
        rel, full = self._path(path, write=True)
        if full.exists():
            raise FileExistsError(f"{rel!r} already exists (use p.write to change it)")
        self.write(rel, text)
        return True

    def delete(self, path: str) -> bool:
        """파일이나 폴더를 안의 내용까지 지운다. 원래 없었으면 False를 반환한다."""
        rel, full = self._path(path, write=True)
        self._refuse_mvn_inside(path, full)
        if full.is_dir() and not full.is_symlink():
            gone = sorted(self._walk(full, rel))
            shutil.rmtree(full)
            for f in gone:
                self._mark(f)
        elif full.exists() or full.is_symlink():
            full.unlink()
            self._mark(rel)
        else:
            return False
        self._listing = None
        return True

    def move(self, src: str, dst: str) -> bool:
        """파일이나 폴더를 옮기거나 이름을 바꾼다.
        ``dst``가 이미 있으면 FileExistsError를 던진다. 부모 폴더는 필요하면 만든다."""
        s_rel, s_full = self._path(src, write=True)
        d_rel, d_full = self._path(dst, write=True)
        if not s_full.exists():
            raise FileNotFoundError(f"no such file or folder: {s_rel!r}")
        self._refuse_mvn_inside(src, s_full)
        if d_full.exists():
            raise FileExistsError(f"{d_rel!r} already exists")
        if s_full.is_dir():
            if d_rel == s_rel or d_rel.startswith(s_rel + "/"):
                raise ValueError(f"cannot move {s_rel!r} into itself")
            pairs = [(f, d_rel + f[len(s_rel):]) for f in sorted(self._walk(s_full, s_rel))]
        else:
            pairs = [(s_rel, d_rel)]
        d_full.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s_full), str(d_full))
        for a, b in pairs:
            self._mark(a)
            self._mark(b)
            if a in self._encodings:
                self._encodings[b] = self._encodings.pop(a)
        self._listing = None
        return True

    def pom(self, path: str = "pom.xml") -> PomHelper:
        """pom.xml 하나를 편집하는 객체를 반환한다.
        서식과 주석은 유지한다. ``save()``를 호출하기 전에는 파일에 쓰지 않는다."""
        rel, full = self._file(path)
        return PomHelper(self, rel, full)

    def log(self, msg: Any) -> None:
        """메시지를 줄 단위로 로그에 남긴다.
        줄 길이는 MAX_LOG_LINE_CHARS, 줄 수는 ``script.log_lines``까지다. 로그는 KB의 시도 기록에 남는다."""
        for line in str(msg).splitlines() or [""]:
            if len(line) > MAX_LOG_LINE_CHARS:
                line = line[:MAX_LOG_LINE_CHARS] + " …"
            if len(self._log) < self._log_cap:
                self._log.append(line)
                self._event(log=line)
            else:
                self._dropped += 1

    def _print(self, *args: Any, sep: Optional[str] = " ", end: Optional[str] = "\n", file: Any = None,
               flush: bool = False) -> None:
        """스크립트 안의 ``print``를 대신한다. ``file`` 인자와 상관없이 출력을 로그로 보낸다."""
        self.log((" " if sep is None else str(sep)).join(str(a) for a in args))


class PomHelper:
    """``p.pom(path)``가 반환하는 pom 편집 클래스. PomEditor를 감싸고, 저장할 때 경로를 검사한다.
    변경 메서드는 pom이 바뀌면 True를 반환한다. ``save()``가 실제로 파일에 쓴 뒤에야 바뀐 파일로 센다."""

    def __init__(self, helper: FixHelper, rel: str, full: Path):
        from sbmig.restructure.pom_editor import PomEditor  # pom을 편집할 때만 lxml을 불러온다
        self._helper = helper
        self._rel = rel
        self._full = full
        self._ed = PomEditor(full)

    @staticmethod
    def _gav(g: str, a: str, version: Optional[str] = None, scope: Optional[str] = None,
             type: Optional[str] = None, classifier: Optional[str] = None) -> Any:
        from sbmig.core.models import GAV
        return GAV(group_id=str(g), artifact_id=str(a), version=version, scope=scope, type=type,
                   classifier=classifier)

    def add_dependency(self, g: str, a: str, version: Optional[str] = None, scope: Optional[str] = None,
                       type: Optional[str] = None, classifier: Optional[str] = None) -> bool:
        """``<dependencies>``에 g:a 의존성을 추가한다. 이미 있으면 주어진 필드를 채운다."""
        return self._ed.add_dependency(self._gav(g, a, version, scope, type, classifier), if_absent=False)

    def add_managed_dependency(self, g: str, a: str, version: Optional[str] = None, scope: Optional[str] = None,
                               type: Optional[str] = None, classifier: Optional[str] = None) -> bool:
        """``<dependencyManagement>``에 g:a 의존성을 추가한다. BOM이면 type="pom", scope="import"로 넣는다."""
        return self._ed.add_managed_dependency(self._gav(g, a, version, scope, type, classifier), if_absent=False)

    def remove_dependency(self, g: str, a: str) -> bool:
        """``<dependencies>``에서 g:a 의존성을 지운다. 바뀌면 True를 반환한다."""
        return self._ed.remove_dependency(g, a)

    def remove_managed_dependency(self, g: str, a: str) -> bool:
        """``<dependencyManagement>``에서 g:a 의존성을 지운다. 바뀌면 True를 반환한다."""
        return self._ed.remove_managed_dependency(g, a)

    def set_dependency_version(self, g: str, a: str, version: Optional[str]) -> bool:
        """g:a의 직접 선언과 관리 선언의 버전을 바꾼다.
        버전이 이 pom의 ``${property}``이면 그 속성 값을 바꾼다.
        None이면 ``<version>``을 지운다. 그러면 부모가 버전을 관리한다."""
        return self._ed.set_dependency_version(g, a, version)

    def add_exclusion(self, g: str, a: str, ex_g: str, ex_a: str) -> bool:
        """g:a의 모든 선언에 ``<exclusion>`` ex_g:ex_a를 추가한다.
        직접 선언과 관리 선언 모두에 넣는다. g:a가 없거나 이미 제외돼 있으면 False를 반환한다."""
        from lxml import etree
        ed = self._ed
        before = ed.to_string()
        for managed in (False, True):
            for dep in ed.dependency_elements(managed):
                if ed.text_of(dep, "groupId") != g or ed.text_of(dep, "artifactId") != a:
                    continue
                excl = ed.child(dep, "exclusions")
                if any(ed.text_of(x, "groupId") == ex_g and ed.text_of(x, "artifactId") == ex_a
                       for x in ed.children(excl, "exclusion")):
                    continue
                if excl is None:
                    excl = ed.copy_into(dep, etree.Element("exclusions"), ordered=True)
                item = etree.Element("exclusion")
                etree.SubElement(item, "groupId").text = ex_g
                etree.SubElement(item, "artifactId").text = ex_a
                ed.copy_into(excl, item)
        return ed.to_string() != before

    def set_property(self, key: str, value: str) -> bool:
        """``<properties>``에 값을 넣는다. 바뀌면 True를 반환한다."""
        return self._ed.set_property(key, str(value))

    def remove_property(self, key: str) -> bool:
        """``<properties>``에서 키를 지운다. 바뀌면 True를 반환한다."""
        return self._ed.remove_property(key)

    def set_plugin_version(self, g: str, a: str, version: str) -> bool:
        """플러그인 g:a의 build와 pluginManagement 선언에서 버전을 바꾼다. pom이 바뀌면 True를 반환한다.
        버전이 이 pom의 ``${property}``이면 그 속성 값을 바꾼다. 플러그인을 새로 추가하지는 않는다.
        g가 빈 문자열이면 org.apache.maven.plugins로 본다."""
        return self._ed.set_plugin_version(g, a, version)

    def has_dependency(self, g: str, a: str) -> bool:
        """g:a 의존성이 이 pom에 선언돼 있는지 반환한다."""
        return self._ed.has_dependency(g, a)

    def dependencies(self, managed: bool = False) -> list[dict[str, Any]]:
        """선언된 의존성 목록을 dict로 반환한다. ``managed``가 True면 dependencyManagement 목록이다.

        Keys: group_id, artifact_id, version, scope, type, classifier, optional."""
        gavs = self._ed.managed_dependencies() if managed else self._ed.dependencies()
        return [g.model_dump() for g in gavs]

    def get_property(self, key: str) -> Optional[str]:
        """``<properties>``의 값을 반환한다. 없으면 None을 반환한다."""
        return self._ed.get_property(key)

    def text(self) -> str:
        """저장될 pom 텍스트를 LF 줄끝으로 반환한다."""
        return self._ed.to_string().replace("\r\n", "\n")

    def save(self) -> bool:
        """pom을 파일에 쓴다. 원래 인코딩, BOM, 줄끝은 유지한다. 바뀐 내용이 없으면 False를 반환한다.
        쓰기 직전에 빌드 출력, ``.git``, 심볼릭 링크 규칙으로 경로를 다시 검사한다."""
        self._helper._path(self._rel, write=True)
        if not self._ed.changed:
            return False
        self._ed.save()
        self._helper._mark(self._rel)
        return True


# LLM 프롬프트에 넣는 (API, 설명) 표. docs/INTERFACES.md "Script contract (S)"와 내용을 맞춰야 한다
_API_ROWS: tuple[tuple[str, str], ...] = (
    ("`p.errors`",
     ("this case's build errors: list of dicts with `file`, `line`, `column`, `message`, `symbol`, `location`, "
      "`kind`, `module`, `signature`, `signature_generic`, `artifact`")),
    ('`p.files(glob="**/*")`',
     ("sorted relative paths of the files matching `glob` (`**/` = any folder depth incl. the root, `*` stays "
      "inside one folder); `.git/`, `target/`, `node_modules/` are never listed")),
    ("`p.read(path)` / `p.exists(path)`",
     "file text (encoding detected, line ends `\\n`) / does the file or folder exist"),
    ("`p.write(path, text)`",
     "replace a file's text; keeps its encoding, CRLF / LF and BOM (a new file: UTF-8, `\\n`); True when it changed"),
    ("`p.replace(path, old, new, count=-1)` / `p.sub(path, pattern, repl, count=0, flags=0)`",
     "plain / `re` replacement in one file; returns the number of replacements"),
    ("`p.create(path, text)` / `p.delete(path)` / `p.move(src, dst)`",
     ("new file (an existing one is refused) / delete a file or folder / move a file or folder (`dst` must not "
      "exist)")),
    ('`p.pom(path="pom.xml")`',
     ("pom editor keeping formatting and comments: `add_dependency(g, a, version=None, scope=None, type=None, "
      "classifier=None)`, `remove_dependency(g, a)`, `set_dependency_version(g, a, version)` (None = drop "
      "`<version>`), `add_exclusion(g, a, ex_g, ex_a)`, `add_managed_dependency(g, a, version=None, scope=None, "
      "type=None, classifier=None)`, `remove_managed_dependency(g, a)`, `set_property(k, v)`, "
      "`remove_property(k)`, `set_plugin_version(g, a, v)`, `has_dependency(g, a)`, `dependencies(managed=False)`, "
      "`get_property(k)`, `text()`, `save()`; mutators return True when the pom changed, nothing is written before "
      "`save()`")),
    ("`p.log(msg)`", "a log line kept with the attempt; `print(...)` logs too"),
)


def helper_api_doc(extra_imports: Iterable[str] = (), timeout_s: Optional[int] = None) -> str:
    """수정 스크립트 프롬프트에 넣을 도우미 API 설명과 규칙을 markdown으로 만든다.
    ``script.extra_allowed_imports``와 ``script.timeout_seconds``를 주면 그 값을 채워 넣는다."""
    allowed = ", ".join(f"`{m}`" for m in (*ALLOWED_IMPORTS, *[e for e in extra_imports if e]))
    names = ", ".join(f"`{n}`" for n in REFUSED_NAMES)
    modules = ", ".join(f"`{m}`" for m in REFUSED_MODULES)
    limit = f"a limit of {timeout_s} s" if timeout_s else "a time limit"
    rows = "\n".join(f"| {api} | {what} |" for api, what in _API_ROWS)
    return (
        "The script defines `def fix(p)` and changes files only through `p` (paths relative to the project folder, "
        "`/` separators):\n\n"
        f"| API | what it does |\n|---|---|\n{rows}\n\n"
        f"Rules: imports only {allowed}. Not available: the builtins {names} (`re.compile` is fine), the modules "
        f"{modules}, attributes starting with `_`. Absolute paths, drive letters, `..` leaving the project, `.git/`, "
        "writes under `target/` and writes under any `.mvn/` folder raise `PathRefused` and fail the run; the builds "
        "of this run do not read `.mvn/` or any Maven settings file of the project (repository access comes from the "
        "server's settings), so an artifact the repositories do not serve cannot be fixed there. The script runs in "
        "a separate process "
        f"with {limit}; an exception fails the run and its changes are rolled back.")


HELPER_API_DOC = helper_api_doc()
