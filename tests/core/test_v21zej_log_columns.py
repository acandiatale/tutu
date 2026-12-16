"""v2.1z-ej: the console log is not cut at 80 columns when stdout is a pipe (a pod) and COLUMNS is not set.

rich takes 80 columns when its file is not a terminal; the operator's `kubectl logs … | grep 'registrants:'` then lost
the end of each long line. Only the log handler gets the wider console; a terminal and a set COLUMNS are untouched.
"""
from __future__ import annotations

import logging
import types

import pytest
import rich
from rich.logging import RichHandler

from sbmig import cli


def _fake_global(monkeypatch, terminal: bool) -> None:
    monkeypatch.setattr(rich, "get_console", lambda: types.SimpleNamespace(is_terminal=terminal))


def test_the_width_is_the_childs_width():
    from sbmig.web import worker

    assert cli.LOG_COLUMNS == 200 == int(worker.CHILD_COLUMNS)


@pytest.mark.parametrize("env", [{}, {"COLUMNS": ""}, {"COLUMNS": "   "}])
def test_not_a_terminal_and_no_columns_gives_200(monkeypatch, env):
    _fake_global(monkeypatch, terminal=False)
    console = cli._log_console(env)
    assert console is not None and console.width == 200


@pytest.mark.parametrize("terminal", [False, True])
def test_a_set_columns_wins(monkeypatch, terminal):
    _fake_global(monkeypatch, terminal=terminal)
    assert cli._log_console({"COLUMNS": "80"}) is None       # RichHandler then takes rich's console, as before


def test_a_terminal_is_untouched(monkeypatch):
    _fake_global(monkeypatch, terminal=True)
    assert cli._log_console({}) is None


def test_setup_logging_gives_the_handler_the_wide_console_on_a_pipe(monkeypatch):
    root = logging.getLogger("sbmig")
    monkeypatch.setattr(root, "handlers", [h for h in root.handlers if not isinstance(h, RichHandler)])
    monkeypatch.setattr(root, "propagate", root.propagate)
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(cli, "install_thread_dump_signal", lambda: None)
    _fake_global(monkeypatch, terminal=False)
    cli.setup_logging()
    [h] = [h for h in root.handlers if isinstance(h, RichHandler)]
    assert h.console.width == 200 and h.level == logging.INFO


def test_setup_logging_on_a_terminal_keeps_richs_console(monkeypatch):
    root = logging.getLogger("sbmig")
    monkeypatch.setattr(root, "handlers", [h for h in root.handlers if not isinstance(h, RichHandler)])
    monkeypatch.setattr(root, "propagate", root.propagate)
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(cli, "install_thread_dump_signal", lambda: None)
    sentinel = rich.get_console()
    real = rich.console.Console
    created: list = []

    class Spy(real):
        def __init__(self, *a, **kw):
            created.append(kw)
            super().__init__(*a, **kw)

    monkeypatch.setattr(rich.console, "Console", Spy)
    monkeypatch.setattr(rich, "get_console", lambda: types.SimpleNamespace(is_terminal=True))
    import rich.logging as rl
    monkeypatch.setattr(rl, "get_console", lambda: sentinel)
    cli.setup_logging()
    [h] = [h for h in root.handlers if isinstance(h, RichHandler)]
    assert h.console is sentinel and created == []


# ── no padding up to the width ───────────────────────────────────────────────────────────────────────────────────────
def test_the_wide_console_writes_through_the_trimmed_stream(monkeypatch):
    _fake_global(monkeypatch, terminal=False)
    console = cli._log_console({})
    assert isinstance(console.file, cli._TrimmedStdout)


@pytest.mark.parametrize("writes, expected", [
    (["abc   \n"], "abc\n"),
    (["abc \t \n", "def\t\n"], "abc\ndef\n"),
    (["a  b   c  \n"], "a  b   c\n"),                     # inner blanks stay
    (["\n", "   \n", "\t\n", "x\n"], "\n\n\nx\n"),         # an empty line stays, a line of blanks becomes empty
    (["abc   ", "\n"], "abc\n"),                          # held blanks dropped before a line end
    (["abc   ", "  \n"], "abc\n"),
    (["abc   ", "def\n"], "abc   def\n"),                 # nothing lost at a write boundary
    (["abc", "   ", "def  \n"], "abc   def\n"),
    (["  lead\n"], "  lead\n"),
])
def test_trailing_blanks_go_and_nothing_else(capsys, writes, expected):
    s = cli._TrimmedStdout()
    for w in writes:
        assert s.write(w) == len(w)
    s.flush()
    assert capsys.readouterr().out == expected


def test_the_stream_follows_the_current_stdout_and_says_it_is_no_terminal(monkeypatch):
    import io

    s = cli._TrimmedStdout()
    first, second = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", first)
    s.write("one  \n")
    monkeypatch.setattr("sys.stdout", second)
    s.write("two \n")
    assert first.getvalue() == "one\n" and second.getvalue() == "two\n"
    assert s.isatty() is False and s.encoding == (getattr(second, "encoding", None) or "utf-8")


def test_a_record_through_the_wide_console_has_no_padding_and_stays_masked(monkeypatch, capsys):
    from sbmig.core import scrub
    from sbmig.core.stage import stage_formatter

    secret = "made-up-secret-ej-7"
    scrub.set_output_scrubber(lambda t: t.replace(secret, "***"))
    try:
        _fake_global(monkeypatch, terminal=False)
        h = RichHandler(console=cli._log_console({}), show_path=False, markup=False, show_time=True, show_level=True)
        h.setFormatter(stage_formatter("[%(stage)s] %(message)s", datefmt=None))
        lg = logging.getLogger("sbmig.test_v21zej_log_columns")
        lg.propagate = False
        monkeypatch.setattr(lg, "level", logging.DEBUG)
        lg.addHandler(h)
        try:
            lg.warning("registrants: cannot ask the registry at 127.0.0.1:55453/sbmig as sbmig_web (InterfaceError -); "
                       "password %s; requests that need it are refused for 5s", secret)
            lg.info("registrants: ready")
        finally:
            lg.removeHandler(h)
    finally:
        scrub.set_output_scrubber(None)
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert len(lines) == 2, out
    assert all(ln == ln.rstrip(" \t") for ln in lines)
    assert "(InterfaceError -)" in lines[0] and lines[0].endswith("refused for 5s")
    assert lines[1].endswith("registrants: ready")
    assert secret not in out and "***" in lines[0]
