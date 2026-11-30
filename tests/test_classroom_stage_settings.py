import time
import pytest
from bim_automodel.classroom import stage_settings


def test_experiment_budgets_are_opt_in_and_do_not_mutate_defaults():
    defaults={'timeout_seconds':15,'_deadline':time.monotonic()+35,'repair_associations':False}
    assert stage_settings({},'review',defaults)==defaults
    before=time.monotonic()
    result=stage_settings({'llm':{'classroom_stages':{'review':{'timeout_seconds':90,'budget_seconds':240,'repair_associations':True}}}},'review',defaults)
    assert result['timeout_seconds']==90 and result['_deadline']>=before+240
    assert not result['repair_associations'] and defaults['timeout_seconds']==15


@pytest.mark.parametrize('value',[0,901,float('nan'),True,'300'])
def test_invalid_experiment_budget_is_rejected(value):
    with pytest.raises(ValueError):
        stage_settings({'llm':{'classroom_stages':{'intake':{'budget_seconds':value}}}},'intake',{})
