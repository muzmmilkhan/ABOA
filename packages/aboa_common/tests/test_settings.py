import pytest

from aboa_common.settings import BaseServiceSettings


def test_defaults_to_dev() -> None:
    assert BaseServiceSettings().environment == "dev"


def test_reads_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert BaseServiceSettings().environment == "staging"


def test_rejects_unknown_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "qa")
    with pytest.raises(ValueError):
        BaseServiceSettings()
