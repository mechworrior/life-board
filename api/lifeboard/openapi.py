"""Export the OpenAPI schema: python -m lifeboard.openapi [OUT]."""

import json
import sys

from lifeboard.main import app


def main() -> None:
    text = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    else:
        sys.stdout.reconfigure(newline="\n")  # type: ignore[attr-defined]
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
