"""Portable constraint reports and JSON conversion."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

import numpy as np

JsonDict = dict[str, Any]


def _jsonable(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return _jsonable(float(value))
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, np.bool_):
        return bool(value)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


@dataclass(slots=True)
class ConstraintViolation:
    """Single feasibility or engineering-limit violation."""

    name: str
    magnitude: float
    limit: float | None = None
    unit: str = ""
    location: str | int | None = None
    time_index: int | None = None
    metadata: JsonDict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.magnitude < 0:
            raise ValueError("magnitude cannot be negative")

    def to_dict(self) -> JsonDict:
        return _jsonable(asdict(self))
