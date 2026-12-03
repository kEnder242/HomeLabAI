# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import json
import os
import time
from dataclasses import asdict, dataclass, field
from enum import Enum


class SensoryMode(Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    DISABLED = "DISABLED"


# [Task 17.3] Single Source of Versioning
LAB_VERSION = "5.0.0-foyer"
_DEFAULT_INFRA_PATH = os.path.expanduser("~/Dev_Lab/HomeLabAI/config/infrastructure.json")


def get_active_model_name(infra_path: str = _DEFAULT_INFRA_PATH) -> str:
    """Resolve the active inference model display name from infrastructure.json."""
    try:
        if os.path.exists(infra_path):
            with open(infra_path, "r") as f:
                data = json.load(f)
            eng = data.get("inference_engine", {})
            mode = eng.get("mode", "moe-cuda-rpc")
            mode_key = mode.replace("-", "_")
            model_path = eng.get(mode_key, {}).get("model", "")
            if model_path:
                base = os.path.basename(model_path).replace(".gguf", "")
                for suffix in ("-UD-Q4_K_M", "-Q8_0", "-Q4_K_M"):
                    base = base.removesuffix(suffix)
                return base
            manifest = data.get("model_manifest", {})
            unified = manifest.get("local-unified-base", manifest.get("unified-base"))
            if unified:
                return unified
    except Exception:
        pass
    return "MiniCPM5-15B-A2.5B"

# [Task 4.1] V5 Common: Unified types for the Modular Suite


@dataclass
class IntentEvent:
    query: str
    source: str
    timestamp: float = field(default_factory=time.time)
    status: str = "PENDING"
    id: str = field(default_factory=lambda: os.urandom(4).hex())
    metadata: dict = field(default_factory=dict)

    def to_json(self):
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, data_str):
        data = json.loads(data_str)
        return cls(**data)


@dataclass
class NodeStatus:
    name: str
    online: bool = False
    pid: int | None = None
    vram_mib: int = 0
    role: str = ""


@dataclass
class LabStatus:
    state: str = "INIT"
    timestamp: float = field(default_factory=time.time)
    state_changed_at: float = field(default_factory=time.time)
    version: str = LAB_VERSION
    vram_used: int = 0
    vram_total: int = 0
    ram_pct: float = 0.0
    available_ram: float = 0.0  # in GB
    engine_up: bool = False
    vocal: bool = False
    sensory_mode: SensoryMode = SensoryMode.ACTIVE
    nodes: dict[str, NodeStatus] = field(default_factory=dict)
    active_intent_id: str | None = None
    recovery_level: int = 0
    recovery_in_progress: bool = False
    active_domain: str | None = None
    silicon_health: str = "UNKNOWN"
    arc_rebar_gb: float | None = None
    silicon_warnings: list[str] = field(default_factory=list)

    def __setattr__(self, name, value):
        if name == "state" and hasattr(self, "state") and self.state != value:
            super().__setattr__("state_changed_at", time.time())
        super().__setattr__(name, value)

    def to_dict(self):
        # [Task 9.7] UI Compatibility Layer (V3 -> V5 Bridge)
        vram_pct = (
            (self.vram_used / self.vram_total * 100) if self.vram_total > 0 else 0
        )
        now = time.time()
        state_duration = (
            max(0.0, now - self.state_changed_at)
            if getattr(self, "state_changed_at", 0) > 0
            else 0.0
        )

        # Discover style key
        style_key = "38637b40"  # Fallback
        try:
            workspace = os.path.expanduser("~/Dev_Lab/Portfolio_Dev")
            style_path = os.path.join(workspace, "field_notes/style.css")
            if os.path.exists(style_path):
                import hashlib

                with open(style_path, "rb") as f:
                    style_key = hashlib.md5(f.read()).hexdigest()[:8]
        except Exception:
            pass

        return {
            "state": self.state,
            "state_changed_at": getattr(self, "state_changed_at", self.timestamp),
            "state_changed_iso": time.strftime(
                "%Y-%m-%d %H:%M:%S",
                time.localtime(getattr(self, "state_changed_at", self.timestamp)),
            ),
            "state_duration_s": round(state_duration, 1),
            "status": (
                "ONLINE"
                if self.state == "OPERATIONAL"
                else (
                    "HIBERNATING (VRAM Free)"
                    if self.state == "HIBERNATING"
                    else self.state
                )
            ),
            "message": {
                # [FEAT-639] Story 97.3: Genuine per-state status strings.
                # No "Lab Hibernating" emitted for non-hibernating states.
                "OPERATIONAL": "Systems Nominal",
                "HIBERNATING": "Standby (Scale-to-Zero)",
                "MAINTENANCE": "Maintenance",
            }.get(self.state, "Lab Offline"),
            "timestamp": time.strftime("%H:%M:%S", time.localtime(self.timestamp)),
            "version": self.version,
            "vram_used": self.vram_used,
            "vram_total": self.vram_total,
            "ram_pct": self.ram_pct,
            "available_ram": self.available_ram,
            "engine_up": self.engine_up,
            "vocal": self.vocal,
            "engine_vocal": self.vocal,
            "full_lab_ready": self.vocal,
            "nodes": {k: asdict(v) for k, v in self.nodes.items()},
            "active_intent_id": self.active_intent_id,
            "active_domain": self.active_domain,
            "silicon_health": self.silicon_health,
            "arc_rebar_gb": self.arc_rebar_gb,
            "silicon_warnings": list(self.silicon_warnings),
            "vitals": {
                "mode": (
                    "DEGRADED"
                    if self.silicon_health == "DEGRADED" and self.state == "OPERATIONAL"
                    else self.state
                ),
                "model": get_active_model_name() if self.engine_up else "-",
                "vram": f"{vram_pct:.1f}%",
                "ram": f"{self.ram_pct:.1f}%",
                "intercom": "ONLINE" if self.vocal else "OFFLINE",
                "brain": "ONLINE" if self.engine_up else "OFFLINE",
                "session": self.active_intent_id or "standby",
                "style_key": style_key,
                "recovery_level": self.recovery_level,
                "recovery_in_progress": self.recovery_in_progress,
                "silicon_health": self.silicon_health,
                "arc_rebar_gb": self.arc_rebar_gb,
            },
        }
