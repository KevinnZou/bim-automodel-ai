"""Explicit single-machine credential persistence in the Git-ignored .env file."""
import os
from pathlib import Path
from dotenv import dotenv_values,set_key,unset_key
from .llm_config import ModelConfig


def saved_model_config(path):
    values=dotenv_values(path) if Path(path).is_file() else {}
    if values.get('BIM_ALLOW_SERVER_KEY',os.getenv('BIM_ALLOW_SERVER_KEY','0'))!='1':return None
    key=values.get('LLM_API_KEY',os.getenv('LLM_API_KEY','')) or ''
    if not key.strip():return None
    return ModelConfig(key.strip(),values.get('LLM_MODEL') or 'deepseek-flash',
                       values.get('LLM_BASE_URL') or 'https://api.deepseek.com')


def save_model_key(path,key):
    key=key.strip()
    if not key or '\n' in key or '\r' in key:raise ValueError('Enter one non-empty API key.')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    # set_key preserves unrelated local configuration and uses atomic rewrites.
    for name,value in [('LLM_API_KEY',key),('LLM_MODEL','deepseek-flash'),
                       ('LLM_BASE_URL','https://api.deepseek.com'),('BIM_ALLOW_SERVER_KEY','1')]:
        set_key(path,name,value)
    if os.name!='nt':path.chmod(0o600)


def forget_model_key(path):
    # Clearing an unsaved personal session must not delete an unrelated CLI key.
    path=Path(path)
    if saved_model_config(path) is None:return
    if path.exists():unset_key(path,'LLM_API_KEY')
    set_key(path,'BIM_ALLOW_SERVER_KEY','0')
    if os.name!='nt':path.chmod(0o600)
