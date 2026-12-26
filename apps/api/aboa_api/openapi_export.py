"""Print the OpenAPI document: ``python -m aboa_api.openapi_export > openapi.json``.

The Control Center's typed client is generated from this file (``make openapi``); CI fails if
the committed copy is stale.
"""

import json
import sys

from aboa_api.config import ApiSettings
from aboa_api.main import create_app


def main() -> None:
    settings = ApiSettings(environment="dev", auth_mode="dev", dev_jwt_secret="x" * 32)
    spec = create_app(settings, configure_telemetry=False).openapi()
    json.dump(spec, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
