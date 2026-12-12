"""Solver-neutral contracts for native electrical transient episodes.

SI units only. A completed native solve is distinct from numerical validation
or equipment feasibility. Native model files and installed plugins are trusted
local code; these contracts do not make them safe for an anonymous HTTP API.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath, PureWindowsPath

from .charging_models import _identifier, _items, _number, _unique


def _token(value: str, name: str) -> None:
    _identifier(value, name)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", value):
        raise ValueError(f"{name} must be an identifier without command characters")


def _relative_file(value: str) -> None:
    _identifier(value, "model file")
    if (
        PurePosixPath(value).is_absolute()
        or PureWindowsPath(value).drive
        or "\\" in value
        or any(p in {".", ".."} for p in value.split("/"))
        or any(c in value for c in "\n\r\0")
        or "//" in value
    ):
        raise ValueError(
            "Model files must be relative paths inside source_dir, using /"
        )


@dataclass(frozen=True, slots=True)
class EmtEngineConfig:
    engine: str = "ngspice"
    executable: str | None = None
    timeout_seconds: float = 120.0
    max_output_bytes: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        _token(self.engine, "engine")
        if self.executable is not None:
            _identifier(self.executable, "executable")
        _number(self.timeout_seconds, "timeout_seconds", positive=True)
        if type(self.max_output_bytes) is not int or self.max_output_bytes < 1024:
            raise ValueError("max_output_bytes must be an integer >= 1024")


@dataclass(frozen=True, slots=True)
class EmtChannel:
    channel_id: str
    native_signal: str
    quantity: str
    unit: str
    reference: str
    positive_direction: str
    reference_signal: str | None = None
    scale: float = 1.0

    def __post_init__(self) -> None:
        _token(self.channel_id, "channel_id")
        for name in ("native_signal", "reference", "positive_direction"):
            _identifier(getattr(self, name), name)
        if self.reference_signal is not None:
            _identifier(self.reference_signal, "reference_signal")
        units = {
            "voltage": "V",
            "current": "A",
            "power": "W",
            "energy": "J",
            "state": "1",
            "angle": "rad",
            "frequency": "Hz",
        }
        if self.quantity not in units or self.unit != units[self.quantity]:
            raise ValueError("Channel quantity and SI unit do not match")
        _number(self.scale, "scale")
        if self.scale == 0:
            raise ValueError("Channel scale cannot silently discard its native signal")


@dataclass(frozen=True, slots=True)
class EmtModelSpec:
    model_id: str
    source_dir: str
    entry_file: str
    model_format: str
    channels: tuple[EmtChannel, ...]
    dependencies: tuple[str, ...] = ()
    fidelity: str = "passive_lumped"
    required_capabilities: tuple[str, ...] = ("passive_transient",)

    def __post_init__(self) -> None:
        _token(self.model_id, "model_id")
        _identifier(self.source_dir, "source_dir")
        _relative_file(self.entry_file)
        _token(self.model_format, "model_format")
        _token(self.fidelity, "fidelity")
        channels = _items(self.channels, EmtChannel, "channels")
        _unique(channels, "channel_id", "channels")
        dependencies = _items(self.dependencies, str, "dependencies", nonempty=False)
        for path in dependencies:
            _relative_file(path)
        if len(set((self.entry_file, *dependencies))) != len(dependencies) + 1:
            raise ValueError("Each native model file must be declared once")
        capabilities = _items(self.required_capabilities, str, "required_capabilities")
        for value in capabilities:
            _token(value, "capability")
        object.__setattr__(self, "channels", channels)
        object.__setattr__(self, "dependencies", dependencies)
        object.__setattr__(self, "required_capabilities", capabilities)


@dataclass(frozen=True, slots=True)
class EmtEpisodeRequest:
    model: EmtModelSpec
    stop_time_s: float
    max_step_s: float
    output_step_s: float
    relative_tolerance: float = 1e-6
    absolute_current_tolerance_a: float = 1e-10
    absolute_voltage_tolerance_v: float = 1e-9
    method: str = "trapezoidal"
    initialization: str = "native_operating_point"

    def __post_init__(self) -> None:
        if not isinstance(self.model, EmtModelSpec):
            raise ValueError("model must be an EmtModelSpec")
        for name in (
            "stop_time_s",
            "max_step_s",
            "output_step_s",
            "relative_tolerance",
            "absolute_current_tolerance_a",
            "absolute_voltage_tolerance_v",
        ):
            _number(getattr(self, name), name, positive=True)
        if self.max_step_s > self.stop_time_s or self.output_step_s > self.stop_time_s:
            raise ValueError("Time steps cannot exceed the episode duration")
        if self.relative_tolerance >= 1:
            raise ValueError("relative_tolerance must be less than 1")
        if self.method not in {"trapezoidal", "gear"}:
            raise ValueError("Unknown requested integration method")
        if self.initialization != "native_operating_point":
            raise ValueError(
                "Only declared native operating-point initialization is supported"
            )


@dataclass(frozen=True, slots=True)
class EmtEngineProbe:
    engine: str
    availability: str
    executable: str | None
    version: str | None
    model_formats: tuple[str, ...]
    capabilities: tuple[str, ...]
    diagnostic: str = ""
    license_status: str = "not_required"
    executable_sha256: str | None = None
    native_module_sha256: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EmtNativeSignal:
    name: str
    values: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class EmtBackendOutput:
    """Native samples; the common runner validates and maps them to SI channels."""

    time_s: tuple[float, ...]
    signals: tuple[EmtNativeSignal, ...]
    solver_diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EmtTrace:
    channel: EmtChannel
    values: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class EmtArtifact:
    path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class EmtEpisodeResult:
    engine: EmtEngineProbe
    model_id: str
    execution_status: str
    diagnostic: str
    time_s: tuple[float, ...] = ()
    traces: tuple[EmtTrace, ...] = ()
    artifacts: tuple[EmtArtifact, ...] = ()
    solver_diagnostics: tuple[str, ...] = ()
    validation_status: str = "not_performed"
    domain: str = "emt"

    @property
    def successful(self) -> bool:
        return self.execution_status == "completed"

    def channel(self, channel_id: str) -> EmtTrace:
        for trace in self.traces:
            if trace.channel.channel_id == channel_id:
                return trace
        raise KeyError(channel_id)

    def to_dict(self) -> dict:
        return {**asdict(self), "successful": self.successful}
