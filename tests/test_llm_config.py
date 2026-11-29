import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from bim_automodel.llm_config import ModelConfig, model_config, model_scope
from bim_automodel.llm import request_json


def test_parallel_requests_use_own_keys_and_restore_environment(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY', 'host-private-key')
    monkeypatch.setenv('LLM_MODEL', 'host-model')
    barrier = Barrier(2)

    class Response:
        status_code = 200
        headers = {}
        def __init__(self, key): self.key = key
        def raise_for_status(self): pass
        def json(self):
            return {'choices': [{'message': {'content': json.dumps({'echo': self.key})}}]}

    def post(endpoint, **kw):
        assert endpoint == 'https://api.deepseek.com/chat/completions'
        assert kw['json']['model'] == 'deepseek-flash'
        return Response(kw['headers']['Authorization'].removeprefix('Bearer '))

    monkeypatch.setattr('bim_automodel.llm.requests.post', post)

    def run(key):
        with model_scope(ModelConfig(api_key=key)):
            barrier.wait(timeout=10)
            accepted = []
            log = request_json('Return JSON', {}, None, {}, accepted.append, 'test')
            assert model_config().api_key == key
            assert accepted == [{'echo': '[redacted]'}]
            assert key not in json.dumps(log)
        return model_config().api_key

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ['alice-private-key', 'bob-private-key']))
    assert results == ['host-private-key', 'host-private-key']
    assert model_config().api_key == 'host-private-key'


def test_empty_override_never_uses_host_key_and_exception_restores_scope(monkeypatch):
    monkeypatch.setenv('LLM_API_KEY', 'host-private-key')
    monkeypatch.setenv('LLM_MODEL', 'host-model')
    def forbidden(*args, **kwargs): raise AssertionError('must not send a request')
    monkeypatch.setattr('bim_automodel.llm.requests.post', forbidden)
    with model_scope(ModelConfig()):
        assert not model_config().configured
        assert request_json('', {}, None, {}, forbidden, 'test')[0]['status'] == 'not_run'
        try:
            with model_scope(ModelConfig(api_key='nested-key')):
                raise ValueError('test unwind')
        except ValueError:
            pass
        assert not model_config().configured
    assert model_config().api_key == 'host-private-key'
    assert 'secret' not in repr(ModelConfig(api_key='secret'))


def test_browser_key_is_personal_clearable_and_used_by_page(monkeypatch,tmp_path):
    from streamlit.testing.v1 import AppTest
    from bim_automodel.pipeline import ROOT
    from app import workspace,model_settings
    monkeypatch.setattr(model_settings,'ENV_PATH',tmp_path/'.env')
    monkeypatch.setenv('LLM_API_KEY', 'host-private-key')
    monkeypatch.delenv('BIM_ALLOW_SERVER_KEY', raising=False)
    seen = []
    original = workspace.new_model
    def inspect_page():
        seen.append(model_config())
        original()
    monkeypatch.setattr(workspace, 'new_model', inspect_page)
    ui = AppTest.from_file(ROOT / 'app/main.py').run()
    assert not ui.exception and not seen[-1].configured
    ui.text_input(key='personal_deepseek_key').set_value('alice-private-key').run()
    assert not ui.exception and seen[-1].api_key == 'alice-private-key'
    ui.radio(key='new_engine').set_value('智能辅助').run()
    assert not ui.checkbox(key='new_cloud').value
    other = AppTest.from_file(ROOT / 'app/main.py').run()
    assert not other.exception and not seen[-1].configured
    assert other.text_input(key='personal_deepseek_key').value == ''
    other.text_input(key='personal_deepseek_key').set_value('bob-private-key').run()
    assert seen[-1].api_key == 'bob-private-key'
    ui.run()
    assert seen[-1].api_key == 'alice-private-key'
    ui.button(key='clear_model_key').click().run()
    assert not ui.exception and not seen[-1].configured
    assert ui.text_input(key='personal_deepseek_key').value == ''
    other.run()
    assert seen[-1].api_key == 'bob-private-key'
