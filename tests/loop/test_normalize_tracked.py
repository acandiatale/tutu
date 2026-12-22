"""The normalisation asks git which of its sources are tracked: one `git ls-files` for the whole tree, names taken
as git lists them. A call per chunk of paths started git once per 200 paths and the planner asked again per source:
a company project with some hundred files outside its module did not get past the planning on Windows."""
from __future__ import annotations

from types import SimpleNamespace

from sbmig.loop import normalize_step as ns


class _Ws:
    def __init__(self, names: list[str]):
        self.names, self.calls = names, []

    def _git_bytes(self, *args, **kw):
        self.calls.append(args)
        return SimpleNamespace(stdout=b"\0".join(n.encode("utf-8") for n in self.names) + b"\0")


def test_one_git_call_for_any_number_of_paths():
    names = [f"DEV/html/p{i}.jsp" for i in range(1000)]
    ws = _Ws(names)
    fn = ns._tracked(ws)
    assert fn(names[:700] + ["DEV/html/absent.jsp"]) == set(names[:700])
    assert ws.calls == [("ls-files", "-z")]


def test_a_name_with_pattern_characters_is_found_by_its_name():
    ws = _Ws(["DEV/img/logo[1].gif", "DEV/img/a*b.txt", "DEV/img/logo1.gif"])
    assert ns._tracked(ws)(["DEV/img/logo[1].gif", "DEV/img/a*b.txt"]) == {"DEV/img/logo[1].gif", "DEV/img/a*b.txt"}


def test_no_list_from_git_means_nothing_is_tracked():
    class Broken:
        def _git_bytes(self, *a, **k):
            raise OSError("git is not there")
    assert ns._tracked(Broken())(["a", "b"]) == set()
