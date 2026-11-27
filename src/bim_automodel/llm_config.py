"""Request-scoped model credentials; CLI retains environment configuration."""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import os


@dataclass(frozen=True)
class ModelConfig:
    api_key: str = field(default='', repr=False)
    model: str = 'deepseek-flash'
    base_url: str = 'https://api.deepseek.com'

    @property
    def configured(self):
        return bool(self.api_key and self.model)


_current: ContextVar[ModelConfig | None] = ContextVar('model_config', default=None)


def model_config():
    override = _current.get()
    if override is not None:
        # An explicitly empty browser key must never fall back to the host's key.
        return override
    return ModelConfig(os.getenv('LLM_API_KEY', ''), os.getenv('LLM_MODEL', ''),
                       os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1'))


@contextmanager
def model_scope(config):
    token = _current.set(config)
    try:
        yield config
    finally:
        _current.reset(token)
