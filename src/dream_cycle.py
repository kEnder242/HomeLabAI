# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import argparse
import asyncio
from datetime import datetime
import json
import logging
import os
import random
import sys
import time
from weakref import WeakKeyDictionary

import aiohttp
import requests
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Configuration
PYTHON_PATH = sys.executable
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_NODE = os.path.join(BASE_DIR, "src/nodes/archive_node.py")
ATTENDANT_URL = "http://127.0.0.1:8765"

# [FEAT-219] Lab Authentication
STYLE_CSS = os.path.join(BASE_DIR, "../Portfolio_Dev/field_notes/style.css")


def get_lab_key():
    import hashlib

    try:
        if os.path.exists(STYLE_CSS):
            with open(STYLE_CSS, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()[:8]
    except Exception:
        pass
    return "UNKNOWN"


LAB_KEY = get_lab_key()
HEADERS = {"X-Lab-Key": LAB_KEY}

# [FEAT-035] Per-loop locks to serialize DREAM_PASS turns on --parallel 1 llama-server
_dream_loop_locks: WeakKeyDictionary = WeakKeyDictionary()


async def ensure_engine_ready():
    """[FEAT-067.2] Attendant-Aware Ignition for Dreaming."""
    # [SPR-116.14 / LAB-127] Pre-wake M5 Air (fire-and-forget WoL, <1ms) before gem #1
    # so macOS Dark Wake completes while archive_node initializes instead of falling
    # back serially onto local :8088 during 02:35 AM dreaming.
    try:
        from infra.engine_client import wake_m5_air
        wake_m5_air()
    except Exception:
        pass
    try:
        # 1. Check Status
        r = requests.get(f"{ATTENDANT_URL}/status?timeout=5", headers=HEADERS, timeout=5)
        status = r.json()

        # [FEAT-235] Operational Shortcut (Direct Execution)
        if status.get("state") == "OPERATIONAL" or status.get("vocal"):
            logging.info("[DREAM] Lab is already operational.")
            # Retrieve model from vitals
            model_name = status.get("vitals", {}).get("model", "unified-base")
            return True, model_name

        # 2. Request Ignition
        logging.warning(f"[DREAM] Lab is {status.get('state')}. Triggering ignition...")
        r = requests.post(f"{ATTENDANT_URL}/wake", headers=HEADERS, timeout=60)

        if r.status_code != 200:
            logging.error(f"[DREAM] Ignition request failed: {r.text}")
            return False, None

        # 3. Wait for Readiness
        for i in range(30):
            r = requests.get(f"{ATTENDANT_URL}/status?timeout=2", headers=HEADERS, timeout=2)
            if r.status_code == 200:
                data = r.json()
                if data.get("vocal"):
                    logging.info("[DREAM] Lab is now READY for synthesis.")
                    model_name = data.get("vitals", {}).get("model", "unified-base")
                    return True, model_name
            await asyncio.sleep(2)

        return False, None
    except Exception as e:
        logging.error(f"[DREAM] Engine readiness check failed: {e}")
        return False, None


def _get_dream_lock():
    """Return a per-loop asyncio.Lock, keyed on the currently running loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop not in _dream_loop_locks:
        _dream_loop_locks[loop] = asyncio.Lock()
    return _dream_loop_locks[loop]


async def _wait_for_foyer_turn_idle(
    session,
    status_url='http://localhost:8765/status?timeout=5',
    poll_interval_s=2.0,
    max_wait_s=180.0,
    intent_id=None,
) -> bool:
    """Poll Foyer /status until the queued turn finishes (round_table_active is False) or max_wait_s elapses."""
    start_t = asyncio.get_running_loop().time()
    deadline = start_t + max_wait_s
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            logging.warning(
                f"[DREAM] Timed out after {max_wait_s:.0f}s waiting for Foyer turn {intent_id or '?'} to go idle."
            )
            return False
        try:
            async with session.get(status_url, timeout=5) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if "round_table_active" in data:
                        active_ids = set(data.get("active_turn_ids") or [])
                        pending_ids = set(data.get("pending_intent_ids") or [])
                        if intent_id and (active_ids or pending_ids):
                            turn_done = (intent_id not in active_ids) and (intent_id not in pending_ids)
                        else:
                            turn_done = not data.get("round_table_active", True)
                        if turn_done:
                            elapsed = asyncio.get_running_loop().time() - start_t
                            logging.info(
                                f"[DREAM] Foyer turn {intent_id or '?'} completed (idle in {elapsed:.1f}s)."
                            )
                            return True
        except Exception:
            pass
        await asyncio.sleep(poll_interval_s)


async def remote_brain_think(prompt, context, wait_for_idle=True, poll_interval_s=2.0, max_wait_s=180.0):
    """Refactored to use standard Lab Hub (8765) rather than raw ports."""
    # Note: Hub endpoint changed from /query to /inject in V5 for intent injection
    HUB_URL = "http://localhost:8765/inject"

    async with _get_dream_lock():
        try:
            async with aiohttp.ClientSession() as session:
                payload = {"query": f"[DREAM_PASS]: {prompt}\n\n[CONTEXT]: {context}"}
                async with session.post(HUB_URL, json=payload, timeout=300) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        intent_id = data.get("id")
                        # V5 returns {"status": "QUEUED", "id": "..."}
                        # Wait until Foyer marks this turn idle before launching the next dream pass.
                        if wait_for_idle:
                            await _wait_for_foyer_turn_idle(
                                session,
                                poll_interval_s=poll_interval_s,
                                max_wait_s=max_wait_s,
                                intent_id=intent_id,
                            )
                        return f"Intent {intent_id} queued for synthesis."
        except Exception as e:
            return f"Synthesis Error: {e}"


class DreamManager:
    def __init__(self, archive, archive_dirs=None):
        self.archive = archive
        self.seen_keys: set[str] = set()
        self.refined_topics: list[dict] = []
        self.archive_dirs = (
            archive_dirs
            if archive_dirs is not None
            else [
                os.path.join(BASE_DIR, "../Portfolio_Dev/field_notes/data"),
                os.path.join(BASE_DIR, "data"),
            ]
        )

    async def run_cycle(self):
        """[FEAT-607 / LAB-110] Accountable Dream Cycle with Telemetry & Zero-Work Guard."""
        import time
        from datetime import datetime

        start_time = time.time()
        logging.info("📥 Recalling chaotic memories from the stream...")
        result = await self.archive.call_tool("get_stream_dump", arguments={})
        data = json.loads(result.content[0].text)
        docs = data.get("documents", [])
        ids = data.get("ids", [])

        turns_synthesized = 0
        items_refined = 0
        error_message = None

        if docs:
            turns_synthesized = len(docs)
            logging.info(f"🧠 Synthesizing {turns_synthesized} turns via The Brain...")
            narrative_input = "\n---\n".join(docs)
            prompt = (
                "Synthesize these interaction logs into a high-density 'Diamond Wisdom' paragraph. "
                "Analyze the technical progression, identifying specific decisions made and validation scars uncovered. "
                "STRICT: NO ROLEPLAY. Provide a professional report suitable for long-term strategic grounding."
            )

            try:
                summary = await remote_brain_think(prompt, narrative_input)
                logging.info(
                    f"💾 Storing high-fidelity wisdom and purging {len(ids)} turns..."
                )
                await self.archive.call_tool(
                    "dream", arguments={"summary": summary, "sources": ids}
                )
                logging.info("✅ Stream Dream Cycle Finished. The Lab has evolved.")
            except Exception as e:
                error_message = f"Synthesis Error: {e}"
                logging.error(error_message)
                return {
                    "status": "FAIL",
                    "turns_synthesized": turns_synthesized,
                    "items_refined": items_refined,
                    "duration_seconds": time.time() - start_time,
                    "timestamp": datetime.now().isoformat(),
                    "error": error_message,
                }
        else:
            logging.info(
                "💤 No chaotic memories found. Transitioning to Refinement Dreaming..."
            )
            try:
                refined = await self.run_refinement_dream()
                if refined:
                    items_refined = 1
                else:
                    error_message = "Zero chaotic turns synthesized and zero archive items refined (BKM-062 Zero-Work Exit Invariant)"
            except Exception as e:
                error_message = f"Refinement Dreaming Error: {e}"
                logging.error(error_message)
        # [FEAT-619 / Story 106.3] Check archive gem freshness on disk
        archive_fresh = False
        gems_file = os.path.join(
            BASE_DIR, "../Portfolio_Dev/field_notes/data/latest_synthesis_gems.json"
        )
        if os.path.exists(gems_file):
            try:
                g_age = time.time() - os.path.getmtime(gems_file)
                with open(gems_file, "r") as gf:
                    gdata = json.load(gf)
                glist = gdata if isinstance(gdata, list) else gdata.get("gems", [])
                archive_fresh = (len(glist) > 0) and (g_age <= 108000)  # 30 hours
            except Exception:
                archive_fresh = False

        duration_seconds = time.time() - start_time
        timestamp = datetime.now().isoformat()

        if turns_synthesized > 0 or items_refined > 0:
            status = "PASS"
        elif archive_fresh and (error_message is None or "BKM-062" in error_message):
            status = "SATURATED"
            error_message = None
        else:
            status = "FAIL"

        return {
            "status": status,
            "turns_synthesized": turns_synthesized,
            "items_refined": items_refined,
            "archive_fresh": archive_fresh,
            "duration_seconds": duration_seconds,
            "timestamp": timestamp,
            "error": error_message,
        }

    async def run_refinement_dream(self):
        """[FEAT-127.1] Recursive Refinement: Upgrade Tier 2 artifacts to Tier 1."""
        logging.info("💎 Initiating Deep Refinement of the 18-year archive...")
        try:
            # [FEAT-067 / Story 106.1] Target raw archive tables directly rather than UI filing cabinet
            try:
                table_res = await self.archive.call_tool("list_archive_tables", arguments={})
            except Exception:
                table_res = None

            if table_res and table_res.content:
                raw_files = table_res.content[0].text
            else:
                cabinet_res = await self.archive.call_tool("list_cabinet", arguments={})
                raw_files = (
                    cabinet_res.content[0].text
                    if (cabinet_res and cabinet_res.content)
                    else "[]"
                )
            files = json.loads(raw_files) if raw_files else []
        except Exception as e:
            logging.warning(f"[DREAM] Could not list archive tables: {e}")
            return False

        if not files:
            return False

        target_files = [f for f in files if f.endswith(".json")]
        if not target_files:
            return False

        random.shuffle(target_files)
        target_file = None
        target_item = None
        target_key = None

        def _dedup_key(fname, item):
            return f"{fname}::{item.get('id') or item.get('summary', '')[:80]}"

        # Scan candidate files to find an un-saturated gem
        for candidate_file in target_files:
            try:
                doc_res = await self.archive.call_tool(
                    "read_document", arguments={"filename": candidate_file}
                )
                raw_doc = doc_res.content[0].text if (doc_res and doc_res.content) else "[]"
                content = json.loads(raw_doc) if raw_doc else []
            except Exception as e:
                logging.warning(f"[DREAM] Could not read document {candidate_file}: {e}")
                continue

            if not isinstance(content, list) or not content:
                continue

            # Prioritize high-impact gems (impact_level >= 3) that are un-saturated (refinement_level < 3)
            candidates = [
                i
                for i in content
                if (
                    (i.get("impact_level") in (3, 4, "3", "4") or i.get("rank", 0) >= 4)
                    and i.get("refinement_level", 0) < 3
                    and "[STRATEGIC_ANCHOR]" not in i.get("summary", "")
                )
            ]
            # Fallback: if no high-impact gems found in this file, check for legacy rank < 4 or any unrefined gem
            if not candidates:
                candidates = [
                    i
                    for i in content
                    if (
                        i.get("refinement_level", 0) < 3
                        or i.get("rank", 0) < 4
                    )
                    and "[STRATEGIC_ANCHOR]" not in i.get("summary", "")
                ]
            if candidates:
                # Per-batch dedup: keep only items whose key is not already in self.seen_keys
                fresh = [
                    i
                    for i in candidates
                    if _dedup_key(candidate_file, i) not in self.seen_keys
                ]
                if not fresh:
                    continue
                # Prefer highest impact first
                fresh.sort(
                    key=lambda x: (
                        int(x.get("impact_level", 1) if str(x.get("impact_level", 1)).isdigit() else 1),
                        int(x.get("rank", 0) if str(x.get("rank", 0)).isdigit() else 0),
                    ),
                    reverse=True,
                )
                target_file = candidate_file
                target_item = fresh[0]
                target_key = _dedup_key(candidate_file, target_item)
                break

        if not target_item or not target_file:
            logging.info("✨ All scanned archive sectors are optimized. Quiescent saturation reached.")
            return False

        logging.info(f"📂 Selected target for refinement: {target_file}")
        logging.info(f"🎯 Refining artifact: {target_item.get('summary', '')[:50]}...")

        prompt = (
            f"Refine the following technical artifact from {target_file} into a high-density 'Diamond' gem. "
            "Inject modern technical context, clarify the validation impact, and ensure professional brevity. "
            "STRICT: NO ROLEPLAY. Return a refined version."
        )

        # Trigger the refinement
        result = await remote_brain_think(prompt, json.dumps(target_item))
        if (
            not isinstance(result, str)
            or not result.strip()
            or result.strip().startswith("Synthesis Error")
            or result.strip().startswith("Error:")
        ):
            logging.warning(f"[DREAM] Refinement inference returned non-green payload: {str(result)[:120]}")
            return False
        self.seen_keys.add(target_key)
        self.refined_topics.append(
            {
                "file": os.path.basename(str(target_file)),
                "date": str(target_item.get("date") or "").strip(),
                "summary": str(target_item.get("summary") or "").strip()[:200],
            }
        )
        # Atomic archive write-back: update ONLY the matched item, preserving all existing keys
        resolved_path = target_file if os.path.isabs(target_file) else None
        if resolved_path is None:
            for d in self.archive_dirs:
                candidate_path = os.path.join(d, target_file)
                if os.path.exists(candidate_path):
                    resolved_path = candidate_path
                    break
        if resolved_path is not None and os.path.exists(resolved_path):
            try:
                with open(resolved_path, "r", encoding="utf-8") as rf:
                    disk_items = json.load(rf)
                matched = None
                for it in disk_items:
                    if _dedup_key(target_file, it) == target_key:
                        matched = it
                        break
                if matched is None:
                    matched = target_item
                prev_level = int(matched.get("refinement_level", 0) or 0)
                matched["refinement_level"] = min(3, prev_level + 1)
                matched["passes"] = int(matched.get("passes", 0) or 0) + 1
                matched["last_dreamed_at"] = datetime.now().isoformat()
                _res = result.strip()
                if (
                    len(_res) >= 50
                    and _res != str(matched.get("summary", "")).strip()
                    and not _res.startswith("Intent ")
                ):
                    matched["refined_summary"] = _res
                tmp_path = f"{resolved_path}.tmp"
                with open(tmp_path, "w", encoding="utf-8") as wf:
                    json.dump(disk_items, wf, indent=2)
                os.replace(tmp_path, resolved_path)
            except Exception as e:
                logging.error(f"[DREAM] Atomic archive write-back failed for {resolved_path}: {e}")
                return False

        # Storage (Mark the intent in the Behavioral DNA)
        summary_text = str(target_item.get("summary") or target_item.get("description") or "")
        await self.archive.call_tool(
            "retrospective_audit",
            arguments={
                "interaction_log": f"Recursive Refinement: {summary_text[:100]}",
                "domain": "refinement",
                "adapter": "exp_for",
                "vibe": "TECHNICAL",
            },
        )
        logging.info("✅ Refinement request dispatched.")

        # Update latest_synthesis_gems.json timestamp to record active refinement
        gems_file = os.path.join(
            BASE_DIR, "../Portfolio_Dev/field_notes/data/latest_synthesis_gems.json"
        )
        try:
            if os.path.exists(gems_file):
                with open(gems_file, "r", encoding="utf-8") as gf:
                    gdata = json.load(gf)
                if isinstance(gdata, dict) and "gems" in gdata:
                    gdata["last_refined"] = datetime.now().isoformat()
                    with open(gems_file, "w", encoding="utf-8") as gf:
                        json.dump(gdata, gf, indent=2)
            else:
                os.utime(gems_file, None)
        except Exception as e:
            logging.warning(f"[DREAM] Failed to update gems file: {e}")

        return True


async def main():
    parser = argparse.ArgumentParser(description="Diamond Dream Cycle")
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="Number of refinement cycles to run (default: 1)",
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=None,
        help="Max duration in seconds to run refinement cycles",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=5.0,
        help="Polite cooldown delay between refinement cycles in seconds (default: 5.0)",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="[DREAM] %(message)s")
    logging.info("🌙 Starting the Diamond Dream Cycle (V5)...")

    # 1. Ensure Engine is Ready
    ready, model_name = await ensure_engine_ready()
    if not ready:
        logging.error("❌ Lab could not be ignited for Dreaming. Aborting.")
        print(
            json.dumps(
                {
                    "status": "FAIL",
                    "turns_synthesized": 0,
                    "items_refined": 0,
                    "duration_seconds": 0.0,
                    "timestamp": "",
                    "error": "Lab could not be ignited for Dreaming",
                }
            )
        )
        return

    env = os.environ.copy()
    env["PYTHONPATH"] = f"{BASE_DIR}/src:{env.get('PYTHONPATH', '')}"
    archive_params = StdioServerParameters(
        command=PYTHON_PATH, args=[ARCHIVE_NODE], env=env
    )

    try:
        async with stdio_client(archive_params) as (ar, aw):
            async with ClientSession(ar, aw) as archive:
                await archive.initialize()
                manager = DreamManager(archive)

                start_time = time.time()
                total_synthesized = 0
                total_refined = 0
                completed_cycles = 0
                last_telemetry = None

                while True:
                    now = time.time()
                    if args.duration and (now - start_time) >= args.duration:
                        logging.info(
                            f"⏱️ Reached duration limit ({args.duration}s). Completed {completed_cycles} cycles."
                        )
                        break
                    if not args.duration and completed_cycles >= args.count:
                        break

                    logging.info(
                        f"💎 Running refinement cycle #{completed_cycles + 1} (elapsed: {int(now - start_time)}s)..."
                    )
                    telemetry = await manager.run_cycle()
                    last_telemetry = telemetry
                    completed_cycles += 1
                    total_synthesized += telemetry.get("turns_synthesized", 0)
                    total_refined += telemetry.get("items_refined", 0)

                    if telemetry.get("status") == "FAIL":
                        logging.warning(
                            f"⚠️ Cycle #{completed_cycles} reported FAIL: {telemetry.get('error')}"
                        )

                    # Polite cooldown & settling interval (FEAT-428 / FEAT-101)
                    has_more = (
                        (args.duration and (time.time() - start_time) < args.duration)
                        or (not args.duration and completed_cycles < args.count)
                    )
                    if has_more:
                        # Periodic socket & memory settling window every 20 cycles
                        if completed_cycles % 20 == 0:
                            logging.info(
                                f"💤 [COOLDOWN] Periodic socket & GC settling window (15s) at cycle #{completed_cycles}..."
                            )
                            import gc
                            gc.collect()
                            await asyncio.sleep(15)
                        else:
                            await asyncio.sleep(args.delay)

                elapsed = time.time() - start_time
                overall_telemetry = {
                    "status": "PASS"
                    if (total_synthesized > 0 or total_refined > 0)
                    else (last_telemetry.get("status") if last_telemetry else "PASS"),
                    "cycles_completed": completed_cycles,
                    "turns_synthesized": total_synthesized,
                    "items_refined": total_refined,
                    "refined_topics": manager.refined_topics,
                    "archive_fresh": last_telemetry.get("archive_fresh", True)
                    if last_telemetry
                    else True,
                    "duration_seconds": elapsed,
                    "timestamp": datetime.now().isoformat(),
                    "error": None,
                }
                print(json.dumps(overall_telemetry))

    except Exception as e:
        logging.error(f"❌ Dream Cycle Crashed: {e}")
        print(
            json.dumps(
                {
                    "status": "FAIL",
                    "turns_synthesized": 0,
                    "items_refined": 0,
                    "duration_seconds": 0.0,
                    "timestamp": "",
                    "error": str(e),
                }
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
