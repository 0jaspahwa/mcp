"""HTTP layer. Kept thin: it parses the body and hands it to tools.call_tool.

Tool errors come back as HTTP 200 with {"ok": false, ...}. They are answers for the
model to read, not transport failures (the same way MCP reports tool errors).
"""

import json
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse

from .store import Store
from .tools import call_tool, describe_tools

ROOT = Path(__file__).resolve().parent.parent


def create_app(data_dir=None, log_path=None) -> FastAPI:
    store = Store(data_dir or os.environ.get("DATA_DIR", ROOT / "data"),
                  log_path or os.environ.get("ACTIONS_LOG", ROOT / "actions_log.jsonl"))
    app = FastAPI(title="Alcovia assistant tools")
    app.state.store = store

    @app.get("/", include_in_schema=False)
    def test_page():
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    @app.get("/tools")
    def list_tools():
        return {"ok": True, "data": describe_tools()}

    @app.post("/reset")
    def reset():
        store.reset()
        return {"ok": True, "data": {"reset": True}}

    @app.post("/tools/{tool_name}")
    async def run_tool(tool_name: str, request: Request):
        raw = await request.body()
        try:
            payload = json.loads(raw) if raw.strip() else None
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = "not json"
        # call_tool is synchronous and runs on the event loop thread, so calls never interleave.
        return call_tool(store, tool_name, payload)

    return app


app = create_app()
