"""재구성이 프로젝트에서 없앤 파일마다 왜 없앴는지 따지는 모듈.

The restructure may remove a file from its place only when it (a) moved it, (b) merged its content into a file it
writes, (b') the file lost a first-wins merge collision and is saved under `<run dir>/merge-conflicts/`, or (c) the
file is a build or IDE by-product of a module that no longer exists (`BYPRODUCT_*`). Everything
else stays where it is, byte for byte. `snapshot` lists the project files before the restructure, `account` sorts
the files missing afterwards into those reasons; whatever is left is unaccounted, and the restructurer puts it back
from the start commit (docs/INTERFACES.md "v2.1z-ct").
"""
from __future__ import annotations

import fnmatch
import os
import posixpath
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

# 없어진 모듈의 빌드와 IDE 부산물. 모듈 폴더 바로 아래에 있을 때만 지운다
BYPRODUCT_FILES = (".classpath", ".project", ".factorypath")
BYPRODUCT_GLOBS = ("*.iml",)
BYPRODUCT_DIRS = ("target",)
# `.settings/` 안에서는 Eclipse, STS, WTP가 쓰는 파일만 부산물이다. 다른 파일은 그대로 둔다
SETTINGS_DIR = ".settings"
SETTINGS_GLOBS = ("org.eclipse.*", "org.springframework.ide.*", "*.prefs", ".jsdtscope")
# 저널과 인수인계 줄에 적는 경로 수의 상한
SHOWN = 20


def is_byproduct(rel: str) -> bool:
    """모듈 폴더 기준 경로가 그 모듈의 빌드나 IDE 부산물이면 True를 반환한다.
    부산물은 모듈 폴더 바로 아래의 이름만 본다. 하위 폴더의 같은 이름은 그 폴더의 것이라 부산물로 보지 않는다."""
    parts = rel.split("/")
    if len(parts) > 1:
        if parts[0] == SETTINGS_DIR:
            return len(parts) == 2 and any(fnmatch.fnmatch(parts[1], g) for g in SETTINGS_GLOBS)
        return parts[0] in BYPRODUCT_DIRS
    return parts[0] in BYPRODUCT_FILES or any(fnmatch.fnmatch(parts[0], g) for g in BYPRODUCT_GLOBS)


def snapshot(root: Path) -> set[str]:
    """프로젝트 폴더의 파일 경로를 모두 반환한다. ``.git`` 폴더 안은 뺀다.

    Paths are posix, relative to `root`; symlinks count as files and are never followed."""
    out: set[str] = set()
    base = str(root)
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        rel_dir = os.path.relpath(dirpath, base).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        keep = []
        for d in dirnames:
            if d == ".git":
                continue
            if os.path.islink(os.path.join(dirpath, d)):
                out.add(f"{rel_dir}/{d}" if rel_dir else d)
                continue
            keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            out.add(f"{rel_dir}/{f}" if rel_dir else f)
    return out


@dataclass
class FileAccount:
    """재구성 전후로 사라진 파일을 사유별로 나눈 결과를 담는 클래스.

    `merged` maps a removed path to the file its content went into; `byproducts` are paths removed as module
    by-products; `unaccounted` are removed paths none of the reasons covers; `left` are files the restructure left
    under the folders of merged modules (filled by the restructurer)."""
    moved: int = 0
    merged: dict[str, str] = field(default_factory=dict)
    collisions: dict[str, str] = field(default_factory=dict)
    byproducts: list[str] = field(default_factory=list)
    unaccounted: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    put_back: int = 0

    def journal(self) -> dict[str, object]:
        """저널에 남길 요약을 반환한다. 경로 목록은 ``SHOWN``개까지만 넣는다."""
        merged = sorted(self.merged)
        return {"event": "restructure_files", "moved": self.moved,
                "merged": len(merged), "merged_paths": [f"{p} -> {self.merged[p]}" for p in merged[:SHOWN]],
                "collisions": len(self.collisions),
                "collision_paths": [f"{p} -> {self.collisions[p]}" for p in sorted(self.collisions)[:SHOWN]],
                "byproducts": len(self.byproducts), "byproduct_paths": sorted(self.byproducts)[:SHOWN],
                "left": len(self.left), "left_paths": sorted(self.left)[:SHOWN],
                "unaccounted": len(self.unaccounted), "unaccounted_paths": sorted(self.unaccounted)[:SHOWN],
                "put_back": self.put_back}


def under(path: str, dirs: set[str]) -> bool:
    """경로가 ``dirs``에 있는 폴더이거나 그 아래에 있으면 True를 반환한다. 이름이 비슷한 다른 폴더는 세지 않는다."""
    cur = path
    while cur:
        if cur in dirs:
            return True
        cur = posixpath.dirname(cur)
    return False


def account(before: set[str], after: set[str], *, moved_from: set[str], where: Callable[[str], str],
            merged: dict[str, str], byproducts: set[str],
            collisions: dict[str, str] | None = None) -> FileAccount:
    """재구성 전 파일 중 지금 그 자리에 없는 파일을 옮김, 합침, 부산물, 설명 없음으로 나눈다.
    옮긴 파일은 옮긴 자리에 지금 있어야 옮김으로 센다. 옮긴 뒤에 지웠으면 그 자리의 사유를 따른다.

    `moved_from` holds every file path the restructure moved and `where` gives its last location; `collisions`
    maps a copy that lost a first-wins merge collision to its saved copy in the run folder; `merged` and
    `byproducts` come from the places that removed a file on purpose (keys may be as-is paths or the place a moved
    file was removed from)."""
    acc = FileAccount()
    for p in sorted(before - after):
        loc = where(p) if p in moved_from else p
        if p in moved_from and loc in after:
            acc.moved += 1
        elif p in merged or loc in merged:
            acc.merged[p] = merged.get(p) or merged[loc]
        elif collisions and p in collisions:
            acc.collisions[p] = collisions[p]
        elif p in byproducts:
            acc.byproducts.append(p)
        else:
            acc.unaccounted.append(p)
    return acc
