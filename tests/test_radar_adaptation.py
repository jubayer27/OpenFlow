"""Mathematical and evidence-boundary checks for the declared RADAR adaptation."""
import copy

import pytest

from computeflow.research.radar import features, fit, loss_gradient, sigmoid


def test_2pl_gradient_matches_finite_differences():
    samples=[(0,[1,.2],1),(1,[1,.8],0)]
    params=[[.3,-.4],[1,.1],[.2,.05]]
    _,*grads=loss_gradient(samples,*params)
    for group in range(3):
        for j in range(len(params[group])):
            plus=copy.deepcopy(params);minus=copy.deepcopy(params)
            plus[group][j]+=1e-6;minus[group][j]-=1e-6
            numerical=(loss_gradient(samples,*plus)[0]-loss_gradient(samples,*minus)[0])/2e-6
            assert grads[group][j]==pytest.approx(numerical,abs=1e-7)


def test_fit_rejects_calibration_and_duplicate_rows_and_learns_configuration_order():
    prompts={'x':'Calculate 2 plus 2','y':'Calculate 3 plus 3'}
    rows=[{'task_id':t,'split':'train','model_id':m,'allowance':512,'score':s,
       'result':{'usage':{'output_tokens':20}}} for t in prompts
       for m,s in [('weak',0),('strong',1)]]
    for invalid in [[{**rows[0],'split':'calibration'}],rows+[rows[0]]]:
        with pytest.raises(ValueError):fit(invalid,prompts)
    artifact=fit(rows,prompts)
    strong=artifact['actions'].index(['strong',512]);weak=artifact['actions'].index(['weak',512])
    assert artifact['abilities'][strong]>artifact['abilities'][weak]
    assert artifact['final_bce']<artifact['initial_bce']
    assert all(w>=0 for w in artifact['discrimination'])
    assert features('hello')==features('hello')
    assert sigmoid(1000)==1 and sigmoid(-1000)==0


def test_unknown_usage_is_not_imputed_into_radar_resource_cost():
    rows = [{'task_id':'x','split':'train','model_id':'m','allowance':512,'score':0,
             'result':{'usage':None}}]
    artifact = fit(rows, {'x':'public query'})
    assert artifact['reserved_output_tokens'] == [512]
    assert 'mean_output_tokens' not in artifact
