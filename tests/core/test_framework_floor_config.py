"""`framework.min_supported_version` (docs/INTERFACES.md "v2.1z-dn"): empty by default, a version typed without quotes
is read as its text (also `upgrade.min_version` / `upgrade.version`, which failed the load before), a value without a
leading digit is a configuration error that names the key, and `config/default.yml` explains it."""
from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from sbmig.core.config import DEFAULT_CONFIG_PATH, FrameworkConfig, UpgradeConfig, load_config, number_text

COMPANY = "artifacts:\n  parent: {group_id: com.example, artifact_id: base-parent, version: 1.0.0}\n"


def _load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str):
    for var in ("SBMIG_FRAMEWORK__MIN_SUPPORTED_VERSION", "SBMIG_UPGRADE__MIN_VERSION", "SBMIG_UPGRADE__VERSION"):
        monkeypatch.delenv(var, raising=False)
    f = tmp_path / "artifacts.yml"
    f.write_text(COMPANY + body, encoding="utf-8")
    return load_config(f)


def test_the_default_is_empty(tmp_path, monkeypatch):
    assert FrameworkConfig().min_supported_version == ""
    assert _load(tmp_path, monkeypatch, "").framework.min_supported_version == ""


def test_integers_without_quotes_are_read_as_text(tmp_path, monkeypatch):
    cfg = _load(tmp_path, monkeypatch, "framework:\n  min_supported_version: 4\n"
                                       "upgrade:\n  min_version: 6\n  version: 7\n")
    assert cfg.framework.min_supported_version == "4"
    assert cfg.upgrade.min_version == "6" and cfg.upgrade.version == "7"
    cfg = _load(tmp_path, monkeypatch, 'framework:\n  min_supported_version: "4.2"\n')
    assert cfg.framework.min_supported_version == "4.2"


def test_a_boolean_is_not_a_number():
    assert number_text(True) is True and number_text(4) == "4" and number_text("x") == "x"
    for model, field in ((FrameworkConfig, "min_supported_version"), (UpgradeConfig, "min_version"),
                         (UpgradeConfig, "version")):
        with pytest.raises(ValidationError):
            model(**{field: True})


@pytest.mark.parametrize("value", ["v4", "RELEASE", "latest", "'  x4'", '"4,0"', '"[4,5)"', '"4.0.0-RELEASE"',
                                   '"1.2.3.4.5"', '"4."', '"1234567890"', '"4 .0"'])
def test_a_value_that_is_not_digits_and_dots_fails_the_load_and_names_the_key(tmp_path, monkeypatch, value):
    """A floor `below` cannot read would switch the check off for every project without a word."""
    with pytest.raises(Exception) as exc:
        _load(tmp_path, monkeypatch, f"framework:\n  min_supported_version: {value}\n")
    assert "framework.min_supported_version" in str(exc.value) and 'e.g. "2"' in str(exc.value)


@pytest.mark.parametrize("value", ['"4"', '"4.2"', '"4.2.0"', '"4.2.0.1"', '" 10.0 "', "4"])
def test_digits_and_dots_load(tmp_path, monkeypatch, value):
    cfg = _load(tmp_path, monkeypatch, f"framework:\n  min_supported_version: {value}\n")
    assert cfg.framework.min_supported_version[0].isdigit()


def test_a_key_without_a_value_is_empty(tmp_path, monkeypatch):
    cfg = _load(tmp_path, monkeypatch, "framework:\n  min_supported_version:\nupgrade:\n  min_version:\n  version:\n")
    assert cfg.framework.min_supported_version == "" and cfg.upgrade.min_version == "" and cfg.upgrade.version == ""


def test_spaces_around_the_value_are_dropped():
    assert FrameworkConfig(min_supported_version="  4 ").min_supported_version == "4"
    assert FrameworkConfig(min_supported_version="   ").min_supported_version == ""


def test_default_yml_explains_the_key_and_the_difference_to_upgrade_min_version():
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    block = text.split("\nframework:\n", 1)[1].split("\n\n", 1)[0]
    assert '  min_supported_version: ""' in block
    assert "회사 파일" in block and "비워 두면 검사하지 않는다" in block and "따옴표" in block
    assert "upgrade.min_version" in block
    up = text.split("\nupgrade:\n", 1)[1].split("\n\n", 1)[0]
    assert "framework.min_supported_version" in up


@pytest.mark.parametrize("key,body", [
    ("framework.min_supported_version", "framework:\n  min_supported_version: 4.10\n"),
    ("upgrade.min_version", "upgrade:\n  min_version: 2.0\n"),
    ("upgrade.version", "upgrade:\n  version: 6.10\n"),
])
def test_an_unquoted_decimal_fails_the_load_and_names_the_key(tmp_path, monkeypatch, key, body):
    """YAML reads 4.10 as 4.1: taking it would lower the value without a word."""
    with pytest.raises(Exception) as exc:
        _load(tmp_path, monkeypatch, body)
    assert f'{key}: write the version in quotes ("4.2")' in str(exc.value)


ENV = {"framework.min_supported_version": "SBMIG_FRAMEWORK__MIN_SUPPORTED_VERSION",
       "upgrade.min_version": "SBMIG_UPGRADE__MIN_VERSION", "upgrade.version": "SBMIG_UPGRADE__VERSION"}


def _value(cfg, key: str) -> str:
    section, name = key.split(".")
    return getattr(getattr(cfg, section), name)


@pytest.mark.parametrize("key", sorted(ENV))
@pytest.mark.parametrize("raw,want", [("4", "4"), ("4.2", "4.2"), ("4.10", "4.10"), ('"4.2"', "4.2"), ("'4.2'", "4.2"),
                                      ("4.2.1", "4.2.1"), ("", ""), (" 4.10 ", "4.10")])
def test_an_environment_variable_is_taken_as_written(tmp_path, monkeypatch, key, raw, want):
    """In an environment variable the text is the version: `4.10` stays `4.10` (a ConfigMap hands it over unquoted)."""
    for var in ENV.values():
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv(ENV[key], raw)
    f = tmp_path / "company.yml"
    f.write_text(COMPANY, encoding="utf-8")
    assert _value(load_config(f), key) == want


def test_an_environment_floor_keeps_its_format_rule(tmp_path, monkeypatch):
    monkeypatch.setenv("SBMIG_FRAMEWORK__MIN_SUPPORTED_VERSION", "abc")
    f = tmp_path / "company.yml"
    f.write_text(COMPANY, encoding="utf-8")
    with pytest.raises(Exception) as exc:
        load_config(f)
    assert "framework.min_supported_version" in str(exc.value) and "digits and dots" in str(exc.value)


def test_other_environment_values_are_still_read_as_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("SBMIG_PACKAGING_CHECK__BUDGET_SHARE", "0.35")
    f = tmp_path / "company.yml"
    f.write_text(COMPANY, encoding="utf-8")
    assert load_config(f).packaging_check.budget_share == 0.35
