"""deploy/CHECKLIST.md is the one page the company's operator follows while deploying. It names manifest lines by
number and README parts by name; both rot silently when a manifest or the README changes. These tests pin that every
line the checklist names holds what it says, that every placeholder of the manifests the operator fills is named,
and that every quoted README part exists."""
from __future__ import annotations

import re
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
CHECKLIST = DEPLOY / "CHECKLIST.md"
README = DEPLOY / "README.md"
FILLED = ("k8s/20-configmap.yaml", "k8s/40-deployment.yaml", "k8s/81-web-job.template.yaml")
ROW = re.compile(r"^\| `([^`]+)` \| (\d+) \| `([^`]+)` \| (.+) \|$")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def _fill_section() -> str:
    return _section(_text(CHECKLIST), "\n## 1. 채울 줄")


def _rows() -> list[tuple[str, int, str]]:
    """The rows of the table of section 1: (file below deploy/, line number, the text of the third column)."""
    lines = _fill_section().splitlines()
    header = lines.index("| 파일 | 줄 | 그 줄에 있는 것 | 넣을 값 |")
    rows = []
    for line in lines[header + 2:]:
        if not line.startswith("|"):
            break
        m = ROW.match(line)
        assert m, f"a row of the table does not have the shape | `file` | number | `text` | value |: {line}"
        rows.append((m.group(1), int(m.group(2)), m.group(3)))
    assert len(rows) >= 10, rows
    return rows


def _line(rel: str, number: int) -> str:
    lines = _text(DEPLOY / rel).splitlines()
    assert 1 <= number <= len(lines), (rel, number, len(lines))
    return lines[number - 1]


def test_every_row_of_the_table_names_a_line_that_holds_its_text():
    for rel, number, text in _rows():
        assert (DEPLOY / rel).is_file(), rel
        assert text in _line(rel, number), f"{rel}:{number} does not hold `{text}`: {_line(rel, number)!r}"


def test_the_table_names_every_placeholder_line_the_operator_fills():
    """A new CHANGE_ME line in 20, 40 or 81 without a row would be found by the operator only when the pod refuses."""
    named = {(rel, number) for rel, number, _ in _rows()}
    for rel in FILLED:
        for number, line in enumerate(_text(DEPLOY / rel).splitlines(), start=1):
            if "CHANGE_ME" in line and not line.lstrip().startswith("#"):
                assert (rel, number) in named, f"{rel}:{number} holds a placeholder and no row names it: {line.strip()}"


def test_the_image_rows_are_the_four_image_lines_the_text_counts():
    images = [(rel, n) for rel, n, text in _rows() if text.startswith("image: ")]
    assert len(images) == 4 and "1 절의 네 `image:` 줄" in _text(CHECKLIST)
    assert sum(1 for rel, _ in images if rel == "k8s/40-deployment.yaml") == 3


# what each optional line the bullet names holds, read from the files: line number -> text the line must hold
OPTIONAL_40 = {36: "# serviceAccountName:", 37: "# hostAliases:", 38: "#   - {ip: CHANGE_ME_IP", 39: "# nodeSelector:",
               40: "# imagePullSecrets:"}
OPTIONAL_81 = {40: "# nodeSelector:", 41: "# nodeSelector:", 42: "# imagePullSecrets:", 43: "# hostAliases:",
               44: "#   - {ip: CHANGE_ME_IP"}


def _numbers(spec: str) -> list[int]:
    out = []
    for part in re.findall(r"(\d+)(?:~(\d+))?", spec):
        first, last = int(part[0]), int(part[1] or part[0])
        out.extend(range(first, last + 1))
    return out


def test_the_optional_lines_the_bullet_names_are_the_commented_lines_it_says():
    bullet = next(ln for ln in _fill_section().splitlines() if "필요할 때만 주석을 푸는 줄" in ln)
    m = re.search(r"40 의 (.+?), 81 의 ([\d~]+)", bullet)
    assert m, bullet
    named_40 = re.findall(r"(\d+(?:~\d+)?)\(([^)]+)\)", m.group(1))
    assert _numbers(" ".join(n for n, _ in named_40)) == sorted(OPTIONAL_40), bullet
    assert dict(named_40) == {"36": "서비스 계정", "37~38": "hostAliases", "39": "nodeSelector", "40": "imagePullSecrets"}
    assert _numbers(m.group(2)) == sorted(OPTIONAL_81), bullet
    for rel, expected in (("k8s/40-deployment.yaml", OPTIONAL_40), ("k8s/81-web-job.template.yaml", OPTIONAL_81)):
        for number, text in expected.items():
            line = _line(rel, number)
            assert line.lstrip().startswith("#"), (rel, number, line)
            assert line.lstrip().startswith(text), f"{rel}:{number} does not hold {text!r}: {line!r}"


def _readme_section(number: str) -> str:
    text = _text(README)
    start = text.index(f"\n## {number}. ")
    end = text.find("\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def _parts(section: str) -> set[str]:
    """The names a reader can find in a README section: its `###` headings and its bold lead-ins (`**name**`, with or
    without a closing full stop)."""
    headings = {m.group(1).strip() for m in re.finditer(r"^### (.+)$", section, re.M)}
    bold = {m.group(1).strip().rstrip(".") for m in re.finditer(r"\*\*([^*]+)\*\*", section)}
    return headings | bold


def test_every_quoted_readme_part_the_checklist_names_exists_in_that_section():
    refs = re.findall(r'README §(\d+) "([^"]+)"', _text(CHECKLIST))
    assert len(refs) >= 10, refs
    for number, name in refs:
        assert name in _parts(_readme_section(number)), f'README §{number} has no heading or bold lead-in "{name}"'
