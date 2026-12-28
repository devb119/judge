"""Write the OpenAPI contract without a database or running server.

    python -m judge_api.openapi --output frontend/src/api/generated/openapi.json

The frontend generates its TypeScript types from this file, and a unit test
fails when the committed copy drifts from the application.
"""

import argparse
import json
import sys
from pathlib import Path

from judge_api.main import create_app
from judge_api.settings import Settings


def contract() -> str:
    # Defaults only: the schema must not depend on a developer's .env.
    app = create_app(Settings(_env_file=None))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, help="File to write; stdout if omitted")
    parser.add_argument(
        "--check", action="store_true", help="Fail if --output is out of date"
    )
    args = parser.parse_args(argv)
    text = contract()
    if args.output is None:
        sys.stdout.write(text)
        return 0
    if args.check:
        current = args.output.read_text("utf-8") if args.output.exists() else ""
        if current != text:
            print(f"{args.output} is out of date; regenerate it.", file=sys.stderr)
            return 1
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, "utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
