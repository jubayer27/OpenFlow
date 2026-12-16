"""Deterministic serialization of typed workflow outputs."""

from __future__ import annotations

import json
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

TextField = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
FunctionName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
SampleValue = Annotated[int, Field(ge=-(10**12), le=10**12)]


class ServiceMetadata(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    service: TextField
    owner: TextField
    version: TextField


class FunctionSampleBundle(ServiceMetadata):
    function_name: FunctionName
    sample_output: SampleValue


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("Duplicate metadata field")
        fields[key] = value
    return fields


def parse_metadata(text: str | None) -> ServiceMetadata:
    if not text or len(text) > 4_096:
        raise ValueError("Expected bounded JSON metadata")
    source = text.strip()
    fence = re.fullmatch(r"```(?:json)?[^\S\n]*\n(.*?)\n```", source, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        source = fence[1]
    return ServiceMetadata.model_validate(json.loads(source, object_pairs_hook=_unique_fields))


def parse_sample(text: str | None) -> int:
    if not text or len(text) > 4_096 or text.count("####") > 1:
        raise ValueError("Expected a single integer sample result")
    sample = text.rsplit("####", 1)[-1].strip()
    if not re.fullmatch(r"-?[0-9]{1,13}", sample) or abs(int(sample)) > 10**12:
        raise ValueError("Sample result must be a bounded integer")
    return int(sample)


def assemble_function_sample(
    metadata: ServiceMetadata | str | None, sample: str | None, function_name: str
) -> str:
    """Validate intermediate outputs and assemble without a model or answer key."""
    fields = metadata if isinstance(metadata, ServiceMetadata) else parse_metadata(metadata)
    bundle = FunctionSampleBundle(
        **fields.model_dump(),
        function_name=function_name,
        sample_output=parse_sample(sample),
    )
    return bundle.model_dump_json()
