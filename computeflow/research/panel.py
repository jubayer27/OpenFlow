"""Versioned development response panels, with capped concurrency and no retries.

Evaluation here is held-out *development* evidence, not the protected main test.
The existing runner supplies durable admissions, reservations and external scoring.
"""
import asyncio
import json
import time
from pathlib import Path

from computeflow import live_provider
from computeflow.research.data import digest, file_hash
from computeflow.research.runner import provenance, run_study, verify_bundle, write_json


def merge(directories: list[Path], destination: Path) -> list[dict]:
    rows = []
    sources = []
    for directory in directories:
        verify_bundle(directory)
        manifest = json.loads((directory / 'manifest.json').read_text())
        if manifest['status'] != 'completed' or manifest['unresolved_admissions']:
            raise ValueError('Incomplete shards cannot become fitted or reported evidence')
        rows.extend(json.loads((directory / 'observations.json').read_text()))
        sources.append({'directory': str(directory), 'checksums_sha256': file_hash(directory / 'checksums.json')})
    identities = [(r['task_id'], r['model_id'], r['allowance']) for r in rows]
    if len(set(identities)) != len(identities):
        raise ValueError('Repeated panel actions are forbidden')
    rows.sort(key=lambda r: (r['task_id'], r['model_id'], r['allowance']))
    write_json(destination, {'rows': rows, 'rows_sha256': digest(rows), 'sources': sources})
    return rows


async def collect(root: Path, stage: str, database_url: str,
                  execution_stage: str = "collect") -> dict:
    specification = json.loads((root / 'study.json').read_text())
    if stage not in {'development', 'evaluation'}:
        raise ValueError('Unknown stage')
    if execution_stage not in {'collect', 'evaluate'}:
        raise ValueError('Unknown execution stage')
    if provenance()['source_sha256'] != specification['source_sha256']:
        raise ValueError('Source changed; preserve this panel and create a new revision')
    if stage == 'evaluation':
        freeze = json.loads((root / 'freeze.json').read_text())
        if freeze['study_sha256'] != file_hash(root / 'study.json'):
            raise ValueError('The development evaluation requires its exact selection freeze')
        if freeze['selection_sha256'] != file_hash(root / 'selection.json'):
            raise ValueError('Selected policies changed after freeze')
    # This limiter spaces starts; concurrency is independently capped by shard count.
    original = live_provider.generate
    lock = asyncio.Lock()
    last_start = 0.0
    halted = False
    count = 0
    timing_path = root / (stage + '-provider-timings.json')
    timings = json.loads(timing_path.read_text()) if timing_path.exists() else {}

    async def limited(store, model, prompt, allowance):
        nonlocal last_start, halted, count
        async with lock:
            if halted:
                raise RuntimeError('Panel halted after provider error/unknown usage; inspect admissions')
            delay = specification['minimum_start_interval_seconds'] - (time.monotonic() - last_start)
            if delay > 0:
                await asyncio.sleep(delay)
            last_start = time.monotonic()
        network_start = time.monotonic()
        observation = await original(store, model, prompt, allowance)
        timings[digest([model.id, prompt, allowance])] = {
            'provider_ms': round((time.monotonic() - network_start) * 1000, 2),
            'includes_rate_limiter_wait': False}
        write_json(timing_path, timings)
        count += 1
        unknown_usage = observation.usage is None or not observation.usage.known
        if observation.error is not None or unknown_usage:
            halted = True
        if count % 12 == 0 or halted:
            print(json.dumps({'stage': stage, 'new_calls': count, 'halted': halted,
                              'error': observation.error, 'usage_known': not unknown_usage}), flush=True)
        return observation

    live_provider.generate = limited
    directories = [root / stage / str(i) for i in range(specification['workers'])]
    try:
        receipts = await asyncio.gather(*(run_study(d / 'protocol.json', d / 'collection',
                execution_stage, database_url=database_url,
                quality_path=root / 'quality.json' if execution_stage == 'evaluate' else None,
                stop_requested=lambda: halted)
                for d in directories), return_exceptions=True)
    finally:
        live_provider.generate = original
    failures = [type(r).__name__ + ': ' + str(r) for r in receipts if isinstance(r, Exception)]
    if halted:
        failures.append('Collection halted after provider error or unknown usage; not a complete response panel')
    if failures:
        write_json(root / (stage + '-interruption.json'), {'failures': failures, 'new_calls': count,
                   'notice': 'Inspect durable admissions. No automatic redispatch of uncertain calls.'})
        raise RuntimeError('; '.join(failures))
    if execution_stage == 'evaluate':
        if any(r['status'] != 'completed' or r['unresolved_admissions'] for r in receipts):
            raise ValueError('Incomplete development policy evaluation')
        return {'stage': stage, 'new_calls': count, 'shards': receipts}
    rows = merge([d / 'collection' for d in directories], root / (stage + '.json'))
    return {'stage': stage, 'new_calls': count, 'items': len(rows), 'shards': receipts}
