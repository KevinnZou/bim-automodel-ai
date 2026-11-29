"""UI acceptance must not populate the user's modeling history."""
import pytest


@pytest.fixture(autouse=True)
def isolate_workspace_runs(tmp_path,monkeypatch):
    monkeypatch.setenv('BIM_WORKSPACE_OUTPUT_DIR',str(tmp_path/'workspace_outputs'))
    # Tests must opt into their own mock credentials, never a developer's .env.
    monkeypatch.setenv('LLM_API_KEY','')
    monkeypatch.setenv('LLM_MODEL','')
    monkeypatch.setenv('BIM_ALLOW_SERVER_KEY','0')
    from app import model_settings
    monkeypatch.setattr(model_settings,'ENV_PATH',tmp_path/'.env')
