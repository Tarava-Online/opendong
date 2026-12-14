"""Check a skin directory before the apps see it: ``python -m app.skin.cli <directory>``."""

import sys
from pathlib import Path

from app.skin.loader import SkinError, load_skin


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m app.skin.cli <directory>", file=sys.stderr)
        return 2
    try:
        skin = load_skin(Path(argv[0]))
    except SkinError as exc:
        print(f"not served: {exc}", file=sys.stderr)
        return 1
    if skin is None:
        print("no skin.json: nothing is served")
        return 0
    print(f"ok: {skin.body['id']}, {skin.body['from']} to {skin.body['to']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
