"""
FastAPI server.

Exposes:
  GET  /api/deal/state        — current deal snapshot
  GET  /api/skills            — loaded skills (YAML -> JSON)
  GET  /api/master            — master skill (steps graph)
  POST /api/run               — start the workflow (async)
  POST /api/hitl/resolve      — approve/reject a pending HITL
  POST /api/reset             — reset deal state
  WS   /ws/events             — live event stream (replays recent history)

In production these would be distinct A2A services; here everything
runs in one process for the demo.
"""

from __future__ import annotations
import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import yaml

from events import BUS
from orchestrator import ORCH, SKILLS_DIR
from mock_data import DB


app = FastAPI(title="EF Deal Review — Agentic Demo")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


FRONTEND_DIR = Path(__file__).parent.parent / "frontend"


# -- State & metadata --------------------------------------------------------

@app.get("/api/deal/state")
async def get_state():
    return {
        "deal": DB.get_deal("D-4421"),
        "takedown": DB.get_takedown("TD-88421"),
        "assets": DB.list_assets_for_takedown("TD-88421"),
        "distribution": DB.get_takedown_distribution("TD-88421"),
    }


@app.get("/api/skills")
async def get_skills():
    out = {}
    for p in SKILLS_DIR.glob("*.yaml"):
        with p.open() as f:
            data = yaml.safe_load(f)
        out[p.stem] = data
    return out


@app.get("/api/master")
async def get_master():
    with (SKILLS_DIR / "master_skill.yaml").open() as f:
        return yaml.safe_load(f)


@app.get("/api/events")
async def get_events():
    return BUS.snapshot()


# -- Control -----------------------------------------------------------------

@app.post("/api/run")
async def run_workflow():
    if ORCH._running:
        return JSONResponse(
            {"ok": False, "error": "workflow already running"}, status_code=409
        )
    # Fire and forget — UI receives progress via WebSocket
    BUS.clear()
    asyncio.create_task(ORCH.run())
    return {"ok": True, "message": "workflow started"}


@app.post("/api/hitl/resolve")
async def resolve_hitl(request: Request):
    body = await request.json()
    action = body.get("action")
    notes = body.get("notes", "")
    if action not in ("approve", "reject"):
        return JSONResponse({"ok": False, "error": "action must be approve|reject"},
                            status_code=400)
    ORCH.resolve_hitl(action, notes)
    await BUS.emit(ORCH.state.deal_id, "hitl.resolved",
                   {"action": action, "notes": notes})
    return {"ok": True}


@app.post("/api/reset")
async def reset():
    if ORCH._running:
        return JSONResponse(
            {"ok": False, "error": "cannot reset while running"}, status_code=409
        )
    DB.reset()
    BUS.clear()
    ORCH.state.init_from_db()
    return {"ok": True}


# -- WebSocket ---------------------------------------------------------------

@app.websocket("/ws/events")
async def ws_events(ws: WebSocket):
    await ws.accept()
    q = await BUS.subscribe()
    try:
        while True:
            ev = await q.get()
            await ws.send_text(json.dumps(ev))
    except WebSocketDisconnect:
        pass
    finally:
        await BUS.unsubscribe(q)


# -- Static frontend ---------------------------------------------------------

@app.get("/")
async def index():
    return FileResponse(FRONTEND_DIR / "index.html")


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
