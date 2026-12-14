"""Every recorded LLM answer of the replay fixtures (`fixtures/projects/*/replay/llm-*.json`) still parses to what
the parsers accepted before the K1 / K3 / K8 changes: same script text, same edits, same review verdict and issue
count. The golden file `data/replay_parse_golden.json` was written by the parsers of commit f0a2599 (hashes of the
script text and of the edits' model dumps); a new replay file must be added to it. Answers of the port step (role
`port`, fixture `fw-convert-port`) are parsed by `sbmig.port.ask.parse_answer`: status, a hash of the files, the number
of assumptions and whether a registration line was read. Answers of the step that rewrites XML bean definitions as
Java configuration (role `beanjava`, fixtures `*-beanjava` and `fw-upgrade-eclipse`) are parsed by
`sbmig.beanjava.answer.parse_answer` for the XML file their `match` names: status, a hash of the files and the names
kept with `<keep-xml>`."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from sbmig.beanjava.answer import parse_answer as parse_beanjava_answer
from sbmig.beanjava.model import XmlFile
from sbmig.fix.script_protocol import parse_script_response
from sbmig.port.ask import PortRequest, parse_answer
from sbmig.review.parse import parse_review_answer

REPO = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((Path(__file__).parent / "data" / "replay_parse_golden.json").read_text(encoding="utf-8"))
FILES = sorted((REPO / "fixtures" / "projects").glob("*/replay/llm-*.json"))


def _h(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def test_every_replay_file_is_in_the_golden_file():
    rels = {str(f.relative_to(REPO / "fixtures" / "projects")) for f in FILES}
    assert len(FILES) >= 78 and rels == set(GOLDEN)


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(REPO / "fixtures" / "projects")))
def test_a_replay_answer_parses_as_before(path: Path):
    entry = json.loads(path.read_text(encoding="utf-8"))
    want = GOLDEN[str(path.relative_to(REPO / "fixtures" / "projects"))]
    assert entry["replay_role"] == want["role"]
    if want["role"] == "port":
        p = _port_answer(entry)
        assert p.status == want["status"] and _h(p.files) == want["files"]
        assert len(p.assumptions) == want["assumptions"] and bool(p.registration) == want["registration"]
        return
    if want["role"] == "beanjava":
        p = _beanjava_answer(entry)
        assert p.status == want["status"] and _h(p.files) == want["files"] and list(p.kept) == want["kept"]
        return
    if want["role"] == "fix":
        p = parse_script_response(entry["response"])
        assert _h(p.code) == want["code"] and _h([e.model_dump() for e in p.edits]) == want["edits"]
        assert p.unclosed == [] or not want["usable"]          # nothing usable would read as cut at the token limit
    else:
        p = parse_review_answer(entry["response"], "stop")
        assert p.ok == want["ok"] and len(p.issues) == want["issues"]
        assert _h(p.script) == want["script"] and _h([e.model_dump() for e in p.edits]) == want["edits"]


def _port_answer(entry: dict):
    """A port answer parsed for the class its `match` names (`^port: <escaped FQN>$`)."""
    fqn = entry["match"][len("^port: "):-1].replace("\\.", ".")
    return parse_answer(entry["response"], PortRequest(name=fqn, path=fqn.replace(".", "/") + ".java", source=""))


def _beanjava_answer(entry: dict):
    """A beanjava answer parsed for the XML file its `match` names (`^beanjava: <escaped xml path>$`)."""
    xml = entry["match"][len("^beanjava: "):-1].replace("\\.", ".")
    return parse_beanjava_answer(entry["response"], XmlFile(path=xml, app="", module=""))
