from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from archmimicry.config import Config, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def base_cfg() -> Config:
    return load_config(REPO_ROOT / "configs" / "pilot.yaml")


@pytest.fixture
def cfg(tmp_path: Path, base_cfg: Config) -> Config:
    paths = dataclasses.replace(
        base_cfg.paths,
        catalog_db=tmp_path / "catalog.sqlite",
        cache_dir=tmp_path / "cache",
        exports_dir=tmp_path / "exports",
        samples_dir=tmp_path / "samples",
        reports_dir=tmp_path / "reports",
    )
    return dataclasses.replace(base_cfg, root=tmp_path, paths=paths)


def repo_metadata(repo_id: int, full_name: str, **overrides):
    owner, name = full_name.split("/", 1)
    data = {
        "id": repo_id,
        "full_name": full_name,
        "owner": {"login": owner},
        "name": name,
        "html_url": f"https://github.com/{full_name}",
        "description": "web application with billing workflow",
        "language": "TypeScript",
        "default_branch": "main",
        "created_at": "2024-02-01T00:00:00Z",
        "pushed_at": "2026-11-01T00:00:00Z",
        "updated_at": "2026-11-01T00:00:00Z",
        "archived": False,
        "fork": False,
        "is_template": False,
        "mirror_url": None,
        "license": {"spdx_id": "MIT"},
        "size": 5000,
        "stargazers_count": 120,
        "forks_count": 7,
        "topics": ["saas", "nextjs"],
    }
    data.update(overrides)
    return data


@pytest.fixture
def make_repo():
    return repo_metadata
