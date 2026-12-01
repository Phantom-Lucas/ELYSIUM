"""Export the schema without opening a database connection or starting the app."""

import json
from pathlib import Path
from app.core import Settings
from app.main import create_app

app = create_app(
    Settings(session_secret="schema-export-only-not-a-runtime-secret-2026")
)
destination = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
destination.write_text(
    json.dumps(app.openapi(), ensure_ascii=False, indent=2), encoding="utf-8"
)
print(destination)
