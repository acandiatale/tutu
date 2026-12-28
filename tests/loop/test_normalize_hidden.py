"""Files the project's ignore rules hide do not stop the normalisation: such a source is copied into the module and
stays where it was, a target under an ignore rule is tracked by the normalisation's commit, and an undo leaves every
file git never knew as it was. Real git in a temporary folder."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from sbmig.loop import normalize_step
from sbmig.report.i18n import tr_line
from sbmig.restructure import normalize as nz

from .fakes import journal_events
from .test_normalize_layout import Packager, _layout, _run, _ws, _zip

ZIP = "help/양식.zip"
SOURCE = f"DEV/public_html/{ZIP}"
TARGET = f"APP/WEB/src/main/webapp/{ZIP}"


class WithZip(Packager):
    """Also packages the zip; ``fail`` makes the rebuilt artifact differ in a class."""

    def __init__(self, fail: bool = False):
        super().__init__()
        self.fail = fail

    def __call__(self, tree, timeout_s, defines):
        import zipfile
        out = super().__call__(tree, timeout_s, defines)
        legacy = self.calls[-1] == "legacy"
        war = tree / "APP/WEB/target/bill.war"
        with zipfile.ZipFile(war) as z:
            entries = {n: z.read(n) for n in z.namelist()}
        entries[ZIP] = (tree / (SOURCE if legacy else TARGET)).read_bytes()
        if self.fail and not legacy:
            entries["WEB-INF/classes/com/example/bill/Codes.class"] = b"other"
        war.write_bytes(_zip(entries))
        return out


def _files(ignore: str = "*.zip\n", **more: str) -> dict[str, str]:
    return {**_layout(), ".gitignore": "target/\n" + ignore, SOURCE: "form", **more}


def _tracked(ws) -> set[str]:
    return set(normalize_step._tracked_files(ws))


def _snapshot(ws) -> dict[str, bytes]:
    return {p.relative_to(ws.root).as_posix(): p.read_bytes() for p in ws.root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(ws.root).parts}


def test_the_plan_copies_a_hidden_source_and_names_it(tmp_path):
    ws = _ws(tmp_path, _files())
    entries = [{"kind": "page", "path": p, "source": f"DEV/public_html/{p}", "module": "APP/WEB", "artifact": "bill.war"}
               for p in ("index.jsp", "css/a.css", ZIP)]
    # the same hidden file under a second name: every move of it is a copy
    entries.append({**entries[-1], "path": "help/form2.zip"})
    plan = nz.plan_normalization(ws.root, {"entries": entries}, {"APP/WEB"}, tracked=normalize_step._tracked(ws))
    assert plan.hidden == [SOURCE]
    assert {(m.source, m.target) for m in plan.copied} == {(SOURCE, TARGET),
                                                           (SOURCE, "APP/WEB/src/main/webapp/help/form2.zip")}
    assert {m.source for m in plan.moved} == {"DEV/public_html/index.jsp", "DEV/public_html/css/a.css"}


def test_a_hidden_source_is_copied_and_the_run_goes_on(cfg, tmp_path, caplog):
    ws = _ws(tmp_path, _files())
    assert SOURCE not in _tracked(ws)
    with caplog.at_level(logging.INFO, logger="sbmig.loop.normalize"):
        _orch, report, calls = _run(cfg, ws, WithZip())
    rec = report.layout_normalization
    assert rec.state == "normalized" and rec.differences == [] and len(calls) == 2, rec
    assert (ws.root / TARGET).read_bytes() == (ws.root / SOURCE).read_bytes() == b"form"
    assert TARGET in _tracked(ws) and SOURCE not in _tracked(ws)
    assert rec.hidden == [SOURCE] and SOURCE not in {m["source"] for m in rec.moved}
    assert [m["target"] for m in rec.copied] == [TARGET]
    ev = next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert ev["hidden"] == [SOURCE]
    said = [r.getMessage() for r in caplog.records if "ignore rules hide" in r.getMessage()]
    assert said == [f"normalize: 1 file(s) the project's ignore rules hide were copied into APP/WEB, the originals "
                    f"stay: {SOURCE}"]
    line = nz.hidden_line("APP/WEB", [SOURCE])
    assert report.manual_followups.count(line) == 1
    assert tr_line("ko", line).startswith("`APP/WEB` 모듈로 옮기면서 파일 1개는 복사했습니다.")
    # a later plain commit still records a change of the copy
    (ws.root / TARGET).write_bytes(b"changed")
    sha = ws.commit("later")
    assert TARGET in ws._git("-c", "core.quotepath=false", "show", "--name-only", "--format=", sha).stdout


def test_a_run_without_hidden_files_names_none(cfg, tmp_path):
    ws = _ws(tmp_path, _layout())
    _orch, report, _calls = _run(cfg, ws, Packager())
    assert report.layout_normalization.state == "normalized"
    assert "hidden" not in report.layout_normalization.model_dump()
    assert "hidden" not in next(e for e in journal_events(ws) if e["event"] == "layout_normalized")
    assert not any("ignore rules hide" in x for x in report.manual_followups)


def test_a_failed_proof_leaves_the_hidden_file_and_removes_the_copy(cfg, tmp_path):
    ws = _ws(tmp_path, _files())
    before = _snapshot(ws)
    _orch, report, _calls = _run(cfg, ws, WithZip(fail=True))
    assert report.layout_normalization.state == "undone"
    assert (ws.root / SOURCE).read_bytes() == b"form" and not (ws.root / TARGET).exists()
    assert {k: v for k, v in _snapshot(ws).items() if k in before} == before
    assert ws._git("status", "--porcelain").stdout == "" and SOURCE not in _tracked(ws)


def test_an_undo_puts_back_a_hidden_module_file_that_was_replaced(cfg, tmp_path):
    """The module's own file at the target is hidden too, with other bytes: no commit holds it, the saved copy does."""
    ws = _ws(tmp_path, _files(**{TARGET: "the module's own"}))
    assert TARGET not in _tracked(ws)
    _orch, report, _calls = _run(cfg, ws, WithZip(fail=True))
    assert report.layout_normalization.state == "undone"
    assert (ws.root / TARGET).read_text() == "the module's own" and TARGET not in _tracked(ws)
    assert ws._git("status", "--porcelain").stdout == ""


@pytest.mark.parametrize("own", [False, True])
def test_a_failure_before_the_commit_leaves_no_hidden_copy(cfg, tmp_path, monkeypatch, own):
    ws = _ws(tmp_path, _files(**({TARGET: "the module's own"} if own else {})))
    real = normalize_step._apply

    def broken(orch, plan, edit):
        real(orch, plan, edit)
        raise OSError("disk full")
    monkeypatch.setattr(normalize_step, "_apply", broken)
    _orch, report, _calls = _run(cfg, ws, WithZip())
    assert report.layout_normalization.state == "undone"
    assert (ws.root / SOURCE).read_bytes() == b"form"
    assert ((ws.root / TARGET).read_text() == "the module's own") if own else not (ws.root / TARGET).exists()
    assert ws._git("status", "--porcelain").stdout == ""


@pytest.mark.parametrize("fail", [False, True])
def test_a_tracked_source_whose_target_is_hidden_is_moved_and_tracked(cfg, tmp_path, fail):
    ws = _ws(tmp_path, _files(ignore="/APP/WEB/src/main/webapp/help/\n"))
    assert SOURCE in _tracked(ws)
    _orch, report, _calls = _run(cfg, ws, WithZip(fail=fail))
    rec = report.layout_normalization
    if fail:
        assert rec.state == "undone" and (ws.root / SOURCE).read_bytes() == b"form"
        assert not (ws.root / TARGET).exists() and ws._git("status", "--porcelain").stdout == ""
        return
    assert rec.state == "normalized" and rec.hidden == []
    assert TARGET in _tracked(ws) and not (ws.root / SOURCE).exists()
    assert SOURCE in {m["source"] for m in rec.moved} and Path(ws.root / TARGET).read_bytes() == b"form"
