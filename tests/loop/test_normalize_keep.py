"""A move whose rebuilt as-is artifact differs in a few entries, none of them a class, is kept and the differences are told
(`normalize.keep_differences`); more differences, or a proof that could not be made, put everything back."""
from __future__ import annotations

import json
import logging
import re
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from sbmig.core.config import NormalizeConfig
from sbmig.restructure import normalize as nz

from .fakes import journal_events
from .test_normalize_layout import Packager, _layout, _run, _ws, _zip


CODES = "WEB-INF/classes/com/example/bill/Codes.class"


class Differs(Packager):
    """The rebuilt WAR lacks `lose`, holds other bytes for `change` and has `add` on top."""

    def __init__(self, lose=(), change=(), add=()):
        super().__init__()
        self.lose, self.change, self.add = lose, change, add

    def __call__(self, tree, timeout_s, defines):
        out = super().__call__(tree, timeout_s, defines)
        if self.calls[-1] == "standard":
            war = tree / "APP/WEB/target/bill.war"
            with zipfile.ZipFile(war) as z:
                entries = {n: z.read(n) for n in z.namelist() if n not in self.lose}
            entries.update({n: b"other" for n in (*self.change, *self.add)})
            war.write_bytes(_zip(entries))
        return out


def _d(what: str, n: int = 1, kind: str = "page") -> list[dict[str, str]]:
    return [{"what": what, "kind": kind, "path": f"{what}{i}", "module": "W"} for i in range(n)]


@pytest.mark.parametrize("diffs,total,share,keep", [
    (_d("lost"), 100, 0, False),                                   # 0 = off
    (_d("added"), 100, 0, False),
    (_d("lost"), 3, 0.1, True),                                    # one is always few
    (_d("lost") + _d("changed"), 19, 0.1, False),
    (_d("lost") + _d("changed"), 20, 0.1, True),                   # lost and changed count together
    (_d("changed", 3), 20, 0.1, False),
    (_d("added") + _d("lost"), 19, 0.1, False),                    # added counts too
    (_d("added") + _d("lost"), 20, 0.1, True),
    (_d("lost", 1, "deliverable"), 5, 0.1, True),
    (_d("lost") + _d("lost", 1, "resource"), 5, 0.1, True),        # one of each kind
    (_d("lost", 2) + _d("lost", 1, "resource"), 19, 0.1, False),
    (_d("lost", 1, "class"), 100, 0.1, False),                     # a class is never tolerated
    (_d("changed", 1, "class"), 100, 0.1, False),
    (_d("added", 1, "class"), 100, 1, False),
    (_d("lost") + _d("added", 1, "class"), 100, 0.1, False),
    (_d("lost", 1, "descriptor"), 100, 1, False),                  # nor a web.xml
    (_d("lost", 5), 5, 1, True),
])
def test_the_limit(diffs, total, share, keep):
    """`total` is the number of entries of each ordinary kind; a thousand classes do not raise the limit."""
    counts = {k: {"asis": total} for k in ("page", "resource", "deliverable", "descriptor")}
    assert nz.few_differences(diffs, {**counts, "class": {"asis": 1000}}, share) is keep


def test_the_setting_is_a_share():
    assert NormalizeConfig().keep_differences == 0.1
    for bad in (-0.1, 1.1):
        with pytest.raises(ValidationError):
            NormalizeConfig(keep_differences=bad)


def test_a_kept_move_tells_its_differences(cfg, tmp_path, caplog):
    cfg.normalize.keep_differences = 1.0             # both pages of this small layout: the share is of the kind
    ws = _ws(tmp_path, _layout())
    with caplog.at_level(logging.INFO, logger="sbmig.loop.normalize"):
        _orch, report, calls = _run(cfg, ws, Differs(lose=["css/a.css"], add=["old.jsp"]))
    rec = report.layout_normalization
    why = ("the rebuilt artifacts lack 1 entry(ies) the original held (`css/a.css`); the module's own folders hold 1 "
           "file(s) the original build did not package (`old.jsp`): remove them or wire them into the build and run "
           "again")
    assert rec.state == "normalized" and rec.why == why and len(calls) == 2
    assert rec.differences == ["lost: page `css/a.css` of `APP/WEB`", "added: page `old.jsp` of `APP/WEB`"]
    assert rec.difference_counts == {"lost": 1, "changed": 0, "added": 1}
    # the tree is the moved one, the listing left for the run is the proof's, the first one is kept beside it
    assert "normalize: APP/WEB builds from its own folders" in ws._git("log", "--format=%s").stdout
    run = Path(ws.run_dir)
    listing = json.loads((run / "logs/asis-artifacts.json").read_text(encoding="utf-8"))
    pages = {e["path"] for e in listing["entries"] if e["kind"] == "page"}
    assert "old.jsp" in pages and "css/a.css" not in pages
    first = json.loads((run / "normalize/asis-artifacts-first.json").read_text(encoding="utf-8"))
    assert "css/a.css" in {e["path"] for e in first["entries"]}
    assert not (run / "normalize/proof-artifacts.json").exists()
    # flags, line, journal, log
    assert {"layout-normalized", "layout-differs"} <= set(report.flags) and "layout-not-normalized" not in report.flags
    assert report.manual_followups[0] == nz.differs_line("APP/WEB", why)
    assert report.manual_followups.count(nz.differs_line("APP/WEB", why)) == 1
    ev = next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert ev["differences"] == rec.differences and ev["difference_counts"] == rec.difference_counts
    n = sum(c["asis"] for c in rec.proof.values())
    said = [r for r in caplog.records if r.getMessage().startswith("normalize: APP/WEB builds")]
    assert [r.levelno for r in said] == [logging.WARNING]
    assert said[0].getMessage() == (
        f"normalize: APP/WEB builds from its own folders now ({len(rec.moved)} moved, {len(rec.copied)} copied); kept "
        f"although the rebuilt artifact differs (1 lost, 0 changed, 1 added of {n}): {why}")
    md = (run / "report.md").read_text(encoding="utf-8")
    assert nz.differs_line("APP/WEB", why) in md
    assert "layout-normalized,layout-differs" in re.search(r"SBMIG-RESULT run=.*? attn=(\S+)", md).group(1)


@pytest.mark.parametrize("how", [{"lose": [CODES]}, {"change": [CODES]}, {"add": [CODES.replace("Codes", "Old")]}])
def test_one_different_class_puts_everything_back(cfg, tmp_path, how):
    cfg.normalize.keep_differences = 1.0
    ws = _ws(tmp_path, _layout())
    _orch, report, calls = _run(cfg, ws, Differs(**how))
    rec = report.layout_normalization
    assert rec.state == "undone" and len(rec.differences) == 1 and ": class `" in rec.differences[0], rec
    assert "layout-differs" not in report.flags and len(calls) == 1
    assert (ws.root / "DEV/src/com/example/bill/Codes.java").is_file()


def test_more_differences_than_the_limit_put_everything_back(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    _orch, report, calls = _run(cfg, ws, Differs(lose=["css/a.css"], change=["index.jsp"]))
    rec = report.layout_normalization
    assert rec.state == "undone" and rec.difference_counts == {} and len(calls) == 1
    assert "layout-not-normalized" in report.flags and "layout-differs" not in report.flags
    assert (ws.root / "DEV/public_html/index.jsp").is_file() and "normalize:" not in ws._git("log", "--format=%s").stdout
    assert (Path(ws.run_dir) / "normalize/proof-artifacts.json").is_file()


def test_a_failed_proof_build_is_never_kept(cfg, tmp_path):
    cfg.normalize.keep_differences = 1.0
    ws = _ws(tmp_path, _layout())

    class Fails(Packager):
        def __call__(self, tree, timeout_s, defines):
            super().__call__(tree, timeout_s, defines)
            return (True, "", "") if self.calls[-1] == "legacy" else (False, "[ERROR] no", "")
    _orch, report, _calls = _run(cfg, ws, Fails())
    rec = report.layout_normalization
    assert rec.state == "undone" and rec.why.startswith("the as-is artifact could not be rebuilt"), rec
    assert "layout-differs" not in report.flags


def test_a_clean_proof_leaves_no_trace_of_differences(cfg, tmp_path, caplog):
    ws = _ws(tmp_path, _layout())
    with caplog.at_level(logging.INFO, logger="sbmig.loop.normalize"):
        _orch, report, _calls = _run(cfg, ws, Packager())
    rec = report.layout_normalization
    assert rec.state == "normalized" and rec.why == "" and rec.differences == [] and rec.difference_counts == {}
    assert "layout-differs" not in report.flags
    assert not any("is not the same as the original" in m for m in report.manual_followups)
    ev = next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert "differences" not in ev and "difference_counts" not in ev
    said = [r for r in caplog.records if r.getMessage().startswith("normalize: APP/WEB builds")]
    assert [r.levelno for r in said] == [logging.INFO] and said[0].getMessage().endswith("the as-is artifact is the same")
