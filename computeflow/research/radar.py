"""Explicit RADAR 2PL adaptation: local frozen features and token cost, not reproduction.

Preserves scalar configuration ability, query difficulty/discrimination and linear
scalarization. Changes: hashed text features replace the original embedding model;
positive discrimination is enforced; output reservations replace USD prices.
See the retained adaptation receipt before describing this as a published baseline.
"""
import hashlib
import math
import re
from collections import defaultdict

from computeflow.planner import plan
from computeflow.research.data import digest


def features(prompt: str, dimensions: int = 32) -> list[float]:
    values = [0.0] * dimensions
    for word in re.findall(r"[a-z]+|[0-9]+", prompt.casefold()):
        index = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % dimensions
        values[index] += 1
    norm = math.sqrt(sum(x*x for x in values)) or 1
    return [1.0] + [x/norm for x in values]


def sigmoid(z: float) -> float:
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    e = math.exp(z)
    return e / (1 + e)


def loss_gradient(samples, abilities, discrimination, difficulty):
    ga = [0.0] * len(abilities)
    gw_a = [0.0] * len(discrimination)
    gw_b = [0.0] * len(difficulty)
    loss = 0.0
    for index, x, y in samples:
        a = sum(w*v for w,v in zip(discrimination,x))
        b = sum(w*v for w,v in zip(difficulty,x))
        gap = abilities[index] - b
        z = a * gap
        loss += max(z,0) + math.log1p(math.exp(-abs(z))) - y*z
        error = sigmoid(z)-y
        ga[index] += error*a
        for j,v in enumerate(x):
            gw_a[j] += error*gap*v
            gw_b[j] -= error*a*v
    n = len(samples)
    if not n:
        raise ValueError("2PL training needs observations")
    return loss/n, [v/n for v in ga], [v/n for v in gw_a], [v/n for v in gw_b]


def fit(rows, prompts: dict[str,str], *, epochs: int = 300) -> dict:
    if not rows or any(r["split"] != "train" for r in rows):
        raise ValueError("RADAR adaptation fits training observations only")
    identities = [(r['task_id'],r['model_id'],r['allowance']) for r in rows]
    if len(set(identities)) != len(identities):
        raise ValueError("Repeated training observations cannot inflate support")
    actions = sorted({(r['model_id'],r['allowance']) for r in rows})
    indices = {a:i for i,a in enumerate(actions)}
    mean_outputs = defaultdict(list)
    samples=[]
    for r in rows:
        if r['score'] not in (0,1):
            raise ValueError("Binary scores required for fit")
        action=(r['model_id'],r['allowance'])
        samples.append((indices[action],features(prompts[r['task_id']]),r['score']))
        # This declared configuration cost exists even when a provider times out.
        # It is a reservation proxy, never imputed actual provider token usage.
        mean_outputs[action].append(r['allowance'])
    size=len(samples[0][1]); abilities=[0.0]*len(actions)
    wa=[1.0]+[0.0]*(size-1); wb=[0.0]*size
    losses=[]
    for _ in range(epochs):
        loss,ga,gwa,gwb=loss_gradient(samples,abilities,wa,wb)
        losses.append(loss)
        abilities=[max(-12,min(12,v-.5*g)) for v,g in zip(abilities,ga)]
        # Positive features and nonnegative coefficients preserve monotonic ability.
        wa=[max(.05 if j==0 else 0,v-.1*(g+.001*v))
            for j,(v,g) in enumerate(zip(wa,gwa))]
        wb=[max(-8,min(8,v-.1*(g+.001*v))) for v,g in zip(wb,gwb)]
    costs=[sum(mean_outputs[a])/len(mean_outputs[a]) for a in actions]
    return {'version':'radar-2pl-token-adaptation-v1','actions':[list(a) for a in actions],
       'abilities':abilities,'discrimination':wa,'difficulty':wb,'reserved_output_tokens':costs,
       'source_rows_sha256':digest(rows),'training_task_ids':sorted({r['task_id'] for r in rows}),
       'epochs':epochs,'initial_bce':losses[0],'final_bce':losses[-1],
       'deviations':'Local hashed features, positivity projection and output-allowance reservations rather than mean charged-token/USD cost; original paper/code/checkpoint results not reproduced'}


def select(artifact, prompt, task, budget, models, *, weight: float):
    if not 0 <= weight <= 1:
        raise ValueError('Scalarization weight must lie in [0,1]')
    x=features(prompt)
    a=sum(w*v for w,v in zip(artifact['discrimination'],x))
    b=sum(w*v for w,v in zip(artifact['difficulty'],x))
    costs=artifact['reserved_output_tokens']; low=min(costs); span=max(costs)-low
    feasible=[]
    for i,(model_id,allowance) in enumerate(artifact['actions']):
        model=next((m for m in models if m.id==model_id and m.enabled),None)
        if model is None: continue
        candidate=plan(task,budget,(model,),output_allowance=allowance)
        if candidate is None or candidate.max_output_tokens!=allowance: continue
        quality=sigmoid(a*(artifact['abilities'][i]-b))
        cost=(costs[i]-low)/span if span else 0.0
        score=weight*quality-(1-weight)*cost
        feasible.append((score,-cost,model_id,allowance,candidate))
    return max(feasible,key=lambda c:c[:4])[-1] if feasible else None
