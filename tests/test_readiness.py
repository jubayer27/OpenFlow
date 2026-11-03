"""Readiness checks fail closed on incomplete or corrupted evidence."""
import json
from pathlib import Path

import pytest

from computeflow.research.readiness import audit, summarize
from computeflow.research.runner import seal
from tests.test_retained_artifacts import retained as retained_fixture

retained = retained_fixture


def test_audit_does_not_grant_authorization_or_export_content(retained):
    study, _, quality, collection, _ = retained
    report = audit(collection, study, quality, Path.cwd())
    assert report['checks']['training_collection_complete']
    assert report['checks']['comparison_complete']
    assert report['checks']['retained_source_consistent']
    assert report['label_files_opened'] == 0
    assert not report['dispatch_permitted'] and not report['paper_submission_ready']
    assert 'category' not in json.dumps(report)


def test_corruption_rejected_before_readiness(retained):
    study = retained[0]
    (study / 'observations.json').write_text('[]')
    with pytest.raises(ValueError, match='checksum'):
        summarize(study, Path.cwd())


def test_count_and_source_mismatch_not_complete(retained, tmp_path):
    study = retained[0]
    manifest = json.loads((study/'manifest.json').read_text())
    manifest['items'] += 1
    (study/'manifest.json').write_text(json.dumps(manifest))
    seal(study)
    report, _, _ = summarize(study, tmp_path)
    assert not report['manifest_count_matches'] and not report['complete']
    assert not report['retained_source_matches'] and report['source_changed']


def test_unknown_usage_suppresses_total_even_with_no_pending_admissions(retained):
    study = retained[0]
    rows = json.loads((study/'observations.json').read_text())
    rows[0]['result']['usage'] = None
    rows[0]['result']['budget']['usage_status'] = 'unknown'
    rows[0]['result']['budget']['reserved_tokens'] = 123
    (study/'observations.json').write_text(json.dumps(rows))
    seal(study)
    report, _, _ = summarize(study, Path.cwd())
    assert report['unresolved_admissions'] == 0
    assert report['unknown_usage_rows'] == 1 and report['total_tokens'] is None
    assert report['uncertain_reserved_tokens'] == 123
