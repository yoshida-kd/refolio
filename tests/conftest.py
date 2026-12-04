"""Every test runs without the machine's settings file and tools: REFOLIO_CONFIG points to a file that does not
exist (unless a test writes it), and REFOLIO_HOME to an empty folder."""
import pytest


@pytest.fixture(autouse=True)
def _isolated(tmp_path_factory, monkeypatch):
    d = tmp_path_factory.mktemp("refolio_env")
    monkeypatch.setenv("REFOLIO_CONFIG", str(d / "env"))
    monkeypatch.setenv("REFOLIO_HOME", str(d / "home"))
    for k in ("REFOLIO_NDLOCR", "REFOLIO_ESRGAN", "REFOLIO_UV", "REFOLIO_AI_URL", "REFOLIO_AI_MODEL",
              "REFOLIO_AI_ALLOW", "REFOLIO_AI_TIMEOUT"):
        monkeypatch.delenv(k, raising=False)
