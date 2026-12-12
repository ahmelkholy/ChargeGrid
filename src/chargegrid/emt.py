"""Pluggable native EMT execution, isolated from charging and power-flow state.

Backends are loaded lazily from ``chargegrid.emt_backends`` entry points or an
explicit in-process registration. Native models/plugins are trusted local code.
There is no analytic, QSTS or alternate-engine fallback after a solver failure.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from importlib import metadata
from pathlib import Path
from typing import Callable, Protocol

from .emt_models import (
    EmtArtifact,
    EmtBackendOutput,
    EmtEngineConfig,
    EmtEngineProbe,
    EmtEpisodeRequest,
    EmtEpisodeResult,
    EmtNativeSignal,
    EmtTrace,
    _token,
)


class EmtExecutionError(RuntimeError):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class EmtBackend(Protocol):
    """A backend runs the copied native model and returns real native samples."""

    def probe(self, config: EmtEngineConfig) -> EmtEngineProbe: ...

    def execute(
        self,
        request: EmtEpisodeRequest,
        output_dir: Path,
        config: EmtEngineConfig,
        probe: EmtEngineProbe,
    ) -> EmtBackendOutput: ...


_REGISTERED: dict[str, Callable[[], EmtBackend]] = {}


def register_emt_backend(name: str, factory: Callable[[], EmtBackend]) -> None:
    """Register an application-owned adapter without changing built-in code."""
    _token(name, "backend name")
    if not callable(factory):
        raise ValueError("Backend factory must be callable")
    if name in discover_emt_backends():
        raise ValueError(f"EMT backend already registered: {name}")
    _REGISTERED[name] = factory


def _entry_points():
    return metadata.entry_points(group="chargegrid.emt_backends")


def discover_emt_backends() -> tuple[str, ...]:
    """Discover names without importing optional engines or plugin modules."""
    names = ["ngspice", "dpsim", *_REGISTERED, *(p.name for p in _entry_points())]
    if len(names) != len(set(names)):
        raise ValueError("Ambiguous duplicate EMT backend entry points")
    return tuple(sorted(names))


def _backend(name: str) -> EmtBackend:
    discover_emt_backends()  # Ambiguous plugins must never override silently.
    if name == "ngspice":
        return NgspiceBackend()
    if name == "dpsim":
        return DPsimBackend()
    if name in _REGISTERED:
        return _REGISTERED[name]()
    for entry in _entry_points():
        if entry.name == name:
            return entry.load()()
    raise EmtExecutionError("unavailable", f"Unknown EMT backend: {name}")


def _json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def emt_settings_path() -> Path:
    """Platform config path; CHARGEGRID_EMT_CONFIG may select another file."""
    override = os.environ.get("CHARGEGRID_EMT_CONFIG")
    if override:
        return Path(override).expanduser()
    if os.name == "nt" and os.environ.get("APPDATA"):
        root = Path(os.environ["APPDATA"])
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return root / "chargegrid" / "emt-engines.json"


def _read_settings(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": 1, "executables": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or not isinstance(data.get("executables"), dict)
    ):
        raise ValueError("Invalid EMT engine settings schema")
    for name, executable in data["executables"].items():
        _token(name, "configured engine")
        if not isinstance(executable, str) or not executable.strip():
            raise ValueError("Configured executable must be a nonempty string")
    return data


def configure_emt_engine(
    config: EmtEngineConfig, *, settings_path: Path | None = None
) -> Path:
    """Persist a successfully probed interpreter/binary; preserve other records."""
    if not isinstance(config, EmtEngineConfig) or config.executable is None:
        raise ValueError(
            "Configuration requires an explicit engine executable/interpreter"
        )
    probe = probe_emt_engine(config)
    if (
        probe.availability not in {"found_unverified", "ready"}
        or probe.executable is None
    ):
        raise ValueError(f"Cannot configure unavailable engine: {probe.diagnostic}")
    path = Path(settings_path) if settings_path is not None else emt_settings_path()
    path = path.expanduser().absolute()
    data = _read_settings(path)
    data["executables"][config.engine] = probe.executable
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".emt-engines-",
            suffix=".json",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            file.write(json.dumps(data, indent=2, allow_nan=False) + "\n")
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def _executable(config: EmtEngineConfig, default: str, env_name: str) -> str | None:
    saved = None
    if config.executable is None and not os.environ.get(env_name):
        saved = _read_settings(emt_settings_path())["executables"].get(config.engine)
    requested = os.path.expanduser(
        config.executable or os.environ.get(env_name) or saved or default
    )
    resolved = shutil.which(requested)
    # Resolving the final symlink of venv/bin/python would invoke the base
    # interpreter and lose the installed native engine's environment.
    return os.path.abspath(resolved) if resolved else None


def probe_emt_engine(config: EmtEngineConfig | None = None) -> EmtEngineProbe:
    config = config or EmtEngineConfig()
    if not isinstance(config, EmtEngineConfig):
        raise ValueError("config must be an EmtEngineConfig")
    try:
        return _backend(config.engine).probe(config)
    except EmtExecutionError as error:
        return EmtEngineProbe(
            config.engine, error.status, None, None, (), (), str(error)
        )
    except Exception as error:
        return EmtEngineProbe(
            config.engine, "probe_failed", None, None, (), (), str(error)
        )


def _execute(
    command: list[str],
    cwd: Path,
    output_dir: Path,
    config: EmtEngineConfig,
    *,
    environment: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    launch_command, launch_cwd = command, cwd
    recorded_command = {
        "argv": command,
        "cwd": str(cwd),
        "timeout_seconds": config.timeout_seconds,
    }
    if sys.platform == "darwin":
        # subprocess's cwd option prevents its posix_spawn path. Move chdir
        # into a fresh interpreter, then replace it with the engine so the same
        # PID, environment, streams and timeout still describe engine execution.
        launch_command = [
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import os,sys; os.chdir(sys.argv[1]); "
            "os.execvpe(sys.argv[2],sys.argv[2:],os.environ)",
            str(cwd),
            *command,
        ]
        launch_cwd = None
        recorded_command["launcher"] = {
            "strategy": "posix_spawn_then_chdir_exec",
            "argv": launch_command,
            "cwd": None,
        }
    _json(
        output_dir / "command.json",
        recorded_command,
    )
    try:
        result = subprocess.run(
            launch_command,
            cwd=launch_cwd,
            env=environment,
            text=True,
            capture_output=True,
            timeout=config.timeout_seconds,
            check=False,
            shell=False,
            close_fds=sys.platform != "darwin",
        )
    except subprocess.TimeoutExpired as error:

        def decoded(value):
            return (
                value.decode("utf-8", errors="replace")
                if isinstance(value, bytes)
                else value or ""
            )

        (output_dir / "stdout.log").write_text(decoded(error.stdout), encoding="utf-8")
        (output_dir / "stderr.log").write_text(decoded(error.stderr), encoding="utf-8")
        raise EmtExecutionError(
            "timeout", "Native EMT process exceeded timeout_seconds"
        ) from error
    (output_dir / "stdout.log").write_text(result.stdout, encoding="utf-8")
    (output_dir / "stderr.log").write_text(result.stderr, encoding="utf-8")
    if result.returncode:
        raise EmtExecutionError(
            "solver_failed",
            f"Native EMT process exited {result.returncode}; inspect logs",
        )
    return result


def _copy_model(request: EmtEpisodeRequest, output_dir: Path) -> None:
    source = Path(request.model.source_dir).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError("Model source_dir must be a directory")
    model_dir = output_dir / "model"
    files = []
    for name in (request.model.entry_file, *request.model.dependencies):
        path = (source / name).resolve(strict=True)
        if not path.is_relative_to(source) or not path.is_file():
            raise ValueError(
                f"Model dependency leaves source_dir or is not a file: {name}"
            )
        target = model_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        files.append(
            {"path": name, "sha256": _hash(target), "size_bytes": target.stat().st_size}
        )
    _json(output_dir / "model_manifest.json", files)


def _validate_trace(
    raw: EmtBackendOutput, request: EmtEpisodeRequest
) -> tuple[EmtTrace, ...]:
    times = raw.time_s
    if (
        len(times) < 2
        or any(not math.isfinite(v) for v in times)
        or any(b <= a for a, b in zip(times, times[1:]))
    ):
        raise EmtExecutionError(
            "invalid_output", "Native times must be finite and strictly increasing"
        )
    tolerance = max(1e-12, request.stop_time_s * 1e-8)
    if abs(times[0]) > tolerance or abs(times[-1] - request.stop_time_s) > tolerance:
        raise EmtExecutionError(
            "incomplete_output",
            "Native trace does not cover the requested 0..stop_time_s",
        )
    signals = {s.name.lower(): s.values for s in raw.signals}
    if len(signals) != len(raw.signals):
        raise EmtExecutionError("invalid_output", "Duplicate native signal names")
    for values in signals.values():
        if len(values) != len(times) or any(not math.isfinite(v) for v in values):
            raise EmtExecutionError(
                "invalid_output", "Native signals have missing or nonfinite values"
            )
    traces = []
    for channel in request.model.channels:
        key = channel.native_signal.lower()
        if key not in signals:
            raise EmtExecutionError(
                "invalid_output", f"Missing native signal: {channel.native_signal}"
            )
        values = signals[key]
        if channel.reference_signal is not None:
            reference = signals.get(channel.reference_signal.lower())
            if reference is None:
                raise EmtExecutionError(
                    "invalid_output",
                    f"Missing reference signal: {channel.reference_signal}",
                )
            values = tuple(a - b for a, b in zip(values, reference))
        values = tuple(v * channel.scale for v in values)
        if any(not math.isfinite(v) for v in values):
            raise EmtExecutionError("invalid_output", "Nonfinite converted channel")
        traces.append(EmtTrace(channel, values))
    return tuple(traces)


def run_emt_episode(
    request: EmtEpisodeRequest,
    output_dir: str | Path,
    *,
    config: EmtEngineConfig | None = None,
) -> EmtEpisodeResult:
    """Run one native episode into a NEW artifact directory; never overwrite a run."""
    if not isinstance(request, EmtEpisodeRequest):
        raise ValueError("request must be an EmtEpisodeRequest")
    config = config or EmtEngineConfig()
    if not isinstance(config, EmtEngineConfig):
        raise ValueError("config must be an EmtEngineConfig")
    output_dir = Path(output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    _json(
        output_dir / "request.json",
        {"episode": asdict(request), "engine": asdict(config)},
    )
    probe = probe_emt_engine(config)
    _json(output_dir / "engine.json", probe.to_dict())
    status, message, times, traces, diagnostics = "completed", "", (), (), ()
    try:
        _copy_model(request, output_dir)
        if probe.availability not in {"found_unverified", "ready"}:
            raise EmtExecutionError(probe.availability, probe.diagnostic)
        if request.model.model_format not in probe.model_formats:
            raise EmtExecutionError(
                "unsupported", "Backend does not support this native model format"
            )
        missing = set(request.model.required_capabilities) - set(probe.capabilities)
        if missing:
            raise EmtExecutionError(
                "unsupported",
                f"Backend lacks requested capabilities: {sorted(missing)}",
            )
        raw = _backend(config.engine).execute(request, output_dir, config, probe)
        traces = _validate_trace(raw, request)
        times, diagnostics = raw.time_s, raw.solver_diagnostics
    except EmtExecutionError as error:
        status, message = error.status, str(error)
    except (OSError, ValueError) as error:
        status, message = "invalid_model", str(error)
    except Exception as error:
        status, message = "backend_failed", f"{type(error).__name__}: {error}"
    artifacts = tuple(
        EmtArtifact(p.relative_to(output_dir).as_posix(), _hash(p), p.stat().st_size)
        for p in sorted(output_dir.rglob("*"))
        if p.is_file() and not p.is_symlink()
    )
    result = EmtEpisodeResult(
        probe,
        request.model.model_id,
        status,
        message,
        times,
        traces,
        artifacts,
        diagnostics,
    )
    _json(output_dir / "result.json", result.to_dict())
    return result


def _signal_name(name: str) -> str:
    name = name.lower()
    return f"i({name[:-7]})" if name.endswith("#branch") else name


def read_ngspice_ascii(path: Path, *, max_bytes: int) -> EmtBackendOutput:
    """Read one real transient raw plot, preserving the native adaptive samples."""
    if not path.is_file() or path.stat().st_size > max_bytes:
        raise EmtExecutionError(
            "invalid_output", "Missing or oversized native raw file"
        )
    try:
        text = path.read_text(encoding="utf-8")
        if not text.endswith("\n"):
            raise ValueError("Native raw file ends inside a value record")
        header, body = text.split("Values:\n", 1)
        if "Flags: real" not in header or "Plotname: Transient Analysis" not in header:
            raise ValueError("Expected a real native transient plot")
        count = int(re.search(r"No\. Variables:\s*(\d+)", header)[1])
        points = int(re.search(r"No\. Points:\s*(\d+)", header)[1])
        variables = header.split("Variables:\n", 1)[1].strip().splitlines()
        if len(variables) != count or count < 2 or points < 2:
            raise ValueError("Invalid native variable/point count")
        names = []
        for index, line in enumerate(variables):
            parts = line.split()
            if len(parts) != 3 or int(parts[0]) != index:
                raise ValueError("Invalid native variable table")
            names.append(_signal_name(parts[1]))
        if names[0] != "time":
            raise ValueError("First native variable must be time")
        tokens = body.split()
        if len(tokens) != points * (count + 1):
            raise ValueError("Native sample count does not match the raw header")
        columns = [[] for _ in names]
        for row in range(points):
            offset = row * (count + 1)
            if int(tokens[offset]) != row:
                raise ValueError("Native point index is not sequential")
            for column in range(count):
                columns[column].append(float(tokens[offset + column + 1]))
        return EmtBackendOutput(
            tuple(columns[0]),
            tuple(
                EmtNativeSignal(name, tuple(values))
                for name, values in zip(names[1:], columns[1:])
            ),
        )
    except (ValueError, IndexError, TypeError, UnicodeError) as error:
        raise EmtExecutionError(
            "invalid_output", f"Invalid ngspice ASCII raw data: {error}"
        ) from error


class NgspiceBackend:
    def probe(self, config: EmtEngineConfig) -> EmtEngineProbe:
        executable = _executable(config, "ngspice", "CHARGEGRID_NGSPICE")
        formats = ("ngspice_circuit",)
        capabilities = ("passive_transient", "native_circuit_transient", "pwl_source")
        if executable is None:
            return EmtEngineProbe(
                config.engine,
                "unavailable",
                None,
                None,
                formats,
                capabilities,
                "ngspice not found; install ngspice or set executable/CHARGEGRID_NGSPICE",
            )
        result = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=min(config.timeout_seconds, 10),
            check=False,
            close_fds=sys.platform != "darwin",
        )
        version = re.search(
            r"ngspice[- ](\d+(?:\.\d+)*)", result.stdout + result.stderr, re.I
        )
        if result.returncode or version is None:
            return EmtEngineProbe(
                config.engine,
                "probe_failed",
                executable,
                None,
                formats,
                capabilities,
                "Executable did not identify as ngspice",
            )
        return EmtEngineProbe(
            config.engine,
            "found_unverified",
            executable,
            version[1],
            formats,
            capabilities,
            "Native executable found; model validation is per episode",
            executable_sha256=_hash(Path(executable)),
        )

    def execute(self, request, output_dir, config, probe):
        model_dir = output_dir / "model"
        entry = model_dir / request.model.entry_file
        text = entry.read_text(encoding="utf-8")
        managed = re.compile(
            r"^\s*\.(control|endc|tran|ac|dc|op|save|print|plot|meas|measure)\b", re.I
        )
        for name in (request.model.entry_file, *request.model.dependencies):
            for line in (model_dir / name).read_text(encoding="utf-8").splitlines():
                if managed.match(line):
                    raise ValueError(
                        "Native model must omit analysis/control/output commands managed by runner"
                    )
                if re.match(r"^\s*\.(include|inc|lib)\b", line, re.I):
                    parts = shlex.split(line)
                    if len(parts) < 2:
                        raise ValueError("Native include has no path")
                    # .lib SECTION starts a library block; .lib FILE SECTION
                    # and .include FILE read model input files.
                    if parts[0].lower() == ".lib" and len(parts) == 2:
                        continue
                    # ngspice tries the including file's directory before the
                    # simulation working directory for nested relative files.
                    including_file = model_dir / name
                    candidates = [
                        (including_file.parent / parts[1]).resolve(),
                        (entry.parent / parts[1]).resolve(),
                    ]
                    included = next(
                        (p for p in candidates if p.is_file()), candidates[0]
                    )
                    declared = {
                        (model_dir / p).resolve()
                        for p in (request.model.entry_file, *request.model.dependencies)
                    }
                    if included not in declared or not included.is_relative_to(
                        model_dir
                    ):
                        raise ValueError(
                            "Native includes must reference declared files in the copied model bundle"
                        )
        lines = [
            line
            for line in text.splitlines()
            if not re.match(r"^\s*\.end\s*$", line, re.I)
        ]
        if not lines:
            raise ValueError("Native circuit is empty")
        signals = sorted(
            {
                s
                for c in request.model.channels
                for s in (c.native_signal, c.reference_signal)
                if s is not None
            }
        )
        if any(not re.fullmatch(r"[A-Za-z0-9_@().#\[\]:+-]+", s) for s in signals):
            raise ValueError("Invalid ngspice saved signal identifier")
        method = "trap" if request.method == "trapezoidal" else "gear"
        lines.extend(
            [
                f".options method={method} maxord=2 reltol={request.relative_tolerance:.17g} "
                f"abstol={request.absolute_current_tolerance_a:.17g} "
                f"vntol={request.absolute_voltage_tolerance_v:.17g}",
                ".save " + " ".join(signals),
                f".tran {request.output_step_s:.17g} {request.stop_time_s:.17g} 0 {request.max_step_s:.17g}",
                ".end",
            ]
        )
        rendered = entry.parent / "__chargegrid_episode__.cir"
        if rendered.exists():
            raise ValueError("Reserved generated model filename already exists")
        rendered.write_text("\n".join(lines) + "\n", encoding="utf-8")
        environment = {**os.environ, "SPICE_ASCIIRAWFILE": "1"}
        _execute(
            [
                probe.executable,
                "-n",
                "-b",
                "-r",
                str(output_dir / "native.raw"),
                "-o",
                str(output_dir / "solver.log"),
                str(rendered),
            ],
            entry.parent,
            output_dir,
            config,
            environment=environment,
        )
        raw = read_ngspice_ascii(
            output_dir / "native.raw", max_bytes=config.max_output_bytes
        )
        return EmtBackendOutput(
            raw.time_s,
            raw.signals,
            (
                "Native DC operating point; native adaptive transient samples",
                "output_step_s is ngspice TSTEP, not a promise of uniform samples",
            ),
        )


class DPsimBackend:
    def probe(self, config: EmtEngineConfig) -> EmtEngineProbe:
        executable = _executable(config, sys.executable, "CHARGEGRID_DPSIM_PYTHON")
        formats = ("dpsim_python",)
        capabilities = ("passive_transient", "native_circuit_transient")
        if executable is None:
            return EmtEngineProbe(
                config.engine,
                "unavailable",
                None,
                None,
                formats,
                capabilities,
                "DPsim interpreter not found",
            )
        script = (
            "import importlib.metadata,json,hashlib,pathlib; import dpsimpy; "
            "print('EV_DPSIM='+json.dumps({'version':importlib.metadata.version('dpsim'),"
            "'emt':hasattr(dpsimpy,'emt'),"
            "'dc_components':all(hasattr(getattr(getattr(dpsimpy,'emt',None),'dc',None),n) "
            "for n in ('VoltageSource','Resistor','Inductor')),"
        )
        script += "'module_sha256':hashlib.sha256(pathlib.Path(dpsimpy.__file__).read_bytes()).hexdigest()}))"
        result = subprocess.run(
            [executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=min(config.timeout_seconds, 15),
            check=False,
            close_fds=sys.platform != "darwin",
        )
        line = next(
            (s for s in result.stdout.splitlines() if s.startswith("EV_DPSIM=")), None
        )
        if result.returncode or line is None:
            return EmtEngineProbe(
                config.engine,
                "unavailable",
                executable,
                None,
                formats,
                capabilities,
                "DPsim unavailable in selected interpreter; set CHARGEGRID_DPSIM_PYTHON or executable",
            )
        data = json.loads(line.split("=", 1)[1])
        if not data["emt"]:
            return EmtEngineProbe(
                config.engine,
                "unsupported",
                executable,
                data["version"],
                formats,
                (),
                "Selected DPsim build has no EMT module",
            )
        if data["dc_components"]:
            capabilities += ("dc_components",)
        return EmtEngineProbe(
            config.engine,
            "found_unverified",
            executable,
            data["version"],
            formats,
            capabilities,
            "DPsim EMT module found; model validation is per episode",
            executable_sha256=_hash(Path(executable)),
            native_module_sha256=data["module_sha256"],
        )

    def execute(self, request, output_dir, config, probe):
        if request.method != "trapezoidal":
            raise EmtExecutionError(
                "unsupported", "DPsim MNA adapter supports trapezoidal integration"
            )
        if request.output_step_s != request.max_step_s:
            raise EmtExecutionError(
                "unsupported",
                "DPsim adapter records every fixed step; output_step_s must equal max_step_s",
            )
        steps = request.stop_time_s / request.max_step_s
        if not math.isclose(steps, round(steps), rel_tol=0, abs_tol=1e-7):
            raise EmtExecutionError(
                "unsupported",
                "DPsim stop_time_s must be an integer number of fixed steps",
            )
        if (
            request.relative_tolerance != 1e-6
            or request.absolute_current_tolerance_a != 1e-10
            or request.absolute_voltage_tolerance_v != 1e-9
        ):
            raise EmtExecutionError(
                "unsupported",
                "DPsim fixed-step adapter cannot apply custom adaptive tolerances",
            )
        _execute(
            [
                probe.executable,
                str(Path(__file__).with_name("emt_dpsim_worker.py")),
                str(output_dir / "request.json"),
                str(output_dir),
            ],
            output_dir / "model",
            output_dir,
            config,
            environment={
                **os.environ,
                "CPS_LOG_DIR": str(output_dir),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        path = output_dir / "native.json"
        if not path.exists() or path.stat().st_size > config.max_output_bytes:
            raise EmtExecutionError(
                "invalid_output", "Missing or oversized DPsim native output"
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return EmtBackendOutput(
                tuple(data["time_s"]),
                tuple(EmtNativeSignal(k, tuple(v)) for k, v in data["signals"].items()),
                tuple(data.get("diagnostics", ())),
            )
        except (ValueError, TypeError, KeyError) as error:
            raise EmtExecutionError(
                "invalid_output", f"Invalid DPsim output: {error}"
            ) from error
