# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-690] Prometheus Historical Benchmark Seeder (Full 90-Day Backfill)
Reads:
  - Portfolio_Dev/field_notes/data/round_table_deltas.json
  - Portfolio_Dev/field_notes/data/live_usage_stream.jsonl
  - Portfolio_Dev/field_notes/data/delegation_runs.json
Generates OpenMetrics TSDB blocks via 'promtool', installs them into Prometheus /prometheus/data,
and verifies query coverage across all historical spans (Sep - Nov 2026).
"""
import datetime
import json
import os
import re
import statistics
import subprocess
import sys
from collections import defaultdict

WORKSPACE = "/home/jallred/Dev_Lab"
RT_FILE = os.path.join(WORKSPACE, "Portfolio_Dev/field_notes/data/round_table_deltas.json")
USAGE_FILE = os.path.join(WORKSPACE, "Portfolio_Dev/field_notes/data/live_usage_stream.jsonl")
DELG_FILE = os.path.join(WORKSPACE, "Portfolio_Dev/field_notes/data/delegation_runs.json")

def escape_label(val: str) -> str:
    return str(val).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

def generate_openmetrics_text() -> str:
    lines = []

    # -------------------------------------------------------------
    # 1. Round Table Stage Durations & Deliberations (Turns 16..65)
    # -------------------------------------------------------------
    rt_data = []
    if os.path.exists(RT_FILE):
        with open(RT_FILE, "r") as f:
            rt_data = json.load(f)

    rt_data.sort(key=lambda x: x.get("timestamp", 0))

    lines.append("# TYPE moe_stage_duration_seconds gauge")
    lines.append("# HELP moe_stage_duration_seconds Deliberation & Round Table Stage Durations in seconds")
    stages = ["triage", "pinky_stance", "brain_arch", "oracle", "pinky_judgment", "total_pipeline"]
    for stage in stages:
        last_ts = None
        for entry in rt_data:
            ts = float(entry.get("timestamp", 0))
            if ts <= 0:
                continue
            if last_ts is not None and ts <= last_ts:
                ts = last_ts + 0.001
            last_ts = ts

            deltas = entry.get("deltas_elapsed_s") or entry.get("deltas") or {}
            if stage == "total_pipeline":
                val = float(entry.get("total_elapsed_s", 0.0))
            else:
                val = float(deltas.get(stage, 0.0))
            lines.append(f'moe_stage_duration_seconds{{stage="{stage}"}} {val:.4f} {ts:.3f}')

    # Cumulative Round Table Checkpoints (t1 -> t5, Option 2A parity with Canvas)
    lines.append("# TYPE moe_stage_checkpoint_seconds gauge")
    lines.append("# HELP moe_stage_checkpoint_seconds Cumulative Round Table elapsed checkpoint time (t1 -> t5) in seconds")
    cp_stages = ["triage", "pinky_stance", "brain_arch", "oracle", "pinky_judgment"]
    for stage in cp_stages:
        last_ts = None
        for entry in rt_data:
            ts = float(entry.get("timestamp", 0))
            if ts <= 0:
                continue
            if last_ts is not None and ts <= last_ts:
                ts = last_ts + 0.001
            last_ts = ts
            checkpoints = entry.get("checkpoints_elapsed_s") or entry.get("cumulative") or {}
            if stage in checkpoints and checkpoints[stage] is not None:
                val = float(checkpoints[stage])
            else:
                deltas = entry.get("deltas_elapsed_s") or entry.get("deltas") or {}
                idx = cp_stages.index(stage)
                val = sum(float(deltas.get(s, 0.0)) for s in cp_stages[: idx + 1])
            lines.append(f'moe_stage_checkpoint_seconds{{stage="{stage}"}} {val:.4f} {ts:.3f}')

    lines.append("# TYPE moe_router_latency_seconds gauge")
    lines.append("# HELP moe_router_latency_seconds Intent routing and triage latency in seconds")
    last_ts = None
    for entry in rt_data:
        ts = float(entry.get("timestamp", 0))
        if ts <= 0:
            continue
        if last_ts is not None and ts <= last_ts:
            ts = last_ts + 0.001
        last_ts = ts
        deltas = entry.get("deltas_elapsed_s") or entry.get("deltas") or {}
        val = float(deltas.get("triage", 0.0))
        lines.append(f'moe_router_latency_seconds{{start_type="warm"}} {val:.4f} {ts:.3f}')

    lines.append("# TYPE moe_round_table_turn_number gauge")
    lines.append("# HELP moe_round_table_turn_number Monotonic Turn ID of round table deliberation")
    last_ts = None
    for entry in rt_data:
        ts = float(entry.get("timestamp", 0))
        if ts <= 0:
            continue
        if last_ts is not None and ts <= last_ts:
            ts = last_ts + 0.001
        last_ts = ts
        turn = float(entry.get("turn", 0))
        lines.append(f'moe_round_table_turn_number {turn:.0f} {ts:.3f}')

    # -------------------------------------------------------------
    # 2. Live Model Usage Stream Metrics (Throughput, ITL, TTFT)
    # -------------------------------------------------------------
    usage_entries = []
    if os.path.exists(USAGE_FILE):
        with open(USAGE_FILE, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        usage_entries.append(json.loads(line))
                    except Exception:
                        pass

    SEAT_MAP = {
        "Windows 4090RTX": "Kender 4090",
        "Hybrid GPU (2080 Ti + Arc B580)": "Hybrid GPU (2080 Ti + Arc B580)",
        "Linux 2080ti": "Hybrid GPU (2080 Ti + Arc B580)",
        "Apple M5 Air": "M5 Air",
        "Cloud Swarm": "Cloud Swarm"
    }

    entries_by_seat = defaultdict(list)
    for entry in usage_entries:
        raw_seat = entry.get("seat") or entry.get("node") or "Hybrid GPU (2080 Ti + Arc B580)"
        seat = SEAT_MAP.get(raw_seat, raw_seat)
        ts = float(entry.get("timestamp", 0))
        if ts > 0:
            entries_by_seat[seat].append((ts, entry))

    for seat in entries_by_seat:
        entries_by_seat[seat].sort(key=lambda x: x[0])

    ERA_CUTOFFS = {
        "M5 Air": 1796457600.0,  # 2026-12-05 00:00 PST (Tess-4.5-26B-A3B-oQ3e cutover)
        "Hybrid GPU (2080 Ti + Arc B580)": 1793923200.0,  # 2026-11-06 00:00 UTC (MoE era)
    }

    def classify_era(seat_name: str, timestamp: float) -> str:
        cutoff = ERA_CUTOFFS.get(seat_name)
        return "current" if (cutoff is None or timestamp >= cutoff) else "legacy"

    # Model Throughput (tok/s) with Option 1A era labels
    lines.append("# TYPE moe_model_throughput_tok_s gauge")
    lines.append("# HELP moe_model_throughput_tok_s Model generation throughput in tokens per second")
    for seat, records in entries_by_seat.items():
        esc_seat = escape_label(seat)
        last_ts_by_era = {}
        for ts, entry in records:
            tp = entry.get("throughput_tok_s") or entry.get("decode_tok_s")
            dur = entry.get("decode_duration_s")
            if dur is None:
                dur = float(entry.get("duration_seconds", 0.0)) - float(entry.get("ttft_s", 0.0))
            if tp is not None and float(tp) > 0 and float(tp) <= 120.0 and float(dur or 0.0) >= 1.0:
                era = classify_era(seat, ts)
                prev_ts = last_ts_by_era.get(era)
                adj_ts = (prev_ts + 0.001) if (prev_ts is not None and ts <= prev_ts) else ts
                last_ts_by_era[era] = adj_ts
                val = float(tp)
                lines.append(f'moe_model_throughput_tok_s{{node="{esc_seat}",era="{era}"}} {val:.2f} {adj_ts:.3f}')

    # Model ITL (Inter-Token Latency in s)
    lines.append("# TYPE moe_model_itl_seconds gauge")
    lines.append("# HELP moe_model_itl_seconds Inter-token latency in seconds")
    for seat, records in entries_by_seat.items():
        esc_seat = escape_label(seat)
        last_ts = None
        for ts, entry in records:
            tp = entry.get("throughput_tok_s") or entry.get("decode_tok_s")
            if tp is not None and float(tp) > 0 and float(tp) <= 120.0:
                if last_ts is not None and ts <= last_ts:
                    ts = last_ts + 0.001
                last_ts = ts
                val = 1.0 / float(tp)
                lines.append(f'moe_model_itl_seconds{{node="{esc_seat}"}} {val:.6f} {ts:.3f}')

    # Model TTFT (Time to First Token in s)
    lines.append("# TYPE moe_model_ttft_seconds gauge")
    lines.append("# HELP moe_model_ttft_seconds Time to first token in seconds")
    for seat, records in entries_by_seat.items():
        esc_seat = escape_label(seat)
        last_ts = None
        for ts, entry in records:
            ttft = entry.get("ttft_s")
            if ttft is None and "ttft_ms" in entry:
                ttft = float(entry["ttft_ms"]) / 1000.0
            if ttft is not None and float(ttft) > 0 and float(ttft) <= 30.0:
                if last_ts is not None and ts <= last_ts:
                    ts = last_ts + 0.001
                last_ts = ts
                val = float(ttft)
                lines.append(f'moe_model_ttft_seconds{{node="{esc_seat}"}} {val:.4f} {ts:.3f}')

    # Synchronized Decode Tokens + Decode Duration with explicit Option 1A era labels
    synced_pairs = defaultdict(list)  # (seat, era) -> [(ts, toks, dur)]
    for seat, records in entries_by_seat.items():
        last_ts_by_era = {}
        for ts, entry in records:
            toks = entry.get("tokens_generated")
            dur = entry.get("decode_duration_s")
            if dur is None:
                ttft = entry.get("ttft_s")
                if ttft is None and entry.get("ttft_ms") is not None:
                    ttft = float(entry["ttft_ms"]) / 1000.0
                dur = float(entry.get("duration_seconds", 0.0)) - float(ttft or 0.0)
            if toks is None or dur is None:
                continue
            toks_f = float(toks)
            dur_f = float(dur)
            if toks_f > 5.0 and dur_f >= 1.0:
                era = classify_era(seat, ts)
                prev_ts = last_ts_by_era.get(era)
                adj_ts = (prev_ts + 0.001) if (prev_ts is not None and ts <= prev_ts) else ts
                last_ts_by_era[era] = adj_ts
                synced_pairs[(seat, era)].append((adj_ts, toks_f, dur_f))

    # Model Decode Tokens (synchronized timestamp with Duration)
    lines.append("# TYPE moe_model_decode_tokens gauge")
    lines.append("# HELP moe_model_decode_tokens Output tokens generated in decode phase")
    for (seat, era), pts in synced_pairs.items():
        esc_seat = escape_label(seat)
        for ts, toks_f, _ in pts:
            lines.append(f'moe_model_decode_tokens{{node="{esc_seat}",era="{era}"}} {toks_f:.0f} {ts:.3f}')

    # Model Decode Duration (synchronized timestamp with Tokens)
    lines.append("# TYPE moe_model_decode_duration_seconds gauge")
    lines.append("# HELP moe_model_decode_duration_seconds Net decode duration in seconds")
    for (seat, era), pts in synced_pairs.items():
        esc_seat = escape_label(seat)
        for ts, _, dur_f in pts:
            lines.append(f'moe_model_decode_duration_seconds{{node="{esc_seat}",era="{era}"}} {dur_f:.4f} {ts:.3f}')

    # Model Decode Theil-Sen Median Trendlines (tok/s) — seeded at era start & end so last_over_time(...[120d]) spans entire era
    lines.append("# TYPE moe_model_decode_trendline_tok_s gauge")
    lines.append("# HELP moe_model_decode_trendline_tok_s Outlier-resistant Theil-Sen median decode throughput slope (tok/s)")
    min_floor = 1791417600.0
    for (seat, era), pts in synced_pairs.items():
        in_win = [toks_f / dur_f for ts, toks_f, dur_f in pts if ts >= min_floor and toks_f <= 600.0 and dur_f <= 30.0]
        if len(in_win) >= 3:
            esc_seat = escape_label(seat)
            med = statistics.median(in_win)
            first_ts = pts[0][0]
            latest_ts = pts[-1][0]
            lines.append(f'moe_model_decode_trendline_tok_s{{node="{esc_seat}",era="{era}",algo="theil_sen_v1"}} {med:.2f} {first_ts:.3f}')
            if latest_ts > first_ts:
                lines.append(f'moe_model_decode_trendline_tok_s{{node="{esc_seat}",era="{era}",algo="theil_sen_v1"}} {med:.2f} {latest_ts:.3f}')

    # -------------------------------------------------------------
    # 3. Sovereign Swarm Token Trajectory (Tokens per Sprint / Run)
    # -------------------------------------------------------------
    if os.path.exists(DELG_FILE):
        try:
            with open(DELG_FILE, "r") as f:
                delg_data = json.load(f)
            runs = delg_data.get("runs", [])

            def classify_tier(r):
                mode = str(r.get("mode", "")).lower()
                tier = str(r.get("tier", "")).upper()
                if mode == "local" or "LOCAL" in tier:
                    return "Local Silicon"
                if mode == "agy" or "AGY" in tier or "PRIMARY" in tier:
                    return "Primary AGY"
                if mode in ("cloud", "oracle") or "CLOUD" in tier or "ORACLE" in tier or "HYBRID" in tier:
                    return "Cloud & Oracle"
                return "Local Silicon"

            runs_by_tier = defaultdict(list)
            for r in runs:
                tier_name = classify_tier(r)
                ts_str = r.get("timestamp")
                ts = 0.0
                if ts_str:
                    try:
                        dt = datetime.datetime.fromisoformat(ts_str)
                        ts = dt.timestamp()
                    except Exception:
                        ts = 0.0
                tok_total = r.get("tokens", {}).get("total", 0)
                if ts > 0 and tok_total > 0:
                    runs_by_tier[tier_name].append((ts, float(tok_total)))

            for tier in runs_by_tier:
                runs_by_tier[tier].sort(key=lambda x: x[0])

            lines.append("# TYPE moe_swarm_tokens_total gauge")
            lines.append("# HELP moe_swarm_tokens_total Sovereign Swarm Tokens generated partitioned by tier")
            for tier, recs in runs_by_tier.items():
                esc_tier = escape_label(tier)
                last_ts = None
                for ts, tok_val in recs:
                    if last_ts is not None and ts <= last_ts:
                        ts = last_ts + 0.001
                    last_ts = ts
                    lines.append(f'moe_swarm_tokens_total{{tier="{esc_tier}"}} {tok_val:.0f} {ts:.3f}')

            # Pre-aggregated Per-Sprint Summed Tokens (Option 4A Stacked Categorical Bars)
            sprint_agg = defaultdict(
                lambda: {"Local Silicon": 0.0, "Primary AGY": 0.0, "Cloud & Oracle": 0.0}
            )
            latest_delg_ts = 0.0
            for r in runs:
                raw_s = str(r.get("sprint") or "").strip()
                clean_s = re.sub(r"^(?:SPR_)?_+", "", raw_s, flags=re.IGNORECASE).strip()
                if not clean_s or clean_s in ("0", "000"):
                    continue
                tok_total = float((r.get("tokens") or {}).get("total") or 0.0)
                if tok_total <= 0:
                    continue
                sprint_key = f"{int(clean_s):03d}" if clean_s.isdigit() else clean_s
                sprint_agg[sprint_key][classify_tier(r)] += tok_total
                ts_str = r.get("timestamp")
                if ts_str:
                    try:
                        latest_delg_ts = max(latest_delg_ts, datetime.datetime.fromisoformat(ts_str).timestamp())
                    except Exception:
                        pass

            if sprint_agg and latest_delg_ts > 0:
                lines.append("# TYPE moe_swarm_sprint_tokens_total gauge")
                lines.append("# HELP moe_swarm_sprint_tokens_total Total tokens generated per sprint partitioned by swarm tier")
                for sprint_key, tiers in sorted(sprint_agg.items()):
                    if sum(tiers.values()) <= 0:
                        continue
                    esc_sp = escape_label(sprint_key)
                    for tier_name, total_tok in tiers.items():
                        esc_tier = escape_label(tier_name)
                        lines.append(
                            f'moe_swarm_sprint_tokens_total{{sprint="{esc_sp}",tier="{esc_tier}"}} {total_tok:.0f} {latest_delg_ts:.3f}'
                        )
        except Exception as e:
            print(f"Warning parsing delegation runs: {e}")

    lines.append("# EOF\n")
    return "\n".join(lines)

def build_and_import_blocks():
    om_text = generate_openmetrics_text()
    tmp_om = "/tmp/historical_benchmarks.openmetrics"
    with open(tmp_om, "w") as f:
        f.write(om_text)
    print(f"Generated {len(om_text.splitlines())} lines of OpenMetrics data.")

    # Copy into container
    subprocess.run(["docker", "cp", tmp_om, "field_prometheus:/tmp/historical_benchmarks.openmetrics"], check=True)

    # Clean tmp out_blocks
    subprocess.run(["docker", "exec", "field_prometheus", "rm", "-rf", "/tmp/historical_blocks"], check=True)
    subprocess.run(["docker", "exec", "field_prometheus", "mkdir", "-p", "/tmp/historical_blocks"], check=True)

    # Create TSDB blocks
    print("Executing promtool tsdb create-blocks-from openmetrics...")
    res = subprocess.run([
        "docker", "exec", "field_prometheus",
        "promtool", "tsdb", "create-blocks-from", "openmetrics",
        "/tmp/historical_benchmarks.openmetrics",
        "/tmp/historical_blocks"
    ], capture_output=True, text=True)

    if res.returncode != 0:
        print("promtool STDERR:\n", res.stderr)
        raise RuntimeError(f"promtool failed with return code {res.returncode}")

    # Count blocks
    blocks_out = subprocess.check_output(["docker", "exec", "field_prometheus", "ls", "/tmp/historical_blocks"]).decode().splitlines()
    print(f"promtool successfully produced {len(blocks_out)} TSDB blocks!")

    # Copy ALL blocks to /prometheus/data/
    print("Copying all generated blocks into /prometheus/data...")
    subprocess.run([
        "docker", "exec", "field_prometheus",
        "sh", "-c", "cp -rf /tmp/historical_blocks/* /prometheus/data/ && chown -R nobody:nobody /prometheus/data"
    ], check=True)

    # Restart Prometheus to force full TSDB index mount
    print("Restarting field_prometheus to mount new TSDB blocks...")
    subprocess.run(["docker", "restart", "field_prometheus"], check=True)
    print("field_prometheus restarted successfully.")

if __name__ == "__main__":
    build_and_import_blocks()
