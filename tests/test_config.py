from __future__ import annotations

from pathlib import Path

import pytest

from archmimicry.config import ConfigError, load_config


def test_load_pilot_config(base_cfg):
    assert base_cfg.version == 1
    assert base_cfg.limits.disk_budget_bytes == 20 * 1024 ** 3
    assert len(base_cfg.strategies) >= 10
    assert set(base_cfg.limits.target_by_lang) == {"ts_js", "python", "cpp"}


def test_missing_key_is_error(tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\npaths: {}\n")
    with pytest.raises(ConfigError, match="missing required key"):
        load_config(bad)


def test_unknown_lang_group_is_error(tmp_path: Path):
    text = (Path(__file__).resolve().parents[1] / "configs" / "pilot.yaml").read_text()
    text = text.replace("lang_group: ts_js", "lang_group: rust", 1)
    bad = tmp_path / "configs" / "pilot.yaml"
    bad.parent.mkdir(parents=True)
    bad.write_text(text)
    with pytest.raises(ConfigError, match="lang_group unknown"):
        load_config(bad)
