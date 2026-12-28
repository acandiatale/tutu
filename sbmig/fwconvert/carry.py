"""사내 규정 전환에서 원본의 클래스, 라이브러리, 빈 설정을 옮길 때 쓰는 공통 자료형을 모은 모듈.
옮긴 것과 옮기지 않은 것을 같은 모양의 행으로 남긴다.

Contract: docs/INTERFACES.md "v2.1z-do". Shared by the class / library carry and the context carry so that both
write the same rows. Rules:
- A row never holds a VALUE (a property value, a parameter value, a bean property): names only.
- `kind` and `why` are closed lists (`KINDS`, `WHY`); a reader that meets an unknown code prints the code itself.
- `FrameworkTypes.owns` decides by PACKAGE, from the jars that were read and from configured prefixes. Only when
  neither exists it falls back to the framework's NAME (a package segment equal to the lower-case name, or a simple
  name that starts with the name). A caller asks it only about types that are NOT the project's own classes: a
  project package may contain the framework's name.
- The two hand-over lines and the two flags are defined here so that the writer and the Korean patterns share them.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .model import GeneratedFile

# ---- 행의 종류와 이유 ------------------------------------------------------------------

KIND_CLASS = "class"            # 원본의 Java 클래스
KIND_BEAN = "bean"              # 빈 설정 파일의 빈 정의
KIND_ELEMENT = "element"        # 빈 정의가 아닌 설정 요소
KIND_CONTEXT = "context"        # 빈 설정 파일 또는 그 위치
KIND_LIBRARY = "library"        # 원본 pom의 의존성
KIND_PROPERTY = "property"      # properties 파일 또는 그 안의 키
KIND_RESOURCE = "resource"      # classpath 폴더의 그 밖의 파일 또는 그 폴더
KIND_BUILD_COPY = "build-copy"  # 원본의 빌드가 classpath 폴더 밖에서 클래스 폴더로 복사하는 파일
KINDS = (KIND_CLASS, KIND_BEAN, KIND_ELEMENT, KIND_CONTEXT, KIND_LIBRARY, KIND_PROPERTY, KIND_RESOURCE,
         KIND_BUILD_COPY)

# 종류마다 쓸 수 있는 이유 코드
WHY = {
    # not-scanned은 옮겼지만 빈으로 등록되지 않는 클래스다. 나머지는 옮기지 않은 클래스다
    # converted는 전환이 직접 바꾼 activity 클래스다. 행으로 남기지 않고 OwnCarry.left에만 둔다
    # port-failed는 옮겨 쓴 뒤에 옮길 수 있게 됐지만 빌드를 통과하지 못한 클래스다
    # registered-twice는 옮겼지만 생성한 애플리케이션의 스캔과 빈 설정 파일이 함께 등록하는 클래스다
    KIND_CLASS: ("uses-framework", "refers-to-left", "duplicate", "collision", "unreadable", "not-scanned",
                 "converted", "port-failed", "registered-twice"),
    # other-datasource는 application.yml의 데이터소스와 함께 둘 수 없어서 뺀 다른 데이터소스다
    # not-restored는 클래스를 옮겨 썼지만 설정 파일을 고칠 수 없어서 되살리지 못한 빈이다
    KIND_BEAN: ("replaced", "other-datasource", "web-layer", "framework-class", "class-left", "refers-to-left",
                "not-restored"),
    KIND_ELEMENT: ("not-carried",),
    KIND_CONTEXT: ("web-layer", "not-declared", "unresolved", "unreadable", "collision"),
    # collision은 프로젝트 안 jar를 결과의 lib 폴더로 옮길 때 이름이 겹친 경우다
    KIND_LIBRARY: ("framework", "container", "test", "system", "unreadable", "collision"),
    KIND_PROPERTY: ("file-missing", "collision"),
    # excluded는 결과가 원본에서 받지 않기로 정한 이름이다. backup은 읽지 않은 백업 폴더의 classpath 폴더다
    # mapper는 어느 변환기도 읽지 않은 SQL mapper 파일이나 그 설정 파일이다
    # datasource-copy는 DB 접속 설정을 가져온 파일과 바이트가 같은 파일이다. skipped-folder는 이름 때문에 읽지 않은 폴더다
    KIND_RESOURCE: ("excluded", "collision", "too-large", "limit", "unreadable", "backup", "mapper",
                    "datasource-copy", "skipped-folder"),
    # 클래스패스 폴더 밖에 있어서 옮기지 않은 파일이다. 어느 pom이 복사하는지 ref에 둔다
    KIND_BUILD_COPY: ("not-on-classpath",),
}
# 옮겼지만 빈으로 등록되지 않는 클래스의 묶음 키. 결과에 있는 클래스라서 "옮기지 않은 것"으로 세지 않는다
NOT_SCANNED = f"{KIND_CLASS}:not-scanned"
# 옮겼지만 빈으로 두 번 등록되는 클래스의 묶음 키. 결과에 있는 클래스다
REGISTERED_TWICE = f"{KIND_CLASS}:registered-twice"
# 결과에 있는 클래스에 대한 알림이라서 "옮기지 않은 것"으로 세지 않는 묶음 키
IN_RESULT = (NOT_SCANNED, REGISTERED_TWICE)

ROWS_CAP = 200                  # 보고서에 넣는 행 수의 한도. 전체는 실행 폴더의 파일에 둔다

FLAG_CARRIED = "own-code-carried"   # 원본의 클래스나 설정을 하나라도 옮겼다
FLAG_LEFT = "own-code-left"         # 옮기지 않은 것이 하나라도 있다

# 옮긴 것의 개수 키. ConversionInfo.carried의 키와 같다
CARRIED_KEYS = ("classes", "libraries", "context_files", "beans", "properties", "resources")


def carried_line(carried: dict[str, int], module: str) -> str:
    """옮긴 것을 알리는 인계 문장을 만든다. 개수만 넣고 목록은 넣지 않는다."""
    n = {k: int(carried.get(k, 0) or 0) for k in CARRIED_KEYS}
    return (f"own code carried over: {n['classes']} classes, {n['libraries']} libraries, "
            f"{n['context_files']} bean definition files with {n['beans']} beans, "
            f"{n['properties']} properties files (module {module})")


def left_count(total: int, counts: dict[str, int]) -> int:
    """결과에 없는 것의 개수를 반환한다. 결과에 있는 클래스에 대한 알림(등록되지 않음, 두 번 등록됨)은 뺀다.
    ``total``은 행 전체의 개수고 ``counts``는 "종류:이유"별 개수다."""
    counts = counts or {}
    return max(int(total or 0) - sum(int(counts.get(k, 0) or 0) for k in IN_RESULT), 0)


def left_line(total: int, counts: dict[str, int]) -> str:
    """옮기지 않은 것을 알리는 인계 문장을 만든다. 종류별 개수만 넣는다.
    ``total``은 행 전체의 개수고 ``counts``는 "종류:이유"별 개수다. 결과에 있는 클래스에 대한 알림은 세지 않는다.

    Callers write the line (and `FLAG_LEFT`) only when `left_count` is above 0."""
    by_kind = dict.fromkeys(KINDS, 0)
    for key, value in (counts or {}).items():
        if str(key) in IN_RESULT:
            continue
        kind = str(key).split(":", 1)[0]
        if kind in by_kind:
            by_kind[kind] += int(value or 0)
    parts = ", ".join(f"{by_kind[k]} {k}" for k in KINDS if by_kind[k])
    return (f"own code not carried over: {left_count(total, counts)} items ({parts}); "
            f"the conversion section lists them")


@dataclass(frozen=True)
class LeftRow:
    """옮기지 않은 것 하나. 값은 담지 않고 이름만 담는다."""
    kind: str                   # KINDS 가운데 하나
    name: str                   # 클래스 전체 이름, 빈 id, 요소 이름, 위치, g:a, 키
    why: str                    # WHY[kind] 가운데 하나
    cls: str = ""               # 빈의 클래스. 빈이 아니면 빈 문자열
    file: str = ""              # 원본 파일. 원본 루트 기준
    ref: str = ""               # 이유가 가리키는 것(프레임워크 타입, 옮기지 않은 클래스나 빈, 대신하는 것)

    def as_dict(self) -> dict[str, str]:
        """보고서에 넣을 문자열 사전으로 바꾼다."""
        return {"kind": self.kind, "name": self.name, "why": self.why, "cls": self.cls,
                "file": self.file, "ref": self.ref}


def count_key(row: LeftRow) -> str:
    """행을 세는 키를 반환한다. 종류와 이유를 콜론으로 잇는다."""
    return f"{row.kind}:{row.why}"


def cap_rows(rows: list[LeftRow], cap: int = ROWS_CAP, keep: Iterable[str] = ()) -> list[LeftRow]:
    """행 목록을 한도까지 줄인다. "종류:이유" 묶음마다 돌아가며 뽑아서 어느 묶음도 통째로 빠지지 않는다.
    ``keep``에 이름이 있는 클래스 행은 한도와 상관없이 남긴다. 남긴 행은 받은 순서 그대로 반환한다.

    Other report sentences rely on the kept rows (the guide's web.xml paragraph tells the reader that a class missing
    from the list was carried), so they are never cut; the rest is drawn in turns over `count_key` groups."""
    names = set(keep)
    kept = [r for r in rows if r.kind == KIND_CLASS and r.name in names]
    picked: set[int] = {id(r) for r in kept}
    room = max(cap - len(kept), 0)
    if len(rows) <= cap and not kept:
        return list(rows)
    groups: dict[str, list[LeftRow]] = {}
    for row in rows:
        if id(row) not in picked:
            groups.setdefault(count_key(row), []).append(row)
    cursors = dict.fromkeys(groups, 0)
    taken = 0
    while taken < room:
        moved = False
        for key, group in groups.items():
            at = cursors[key]
            if at < len(group) and taken < room:
                picked.add(id(group[at]))
                cursors[key] = at + 1
                taken += 1
                moved = True
        if not moved:
            break
    return [row for row in rows if id(row) in picked]


# ---- 프레임워크 타입 --------------------------------------------------------------------


@dataclass
class FrameworkTypes:
    """프레임워크가 제공하는 타입인지 판단한다. 원본 프로젝트가 직접 만든 클래스는 묻기 전에 걸러야 한다.
    읽은 jar나 설정한 패키지가 있으면 패키지로 판단한다. 둘 다 없으면 프레임워크 이름으로 판단한다.
    이름도 없으면 ``known``이 False이고 어떤 타입도 프레임워크 타입이 아니다."""
    packages: frozenset[str] = frozenset()      # 프레임워크 jar 안 클래스의 패키지
    prefixes: tuple[str, ...] = ()              # 설정으로 준 패키지 앞부분
    name: str = ""                              # 프레임워크 표시 이름. jar도 설정도 없을 때만 쓴다
    sources: list[str] = field(default_factory=list)    # 읽은 jar의 파일 이름
    notes: list[str] = field(default_factory=list)      # 읽지 못한 jar와 이유
    jar_files: list[str] = field(default_factory=list)  # 읽은 jar 가운데 파일로 있는 것의 경로
    classifier_jars: list[str] = field(default_factory=list)  # 분류자가 붙은 jar 파일의 경로. 패키지는 읽지 않는다

    @property
    def by_package(self) -> bool:
        """패키지로 판단할 근거(읽은 jar의 패키지나 설정한 패키지)가 있으면 True를 반환한다."""
        return bool(self.packages or self.prefixes)

    @property
    def by_name(self) -> bool:
        """패키지를 몰라서 프레임워크 이름으로만 판단해야 하면 True를 반환한다. 패키지로 볼 때보다 부정확하다."""
        return not self.by_package and bool(self.name.strip())

    @property
    def known(self) -> bool:
        """판단할 근거가 하나라도 있으면 True를 반환한다. False면 ``owns``가 어떤 타입에도 False를 반환한다."""
        return self.by_package or self.by_name

    def owns(self, type_name: str) -> bool:
        """전체 이름이 프레임워크 타입이면 True를 반환한다. 패키지 이름을 그대로 줘도 된다.
        ``pkg.*`` 꼴의 임포트는 별표를 떼고 패키지로 본다."""
        name = (type_name or "").strip()
        if name.endswith(".*"):
            name = name[:-2]
        if not name:
            return False
        if self.by_package:
            if name in self.packages:
                return True
            # 중첩 클래스와 정적 임포트가 있으므로 뒤에서부터 패키지가 맞는 곳을 찾는다
            head = name
            while "." in head:
                head = head.rsplit(".", 1)[0]
                if head in self.packages:
                    return True
            return any(name == p or name.startswith(p + ".") for p in self.prefixes if p)
        if self.by_name:
            fw = self.name.strip()
            parts = name.split(".")
            if fw.lower() in parts[:-1] or (len(parts) == 1 and parts[0] == fw.lower()):
                return True
            # 대문자로 시작하는 첫 조각이 클래스 이름이다
            return any(seg[:1].isupper() and seg.startswith(fw) for seg in parts)
        return False


# ---- 옮긴 결과 --------------------------------------------------------------------------


@dataclass(frozen=True)
class LibraryDep:
    """결과 boot 모듈의 pom에 넣을 의존성 하나. 원본에 선언된 그대로다. 버전을 모르면 빈 문자열이다."""
    group_id: str
    artifact_id: str
    version: str = ""
    scope: str = ""
    classifier: str = ""
    type: str = ""
    optional: bool = False
    exclusions: tuple[str, ...] = ()        # "g:a"
    source: str = ""                        # 선언한 원본 pom. 원본 루트 기준

    @property
    def key(self) -> str:
        """``g:a``를 반환한다."""
        return f"{self.group_id}:{self.artifact_id}"


@dataclass
class OwnCarry:
    """원본의 클래스와 라이브러리를 옮긴 결과."""
    files: list[GeneratedFile] = field(default_factory=list)   # 결과 프로젝트에 쓸 클래스 파일
    carried: dict[str, str] = field(default_factory=dict)      # 클래스 전체 이름과 결과 경로
    left: dict[str, LeftRow] = field(default_factory=dict)     # 옮기지 않은 클래스의 전체 이름과 행
    libraries: list[str] = field(default_factory=list)         # 옮긴 의존성의 g:a
    # 옮긴 클래스 가운데 스프링 스테레오타입 어노테이션이 붙은 것. 클래스 전체 이름과 어노테이션 이름
    stereotyped: dict[str, str] = field(default_factory=dict)
    rows: list[LeftRow] = field(default_factory=list)          # 옮기지 않은 클래스와 라이브러리
    module: str = ""                                           # 클래스를 둔 모듈 디렉터리
    reencoded: int = 0                                         # UTF-8로 바꿔 쓴 파일 수
    errors: list[str] = field(default_factory=list)
    deps: list[LibraryDep] = field(default_factory=list)       # 옮긴 의존성의 선언. ``libraries``와 같은 순서다
    skipped: list[str] = field(default_factory=list)           # 보고서의 skipped 줄. 프레임워크 jar를 읽지 못한 경우 등
    jars: dict[str, str] = field(default_factory=dict)         # 옮긴 프로젝트 안 jar의 원본 경로와 결과 경로
    # 옮기지 않은 클래스가 어노테이션으로 등록했을 빈 이름과 그 클래스 전체 이름
    left_beans: dict[str, str] = field(default_factory=dict)
    # 스테레오타입이 붙은 옮긴 클래스와, 컴포넌트 스캔이 그 클래스에 주는 빈 이름
    scan_names: dict[str, str] = field(default_factory=dict)
    # 클래스를 찾은 자바 소스 폴더. pom이 정한 폴더 뒤에 패키지 줄로 찾은 폴더다. None이면 모르는 것이다
    source_roots: list[str] | None = None
    # 클래스 옮기기가 판단한 자바 소스 파일의 원본 경로. 옮겼거나 행으로 남긴 파일이다. None이면 모르는 것이다
    java_sources: frozenset[str] | None = None

    def is_own(self, type_name: str) -> bool:
        """원본 프로젝트가 직접 정의한 클래스면 True를 반환한다. 옮겼는지는 따지지 않는다."""
        return type_name in self.carried or type_name in self.left

    def left_row(self, type_name: str) -> LeftRow | None:
        """옮기지 않은 클래스면 이유가 있는 행을 반환한다. 빈 설정을 옮길 때 이 클래스를 쓰는 빈을 함께 빼려고 확인한다.
        None이면 옮긴 클래스이거나 원본 프로젝트의 클래스가 아니다. 둘은 ``is_own``으로 구분한다."""
        return self.left.get(type_name)


@dataclass
class CarriedBytes(GeneratedFile):
    """원본 바이트 그대로 써야 하는 파일 하나. 쓸 때는 ``text``가 아니라 ``data``를 쓴다.

    Spring XML keeps its own encoding declaration and a properties file is never re-encoded, so a writer must write
    ``data`` byte for byte. ``text`` is a readable copy only (decoded with the file's encoding, errors replaced)."""
    data: bytes = b""


@dataclass
class ContextCarry:
    """빈 설정 파일과 properties 파일을 옮긴 결과."""
    files: list[GeneratedFile] = field(default_factory=list)   # 결과 프로젝트에 쓸 파일
    # 애플리케이션 클래스가 불러올 위치. classpath: 뒤에 결과 모듈의 리소스 경로를 쓴다
    imports: list[str] = field(default_factory=list)
    rows: list[LeftRow] = field(default_factory=list)          # 옮기지 않은 파일, 빈, 요소, 키
    counts: dict[str, int] = field(default_factory=dict)       # context_files, beans, properties, aliases
    errors: list[str] = field(default_factory=list)
    # application.yml에 DB 연결이 없어서 원본 그대로 둔 데이터소스 정의. 키는 name, file(원본 기준 경로)이다
    datasource_kept: dict[str, str] = field(default_factory=dict)
    # 쓸 파일의 결과 경로와 그 파일을 만든 원본 파일의 경로
    sources: dict[str, str] = field(default_factory=dict)
    # 보고서에 남길 줄. classpath, webapp 폴더 밖에서 경로 끝으로 찾은 파일마다 한 줄이다
    skipped: list[str] = field(default_factory=list)
    # classpath 폴더의 그 밖의 파일을 옮긴 결과 경로. 옮긴 순서다
    resources: list[str] = field(default_factory=list)
    # 옮긴 파일 가운데 로그 설정 파일의 classpath 경로
    logging: list[str] = field(default_factory=list)
    # 행 수를 줄인 "종류:이유"의 정확한 개수. 줄이지 않았으면 비어 있다
    left_counts: dict[str, int] = field(default_factory=dict)
