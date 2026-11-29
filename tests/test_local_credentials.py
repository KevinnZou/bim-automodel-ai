import os
import pytest
from dotenv import dotenv_values
from streamlit.testing.v1 import AppTest
from bim_automodel.local_credentials import saved_model_config,save_model_key,forget_model_key
from bim_automodel.pipeline import ROOT


def test_saved_key_survives_fresh_read_preserves_other_settings_and_can_be_deleted(tmp_path,monkeypatch):
    monkeypatch.delenv('BIM_ALLOW_SERVER_KEY',raising=False)
    p=tmp_path/'.env';p.write_text('OTHER_SETTING=keep\n',encoding='utf-8')
    assert saved_model_config(p) is None
    save_model_key(p,' test-personal-key ')
    assert saved_model_config(p).api_key=='test-personal-key'
    assert dotenv_values(p)['OTHER_SETTING']=='keep'
    if os.name!='nt':assert p.stat().st_mode&0o777==0o600
    save_model_key(p,'replacement-personal-key')
    assert saved_model_config(p).api_key=='replacement-personal-key'
    forget_model_key(p)
    assert saved_model_config(p) is None
    assert not dotenv_values(p).get('LLM_API_KEY')
    assert dotenv_values(p)['OTHER_SETTING']=='keep'


def test_unsaved_cli_key_is_not_deleted_and_invalid_values_do_not_modify_file(tmp_path):
    p=tmp_path/'.env';p.write_text('LLM_API_KEY=cli-private\nBIM_ALLOW_SERVER_KEY=0\n',encoding='utf-8')
    original=p.read_bytes();forget_model_key(p);assert p.read_bytes()==original
    for value in ('','  ','line1\nline2'):
        with pytest.raises(ValueError):save_model_key(p,value)
        assert p.read_bytes()==original


def test_browser_save_auto_load_in_new_session_and_clear_memory(tmp_path,monkeypatch):
    from app import model_settings
    monkeypatch.setattr(model_settings,'ENV_PATH',tmp_path/'.env')
    monkeypatch.setenv('BIM_ALLOW_SERVER_KEY','0')
    original=model_settings.st.get_option
    monkeypatch.setattr(model_settings.st,'get_option',lambda key:'127.0.0.1' if key=='server.address' else original(key))
    ui=AppTest.from_file(ROOT/'app/main.py').run()
    ui.text_input(key='personal_deepseek_key').set_value('test-remembered-key').run()
    ui.button(key='save_model_key').click().run()
    assert not ui.exception
    assert saved_model_config(model_settings.ENV_PATH).api_key=='test-remembered-key'
    restarted=AppTest.from_file(ROOT/'app/main.py').run()
    assert not restarted.exception and restarted.checkbox(key='use_host_model_key').value
    assert 'test-remembered-key' not in str(restarted)
    restarted.button(key='clear_model_key').click().run()
    assert not restarted.exception and saved_model_config(model_settings.ENV_PATH) is None
    again=AppTest.from_file(ROOT/'app/main.py').run()
    assert not again.exception and again.text_input(key='personal_deepseek_key').value==''


def test_shared_backend_cannot_save_key(tmp_path,monkeypatch):
    from app import model_settings
    monkeypatch.setattr(model_settings,'ENV_PATH',tmp_path/'.env')
    monkeypatch.setenv('BIM_ALLOW_SERVER_KEY','0')
    original=model_settings.st.get_option
    monkeypatch.setattr(model_settings.st,'get_option',lambda key:'0.0.0.0' if key=='server.address' else original(key))
    save_model_key(model_settings.ENV_PATH,'test-host-saved-key')
    ui=AppTest.from_file(ROOT/'app/main.py').run()
    assert not any(c.key=='use_host_model_key' for c in ui.checkbox)
    ui.text_input(key='personal_deepseek_key').set_value('test-session-only').run()
    assert ui.button(key='save_model_key').disabled
    ui.button(key='clear_model_key').click().run()
    assert saved_model_config(model_settings.ENV_PATH).api_key=='test-host-saved-key'
