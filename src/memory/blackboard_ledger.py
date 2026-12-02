# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
# [FEAT-523] Round Table Context Scope & Blackboard Ledger
# [FEAT-529] Atomic delta export engine for live turn memory to round table delta-t bridge
import json
import logging
import os
import time
import threading
from enum import Enum
from pathlib import Path
from typing import Any

DEFAULT_MAX_HISTORY_TURNS = 10
DEFAULT_IDLE_TIMEOUT_SECONDS = 900.0


def load_session_memory_limits() -> tuple[int, float]:
    """[FEAT-539 / SPR-112 / SPR-116.10] Load canonical session history limits from lab_accountability_thresholds.json."""
    config_path = (
        Path(__file__).resolve().parents[2]
        / "config"
        / "lab_accountability_thresholds.json"
    )
    max_turns = DEFAULT_MAX_HISTORY_TURNS
    idle_timeout_s = DEFAULT_IDLE_TIMEOUT_SECONDS
    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            session_cfg = data.get("session", {}) if isinstance(data, dict) else {}
            if isinstance(session_cfg.get("max_history_turns"), (int, float)):
                max_turns = max(1, int(session_cfg["max_history_turns"]))
            if isinstance(session_cfg.get("idle_timeout_seconds"), (int, float)):
                idle_timeout_s = max(0.0, float(session_cfg["idle_timeout_seconds"]))
        except Exception as e:
            logging.warning(f"[BLACKBOARD] Failed reading session limits from {config_path}: {e}")
    return max_turns, idle_timeout_s


class ContextScope(Enum):
    """[FEAT-523] Round Table Context Scope standard."""

    TURN = "TURN"  # Strict single-turn isolation (e.g. Triage, Deep Thought)
    LONG = "LONG"  # Long-form injected context (e.g. Pinky, Brain)


class BlackboardLedger:
    """[FEAT-523 / FEAT-529 / FEAT-539] Round Table Blackboard Ledger for inter-turn distillation, TTL + bounded context pruning & consensus DNA."""

    def __init__(
        self,
        max_turns: int | None = None,
        idle_timeout_seconds: float | None = None,
    ):
        cfg_turns, cfg_ttl = load_session_memory_limits()
        self.max_turns = cfg_turns if max_turns is None else max_turns
        self.idle_timeout_seconds = (
            cfg_ttl if idle_timeout_seconds is None else float(idle_timeout_seconds)
        )
        self._next_turn_id: int = 0
        self.bullets: list[dict[str, Any]] = []
        self.consensus_1liners: list[dict[str, Any]] = []
        self.round_table_records: list[dict[str, Any]] = []
        self.archived_bullets: list[dict[str, Any]] = []
        self.archived_consensus: list[dict[str, Any]] = []

    def next_turn_id(self) -> int:
        """[SPR-116.10] Monotonic session turn ID immune to 15-minute round_table_memory decay resets."""
        self._next_turn_id += 1
        return self._next_turn_id

    def prune_context(
        self,
        max_turns: int | None = None,
        idle_timeout_seconds: float | None = None,
        now_ts: float | None = None,
    ):
        """[FEAT-523 / FEAT-539] Rolling TTL (900s) + bounded turn-count pruning for active prompt memory."""
        now = time.time() if now_ts is None else float(now_ts)
        ttl = (
            self.idle_timeout_seconds
            if idle_timeout_seconds is None
            else float(idle_timeout_seconds)
        )

        # 1. Rolling idle-window TTL decay (default 900s / 15 min per FEAT-539 & SPR-112)
        if ttl and ttl > 0:
            fresh_bullets = []
            for b in self.bullets:
                if now - float(b.get("ts", now)) <= ttl:
                    fresh_bullets.append(b)
                else:
                    self.archived_bullets.append(b)
            self.bullets = fresh_bullets

            fresh_consensus = []
            for c in self.consensus_1liners:
                if now - float(c.get("ts", now)) <= ttl:
                    fresh_consensus.append(c)
                else:
                    self.archived_consensus.append(c)
            self.consensus_1liners = fresh_consensus

        # 2. Distinct-turn window cap (default 10 turns per lab_accountability_thresholds.json:session)
        limit = max_turns if max_turns is not None else self.max_turns
        if not limit or limit <= 0:
            return

        all_turns = sorted(
            set(b["turn"] for b in self.bullets)
            | set(c["turn"] for c in self.consensus_1liners)
        )
        if len(all_turns) > limit:
            cutoff_turn = all_turns[-limit]

            keep_bullets = []
            for b in self.bullets:
                if b["turn"] >= cutoff_turn:
                    keep_bullets.append(b)
                else:
                    self.archived_bullets.append(b)
            self.bullets = keep_bullets

            keep_consensus = []
            for c in self.consensus_1liners:
                if c["turn"] >= cutoff_turn:
                    keep_consensus.append(c)
                else:
                    self.archived_consensus.append(c)
            self.consensus_1liners = keep_consensus

        # 3. Entry-count safety belt: even if a legacy caller reuses turn=1 repeatedly, never grow unboundedly
        max_bullets = limit * 4
        if len(self.bullets) > max_bullets:
            overflow = len(self.bullets) - max_bullets
            self.archived_bullets.extend(self.bullets[:overflow])
            self.bullets = self.bullets[overflow:]

        max_consensus = limit * 2
        if len(self.consensus_1liners) > max_consensus:
            overflow = len(self.consensus_1liners) - max_consensus
            self.archived_consensus.extend(self.consensus_1liners[:overflow])
            self.consensus_1liners = self.consensus_1liners[overflow:]

    def record_bullet(self, turn: int, author: str, bullet: str):
        self.bullets.append(
            {
                "turn": int(turn),
                "author": str(author),
                "bullet": str(bullet),
                "ts": time.time(),
            }
        )
        self.prune_context()

    def record_consensus(self, turn: int, consensus_line: str):
        self.consensus_1liners.append(
            {"turn": int(turn), "consensus": str(consensus_line), "ts": time.time()}
        )
        self.prune_context()

    def get_summary(self, turn: int | None = None, now_ts: float | None = None) -> str:
        # [FEAT-539 / SPR-116.10] Always enforce rolling TTL + turn cap before prompt injection
        self.prune_context(now_ts=now_ts)
        lines = []
        relevant_bullets = [
            b for b in self.bullets if turn is None or b["turn"] == turn
        ]
        if relevant_bullets:
            lines.append("Distillation Bullets:")
            for b in relevant_bullets:
                lines.append(f"- [{b['author'].upper()}]: {b['bullet']}")
        relevant_consensus = [
            c for c in self.consensus_1liners if turn is None or c["turn"] == turn
        ]
        if relevant_consensus:
            lines.append("Consensus:")
            for c in relevant_consensus:
                lines.append(f"{c['consensus']}")
        return "\n".join(lines)

    def get_bounded_prompt_context(self, max_turns: int = 10) -> str:
        """Return a compact, bounded context summary of the latest N turns for resident model prompt injection."""
        all_turns = sorted(
            set(b["turn"] for b in self.bullets)
            | set(c["turn"] for c in self.consensus_1liners)
        )
        if not all_turns:
            return ""

        target_turns = all_turns[-max_turns:]
        sections = []
        for t in target_turns:
            turn_bullets = [b for b in self.bullets if b["turn"] == t]
            turn_consensus = [c for c in self.consensus_1liners if c["turn"] == t]

            t_lines = [f"### Round Table Turn {t}:"]
            for b in turn_bullets:
                t_lines.append(f"  * [{b['author'].upper()}]: {b['bullet']}")
            for c in turn_consensus:
                t_lines.append(f"  * Consensus: {c['consensus']}")
            sections.append("\n".join(t_lines))

        return "\n\n".join(sections)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bullets": list(self.bullets),
            "consensus": list(self.consensus_1liners),
            "archived_bullets_count": len(self.archived_bullets),
            "archived_consensus_count": len(self.archived_consensus),
            "count_bullets": len(self.bullets),
            "count_consensus": len(self.consensus_1liners),
        }

    def append_round_table_delta(
        self,
        turn: int,
        topic: str,
        scope: str,
        deltas: dict[str, float],
        bullets: list[str],
        consensus: str,
        output_path: str | None = None,
        user_prompt: str = "",
    ) -> dict[str, Any]:
        """[FEAT-529] Atomic delta export engine for live turn memory to round table delta-t bridge."""
        if output_path is None:
            output_path = os.path.expanduser(
                "~/Dev_Lab/Portfolio_Dev/field_notes/data/round_table_deltas.json"
            )
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        records = []
        if os.path.exists(output_path):
            try:
                with open(output_path, "r") as f:
                    existing = json.load(f)
                    if isinstance(existing, list):
                        records = existing
            except Exception:
                records = []

        # Monotonic turn enforcement: strictly continuous sequence across sessions independent of rolling window size
        highest_turn = max((r.get("turn", 0) for r in records), default=0)
        monotonic_turn = (highest_turn + 1) if (not turn or turn <= highest_turn) else int(turn)

        raw_t1 = round(float(deltas.get("triage", 0.0)), 3)
        raw_t2 = round(float(deltas.get("pinky_stance", 0.0)), 3)
        raw_t3 = round(float(deltas.get("brain_arch", 0.0)), 3)
        raw_t4 = round(float(deltas.get("oracle", 0.0)), 3)
        raw_t5 = round(float(deltas.get("pinky_judgment", 0.0)), 3)

        # Detect whether caller passed monotonic checkpoints (t1 <= t2 <= t3 <= t4 <= t5) or isolated durations
        is_checkpoint = (raw_t5 >= raw_t4 >= raw_t3 >= raw_t2 >= raw_t1) and (raw_t5 > raw_t1)
        if is_checkpoint:
            t1_elapsed = raw_t1
            t2_elapsed = raw_t2
            t3_elapsed = raw_t3
            t4_elapsed = raw_t4
            t5_elapsed = raw_t5
            d1 = t1_elapsed
            d2 = max(0.001, round(t2_elapsed - t1_elapsed, 3))
            d3 = max(0.001, round(t3_elapsed - t2_elapsed, 3))
            d4 = max(0.001, round(t4_elapsed - t3_elapsed, 3))
            d5 = max(0.001, round(t5_elapsed - t4_elapsed, 3))
        else:
            d1 = raw_t1
            d2 = raw_t2
            d3 = raw_t3
            d4 = raw_t4
            d5 = raw_t5
            t1_elapsed = d1
            t2_elapsed = round(t1_elapsed + d2, 3)
            t3_elapsed = round(t2_elapsed + d3, 3)
            t4_elapsed = round(t3_elapsed + d4, 3)
            t5_elapsed = round(t4_elapsed + d5, 3)

        turn_entry = {
            "turn": monotonic_turn,
            "timestamp": int(time.time()),
            "time_str": time.strftime("%H:%M:%S"),
            "topic": topic or "ROUND_TABLE_DELIBERATION",
            "scope": scope or "CONTEXT_SCOPE_LONG",
            "user_prompt": user_prompt or f"Deliberation turn {monotonic_turn} ({topic})",
            "turn_mode": "FULL_ROUND_TABLE",
            "is_full_round_table": True,
            "checkpoints_elapsed_s": {
                "triage": t1_elapsed,
                "pinky_stance": t2_elapsed,
                "brain_arch": t3_elapsed,
                "oracle": t4_elapsed,
                "pinky_judgment": t5_elapsed,
            },
            "deltas_elapsed_s": {
                "triage": d1,
                "pinky_stance": d2,
                "brain_arch": d3,
                "oracle": d4,
                "pinky_judgment": d5,
            },
            "cumulative": {
                "triage": t1_elapsed,
                "pinky_stance": t2_elapsed,
                "brain_arch": t3_elapsed,
                "oracle": t4_elapsed,
                "pinky_judgment": t5_elapsed,
            },
            "deltas": {
                "triage": d1,
                "pinky_stance": d2,
                "brain_arch": d3,
                "oracle": d4,
                "pinky_judgment": d5,
            },
            "total_elapsed_s": t5_elapsed,
            "total_s": t5_elapsed,
            "distillation_bullets": bullets if bullets else ["Live turn registered."],
            "consensus_1liner": consensus if consensus else "Consensus nominal.",
        }

        updated = False
        for idx, r in enumerate(records):
            if r.get("turn") == turn_entry["turn"]:
                records[idx] = turn_entry
                updated = True
                break
        if not updated:
            records.append(turn_entry)

        if len(records) > 50:
            records = records[-50:]

        self.round_table_records = records

        tmp_path = f"{output_path}.tmp_{os.getpid()}"
        try:
            with open(tmp_path, "w") as f:
                json.dump(records, f, indent=2)
            os.replace(tmp_path, output_path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

        # [STORY 103.22 / FEAT-444] Non-blocking commit of single turn to ChromaDB
        try:
            threading.Thread(
                target=self.commit_to_chroma,
                args=(turn_entry,),
                daemon=True,
            ).start()
        except Exception as e:
            logging.warning(f"[BLACKBOARD] Background ChromaDB thread spawn failed: {e}")

        # [FEAT-690] Non-blocking trigger push to Prometheus benchmark exporter (:8011)
        try:
            threading.Thread(
                target=self.notify_prometheus_exporter,
                args=(turn_entry,),
                daemon=True,
            ).start()
        except Exception as e:
            logging.debug(f"[BLACKBOARD] Prometheus push spawn failed: {e}")

        return turn_entry

    def notify_prometheus_exporter(self, entry: dict[str, Any]):
        """[FEAT-690] Fire-and-forget push of round table deltas to benchmark exporter."""
        try:
            import urllib.request
            data = json.dumps(entry).encode("utf-8")
            req = urllib.request.Request(
                "http://127.0.0.1:8011/push",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                pass
        except Exception:
            pass

    def commit_to_chroma(
        self,
        single_record: dict | None = None,
        client=None,
        collection_name: str = "blackboard_ledger_dna",
    ):
        """[FEAT-444 / STORY 103.22] Non-fatal commit of structured turn records to ChromaDB."""
        try:
            if client is None:
                import chromadb

                client = chromadb.HttpClient(host="127.0.0.1", port=8001)
            col = client.get_or_create_collection(name=collection_name)
            
            # Embed structured turn summaries in a single batch
            records_to_sync = (
                [single_record]
                if single_record
                else getattr(self, "round_table_records", [])
            )
            ids, docs, metas = [], [], []
            for r in records_to_sync:
                if not r:
                    continue
                turn_num = r.get("turn", 0)
                ts = r.get("timestamp", int(time.time()))
                doc_id = f"bb_turn_{turn_num}_{ts}"
                prompt = r.get("user_prompt", "")
                bullets_joined = "\n".join(r.get("distillation_bullets", []))
                consensus = r.get("consensus_1liner", "")
                doc_text = (
                    f"Turn {turn_num} | Topic: {r.get('topic')}\n"
                    f"User Prompt: {prompt}\n"
                    f"Distillation Bullets:\n{bullets_joined}\n"
                    f"Consensus: {consensus}"
                )
                ids.append(doc_id)
                docs.append(doc_text)
                metas.append({
                    "turn": turn_num,
                    "ts": ts,
                    "topic": str(r.get("topic", "STANDARD")),
                    "type": "turn_summary",
                })
            if ids:
                col.upsert(ids=ids, documents=docs, metadatas=metas)

            if not single_record:
                c_ids, c_docs, c_metas = [], [], []
                for idx, c in enumerate(self.consensus_1liners):
                    c_ids.append(f"bb_consensus_{c['turn']}_{int(c['ts'])}_{idx}")
                    c_docs.append(c["consensus"])
                    c_metas.append({"turn": c["turn"], "ts": c["ts"], "type": "consensus"})
                if c_ids:
                    col.upsert(ids=c_ids, documents=c_docs, metadatas=c_metas)
        except Exception as e:
            logging.warning(f"[BLACKBOARD] Non-fatal ChromaDB sync failed: {e}")


def append_round_table_delta(
    turn: int,
    topic: str,
    scope: str,
    deltas: dict[str, float],
    bullets: list[str],
    consensus: str,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Module-level helper to append a round table delta atomically."""
    ledger = BlackboardLedger()
    return ledger.append_round_table_delta(
        turn, topic, scope, deltas, bullets, consensus, output_path=output_path
    )


# Backward-compatibility alias
BlackboardLedgerV2 = BlackboardLedger
