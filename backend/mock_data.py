"""
Mock deal data for the demo. Represents a takedown TD-88421 under
deal D-4421 for borrower "ACME Manufacturing Inc." — three assets totaling
$150,000. Two assets start with missing collateral codes to exercise the
remediation loop.
"""

from copy import deepcopy


# In-memory "Siebel" database — mutated by write tools during the demo.
# A fresh copy is loaded each time the deal is reset.

_INITIAL_STATE = {
    "deal": {
        "id": "D-4421",
        "borrower": "ACME Manufacturing Inc.",
        "type": "equipment_lease",
        "amount_total": 150000,
        "created": "2026-04-20T09:00:00Z",
    },
    "takedown": {
        "id": "TD-88421",
        "deal_id": "D-4421",
        "amount": 150000,
        "distribution_status": "Pending",
        "distribution_plan": {
            "AST-001": 45000,
            "AST-002": 60000,
            "AST-003": 45000,
        },
    },
    "assets": {
        "AST-001": {
            "id": "AST-001",
            "takedown_id": "TD-88421",
            "description": "CNC Milling Machine, Haas VF-2",
            "manufacturer": "Haas Automation",
            "serial": "HAAS-1001-2025",
            "collateral_code": "MF-1001",   # valid
            "distributed_amount": 0,
        },
        "AST-002": {
            "id": "AST-002",
            "takedown_id": "TD-88421",
            "description": "Industrial Generator, 250kW",
            "manufacturer": "Caterpillar",
            "serial": "CAT-GEN-88-2024",
            "collateral_code": "",           # missing — will trigger remediation
            "distributed_amount": 0,
        },
        "AST-003": {
            "id": "AST-003",
            "takedown_id": "TD-88421",
            "description": "Forklift, Toyota 8FG25",
            "manufacturer": "Toyota",
            "serial": "TOY-FL-8FG25-455",
            "collateral_code": "",           # missing — will trigger remediation
            "distributed_amount": 0,
        },
    },
    # Pre-populated lookups the update skill will consult for remediation values
    "lookups": {
        "collateral_codes_by_asset": {
            "AST-002": "GN-2050",
            "AST-003": "FK-3015",
        },
        "taxonomy_valid_codes": [
            "MF-1001", "MF-1002", "GN-2050", "GN-2051",
            "FK-3015", "FK-3016", "TR-4000",
        ],
    },
}


class MockSiebelDB:
    """Thread-friendly mock of the underlying system of record."""

    def __init__(self):
        self._state = deepcopy(_INITIAL_STATE)

    def reset(self):
        self._state = deepcopy(_INITIAL_STATE)

    # Read operations -----------------------------------------------------

    def get_deal(self, deal_id: str) -> dict:
        return deepcopy(self._state["deal"]) if self._state["deal"]["id"] == deal_id else None

    def get_takedown(self, takedown_id: str) -> dict:
        td = self._state["takedown"]
        return deepcopy(td) if td["id"] == takedown_id else None

    def list_assets_for_takedown(self, takedown_id: str) -> list:
        return [
            deepcopy(a) for a in self._state["assets"].values()
            if a["takedown_id"] == takedown_id
        ]

    def get_asset(self, asset_id: str) -> dict:
        a = self._state["assets"].get(asset_id)
        return deepcopy(a) if a else None

    def validate_collateral_code_taxonomy(self, code: str) -> dict:
        if not code:
            return {"code": code, "valid": False, "reason": "empty"}
        valid = code in self._state["lookups"]["taxonomy_valid_codes"]
        return {"code": code, "valid": valid,
                "reason": "ok" if valid else "not_in_taxonomy"}

    def get_takedown_distribution(self, takedown_id: str) -> dict:
        td = self._state["takedown"]
        if td["id"] != takedown_id:
            return None
        assets = self.list_assets_for_takedown(takedown_id)
        return {
            "takedown_id": takedown_id,
            "distribution_status": td["distribution_status"],
            "total_allocated": sum(a["distributed_amount"] for a in assets),
            "per_asset": {a["id"]: a["distributed_amount"] for a in assets},
        }

    def get_asset_distributed_amount(self, asset_id: str) -> float:
        a = self._state["assets"].get(asset_id)
        return a["distributed_amount"] if a else None

    def get_lookup(self, name: str):
        return deepcopy(self._state["lookups"].get(name))

    # Write operations ----------------------------------------------------

    def update_asset_field(self, asset_id: str, field: str, value,
                           idempotency_key: str = None) -> dict:
        asset = self._state["assets"].get(asset_id)
        if not asset:
            return {"ok": False, "error": f"asset {asset_id} not found"}
        old = asset.get(field)
        asset[field] = value
        return {"ok": True, "entity_id": asset_id, "field": field,
                "old_value": old, "new_value": value,
                "idempotency_key": idempotency_key}

    def set_asset_distributed_amount(self, asset_id: str, amount: float) -> dict:
        asset = self._state["assets"].get(asset_id)
        if not asset:
            return {"ok": False, "error": f"asset {asset_id} not found"}
        asset["distributed_amount"] = amount
        return {"ok": True, "entity_id": asset_id, "new_amount": amount}

    def set_takedown_distribution_status(self, takedown_id: str, status: str) -> dict:
        td = self._state["takedown"]
        if td["id"] != takedown_id:
            return {"ok": False, "error": f"takedown {takedown_id} not found"}
        td["distribution_status"] = status
        return {"ok": True, "takedown_id": takedown_id, "status": status}


# Single shared instance for the demo process
DB = MockSiebelDB()
