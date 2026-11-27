"""UI acceptance must not populate the user's modeling history."""
import pytest


@pytest.fixture(autouse=True)
def isolate_workspace_runs(tmp_path,monkeypatch):
    monkeypatch.setenv('BIM_WORKSPACE_OUTPUT_DIR',str(tmp_path/'workspace_outputs'))
