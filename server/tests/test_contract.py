from pathlib import Path

import yaml
from openapi_spec_validator import validate

from app.main import create_app
from app.settings import Settings

CONTRACT = Path(__file__).resolve().parents[2] / "contract" / "openapi.yaml"
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def operations(spec: dict) -> set[tuple[str, str]]:
    return {
        (path, method)
        for path, item in spec["paths"].items()
        for method in item
        if method in HTTP_METHODS
    }


def test_contract_is_valid_openapi_31() -> None:
    spec = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    assert spec["openapi"].startswith("3.1")
    assert spec["info"]["title"] == "Open Dong API"
    assert spec["info"]["license"]["identifier"] == "AGPL-3.0-or-later"
    validate(spec)


def test_server_matches_contract() -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    generated = create_app(Settings(database_url="postgresql://u:p@127.0.0.1:1/db")).openapi()
    assert operations(generated) == operations(contract)
    assert generated["info"]["version"] == contract["info"]["version"]
