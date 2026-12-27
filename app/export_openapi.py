"""Writes the API description that the web client is generated from.

python -m app.export_openapi ../web/openapi.json
"""

import json
import sys
from pathlib import Path

from app.main import describe_api

if __name__ == "__main__":
    document = json.dumps(describe_api().openapi(), indent=2, ensure_ascii=False)
    Path(sys.argv[1]).write_text(document + "\n", encoding="utf-8")
