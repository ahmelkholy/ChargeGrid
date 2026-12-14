# ChargeGrid

[![Tests](https://github.com/ahmelkholy/ChargeGrid/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/ahmelkholy/ChargeGrid/actions/workflows/test.yml)
[![Pages](https://github.com/ahmelkholy/ChargeGrid/actions/workflows/pages/pages-build-deployment/badge.svg?branch=main)](https://ahmelkholy.github.io/ChargeGrid/)
[![Latest tag](https://img.shields.io/github/v/tag/ahmelkholy/ChargeGrid?sort=semver&label=release)](https://github.com/ahmelkholy/ChargeGrid/tags)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://github.com/ahmelkholy/ChargeGrid/blob/main/pyproject.toml)
[![Contributions](https://img.shields.io/badge/PRs-welcome-16845B)](https://github.com/ahmelkholy/ChargeGrid/blob/main/CONTRIBUTING.md)

[Documentation](https://ahmelkholy.github.io/ChargeGrid/) · [Contributing](CONTRIBUTING.md) · [Cite ChargeGrid](#cite-chargegrid)

Model EV charging sessions under shared site limits, estimate charge time with battery taper, and check native electromagnetic transient simulations against a closed-form reference.

| Zenodo record | DOI | Discovery | License |
| --- | --- | --- | --- |
| [Preprint v1.0](https://zenodo.org/records/25197259) | [![Preprint DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25197259.svg)](https://doi.org/10.5281/zenodo.25197259) | [![OpenAIRE lookup for the preprint](https://img.shields.io/badge/OpenAIRE-lookup-0056A6)](https://explore.openaire.eu/search/result?pid=10.5281/zenodo.25197259) | [![CC BY 4.0](https://img.shields.io/badge/license-CC%20BY%204.0-176B58)](https://creativecommons.org/licenses/by/4.0/) |
| [Software v0.2.0](https://zenodo.org/records/25196632) | [![Software DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25196632.svg)](https://doi.org/10.5281/zenodo.25196632) | [![OpenAIRE lookup for the software](https://img.shields.io/badge/OpenAIRE-lookup-0056A6)](https://explore.openaire.eu/search/result?pid=10.5281/zenodo.25196632) | [![License](https://img.shields.io/github/license/ahmelkholy/ChargeGrid)](https://github.com/ahmelkholy/ChargeGrid/blob/main/LICENSE) |

## Documentation

- [Model guide](https://ahmelkholy.github.io/ChargeGrid/models.html) covers equipment limits, charging, V2G, PV, cost and emissions.
- [API reference](https://ahmelkholy.github.io/ChargeGrid/reference.html) lists constructors, parameters, defaults and results.
- [Solver guide](https://ahmelkholy.github.io/ChargeGrid/#engines) describes native installation, model inputs and numerical checks.

## Start with Python 3.10 or later

```sh
git clone https://github.com/ahmelkholy/ChargeGrid.git
cd ChargeGrid
python -m venv .venv
source .venv/bin/activate
python -m pip install .
python examples/battery.py
python examples/session.py
python examples/bidirectional.py
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`. NumPy installs with the package.

```python
from chargegrid import TaperBatterySpec, time_to_target

pack = TaperBatterySpec(60, 50, charge_efficiency=0.9)
hours = time_to_target(pack, initial_energy_kwh=12,
                       target_energy_kwh=54, requested_grid_power_kw=50)
print(f"{60 * hours:.2f} min")  # 58.06 min
```

The session simulator uses constant efficiency and separate grid, connector and battery boundaries. The taper calculation runs independently. Neither verifies network feasibility.

## Optional native checks

[![ngspice version tested](https://img.shields.io/badge/ngspice-47%20tested-19665a)](https://ahmelkholy.github.io/ChargeGrid/#engines)
[![DPsim version tested](https://img.shields.io/badge/DPsim-1.4.0%20tested-19665a)](https://ahmelkholy.github.io/ChargeGrid/#engines)

Install [ngspice](https://ngspice.sourceforge.io/download.html) on PATH or point CHARGEGRID_NGSPICE to the binary. For [DPsim](https://github.com/sogno-platform/dpsim), set CHARGEGRID_DPSIM_PYTHON to a Python executable with the dpsimpy EMT DC components. Each command needs only its own engine.

```sh
python examples/transient.py ngspice
python examples/transient.py dpsim
```

Only run trusted local models. They can execute code. Generated run folders may contain paths, source files and logs. Review before sharing. External solvers retain their own licenses.

## Cite ChargeGrid

### Preprint

Elkholy, A. M. (2026). *ChargeGrid: Reproducible checks for EV charging and native electromagnetic transients* (v1.0) [Preprint]. Zenodo. [10.5281/zenodo.25197259](https://doi.org/10.5281/zenodo.25197259) · [PDF](https://zenodo.org/records/25197259/files/ChargeGrid-preprint.pdf?download=1)

### Software

Elkholy, A. (2026). *ChargeGrid: EV charging, battery taper and native electromagnetic transients* (v0.2.0) [Software]. Zenodo. [10.5281/zenodo.25196632](https://doi.org/10.5281/zenodo.25196632).

Download the [archived source](https://zenodo.org/records/25196632) or use [CITATION.cff](CITATION.cff). The [all-versions DOI](https://doi.org/10.5281/zenodo.25196631) identifies the project across releases. Report solver versions, model inputs and time steps with your results.
