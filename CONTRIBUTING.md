# Contributing to ChargeGrid Core

Open an issue with a minimal synthetic example, expected units, observed values and package versions. For a change, fork the repository and create a topic branch. From your clone in an activated virtual environment run

```sh
python -m pip install -e . pytest build
python -m pytest -q
python -m build
python -m http.server 8000 --directory docs --bind 127.0.0.1
```

Open http://127.0.0.1:8000 to preview the docs. Tests skip absent engines. Run the relevant native example when changing a backend and report the solver version and maximum error.

Keep contributions small. Include a regression test, describe the physical assumptions and sign convention, and update the docs. Submit a pull request against main. Contributions must be yours to distribute under MIT. Use synthetic data and exclude local configuration, logs, native binaries and raw run folders. The repository ignores new file categories by default. Extend the allowlist narrowly when needed.
