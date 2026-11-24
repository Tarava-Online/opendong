from pathlib import Path

import yaml
from openapi_spec_validator import validate

from app.main import create_app
from app.settings import Settings

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
PLANNED = "x-opendong-status"


def operations(spec: dict, *, planned: bool | None = None) -> set[tuple[str, str]]:
    """Operations of a spec; ``planned`` filters on the ``x-opendong-status: planned`` marker."""
    return {
        (path, method)
        for path, item in spec["paths"].items()
        for method, op in item.items()
        if method in HTTP_METHODS and (planned is None or (op.get(PLANNED) == "planned") == planned)
    }


def test_contract_is_valid_openapi_31() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    assert spec["openapi"].startswith("3.1")
    assert spec["info"]["title"] == "Open Dong API"
    assert spec["info"]["license"]["identifier"] == "AGPL-3.0-or-later"
    validate(spec)


def test_planned_marker_values() -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    for item in contract["paths"].values():
        for method, op in item.items():
            if method in HTTP_METHODS and PLANNED in op:
                assert op[PLANNED] == "planned"


def test_server_matches_contract() -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    generated = create_app(Settings(database_url="postgresql://u:p@127.0.0.1:1/db")).openapi()
    served = operations(generated)
    # Every implemented contract operation is served, and nothing else is.
    assert served == operations(contract, planned=False)
    # A planned operation must lose its marker in the change that implements it.
    assert not served & operations(contract, planned=True)
    assert generated["info"]["version"] == contract["info"]["version"]
