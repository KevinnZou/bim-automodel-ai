import pytest
from app.ai_status import ai_state


@pytest.mark.parametrize('allow_cloud,log,expected',[
    (False,{'status':'success','calls':[{'status':'success'}]},'local'),
    (True,{'status':'not_run','calls':[],'effective_actions':{}},'not_run'),
    (True,{'status':'failed_or_partial','calls':[{'status':'failed','http_status':402}],'effective_actions':{}},'failed'),
    (True,{'status':'failed_or_partial','calls':[{'status':'tool_calls'}]},'failed'),
    (True,{'status':'success','calls':[{'status':'success'}],'stages':{'furniture_semantics':'failed'}},'partial'),
    (True,{'status':'failed_or_partial','calls':[{'status':'success'},{'status':'failed'}]},'partial'),
    (True,{'status':'success','calls':[{'status':'failed'},{'status':'success'}],'stages':{'furniture_semantics':'not_run'}},'success'),
])
def test_actual_ai_outcome(allow_cloud,log,expected):
    assert ai_state(dict(mode='fusion',allow_cloud=allow_cloud),log)==expected
