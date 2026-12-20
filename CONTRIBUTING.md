# Contributing

Branch from current `main`. In a pull request, identify the affected runner or dashboard behavior, the failure case covered by tests, and any operator action required after an upgrade.

## Test without deploying

From the repository root, run the pipeline tests with Python 3.10+ and Git.

```sh
python3 -B -m unittest discover -s tests -v
```

For the dashboard, use Python 3.12 and Node 22 or newer. From the repository root run

```sh
cd dashboard
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt httpx
(cd ui && npm ci && npm run build)
.venv/bin/python -B -m unittest discover -s tests -v
```

Use disposable Git repositories and temporary state for rollback tests. Mock service and deployment operations. CI runs both suites on hosted Linux workers. It has no installation or deployment step. Document changes to operator commands in the [dashboard guide](dashboard/SETUP.md).

## Versioning

Record changes to CLI flags, configuration, artifacts and saved state under [Unreleased](CHANGELOG.md#unreleased). For a planned release, choose a major version for incompatible contracts, a minor version for compatible features or a patch version for fixes. Include upgrade and rollback steps for state changes. The dashboard's package version describes the UI build.
