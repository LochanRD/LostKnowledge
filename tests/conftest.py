import json
from pathlib import Path

import pytest

from lostknowledge import db
from lostknowledge.config import Config

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def cfg(tmp_path):
    c = Config.load(tmp_path / "home")
    c.ensure_dirs()
    return c


@pytest.fixture
def conn(cfg):
    c = db.connect(cfg.db_path)
    yield c
    c.close()


@pytest.fixture
def export_path():
    return FIXTURES / "likes_and_favorites.json"


@pytest.fixture
def export_doc(export_path):
    return json.loads(export_path.read_text())
