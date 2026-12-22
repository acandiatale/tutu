"""프레임워크 jar를 저장소에서 받아 실행 폴더에 파일로 두는 모듈.
옮겨 쓰기의 리더가 읽을 jar가 로컬 저장소에 없을 때 쓴다.

docs/INTERFACES.md "v2.1z-dy" part 2. ``JarFetcher`` is the ``ConvertOptions.jar_file`` callable of a run whose
``convert.carry_own`` and ``convert.port`` are both on (``Orchestrator._carry_options``). Called with
``(groupId, artifactId, version, classifier)`` (``""`` = the plain jar), it

1. re-validates the four values: ``owncarry._repo_coords``, a version, at most ``VALUE_MAX`` characters each, ASCII
   ``[A-Za-z0-9_][A-Za-z0-9_.+-]*`` per value (per dot-separated segment of the group id), no value ending with a
   dot, no ``..``, a classifier also matching ``owncarry._CLASSIFIER``, and a group whose FIRST dot-separated
   segment is no reserved Windows device name (``CON``, ``PRN``, ``AUX``, ``NUL``, ``COM1``-``COM9``,
   ``LPT1``-``LPT9``, any case; the group is one folder ``<g>``, the file name starts with ``<a>-``). A refused value
   builds no path and never reaches the lookup;
2. when the local Maven repository path is known and ``<local repo>/<g as folders>/<a>/<v>/<file name>`` exists in
   any form (``os.lstat``: a file, a link, a folder, a special file), returns None and asks nothing: ``framework_types``
   already took or refused that file by its own rule, and the lookup's local fallback would follow a link;
3. targets ``<run dir>/convert/fwjars/<groupId>/<a>-<v>[-<classifier>].jar`` (the group id is ONE folder, dots
   kept). Neither ``fwjars/`` nor the group folder may be a link (``os.lstat``, checked again right before the open);
4. reuses a regular file at the target only when the folder's listing holds exactly that name; a name that differs
   only by case is ``name taken`` and nothing is fetched (case-insensitive file systems);
5. else asks ``lookup.jar_bytes(g, a, v, classifier or None)`` of the run's lazily made ``RepositoryLookup`` and
   takes the answer only when it is non-empty ``bytes`` not over ``owncarry.JAR_MAX_BYTES`` that
   ``zipfile.is_zipfile`` accepts (a repository manager may answer an HTML page with status 200);
6. writes it under a temporary name beside the target and renames it into place (``os.replace``); a failure leaves
   no file under the final name; after the rename the target's real path is checked once more and the file is
   unlinked when it lies outside ``fwjars/``;
7. per run (per instance): at most ``FW_FETCH_MAX_ASKS`` lookup calls (a reused file or a remembered miss is not a
   call), ``FW_FETCH_MAX_SECONDS`` summed inside lookup calls (monotonic clock, injectable), ``FW_FETCH_MAX_FILES``
   files and ``FW_FETCH_MAX_TOTAL_BYTES`` bytes written. A single slow request is bounded only by the lookup's
   per-read timeout and size cap;
8. never raises.

Log, INFO, this module's logger, once per ``(g, a, v, classifier)``:
``framework conversion: <file name> fetched from the repository for the port (<n> bytes)`` and
``framework conversion: <file name> not fetched for the port (<why>)``, ``<why>`` one of ``no repository lookup``,
``the local repository holds that name as <a link | a folder | a file | a special file>, not used``,
``name taken``, ``not in the repositories`` (with the lookup's ``_last_error`` in parentheses, user info cut, when it
has one; ``lookup failed: <ExceptionType>`` when the lookup raised), ``not a jar``, ``too large``,
``too many requests``, ``out of time``, ``too many files``, ``too large in total``, ``write failed: <ExceptionType>``
or ``write failed: outside the folder``. Every key a cap stops gets its own line. A refused value logs
``framework conversion: <g>:<a> not fetched for the port (coordinates refused)`` when the group and artifact ids pass
the character rule and the length cap, else the same line with ``a framework jar`` in place of ``<g>:<a>``. No URL
with user info, no credential. Plain POSIX and Windows calls only: ``os.replace``, ``os.fsync`` on the file, no
directory descriptor.
"""
from __future__ import annotations

import io
import logging
import os
import re
import stat
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from sbmig.core.urls import without_userinfo
from sbmig.fwconvert.owncarry import _CLASSIFIER, JAR_MAX_BYTES, _repo_coords

log = logging.getLogger(__name__)

FETCH_DIR = "fwjars"                                # 실행 폴더의 convert/ 아래에서 받은 jar를 두는 폴더
FW_FETCH_MAX_FILES = 60                             # 한 실행에서 쓰는 jar 파일 수의 상한
FW_FETCH_MAX_TOTAL_BYTES = 256 * 1024 * 1024        # 한 실행에서 쓰는 jar 바이트 합의 상한
FW_FETCH_MAX_ASKS = 120                             # 한 실행에서 저장소 조회기를 부르는 횟수의 상한
FW_FETCH_MAX_SECONDS = 180.0                        # 한 실행에서 저장소 조회기 안에서 쓴 시간 합의 상한(초)
VALUE_MAX = 200                                     # 좌표 값 하나의 길이 상한
_VALUE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", re.ASCII)
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_+-]*", re.ASCII)
_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                       *(f"LPT{i}" for i in range(1, 10))})
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _group_ok(g: Any) -> bool:
    """groupId가 글자 규칙과 길이 상한에 맞으면 True를 반환한다. 점으로 나눈 조각마다 본다."""
    return isinstance(g, str) and 0 < len(g) <= VALUE_MAX and all(_SEGMENT.fullmatch(seg) for seg in g.split("."))


def _part_ok(x: Any) -> bool:
    """artifactId, 버전, classifier 중 하나의 값을 파일 이름에 써도 안전하면 True를 반환한다.
    좌표는 올린 프로젝트에서 읽은 값이라 믿을 수 없다. 허용한 문자만 쓰고 너무 길지 않아야 한다."""
    return (isinstance(x, str) and 0 < len(x) <= VALUE_MAX and bool(_VALUE.fullmatch(x)) and not x.endswith(".")
            and ".." not in x)


def _valid(g: Any, a: Any, v: Any, classifier: Any) -> bool:
    """네 값이 파일 이름과 폴더 이름으로 써도 되는 값이면 True를 반환한다.
    ASCII 글자, 숫자, 밑줄, 하이픈, 점, 더하기만 받는다. 그룹 폴더 이름이 Windows 장치 이름이면 받지 않는다.

    Only the group folder's FIRST dot-separated segment can make a device name (``con.example``); the file name
    always starts with ``<a>-``, so the artifact id, version and classifier get no device-name check."""
    if not all(isinstance(x, str) for x in (g, a, v, classifier)):
        return False
    if not v or any(len(x) > VALUE_MAX for x in (g, a, v, classifier)):
        return False
    if not _repo_coords(g, a, v) or (classifier and not _CLASSIFIER.fullmatch(classifier)):
        return False
    if not _group_ok(g) or not all(_part_ok(x) for x in (a, v) + ((classifier,) if classifier else ())):
        return False
    return g.split(".")[0].upper() not in _RESERVED


def _error_text(lookup: Any) -> str:
    """저장소에서 jar를 받지 못했을 때, 로그에 덧붙일 저장소 조회의 마지막 오류를 반환한다.
    URL의 사용자 정보와 제어 문자는 빼고 120자까지만 쓴다. 남은 오류가 없으면 빈 문자열이고, 덧붙이지 않는다."""
    try:
        text = getattr(lookup, "_last_error", "")
        if not isinstance(text, str) or not text.strip():
            return ""
        return _CONTROL.sub(" ", without_userinfo(text)).strip()[:120]
    except Exception:  # noqa: BLE001
        return ""


class _Refused(Exception):
    """받지 않기로 한 이유를 담아 ``_fetch``에서 빠져나오는 예외."""


class JarFetcher:
    """저장소에서 받은 프레임워크 jar를 실행 폴더에 파일로 두고 그 경로를 돌려주는 함수 객체.
    실행마다 하나를 만들고 조회 횟수, 조회 시간, 파일 수, 바이트 합의 상한을 그 안에서 센다. 예외를 던지지 않는다."""

    def __init__(self, convert_dir: Path, lookup_of: Callable[[], Any], local_repo: Optional[Path | str] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.root = Path(convert_dir) / FETCH_DIR
        self._lookup_of = lookup_of
        self.local_repo = Path(local_repo) if local_repo else None
        self._clock = clock
        self.files = 0                                   # 이 실행에서 쓴 파일 수
        self.total = 0                                   # 이 실행에서 쓴 바이트 합
        self.asks = 0                                    # 이 실행에서 조회기를 부른 횟수
        self.spent = 0.0                                 # 이 실행에서 조회기 안에서 쓴 시간(초)
        self._said: set[tuple[str, str, str, str]] = set()
        self._missed: set[tuple[str, str, str, str]] = set()   # 받지 못한 좌표. 같은 실행에서 다시 묻지 않는다

    def __call__(self, g: str, a: str, v: str, classifier: str = "") -> Optional[Path]:
        """좌표의 jar를 저장소에서 받아 파일 경로를 반환한다. 이 실행에서 이미 받았으면 그 파일을 다시 쓴다.
        받지 못하면 예외 대신 None을 반환한다. 옮겨 쓰기는 그 jar의 내용을 모르는 채로 계속한다."""
        try:
            return self._fetch(g, a, v, classifier)
        except Exception as e:  # noqa: BLE001 - 받지 못한 것으로 본다
            log.info("framework conversion: a framework jar not fetched for the port (%s)", type(e).__name__)
            return None

    def _say(self, key: tuple[str, str, str, str], line: str, *args: Any) -> None:
        """받은 결과를 좌표마다 한 번만 로그에 남긴다."""
        if key not in self._said:
            self._said.add(key)
            log.info(line, *args)

    def _not(self, key: tuple[str, str, str, str], name: str, why: str) -> None:
        """받지 못한 좌표로 기억하고 이유를 로그에 남긴다. 기억한 좌표는 이 실행에서 저장소에 다시 요청하지 않는다."""
        self._missed.add(key)
        self._say(key, "framework conversion: %s not fetched for the port (%s)", name, why)

    def _cap(self, key: tuple[str, str, str, str], name: str, why: str) -> None:
        # 상한에 걸린 좌표도 좌표마다 한 줄씩 남긴다
        self._not(key, name, why)

    def _folders_ok(self, group: Path) -> bool:
        """``fwjars/``와 그룹 폴더가 링크가 아니고, 있으면 폴더인지 본다. 없는 폴더는 괜찮다."""
        for d in (self.root, group):
            try:
                st = os.lstat(d)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(st.st_mode):
                return False
        return True

    def _inside(self, target: Path) -> bool:
        """링크를 모두 풀어 본 실제 경로가 받은 jar를 두는 폴더 안이면 True를 반환한다. 폴더 밖에는 쓰지 않는다."""
        root = os.path.realpath(self.root)
        return os.path.realpath(target).startswith(root + os.sep)

    def _local_form(self, g: str, a: str, v: str, name: str) -> str:
        """로컬 저장소에 그 이름이 있으면 그 형태를 반환한다. 없거나 로컬 저장소를 모르면 빈 문자열이다.
        형태는 ``a link``, ``a folder``, ``a file``, ``a special file`` 가운데 하나다."""
        if self.local_repo is None:
            return ""
        try:
            mode = os.lstat(self.local_repo.joinpath(*g.split("."), a, v, name)).st_mode
        except FileNotFoundError:
            return ""
        except (OSError, ValueError):
            return "a special file"
        if stat.S_ISLNK(mode):
            return "a link"
        if stat.S_ISDIR(mode):
            return "a folder"
        return "a file" if stat.S_ISREG(mode) else "a special file"

    def _fetch(self, g: str, a: str, v: str, classifier: str) -> Optional[Path]:
        """jar 하나를 받아 실행 폴더에 쓰고 경로를 반환한다. ``__call__``의 본문이다.
        이미 받은 파일이 있으면 그것을 쓴다. 로컬 저장소에 같은 이름이 있으면 받지 않는다. 앞에서 이미 거른 파일이다.
        받지 않았거나 받지 못했거나 저장하지 못하면 None이고, 이유는 좌표마다 로그에 남긴다.
        안전하지 않은 좌표, 상한(요청 수, 시간, 크기) 초과, jar가 아닌 내용도 여기에 든다."""
        if not _valid(g, a, v, classifier):
            if _group_ok(g) and _part_ok(a):
                # 두 값이 글자 규칙에 맞으면 로그에 써도 된다
                log.info("framework conversion: %s:%s not fetched for the port (coordinates refused)", g, a)
            else:
                log.info("framework conversion: a framework jar not fetched for the port (coordinates refused)")
            return None
        key = (g, a, v, classifier)
        name = f"{a}-{v}" + (f"-{classifier}" if classifier else "") + ".jar"
        form = self._local_form(g, a, v, name)
        if form:
            self._not(key, name, f"the local repository holds that name as {form}, not used")
            return None
        group = self.root / g
        target = group / name
        if not self._folders_ok(group) or not self._inside(target):
            self._not(key, name, "write failed: outside the folder")
            return None
        try:
            listing = os.listdir(group)
        except FileNotFoundError:
            listing = []
        if name in listing:
            if stat.S_ISREG(os.lstat(target).st_mode):
                return target
            self._not(key, name, "name taken")
            return None
        if any(n.lower() == name.lower() for n in listing):
            self._not(key, name, "name taken")
            return None
        if key in self._missed:
            return None
        if self.files >= FW_FETCH_MAX_FILES:
            self._cap(key, name, "too many files")
            return None
        if self.asks >= FW_FETCH_MAX_ASKS:
            self._cap(key, name, "too many requests")
            return None
        if self.spent >= FW_FETCH_MAX_SECONDS:
            self._cap(key, name, "out of time")
            return None
        lookup = self._lookup_of()
        fn = getattr(lookup, "jar_bytes", None) if lookup else None
        if not callable(fn):
            self._not(key, name, "no repository lookup")
            return None
        self.asks += 1
        start = self._clock()
        try:
            data = fn(g, a, v, classifier or None)
        except Exception as e:  # noqa: BLE001 - 조회 실패는 저장소에 없는 것으로 본다
            self._not(key, name, f"not in the repositories (lookup failed: {type(e).__name__})")
            return None
        finally:
            self.spent += max(0.0, self._clock() - start)
        if not isinstance(data, bytes) or not data:
            err = _error_text(lookup)
            self._not(key, name, "not in the repositories" + (f" ({err})" if err else ""))
            return None
        if len(data) > JAR_MAX_BYTES:
            self._not(key, name, "too large")
            return None
        if not zipfile.is_zipfile(io.BytesIO(data)):
            self._not(key, name, "not a jar")
            return None
        if self.total + len(data) > FW_FETCH_MAX_TOTAL_BYTES:
            self._cap(key, name, "too large in total")
            return None
        try:
            self._write(group, target, data)
        except _Refused as e:
            self._not(key, name, str(e))
            return None
        except Exception as e:  # noqa: BLE001 - 쓰지 못하면 받지 않은 것으로 본다
            self._not(key, name, f"write failed: {type(e).__name__}")
            return None
        self.files += 1
        self.total += len(data)
        self._say(key, "framework conversion: %s fetched from the repository for the port (%d bytes)", name, len(data))
        return target

    def _write(self, group: Path, target: Path, data: bytes) -> None:
        """임시 이름으로 쓰고 제 이름으로 바꾼다. 폴더가 링크이거나 결과가 폴더 밖이면 ``_Refused``를 던진다."""
        outside = "write failed: outside the folder"
        self.root.parent.mkdir(parents=True, exist_ok=True)
        for d in (self.root, group):
            try:
                os.mkdir(d)
            except FileExistsError:
                pass
        if not self._folders_ok(group) or not self._inside(target):
            raise _Refused(outside)
        tmp: Optional[Path] = group / f".{uuid.uuid4().hex}.part"
        try:
            if not self._folders_ok(group):
                raise _Refused(outside)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                         | getattr(os, "O_BINARY", 0), 0o644)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            tmp = None
            if not self._inside(target) or not self._folders_ok(group):
                # 바꾸는 사이에 폴더가 링크로 바뀌었다. 밖에 쓴 파일은 지운다
                try:
                    os.unlink(target)
                except OSError:
                    pass
                raise _Refused(outside)
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
