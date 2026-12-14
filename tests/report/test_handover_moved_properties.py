"""The hand-over's "properties to set" on an upgrade run that moved a context file (v2.1z-ea part 3): a row names the
file where it is in the result, with a line of the final file or none; `application.properties` is matched to its
module by the upgrade's module folders; a record without the `moves` key renders as before."""
from __future__ import annotations

from sbmig.core.models import CaseType, HandoverSummary, RunReport, UpgradeInfo, utcnow
from sbmig.fwupgrade.model import EDIT_MOVE, EDIT_WRITE, Edit, UpgradeResult
from sbmig.loop.upgrade import move_pairs, upgrade_info
from sbmig.report import handover, markdown
from sbmig.report.handover import (BEFORE_UPGRADE, NOW_IN_PROPERTIES, PROPERTY_SEP, _boot_properties_text,
                                   _fill_properties, mark_upgraded_refs)

OLD = "DEV/WebContent/WEB-INF/applicationContext.xml"
NEW = "DEV/src/main/resources/applicationContext.xml"
PROPS = "DEV/src/main/resources/application.properties"
CTX = ("<beans>\n"                                   # 1
       "  <context:annotation-config/>\n"            # 2
       "  <bean id=\"ds\">\n"                          # 3
       "    <property name=\"url\" value=\"${db.url}\"/>\n"          # 4
       "    <property name=\"username\" value=\"${db.username:sa}\"/>\n"  # 5
       "  </bean>\n"
       "  <bean id=\"other\"><property name=\"url\" value=\"${db.url}\"/></bean>\n"  # 7
       "</beans>\n")


def row(key: str, refs: str) -> str:
    return PROPERTY_SEP.join([key, "property-source:file", refs, "-", key.upper().replace(".", "_")])


def refs(rows: list[str]) -> list[str]:
    return [r.split(PROPERTY_SEP)[2] for r in rows]


class View:
    """The git view the hand-over reads: HEAD's files and the files the upgrade commit changed (renames as the new
    path only, as git reports them without rename detection)."""

    def __init__(self, files: dict[str, str], changed: list[str]):
        self.files, self.changed = files, changed

    def head(self) -> str:
        return "HEAD"

    def tree_entries(self, sha: str) -> dict[str, tuple[str, str]]:
        return {p: ("100644", "0") for p in self.files}

    def file_at(self, sha: str, path: str):
        return self.files.get(path)

    def changed_between(self, a: str, b: str) -> list[str]:
        return list(self.changed)

    def _git(self, *args: str, check: bool = True):
        from types import SimpleNamespace
        assert args[:2] == ("cat-file", "-s")
        return SimpleNamespace(returncode=0, stdout=str(self.sizes.get(args[2], 0)) + "\n")

    sizes: dict[str, int] = {}


def run(moves: bool = True) -> RunReport:
    u = UpgradeInfo(upgraded=True, commit="abc", modules=[{"path": "APP"}, {"path": "DEV"}],
                    moved=[NEW], removed=["DEV/WebContent/WEB-INF/web.xml"],
                    moves=[{"from": OLD, "to": NEW}] if moves else [])
    r = RunReport(run_id="r", project_name="p", case_type=CaseType.SPRING_LEGACY, started_at=utcnow(), upgrade=u)
    r.handover = HandoverSummary()
    return r


# ------------------------------------------------------------------------------------------- the rows
def test_a_moved_file_is_named_where_it_is_now_with_the_line_of_the_final_file():
    rows = [row("db.url", f"{OLD}:12, {OLD}:40"), row("db.username", f"{OLD}:13")]
    out = mark_upgraded_refs(rows, {NEW}, {}, moves={OLD: NEW}, final={NEW: CTX}.get)
    assert refs(out) == [f"{NEW}:4, {NEW}:7", f"{NEW}:5"]


def test_a_line_that_cannot_be_told_is_left_out():
    # the row names the file once but the final file holds the key twice; a cut cell hides other places
    rows = [row("db.url", f"{OLD}:12"), row("db.username", f"{OLD}:13, src/A.java:3 (+2 more)")]
    out = mark_upgraded_refs(rows, {NEW}, {}, moves={OLD: NEW}, final={NEW: CTX}.get)
    assert refs(out) == [NEW, f"{NEW}, src/A.java:3 (+2 more)"]


def test_a_key_the_moved_file_no_longer_reads_is_marked():
    rows = [row("CONFIG_PATH", f"{OLD}:12"), row("mail.host", f"{OLD}:30")]
    props = {"DEV/": "spring.mail.host=${mail.host}\n"}
    out = mark_upgraded_refs(rows, {NEW}, props, moves={OLD: NEW}, final={NEW: CTX}.get)
    assert refs(out) == [OLD + BEFORE_UPGRADE, OLD + NOW_IN_PROPERTIES]


def test_a_moved_file_gone_from_the_result_keeps_its_path_and_the_marker():
    rows = [row("db.url", f"{OLD}:12")]
    assert refs(mark_upgraded_refs(rows, set(), {}, moves={OLD: NEW}, final={}.get)) == [OLD + BEFORE_UPGRADE]
    assert refs(mark_upgraded_refs(rows, set(), {}, moves={OLD: NEW})) == [OLD + BEFORE_UPGRADE]


def test_without_moves_the_rows_are_as_before():
    rows = [row("db.url", f"{OLD}:12, src/main/resources/ctx.xml:3"), row("x", "src/A.java:1")]
    touched = {"src/main/resources/ctx.xml", NEW}
    props = {"": "a=${db.url}\n"}
    assert mark_upgraded_refs(rows, touched, props) == mark_upgraded_refs(rows, touched, props, moves={}, final=None)
    assert refs(mark_upgraded_refs(rows, touched, props)) == [
        f"{OLD}:12, src/main/resources/ctx.xml" + NOW_IN_PROPERTIES, "src/A.java:1"]


# ------------------------------------------------------------------------------------------- the module of a file
def test_application_properties_is_matched_by_the_module_folder():
    view = View({PROPS: "a=1\n", "DEV/sub/src/main/resources/application.properties": "b=2\n",
                 "src/main/resources/application.properties": "c=3\n"}, [])
    # without module rows (an older record): the part of the path before the resource folder
    assert _boot_properties_text(view) == {"DEV/": "a=1\n", "DEV/sub/": "b=2\n", "": "c=3\n"}
    # with module rows: the deepest module folder that holds the file; the module's own file wins
    assert _boot_properties_text(view, ["APP/", "DEV/"]) == {"DEV/": "a=1\n"}
    assert _boot_properties_text(view, ["", "DEV/"]) == {"DEV/": "a=1\n", "": "c=3\n"}
    assert handover._upgrade_module_dirs(run()) == ["APP/", "DEV/"]


# ------------------------------------------------------------------------------------------- the whole hand-over
def _filled(r: RunReport, view: View, monkeypatch) -> list[str]:
    monkeypatch.setattr(handover, "property_rows", lambda inv, cfg=None: [
        row("CONFIG_PATH", f"{OLD}:12"), row("db.url", f"{OLD}:33"), row("db.username", f"{OLD}:34"),
        row("spring.mail.host", f"{OLD}:50")])
    monkeypatch.setattr(handover, "property_guide", lambda cfg=None: [])
    h = HandoverSummary()
    _fill_properties(h, r, None, view)
    return h.properties_to_set


def test_the_hand_over_names_the_moved_file_and_renders_in_both_languages(monkeypatch):
    ctx = CTX.replace("${db.url}\"/></bean>", "x\"/></bean>")          # the key once, at line 4
    view = View({NEW: ctx, PROPS: "spring.mail.host=${spring.mail.host}\n"}, [NEW, PROPS, "DEV/pom.xml"])
    r = run()
    out = _filled(r, view, monkeypatch)
    assert refs(out) == [OLD + BEFORE_UPGRADE, f"{NEW}:4", f"{NEW}:5", OLD + NOW_IN_PROPERTIES]
    assert not any(OLD + ":" in x for x in out)
    r.handover.properties_to_set = out
    en = "\n".join(markdown.properties_lines(r.handover, r, "en"))
    ko = "\n".join(markdown.properties_lines(r.handover, r, "ko"))
    assert f"| {NEW}:4 |" in en and f"| {NEW}:4 |" in ko
    assert f"{OLD} (before the upgrade)" in en and f"{OLD}(업그레이드 전 위치)" in ko
    assert f"{NEW} (before the upgrade)" not in en and f"{NEW}(업그레이드 전 위치)" not in ko
    assert f"{OLD} (before the upgrade; now read from application.properties)" in en


def test_an_older_record_without_moves_renders_as_before(monkeypatch):
    view = View({NEW: CTX, PROPS: "spring.mail.host=${spring.mail.host}\n"}, [NEW, PROPS])
    old = run(moves=False)
    # a report.json written before the key existed loads with an empty list
    data = old.model_dump(mode="json")
    del data["upgrade"]["moves"]
    loaded = RunReport.model_validate(data)
    assert loaded.upgrade.moves == []
    out = _filled(loaded, view, monkeypatch)
    # as before v2.1z-ea: the old path with its as-is line, nothing marked (git names the new path only)
    assert refs(out) == [f"{OLD}:12", f"{OLD}:33", f"{OLD}:34", f"{OLD}:50"]


# ------------------------------------------------------------------------------------------- the record
def test_the_record_keeps_moved_and_gains_the_pairs():
    res = UpgradeResult(upgraded=True, moved=["b/x.xml", "a/y.xml"],
                        edits=[Edit(EDIT_MOVE, "w/WEB-INF/y.xml", dest="a/y.xml"),
                               Edit(EDIT_WRITE, "pom.xml", b"<p/>"),
                               Edit(EDIT_MOVE, "w/WEB-INF/x.xml", b"<beans/>", "b/x.xml")])
    assert move_pairs(res) == [{"from": "w/WEB-INF/y.xml", "to": "a/y.xml"},
                               {"from": "w/WEB-INF/x.xml", "to": "b/x.xml"}]
    info = upgrade_info(res, "abc")
    assert info.moved == ["b/x.xml", "a/y.xml"]
    assert sorted(x["to"] for x in info.moves) == sorted(info.moved)
    assert upgrade_info(UpgradeResult()).moves == []


# ------------------------------------------------------------------------------------------- review fixes
def _one(refs_cell: str, text: str, key: str = "db.url") -> str:
    out = mark_upgraded_refs([row(key, refs_cell)], {NEW}, {}, moves={OLD: NEW}, final={NEW: text}.get)
    return refs(out)[0]


def test_a_placeholder_only_in_an_xml_comment_is_no_place():
    # the as-is reader (sbmig.analyze.properties.scan_xml) skips comments, so the row does too
    assert _one(f"{OLD}:33", "<!-- was ${db.url} -->\n<p value=\"x\"/>\n") == OLD + BEFORE_UPGRADE


def test_a_comment_and_a_real_line_give_the_real_line():
    assert _one(f"{OLD}:33", "<!-- uses ${db.url} -->\n<p value=\"${db.url}\"/>\n") == f"{NEW}:2"


def test_a_comment_over_three_lines_is_skipped_and_keeps_the_line_count():
    text = "<!--\n  old: ${db.url}\n  ${db.url} -->\n<p value=\"${db.url}\"/>\n"
    assert _one(f"{OLD}:33", text) == f"{NEW}:4"
    # two places named, one real line left: the count does not match, so no line is guessed
    assert _one(f"{OLD}:12, {OLD}:33", text) == NEW


def test_a_cut_cell_names_a_file_once_and_keeps_its_tail_last():
    text = "<a v=\"${db.url}\"/>\n<b v=\"${db.url}\"/>\n<c v=\"${db.url}\"/>\n"
    assert _one(f"{OLD}:12, {OLD}:40 (+1 more)", text) == f"{NEW} (+1 more)"
    assert _one(f"{OLD}:12, src/A.java:3, {OLD}:40 (+1 more)", text) == f"{NEW}, src/A.java:3 (+1 more)"


# ------------------------------------------------------------------------------------------- the read of the final file
class GitView(View):
    """HEAD as a real git tree lists it: regular files with their blob sha, a link apart (file_at gives its target)."""

    def __init__(self, files: dict[str, str], links: dict[str, str], sizes: dict[str, int]):
        super().__init__(files, [])
        self.links, self.sizes = links, sizes
        self.read_paths: list[str] = []

    def tree_entries(self, sha: str) -> dict[str, tuple[str, str]]:
        return {p: ("100644", "sha-" + p) for p in self.files}

    def file_at(self, sha: str, path: str):
        self.read_paths.append(path)
        return self.files.get(path, self.links.get(path))


def test_a_final_file_over_the_analyzers_cap_gives_the_new_path_without_a_line():
    from sbmig.analyze.properties import MAX_FILE_BYTES
    view = GitView({NEW: CTX}, {}, {"sha-" + NEW: MAX_FILE_BYTES + 1})
    read = handover._final_reader(view)
    assert read(NEW) == handover.UNREADABLE and NEW not in view.read_paths      # sized, never read
    out = mark_upgraded_refs([row("db.username", f"{OLD}:13")], {NEW}, {}, moves={OLD: NEW}, final=read)
    assert refs(out) == [NEW]
    view.sizes = {"sha-" + NEW: MAX_FILE_BYTES}
    out = mark_upgraded_refs([row("db.username", f"{OLD}:13")], {NEW}, {}, moves={OLD: NEW},
                             final=handover._final_reader(view))
    assert refs(out) == [f"{NEW}:5"]


def test_a_link_in_place_of_the_moved_file_gives_the_new_path_without_a_line():
    view = GitView({}, {NEW: "../../WebContent/WEB-INF/applicationContext.xml"}, {})
    out = mark_upgraded_refs([row("db.url", f"{OLD}:12")], {NEW}, {}, moves={OLD: NEW},
                             final=handover._final_reader(view))
    assert refs(out) == [NEW]
    # a file in no form in HEAD is gone: the original path with the marker
    out = mark_upgraded_refs([row("db.url", f"{OLD}:12")], {NEW}, {}, moves={OLD: NEW},
                             final=handover._final_reader(GitView({}, {}, {})))
    assert refs(out) == [OLD + BEFORE_UPGRADE]
