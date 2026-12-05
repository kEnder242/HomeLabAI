# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import json
import os
import time

DATA_DIR = os.path.expanduser("~/Dev_Lab/Portfolio_Dev/field_notes/data")
CUMULATIVE_JSON_PATH = os.path.join(DATA_DIR, "cumulative_tokens.json")
STREAM_JSONL_PATH = os.path.join(DATA_DIR, "live_usage_stream.jsonl")

# Standard commercial rate ($3.00 per 1M tokens / Claude 3.5 Sonnet) & residential electricity ($0.15 / kWh)
COMMERCIAL_RATE_PER_1M = 3.00
ELECTRICITY_RATE_PER_KWH = 0.15

# Seat power profiles in Watts
POWER_PROFILES_WATTS = {
    "Apple M5 Air": 18.0,
    "Windows 4090RTX": 290.0,
    "Linux 2080ti": 85.0,
    "Cloud Swarm": 0.0,
}


def log_telemetry_event(
    source: str,
    task_title: str,
    seat: str,
    provider: str,
    model: str,
    tokens_generated: int,
    duration_seconds: float,
    raw_throughput_tok_s: float = None,
    ttft_ms: float = None,
    decode_duration_s: float = None,
    wall_throughput_tok_s: float = None,
):
    """
    [FEAT-498 / FEAT-504] Unified Telemetry Logger:
    1. Appends real-world workload events to live_usage_stream.jsonl with tier disambiguation (sovereign_local vs cloud_swarm)
    2. Updates lifetime cumulative sovereign & cloud token counters & realized ROI in cumulative_tokens.json
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tokens_generated = int(tokens_generated) if tokens_generated else 0
        raw_dur = float(duration_seconds) if duration_seconds else 0.0
        # [BKM-024] Enforce >= 1.0s floor to avoid div-0 / velocity spikes that distort chart autoscaling
        duration_seconds = max(1.0, raw_dur)

        # Determine Execution Tier (FEAT-504)
        p_lower = (provider or "").lower()
        s_lower = (seat or "").lower()
        if any(
            k in p_lower for k in ("m5", "4090", "local", "vllm", "ollama", "mlx")
        ) or any(
            k in s_lower for k in ("apple", "windows", "linux", "m5", "4090", "2080")
        ):
            tier = "sovereign_local"
            tier_display = "Sovereign Local"
        else:
            tier = "cloud_swarm"
            tier_display = "Cloud Swarm"

        # Effective workflow velocity with 1000 tok/s sanity limit
        workflow_velocity = round(tokens_generated / duration_seconds, 2)
        # [Metric 1 Standard] Hardware generation throughput must reflect pure LLM decode speed.
        # If raw_throughput_tok_s is not explicitly provided, store None (N/A) rather than falling back to macro task velocity!
        if (
            raw_throughput_tok_s is not None
            and raw_throughput_tok_s > 0
            and raw_throughput_tok_s <= 1000.0
        ):
            tp = round(raw_throughput_tok_s, 2)
        else:
            tp = None

        # [Story 116.27] TTFT + net decode window fields
        if ttft_ms is not None:
            ttft_s = round(max(0.0, float(ttft_ms) / 1000.0), 4)
        else:
            ttft_s = 0.0
        if decode_duration_s is not None:
            net_decode = round(float(decode_duration_s), 3)
        else:
            net_decode = round(max(0.0, raw_dur - ttft_s), 3)

        # 1. Append to live_usage_stream.jsonl only if duration >= 1.0s (filter sub-second div-0 anomalies)
        if raw_dur >= 1.0:
            record = {
                "timestamp": time.time(),
                "date_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                "source": source,
                "task_title": task_title,
                "seat": seat,
                "tier": tier,
                "tier_display": tier_display,
                "provider": provider,
                "model": model,
                "tokens_generated": tokens_generated,
                "duration_seconds": round(duration_seconds, 2),
                "throughput_tok_s": tp,
                "workflow_velocity_tok_s": workflow_velocity,
                "ttft_ms": round(float(ttft_ms), 2) if ttft_ms is not None else 0.0,
                "ttft_s": ttft_s,
                "decode_duration_s": net_decode,
                "decode_tok_s": tp,
                "wall_throughput_tok_s": round(float(wall_throughput_tok_s), 2) if wall_throughput_tok_s is not None else workflow_velocity,
            }
            with open(STREAM_JSONL_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")

            # [FEAT-690] Fire-and-forget push to Prometheus benchmark exporter (:8011)
            try:
                import urllib.request
                data = json.dumps(record).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:8011/push",
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=0.5) as resp:
                    pass
            except Exception:
                pass

        # 2. Update cumulative_tokens.json atomically
        _update_cumulative_totals(
            source, seat, tier, tokens_generated, duration_seconds
        )
    except Exception:
        pass


def _update_cumulative_totals(
    source: str, seat: str, tier: str, tokens_generated: int, duration_seconds: float
):
    """Atomically reads, updates, and writes cumulative_tokens.json."""
    data = {
        "last_updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "lifetime_tokens_generated": 0,
        "sovereign_tokens_generated": 0,
        "cloud_tokens_generated": 0,
        "lifetime_kwh_consumed": 0.0,
        "commercial_api_cost_usd": 0.0,
        "actual_electricity_cost_usd": 0.0,
        "net_dollars_saved_usd": 0.0,
        "percent_saved": 0.0,
        "sources": {
            "swarm_delegations": {"tokens": 0, "runs": 0},
            "web_intercom": {"tokens": 0, "runs": 0},
            "nightly_forge": {"tokens": 0, "runs": 0},
        },
        "tiers": {
            "sovereign_local": {"tokens": 0, "runs": 0},
            "cloud_swarm": {"tokens": 0, "runs": 0},
        },
    }

    if os.path.exists(CUMULATIVE_JSON_PATH):
        try:
            with open(CUMULATIVE_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            pass

    # Ensure tiers dictionary exists
    if "tiers" not in data:
        data["tiers"] = {
            "sovereign_local": {"tokens": 0, "runs": 0},
            "cloud_swarm": {"tokens": 0, "runs": 0},
        }
    if "sovereign_tokens_generated" not in data:
        data["sovereign_tokens_generated"] = data.get("lifetime_tokens_generated", 0)
    if "cloud_tokens_generated" not in data:
        data["cloud_tokens_generated"] = 0

    # Determine category
    s_lower = source.lower()
    cat = "swarm_delegations"
    if "intercom" in s_lower or "mice" in s_lower or "foyer" in s_lower:
        cat = "web_intercom"
    elif "forge" in s_lower or "scan" in s_lower or "refine" in s_lower:
        cat = "nightly_forge"

    if cat not in data["sources"]:
        data["sources"][cat] = {"tokens": 0, "runs": 0}

    data["sources"][cat]["tokens"] += tokens_generated
    data["sources"][cat]["runs"] += 1

    # Update Tier Metrics (FEAT-504)
    if tier in data["tiers"]:
        data["tiers"][tier]["tokens"] += tokens_generated
        data["tiers"][tier]["runs"] += 1
        if tier == "sovereign_local":
            data["sovereign_tokens_generated"] += tokens_generated
        else:
            data["cloud_tokens_generated"] += tokens_generated

    data["lifetime_tokens_generated"] += tokens_generated
    data["last_updated"] = time.strftime("%Y-%m-%d %H:%M:%S")

    # Power & Energy Calculation (only sovereign hardware consumes lab electricity)
    if tier == "sovereign_local":
        watts = POWER_PROFILES_WATTS.get(seat, 18.0)
        hours = duration_seconds / 3600.0
        kwh = (watts * hours) / 1000.0
        data["lifetime_kwh_consumed"] = round(
            data.get("lifetime_kwh_consumed", 0.0) + kwh, 5
        )

    # Financial Cost Comparison (calculated on sovereign tokens generated vs power)
    total_sov_mtok = (
        data.get("sovereign_tokens_generated", data["lifetime_tokens_generated"])
        / 1000000.0
    )
    comm_cost = round(total_sov_mtok * COMMERCIAL_RATE_PER_1M, 4)
    elec_cost = round(data["lifetime_kwh_consumed"] * ELECTRICITY_RATE_PER_KWH, 4)
    savings = round(max(0.0, comm_cost - elec_cost), 4)
    pct = round((savings / comm_cost * 100.0), 1) if comm_cost > 0 else 0.0

    data["commercial_api_cost_usd"] = comm_cost
    data["actual_electricity_cost_usd"] = elec_cost
    data["net_dollars_saved_usd"] = savings
    data["percent_saved"] = pct

    tmp_path = CUMULATIVE_JSON_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, CUMULATIVE_JSON_PATH)
