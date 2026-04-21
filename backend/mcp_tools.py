"""
Mock MCP tool implementations.

In production these would be separate MCP servers exposing tools over
the MCP protocol. Here we provide them as Python callables that the
agent simulator invokes. The tool descriptions, parameters, and return
shapes mirror what a real MCP server would expose, so agents "discover"
tools via the ToolRegistry and their descriptions.
"""

from __future__ import annotations
import asyncio
import time
import uuid
from typing import Any, Callable
from dataclasses import dataclass, field

from mock_data import DB


@dataclass
class MCPTool:
    """A single discoverable tool an agent may invoke."""
    name: str
    description: str
    parameters: dict          # JSON-schema-ish spec
    handler: Callable         # async callable
    mutates_state: bool = False
    server: str = "unknown"   # which MCP server this tool belongs to


class ToolRegistry:
    """Holds all available tools across all MCP servers. Agents query this
    at dispatch time to learn what capabilities they have."""

    def __init__(self):
        self._tools: dict[str, MCPTool] = {}

    def register(self, tool: MCPTool):
        self._tools[tool.name] = tool

    def all_tools(self) -> list[MCPTool]:
        return list(self._tools.values())

    def read_only_tools(self) -> list[MCPTool]:
        return [t for t in self._tools.values() if not t.mutates_state]

    def get(self, name: str) -> MCPTool | None:
        return self._tools.get(name)

    def describe_for_agent(self, agent_type: str) -> list[dict]:
        """Tool descriptions tailored to what an agent type can see."""
        if agent_type == "verifier":
            tools = self.read_only_tools()
        else:
            tools = self.all_tools()
        return [
            {"name": t.name, "description": t.description,
             "parameters": t.parameters, "server": t.server}
            for t in tools
        ]


# Latency simulation — makes the demo feel real
async def _simulate_latency(ms: int = 200):
    await asyncio.sleep(ms / 1000)


# -- Siebel API MCP tools ------------------------------------------------

async def _get_takedown(takedown_id: str) -> dict:
    await _simulate_latency(150)
    td = DB.get_takedown(takedown_id)
    return {"ok": bool(td), "takedown": td}


async def _list_assets_for_takedown(takedown_id: str) -> dict:
    await _simulate_latency(220)
    assets = DB.list_assets_for_takedown(takedown_id)
    return {"ok": True, "count": len(assets),
            "asset_ids": [a["id"] for a in assets]}


async def _get_asset(asset_id: str) -> dict:
    await _simulate_latency(120)
    a = DB.get_asset(asset_id)
    return {"ok": bool(a), "asset": a}


async def _validate_collateral_code_taxonomy(code: str) -> dict:
    await _simulate_latency(80)
    return DB.validate_collateral_code_taxonomy(code)


async def _update_asset_field(asset_id: str, field: str, value: Any,
                              idempotency_key: str = None) -> dict:
    await _simulate_latency(180)
    return DB.update_asset_field(asset_id, field, value, idempotency_key)


async def _get_lookup(name: str) -> dict:
    await _simulate_latency(60)
    return {"ok": True, "lookup": DB.get_lookup(name)}


# -- Playwright Siebel MCP tools (CUA) ----------------------------------

async def _ui_navigate(url: str) -> dict:
    await _simulate_latency(400)
    return {"ok": True, "url": url, "loaded": True}


async def _ui_locate(selector: str) -> dict:
    await _simulate_latency(80)
    # Demo: any selector we declare in our CUA trajectory is "found"
    return {"ok": True, "selector": selector, "found": True}


async def _ui_click(selector: str) -> dict:
    await _simulate_latency(140)
    return {"ok": True, "selector": selector, "clicked": True}


async def _ui_type(selector: str, value: str) -> dict:
    await _simulate_latency(110)
    return {"ok": True, "selector": selector, "typed": value}


async def _ui_read_field(selector: str) -> dict:
    await _simulate_latency(80)
    # In the demo, read-back values are tracked by the CUA simulation itself.
    return {"ok": True, "selector": selector, "value": None,
            "note": "CUA simulation returns values through artifact accounting"}


async def _ui_wait_for(selector: str, timeout_ms: int = 5000) -> dict:
    await _simulate_latency(200)
    return {"ok": True, "selector": selector, "appeared": True}


async def _ui_capture_screenshot(label: str = "screenshot") -> dict:
    await _simulate_latency(120)
    path = f"/tmp/screenshots/{uuid.uuid4().hex[:8]}_{label}.png"
    return {"ok": True, "path": path, "label": label}


# NOTE: This tool is provided for the CUA demo. In production, the CUA
# path would drive real UI clicks that cascade into backend state changes.
# Here we expose a tool that mirrors those state changes so the demo's
# verifier has ground truth to confirm.
async def _ui_persist_distribution(takedown_id: str,
                                   distribution_plan: dict) -> dict:
    await _simulate_latency(220)
    # Apply the distribution to the mock DB — as if the UI triggered it
    for asset_id, amount in distribution_plan.items():
        DB.set_asset_distributed_amount(asset_id, amount)
    DB.set_takedown_distribution_status(takedown_id, "Complete")
    return {"ok": True, "takedown_id": takedown_id,
            "distribution_status": "Complete"}


# -- Validation MCP tools (read-only, verifier-only) ---------------------

async def _verify_takedown_distribution(takedown_id: str) -> dict:
    await _simulate_latency(180)
    d = DB.get_takedown_distribution(takedown_id)
    return {"ok": bool(d), "distribution": d}


async def _verify_asset_distributed_amount(asset_id: str) -> dict:
    await _simulate_latency(100)
    amt = DB.get_asset_distributed_amount(asset_id)
    return {"ok": amt is not None, "asset_id": asset_id,
            "distributed_amount": amt}


# -- Build registry ------------------------------------------------------

def build_registry() -> ToolRegistry:
    reg = ToolRegistry()

    # Siebel API MCP server
    reg.register(MCPTool(
        name="get_takedown",
        description="Retrieve a takedown record by ID. Returns takedown metadata.",
        parameters={"takedown_id": "string"},
        handler=_get_takedown,
        server="siebel-api-mcp",
    ))
    reg.register(MCPTool(
        name="list_assets_for_takedown",
        description="List all asset IDs associated with a takedown.",
        parameters={"takedown_id": "string"},
        handler=_list_assets_for_takedown,
        server="siebel-api-mcp",
    ))
    reg.register(MCPTool(
        name="get_asset",
        description="Retrieve a single asset by ID. Returns all asset fields.",
        parameters={"asset_id": "string"},
        handler=_get_asset,
        server="siebel-api-mcp",
    ))
    reg.register(MCPTool(
        name="validate_collateral_code_taxonomy",
        description="Validate a collateral code against the active taxonomy. "
                    "Returns validity and reason if invalid.",
        parameters={"code": "string"},
        handler=_validate_collateral_code_taxonomy,
        server="siebel-api-mcp",
    ))
    reg.register(MCPTool(
        name="update_asset_field",
        description="Write a new value to a single field on an asset record. "
                    "Idempotent when idempotency_key is provided.",
        parameters={"asset_id": "string", "field": "string", "value": "any",
                    "idempotency_key": "string?"},
        handler=_update_asset_field,
        mutates_state=True,
        server="siebel-api-mcp",
    ))
    reg.register(MCPTool(
        name="get_lookup",
        description="Retrieve a named deal-state lookup (e.g. taxonomy, "
                    "pre-computed mappings).",
        parameters={"name": "string"},
        handler=_get_lookup,
        server="siebel-api-mcp",
    ))

    # Playwright Siebel MCP server
    reg.register(MCPTool(
        name="ui_navigate",
        description="Navigate the browser to a Siebel URL.",
        parameters={"url": "string"},
        handler=_ui_navigate,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_locate",
        description="Locate a DOM element by selector. Returns found/not-found.",
        parameters={"selector": "string"},
        handler=_ui_locate,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_click",
        description="Click a DOM element by selector.",
        parameters={"selector": "string"},
        handler=_ui_click,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_type",
        description="Type a value into an input field selected by selector.",
        parameters={"selector": "string", "value": "string"},
        handler=_ui_type,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_read_field",
        description="Read the current value from a DOM input or label.",
        parameters={"selector": "string"},
        handler=_ui_read_field,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_wait_for",
        description="Wait for a DOM element to appear, up to timeout_ms.",
        parameters={"selector": "string", "timeout_ms": "int?"},
        handler=_ui_wait_for,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_capture_screenshot",
        description="Capture a screenshot of the current browser state. "
                    "Returns path to saved image.",
        parameters={"label": "string?"},
        handler=_ui_capture_screenshot,
        server="playwright-siebel-mcp",
    ))
    reg.register(MCPTool(
        name="ui_persist_distribution",
        description="Persist the distribution plan through the UI save flow. "
                    "Represents the final Save click in the Distribute modal.",
        parameters={"takedown_id": "string", "distribution_plan": "object"},
        handler=_ui_persist_distribution,
        mutates_state=True,
        server="playwright-siebel-mcp",
    ))

    # Validation MCP server (read-only; used by verifier)
    reg.register(MCPTool(
        name="verify_takedown_distribution",
        description="Read-only. Returns the current distribution state of a "
                    "takedown: status, total allocated, per-asset amounts.",
        parameters={"takedown_id": "string"},
        handler=_verify_takedown_distribution,
        server="siebel-validation-mcp",
    ))
    reg.register(MCPTool(
        name="verify_asset_distributed_amount",
        description="Read-only. Returns a single asset's distributed_amount.",
        parameters={"asset_id": "string"},
        handler=_verify_asset_distributed_amount,
        server="siebel-validation-mcp",
    ))

    return reg


REGISTRY = build_registry()
