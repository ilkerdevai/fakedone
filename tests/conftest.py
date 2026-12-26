import pytest


@pytest.fixture(autouse=True)
def no_real_logs(tmp_path, monkeypatch):
    """Tests never read the logs of the person running them."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "no-claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-codex"))
