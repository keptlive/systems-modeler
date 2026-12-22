import pytest

from tests.library_auth import TOKEN


@pytest.fixture(autouse=True)
def library_write_token(monkeypatch):
    monkeypatch.setenv("SYSTEMS_MODELER_WRITE_TOKEN", TOKEN)
