"""`members_not_shown` survives the record (docs/INTERFACES.md "v2.1z-dw" parts 4 and 5): `_port_row` keeps it
(capped, made safe, absent when empty), and a class taken by the step reaches both rendered reports through the
real `port_record` / `apply_port`."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sbmig.loop import convert as cv

from ..report.test_convert_port_report import COUNTS, LEFT, en_part, ko_part, port_record, port_report
from .test_port_step import F0, ans, pcfg  # noqa: F401 - pcfg is a fixture
from .test_port_step_members import Members, _scenario

ROW = {"name": "com.example.A", "file": "app-boot/src/main/java/com/example/A.java",
       "source": "src/main/java/com/example/A.java", "how": "ported", "assumptions": ["x"]}
EN = "  - framework members whose content sbmig could not show to the LLM (their behaviour may be guessed): "
KO = "  - 내용을 LLM에 보여 주지 못한 프레임워크 멤버: "


def _outcome(*rows):
    return SimpleNamespace(status="applied", reason="", counts=dict(COUNTS), commit="9f8e7d6c5b4a",
                           ported=list(rows), left=[])


def test_the_row_keeps_the_labels():
    row = cv._port_row({**ROW, "members_not_shown": ["FwText.split", "FwText.<clinit>"]})
    assert row["members_not_shown"] == ["FwText.split", "FwText.<clinit>"]
    assert cv.port_record(_outcome({**ROW, "members_not_shown": ("FwText.split",)}))["ported"][0][
        "members_not_shown"] == ["FwText.split"]


def test_the_row_caps_the_labels_at_40():
    labels = [f"FwText.m{i:02d}" for i in range(55)]
    assert cv._port_row({**ROW, "members_not_shown": labels})["members_not_shown"] == labels[:40]


def test_no_key_when_the_labels_are_absent_empty_or_not_a_list():
    plain = cv._port_row(dict(ROW))
    assert "members_not_shown" not in plain
    for value in ([], (), None, "", [""], [None], "FwText.split", {"a": 1}, 7):
        assert cv._port_row({**ROW, "members_not_shown": value}) == plain, value


def test_a_hostile_label_is_scrubbed_and_capped_like_the_other_names():
    long = "Fw." + "x" * 1000
    secret = "Fw.password=s3cretpw"
    row = cv._port_row({**ROW, "members_not_shown": [long, secret]})
    got_long, got_secret = row["members_not_shown"]
    assert got_long == cv._port_name(long) and len(got_long) <= cv.PORT_TEXT_CAP
    assert got_secret == cv._port_name(secret) and "s3cretpw" not in got_secret


def _render(rows):
    rec = port_record("applied", ported=rows, left=LEFT, counts=COUNTS, port_commit="9f8e7d6c5b4a")
    r = port_report(rec)
    return en_part(r), ko_part(r)


def test_a_taken_class_reaches_both_reports_through_the_real_record(tmp_path, pcfg):
    labels = tuple(f"FwText.m{i:02d}" for i in range(12))
    s = _scenario(tmp_path, pcfg, Members(SimpleNamespace(text="// com.example.fw.Base\n", shown=(),
                                                          not_shown=labels)))
    s.answers[F0] = [ans(assumptions=["the separator is a bar"])]
    out = s.run()
    assert out.status == "applied"
    # the record carry.json gets, and the rows the report reads (ConversionInfo.ported)
    record_rows = cv.port_record(out)["ported"]
    info = SimpleNamespace()
    cv.apply_port(info, out)
    assert info.ported == record_rows
    [row] = [x for x in record_rows if x["name"] == F0]
    assert row["members_not_shown"] == list(labels)
    en, ko = _render(record_rows)
    shown = ", ".join(f"`{x}`" for x in labels[:10])
    assert EN + shown + " (+2 more)" in en.splitlines()
    assert KO + shown + " 외 2개. 이 부분은 추측으로 옮겼을 수 있습니다. 원본과 꼭 비교해 주세요." in ko.splitlines()


def test_an_empty_list_renders_both_reports_byte_for_byte_as_without_the_key(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, Members(SimpleNamespace(text="", shown=(), not_shown=())))
    s.answers[F0] = [ans()]
    out = s.run()
    assert all("members_not_shown" not in r for r in out.ported)
    with_empty = cv.port_record(_outcome(*[{**r, "members_not_shown": []} for r in out.ported]))["ported"]
    without = cv.port_record(out)["ported"]
    assert with_empty == without
    assert _render(with_empty) == _render(without)
    en, ko = _render(without)
    assert "framework members whose" not in en and "프레임워크 멤버:" not in ko


# ---------------------------------------------------------------- v2.1z-dx: nothing of the framework was read
from sbmig.core.models import ConversionInfo  # noqa: E402



def test_a_run_without_a_jar_reaches_both_reports_through_the_real_record(tmp_path, pcfg):
    s = _scenario(tmp_path, pcfg, Members(), jars=())
    s.answers[F0] = [ans()]
    out = s.run()
    assert out.facts_unread == "no-jar" and cv.port_record(out)["facts_unread"] == "no-jar"
    info = ConversionInfo()
    cv.apply_port(info, out)
    assert info.port_facts_unread == "no-jar"
    r = port_report(port_record(info.port_status, info.port_reason, ported=info.ported, left=info.port_left,
                                counts=info.port, port_facts_unread=info.port_facts_unread))
    assert ("- sbmig could not read the framework's class files (no framework jar on disk): the LLM was shown neither "
            "the signatures nor the contents of the framework's members and rewrote from the source alone") \
        in en_part(r).splitlines()
    assert any(x.startswith("- 프레임워크 jar를 읽지 못해") for x in ko_part(r).splitlines())
