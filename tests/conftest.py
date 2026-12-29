from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture
def tmp_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate user_data_path() to a temporary directory for every test."""
    monkeypatch.setenv("STREAMSIM_DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def event_bus():
    from core.event_bus import EventBus

    return EventBus()


@pytest.fixture
def mock_omni_client():
    client = MagicMock()
    client.analyze = AsyncMock()
    client.embed = AsyncMock(return_value=None)
    return client
