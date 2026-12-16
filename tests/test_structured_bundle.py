import json

import pytest

from computeflow.structured_bundle import assemble_function_sample, parse_metadata, parse_sample


@pytest.mark.parametrize("text", [
    '{"service":"a","owner":"b","owner":"c","version":"v1"}',
    '{"service":"a","owner":2,"version":"v1"}',
    '{"service":"a","owner":"b","version":"v1","extra":true}',
])
def test_invalid_metadata_rejected(text):
    with pytest.raises(ValueError):
        parse_metadata(text)


@pytest.mark.parametrize("value", ["1.2", "explanation 4", "#### 7\n#### 8", "1000000000001"])
def test_invalid_or_ambiguous_sample_rejected(value):
    with pytest.raises(ValueError):
        parse_sample(value)


def test_assembly_keeps_version_and_numeric_type():
    result = assemble_function_sample(
        '```json\n{"service":"S","owner":"Ops","version":"v12.03"}\n```',
        "Computed example.\n#### -14", "sample_result",
    )
    data = json.loads(result)
    assert data["version"] == "v12.03"
    assert data["sample_output"] == -14
