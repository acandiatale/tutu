#!/usr/bin/env python3
"""Diagnostics of a finished web run, for a PC that only a photo of the terminal can leave.

    python scripts/diag.py                 the newest step, on the newest run under out/web
    python scripts/diag.py 1               step 1
    python scripts/diag.py all             every step
    python scripts/diag.py list            the steps
    python scripts/diag.py 1 -r <part>     a run whose folder name holds <part>
    python scripts/diag.py 1 -d <folder>   another folder of run folders
    python scripts/diag.py 1 -w 200        cut the lines at 200 columns (default 150)

A step prints short lines and changes no file of the run. A new step is added at the end of STEPS and a step
keeps its number, so "run step 3" means the same thing on every checkout.
"""
from __future__ import annotations

import argparse
import collections
import json
import posixpath
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

WIDTH = 150
PROP = re.compile(r"\$\{([^}]+)\}")
# Names Maven itself gives a value to; they are not looked up in <properties>
BUILTIN = ("basedir", "project.", "pom.", "env.", "settings.", "java.", "user.", "maven.", "os.", "file.",
           "session.")
BARE_BUILTIN = {"version", "artifactId", "groupId", "basedir"}
LISTING = "asis-artifacts.json"
LONG_KEYS = {"entries", "third_party", "java_sources"}      # only their size is printed


def out(text: Any = "", indent: int = 0, limit: int | None = None) -> None:
    """Print one line, cut in the middle when it is longer than the limit."""
    line = " " * indent + str(text).replace("\r", " ").replace("\n", " ")
    lim = max(40, WIDTH if limit is None else limit)
    if len(line) > lim:
        tail = min(50, lim // 3)
        line = line[: lim - tail - 5] + " ... " + line[-tail:]
    print(line)


def git(cwd: Path, *args: str) -> bytes:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[:200] or f"git {args[0]} failed")
    return r.stdout


def local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def kid(el: Any, name: str) -> Any:
    if el is None:
        return None
    for c in el:
        if local(c.tag) == name:
            return c
    return None


def kids(el: Any, name: str) -> list[Any]:
    return [c for c in el if local(c.tag) == name] if el is not None else []


def txt(el: Any) -> str:
    return (el.text or "").strip() if el is not None else ""


def pick_run(base: Path, part: str) -> Path:
    """The run folder under ``base`` whose journal was written last (of those whose name holds ``part``)."""
    if not base.is_dir():
        raise SystemExit(f"no folder of runs at {base} (give it with -d)")
    runs = [p for p in base.iterdir() if p.is_dir() and (p / "journal.jsonl").is_file() and part in p.name]
    if not runs:
        raise SystemExit(f"no run folder under {base}" + (f" whose name holds {part!r}" if part else ""))
    return max(runs, key=lambda p: (p / "journal.jsonl").stat().st_mtime)


def upload_poms(project: Path, tmp: Path) -> tuple[list[str], str]:
    """Write the poms of the upload under ``tmp`` and return (their paths, where they were read from).
    The upload is the first commit of the run's project; when git cannot be read, the final tree is used."""
    try:
        first = git(project, "rev-list", "--max-parents=0", "HEAD").decode().split()[-1]
        listed = git(project, "-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", first)
        names = [n for n in listed.decode("utf-8", "replace").splitlines() if n == "pom.xml" or n.endswith("/pom.xml")]
        for n in names:
            p = tmp / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(git(project, "show", f"{first}:{n}"))
        return sorted(names), f"the run's first commit {first[:8]}"
    except Exception as e:  # noqa: BLE001 - a diagnostic goes on with what it can read
        names = sorted(p.relative_to(project).as_posix() for p in project.rglob("pom.xml")
                       if ".git" not in p.parts and "target" not in p.parts)
        for n in names:
            p = tmp / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes((project / n).read_bytes())
        return names, f"the FINAL tree (git not read: {type(e).__name__}: {e})"


def parse_poms(tmp: Path, names: list[str]) -> dict[str, Any]:
    poms: dict[str, Any] = {}
    for n in names:
        try:
            poms[n] = ET.fromstring((tmp / n).read_bytes())
        except Exception as e:  # noqa: BLE001
            out(f"{n}: not read ({type(e).__name__}: {e})", 2)
    return poms


def plugin_blocks(root: Any, artifact_id: str) -> list[tuple[str, Any]]:
    """(where, plugin element) for every declaration of the plugin in one pom."""
    found: list[tuple[str, Any]] = []

    def scan(build: Any, where: str) -> None:
        for holder, label in ((kid(build, "plugins"), where),
                              (kid(kid(build, "pluginManagement"), "plugins"), where + " pluginManagement")):
            for pl in kids(holder, "plugin"):
                if txt(kid(pl, "artifactId")) == artifact_id:
                    found.append((label, pl))

    scan(kid(root, "build"), "build")
    for pr in kids(kid(root, "profiles"), "profile"):
        scan(kid(pr, "build"), f"profile {txt(kid(pr, 'id'))}")
    return found


def conf_text(conf: Any) -> str:
    """`name=value` of a <configuration>'s children; a child with children shows the tags below it."""
    parts = []
    for c in list(conf) if conf is not None else []:
        if not isinstance(c.tag, str):
            continue
        if len(c):
            below = ",".join(dict.fromkeys(local(x.tag) for x in c if isinstance(x.tag, str)))
            parts.append(f"{local(c.tag)}=<{below[:60]}>")
        else:
            parts.append(f"{local(c.tag)}={txt(c)}")
    return "  ".join(parts) if parts else "(no configuration)"


def conf_values(pl: Any) -> list[str]:
    vals = []
    for conf in [kid(pl, "configuration")] + [kid(ex, "configuration") for ex in kids(kid(pl, "executions"), "execution")]:
        vals += [txt(c) for c in (list(conf) if conf is not None else []) if isinstance(c.tag, str) and not len(c)]
    return vals


def property_defs(poms: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """Property name -> [(value, where)], from <properties> of every pom and of its profiles."""
    defs: dict[str, list[tuple[str, str]]] = {}
    for rel, r in poms.items():
        for c in list(kid(r, "properties")) if kid(r, "properties") is not None else []:
            if isinstance(c.tag, str):
                defs.setdefault(local(c.tag), []).append((txt(c), rel))
        for pr in kids(kid(r, "profiles"), "profile"):
            for c in list(kid(pr, "properties")) if kid(pr, "properties") is not None else []:
                if isinstance(c.tag, str):
                    defs.setdefault(local(c.tag), []).append((txt(c), f"{rel} profile {txt(kid(pr, 'id'))}"))
    return defs


def parent_chain(rel: str, poms: dict[str, Any]) -> tuple[list[str], str]:
    """The pom and its parents inside the tree, and a word on where the chain left the tree."""
    chain, cur = [rel], rel
    for _ in range(8):
        par = kid(poms[cur], "parent")
        if par is None:
            return chain, "no parent"
        rp_el = kid(par, "relativePath")
        if rp_el is not None and not txt(rp_el):
            return chain, "parent from a repository (empty relativePath)"
        nxt = posixpath.normpath(posixpath.join(posixpath.dirname(cur), txt(rp_el) or "../pom.xml"))
        if not nxt.endswith("pom.xml"):
            nxt = posixpath.join(nxt, "pom.xml")
        if nxt not in poms or nxt in chain:
            return chain, f"parent not in the tree (looked at {nxt})"
        chain.append(nxt)
        cur = nxt
    return chain, ""


def explain(value: str, rel: str, poms: dict[str, Any], defs: dict[str, list[tuple[str, str]]], seen: set[str],
            depth: int = 0) -> None:
    """Print where each `${name}` of a value gets its value, following the values up to six levels."""
    chain, _end = parent_chain(rel, poms)
    for name in dict.fromkeys(PROP.findall(value)):
        if name in seen or depth > 6:
            continue
        seen.add(name)
        if name in BARE_BUILTIN or name.startswith(BUILTIN):
            continue
        hit = None
        for c in chain:
            hit = next(((v, w) for v, w in defs.get(name, []) if w == c or w.startswith(c + " profile ")), None)
            if hit:
                break
        if hit:
            own = "" if hit[1] == rel else "   <-- NOT in the module's own pom"
            out(f"${{{name}}} = {hit[0]}   [{hit[1]}]{own}", 6)
            explain(hit[0], rel, poms, defs, seen, depth + 1)
        elif defs.get(name):
            v, w = defs[name][0]
            out(f"${{{name}}} = {v}   [{w}]   <-- that pom is NOT a parent of {rel}", 6)
            explain(v, rel, poms, defs, seen, depth + 1)
        else:
            out(f"${{{name}}}: defined in NO pom of the tree (a -D, settings.xml or an outside parent)", 6)


def show_plugin(rel: str, artifact_id: str, poms: dict[str, Any], defs: dict[str, list[tuple[str, str]]]) -> None:
    blocks = plugin_blocks(poms[rel], artifact_id)
    if not blocks:
        out(f"{rel}: no {artifact_id} declared", 2)
        return
    for where, pl in blocks:
        out(f"{rel} [{where}] {artifact_id} version={txt(kid(pl, 'version')) or '(none)'}", 2)
        if kid(pl, "configuration") is not None:
            out(f"plugin level: {conf_text(kid(pl, 'configuration'))}", 4, 3 * WIDTH)
        for ex in kids(kid(pl, "executions"), "execution"):
            goals = ",".join(txt(g) for g in kids(kid(ex, "goals"), "goal"))
            out(f"execution id={txt(kid(ex, 'id')) or '(none)'} phase={txt(kid(ex, 'phase')) or '(default)'} "
                f"goals={goals or '(none)'}: {conf_text(kid(ex, 'configuration'))}", 4, 3 * WIDTH)
        seen: set[str] = set()
        for v in conf_values(pl):
            explain(v, rel, poms, defs, seen)


def show_ear_modules(rel: str, poms: dict[str, Any]) -> None:
    for where, pl in plugin_blocks(poms[rel], "maven-ear-plugin"):
        mods = kid(kid(pl, "configuration"), "modules")
        for m in list(mods) if mods is not None else []:
            if isinstance(m.tag, str):
                out(f"{rel} [{where}] {local(m.tag)}: " + "  ".join(
                    f"{local(c.tag)}={txt(c)}" for c in m if isinstance(c.tag, str)), 4, 2 * WIDTH)


def step1(run: Path) -> None:
    """Where the WAR is written, and which module the as-is listing credits."""
    project = run / "project"
    listing: dict[str, Any] = {}
    out("[1.1] as-is listing (logs/%s)" % LISTING)
    path = run / "logs" / LISTING
    kept = run / "normalize"
    if kept.is_dir():
        out(f"note: {kept.name}/ exists: " + ", ".join(sorted(p.name for p in kept.iterdir())[:6]), 2)
    try:
        listing = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        out(f"not read: {type(e).__name__}: {e}", 2)
    entries = [e for e in listing.get("entries") or [] if isinstance(e, dict)]
    for k, v in listing.items():
        if k in LONG_KEYS:
            out(f"{k}: {len(v) if hasattr(v, '__len__') else v} item(s)", 2)
        elif isinstance(v, list) and len(v) > 1:
            out(f"{k}: {len(v)} item(s)", 2)
            for x in v[:12]:
                out(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False), 4, 2 * WIDTH)
        else:
            out(f"{k}: {json.dumps(v, ensure_ascii=False)}", 2, 3 * WIDTH)
    out("entries by module | artifact | kind:", 2)
    for (m, a, k), n in collections.Counter(
            (e.get("module"), e.get("artifact"), e.get("kind")) for e in entries).most_common(30):
        out(f"{n:6d}  {m} | {a} | {k}", 4)
    out("entries by module | top folder of the source:", 2)
    for (m, top), n in collections.Counter(
            (e.get("module"), (str(e.get("source") or "") or "(no source)").split("/")[0]) for e in entries
    ).most_common(20):
        out(f"{n:6d}  {m} | {top}", 4)

    with tempfile.TemporaryDirectory(prefix="sbmig-diag-") as t:
        tmp = Path(t)
        names, where = upload_poms(project, tmp)
        out(f"[1.2] modules, as sbmig reads the poms of {where}")
        out("dir | packaging | finalName | where the pom says the main artifact is written (empty = target/ only)", 2)
        infos = []
        try:
            from sbmig.analyze.packaged import module_infos
            infos = module_infos(tmp, names)
            for m in infos:
                out(f"{m.dir or '.'} | {m.packaging} | {m.final_name!r} | {list(m.declared)}", 4, 2 * WIDTH)
            for n in sorted(set(names) - {posixpath.join(m.dir, 'pom.xml') if m.dir else 'pom.xml' for m in infos}):
                out(f"{n}: left out by the reader (not parsed, or no artifactId)", 4)
        except Exception as e:  # noqa: BLE001
            out(f"failed: {type(e).__name__}: {e}", 2)

        poms = parse_poms(tmp, names)
        defs = property_defs(poms)
        packaging = {n: txt(kid(r, "packaging")) or "jar" for n, r in poms.items()}
        out("[1.3] war plugin of each war module, and where its ${...} values come from")
        wars = [n for n in sorted(poms) if packaging[n] == "war"]
        for n in wars:
            chain, end = parent_chain(n, poms)
            out(f"{n}: parents in the tree: {' <- '.join(chain[1:]) or '(none)'}; {end}", 2)
            show_plugin(n, "maven-war-plugin", poms, defs)
        if not wars:
            out("no pom with packaging war", 2)
        out("[1.4] ear plugin: what each ear module packs")
        ears = [n for n in sorted(poms) if packaging[n] == "ear"]
        for n in ears:
            show_plugin(n, "maven-ear-plugin", poms, defs)
            show_ear_modules(n, poms)
        if not ears:
            out("no pom with packaging ear", 2)

        out("[1.5] modules the normalisation sees as built from outside folders (same call as the run)")
        try:
            from sbmig.restructure import normalize as nz
            mods = {m.dir for m in infos if m.packaging != "pom" and m.dir}
            groups = nz.candidate_entries(nz.proof_listing(listing), mods,
                                          exists=lambda p: (project / p).is_file())
            out(f"artifact modules: {sorted(mods)}", 2)
            for m in sorted(groups):
                tops = collections.Counter(str(e.get("source") or "").split("/")[0] for e in groups[m])
                arts = collections.Counter(str(e.get("artifact") or "") for e in groups[m])
                out(f"{m}: {len(groups[m])} entries; sources {dict(tops.most_common(4))}", 4)
                for a, n in arts.most_common(4):
                    out(f"{n:6d}  from {a}", 6)
            if not groups:
                out("none", 4)
        except Exception as e:  # noqa: BLE001
            out(f"failed: {type(e).__name__}: {e}", 2)


STEPS: list[tuple[int, str, Callable[[Path], None]]] = [
    (1, "where the WAR is written, and which module the as-is listing credits", step1),
]


def main(argv: list[str] | None = None) -> int:
    global WIDTH
    ap = argparse.ArgumentParser(description="Diagnostics of a finished web run (read only).")
    ap.add_argument("what", nargs="*", help="step numbers, 'all' or 'list' (default: the newest step)")
    ap.add_argument("-r", "--run", default="", help="part of the run folder's name (default: the newest run)")
    ap.add_argument("-d", "--dir", default="", help="folder of run folders (default: out/web)")
    ap.add_argument("-w", "--width", type=int, default=WIDTH, help="cut lines at this many columns")
    a = ap.parse_args(argv)
    WIDTH = a.width
    try:
        sys.stdout.reconfigure(errors="replace")       # a console code page that lacks a letter must not stop it
    except Exception:  # noqa: BLE001
        pass
    if "list" in a.what:
        for n, title, _fn in STEPS:
            print(f"{n}  {title}")
        return 0
    known = {n: (title, fn) for n, title, fn in STEPS}
    if "all" in a.what:
        wanted = sorted(known)
    elif a.what:
        try:
            wanted = [int(x) for x in a.what]
        except ValueError:
            ap.error("a step is a number, 'all' or 'list'")
        missing = [n for n in wanted if n not in known]
        if missing:
            ap.error(f"no step {missing[0]} (this checkout has {min(known)}..{max(known)}; git pull?)")
    else:
        wanted = [max(known)]
    base = Path(a.dir) if a.dir else next((p for p in (REPO / "out" / "web", Path.cwd() / "out" / "web")
                                           if p.is_dir()), REPO / "out" / "web")
    run = pick_run(base, a.run)
    try:
        code = git(REPO, "rev-parse", "--short", "HEAD").decode().strip()
    except Exception:  # noqa: BLE001
        code = "?"
    for n in wanted:
        title, fn = known[n]
        print(f"== diag step {n}: {title}")
        out(f"run {run.name}   code {code}")
        try:
            fn(run)
        except Exception as e:  # noqa: BLE001 - one broken step must not hide the others
            out(f"step {n} failed: {type(e).__name__}: {e}")
        print(f"== end of step {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
