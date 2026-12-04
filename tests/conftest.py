from __future__ import annotations

import pytest

from tender_extractor.ingest.loader import load_path
from tender_extractor.settings import Settings


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(offline=True)


@pytest.fixture(scope="session")
def gold_records(settings):
    if not settings.gold_dir.is_dir():
        pytest.skip("client sample package not present in data/gold")
    return list(load_path(settings.gold_dir))
