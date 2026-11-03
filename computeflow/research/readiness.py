"""Read-only development evidence audit. Never opens benchmark label files or dispatches."""
import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from computeflow.research.data import digest, file_hash
from computeflow.research.quality import load_quality
from computeflow.research.runner import verify_bundle


def summarize(directory: Path, source_root: Path) -> tuple[dict, list[dict], dict]:
    verify_bundle(directory)
    manifest = json.loads((directory / 'manifest.json').read_text())
    rows = json.loads((directory / 'observations.json').read_text())
    provenance = json.loads((directory / 'provenance.json').read_text())
    source_changed = []
    for name, expected in provenance['source_files'].items():
        path = PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('Unsafe source manifest path')
        actual = source_root / name
        if not actual.is_file() or file_hash(actual) != expected:
            source_changed.append(name)
    unknown = [r for r in rows if r['result']['budget']['usage_status'] != 'known'
               or r['result']['usage'] is None]
    violations = sum(bool(r['result']['violations']) or bool(
        r['result']['budget'].get('violations')) for r in rows)
    identities = [(r['task_id'], r['system'], r['budget_id'], r['repeat'],
                   r.get('model_id'), r.get('allowance')) for r in rows]
    report = {
        'manifest_sha256': file_hash(directory / 'manifest.json'),
        'checksums_sha256': file_hash(directory / 'checksums.json'),
        'bundle_checksums_verified': True,
        'source_manifest_consistent': digest(provenance['source_files']) ==
        provenance['source_sha256'] == manifest['source_sha256'],
        'retained_source_matches': not source_changed, 'source_changed': sorted(source_changed),
        'status': manifest['status'], 'expected_items': manifest['expected_items'],
        'observed_items': len(rows), 'manifest_count_matches': manifest['items'] == len(rows),
        'complete': manifest['status'] == 'completed' and
        len(rows) == manifest['expected_items'] == manifest['items'] and
        len(set(identities)) == len(rows),
        'dispatched_model_calls': sum(r['result']['budget']['model_calls'] for r in rows),
        'duplicate_rows': len(rows) - len(set(identities)),
        'status_counts': dict(Counter(r['result']['status'] for r in rows)),
        'split_counts': dict(Counter(r['split'] for r in rows)),
        'unknown_usage_rows': len(unknown),
        'known_token_subtotal': sum(r['result']['usage']['input_tokens'] +
            r['result']['usage']['output_tokens'] for r in rows if r not in unknown),
        'total_tokens': None if unknown else sum(r['result']['usage']['input_tokens'] +
            r['result']['usage']['output_tokens'] for r in rows),
        'unresolved_admissions': len(manifest['unresolved_admissions']),
        'uncertain_reserved_tokens': sum(r['result']['budget']['reserved_tokens'] for r in unknown),
        'reservation_violation_rows': violations,
        # Only action identities and accounting, never prompts/answers/scores.
        'usage_followup': [{'request_id': r['result']['request_id'],
                            'stop_reason': r['result']['stop_reason'],
                            'retained_tokens': r['result']['budget']['reserved_tokens'],
                            'resolution': 'Provider usage/billing evidence required; do not retry'}
                           for r in unknown],
    }
    return report, rows, manifest


def audit(collection: Path, comparison: Path, quality: Path, source_root: Path) -> dict:
    fitted, fit_rows, fit_manifest = summarize(collection, source_root)
    compared, compare_rows, compare_manifest = summarize(comparison, source_root)
    artifact = load_quality(quality)
    training = [r for r in fit_rows if r['split'] in {'train', 'calibration'}]
    fit_ids = {r['task_id'] for r in fit_rows}
    compare_ids = {r['task_id'] for r in compare_rows}
    checks = {
        'training_collection_complete': fitted['complete'],
        'training_is_development_only': all(r['split'] in {'train', 'calibration'} for r in fit_rows),
        'quality_rows_match': artifact.source_rows_sha256 == digest(training),
        'quality_dataset_matches': artifact.dataset_sha256 == fit_manifest['dataset_sha256'],
        'comparison_uses_quality': compare_manifest['quality_sha256'] == artifact.sha256,
        'task_ids_disjoint': not (fit_ids & compare_ids),
        'retained_source_consistent': all(r['retained_source_matches'] and
            r['source_manifest_consistent'] for r in (fitted, compared)),
        'comparison_complete': compared['complete'],
        'all_usage_known': not (fitted['unknown_usage_rows'] or compared['unknown_usage_rows'] or
                               fitted['unresolved_admissions'] or compared['unresolved_admissions']),
        'no_reservation_violations': not (fitted['reservation_violation_rows'] or
                                         compared['reservation_violation_rows']),
    }
    return {
        'version': 'development-readiness-v1', 'verified_at': datetime.now(UTC).isoformat(),
        'collection': fitted, 'comparison': compared, 'checks': checks,
        'quality_sha256': artifact.sha256, 'quality_file_sha256': file_hash(quality),
        'action_cells': len(artifact.action_cells),
        'supported_action_cells': sum(c.supported for c in artifact.action_cells.values()),
        'open_evidence_checks': [k for k, v in checks.items() if not v],
        'provider_calls_this_audit': 0, 'label_files_opened': 0,
        'dispatch_permitted': False, 'paper_submission_ready': False,
        'notice': 'Internal integrity audit, not independent review, quota verification, power closure, '
                  'source authentication or official-test authorization. A local frozen flag is insufficient.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('collection', 'comparison', 'quality', 'source_root', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    report = audit(args.collection, args.comparison, args.quality, args.source_root)
    with args.output.open('x') as stream:
        json.dump(report, stream, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
