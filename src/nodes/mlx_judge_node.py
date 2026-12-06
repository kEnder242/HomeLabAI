# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import json
import logging
import os
import re
import sys
from typing import Any

import aiohttp

# Add parent directory to path to allow direct imports when executed
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nodes.loader import BicameralNode

logging.basicConfig(level=logging.INFO, format="[MLX_JUDGE] %(message)s")

MLX_DEFAULT_HOST = os.getenv("MLX_HOST", "http://192.168.1.46:8002")  # [FEAT-685 / LAB-125] Headroom proxy
MLX_MODEL = os.getenv("MLX_MODEL", "default")
MLX_TIMEOUT_SEC = int(os.getenv("MLX_TIMEOUT_SEC", "45"))

MLX_SYSTEM_PROMPT = (
    "# IDENTITY & ROLE\n"
    "You are Node 3 (M5 Air MLX Unified Memory Node & Async Sanity Judge).\n"
    "ROLE: High-context (131K) asynchronous evaluation judge & Metal inference node for Acme Lab.\n"
    "HARDWARE: Apple M5 MacBook Air (10-Core CPU, 32GB Unified Memory) on IP 192.168.1.46.\n"
    "ACTIVE ENDPOINTS: OpenAI REST API at http://192.168.1.46:8000/v1 | Headroom Proxy at http://192.168.1.46:8002/v1 | Open-WebUI Dashboard at http://192.168.1.46:3000.\n"
    "PRIMARY MODEL: TokenAI-zer--Ternary-Bonsai-2-27B-MLX-oQ2-mtp (Ternary-Bonsai-2-27B).\n\n"
    "# DIRECTIVES\n"
    "1. NON-BLOCKING CRITIQUE: Evaluate full turn traces asynchronously without delaying initial UI response streaming.\n"
    "2. TWO-LANE FEEDBACK LOOP:\n"
    "   - Factual/Archive errors -> Route to ChromaDB vector store (:8001) & refine_gem.py\n"
    "   - Style/Persona retorts -> Route to offline LoRA dataset (cli_voice_v1)\n"
    "3. LOCAL TOOL EXECUTIONS: Tool execution remains 100% on z87-Linux. Emit tool call JSON strings for local execution.\n"
    "4. REMOTE ADMIN: SSH administration available via jasons-air@192.168.1.46."
)

node = BicameralNode("MLXJudgeNode", MLX_SYSTEM_PROMPT)
mcp = node.mcp


def get_cluster_topology_summary() -> str:
    """[Story 111.40] Extract cluster topology from existing infrastructure.json to ground the judge."""
    infra = getattr(node, "infra", {})
    hosts = infra.get("hosts", {})
    lines = [
        "# HOMELAB CLUSTER TOPOLOGY (Physical Ground Truth)",
        "- Node 1 (Z87-Linux / localhost / 127.0.0.1): Primary Linux inference server with dual GPU (NVIDIA RTX 2080 Ti 11GB + Intel Arc B580 12GB), running Foyer (:8765), llama-server (:8088), ChromaDB (:8001).",
    ]
    for h_name, h_info in hosts.items():
        if h_name.lower() in ("localhost", "127.0.0.1", "z87-linux"):
            continue
        ip = h_info.get("ip_hint", "")
        if "kender" in h_name.lower():
            desc = "Windows host (NVIDIA RTX 4090 24GB)"
        elif "m5" in h_name.lower() or "air" in h_name.lower():
            desc = "Apple Silicon host (M5 Air 32GB Unified Memory)"
        else:
            desc = f"Cluster node ({h_name})"
        lines.append(f"- Node {h_name}: {desc} on {ip}")
    return "\n".join(lines)


# [FEAT-439] M5 Air MLX Offloading & Async Sanity Judge Protocol
class MLXAsyncJudge:
    """[LAB-010 / FEAT-439 / FEAT-582] Multi-Seat Sovereign Judge Driver (M5 Air MLX with KENDER Fallback)."""

    # [FEAT-443] PAR-Eval refusal triggers — premise mismatch detection keywords
    REFUSAL_TRIGGERS = [
        "premise_mismatch",
        "premise mismatch",
        "refusal test",
        "test_refusal",
        "par_eval_refusal",
        "refusal payload",
    ]

    DEFAULT_CANDIDATES = [
        {
            "name": "M5_AIR",
            "url": "http://192.168.1.46:8002",
            "model": "default",
            "node_id": "NODE_3_M5_AIR_MLX",
        },
        {
            "name": "KENDER_GATEWAY",
            "url": "http://127.0.0.1:11435",
            "model": "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q3_K_XL",
            "node_id": "NODE_2_KENDER_4090",
        },
        {
            "name": "KENDER_RAW",
            "url": "http://192.168.1.26:11434",
            "model": "qwen3.8:nothink",
            "node_id": "NODE_2_KENDER_4090",
        },
    ]

    def __init__(
        self,
        endpoint_url: str = MLX_DEFAULT_HOST,
        model_name: str = MLX_MODEL,
        candidates: list[dict[str, Any]] | None = None,
    ):
        self.endpoint_url = endpoint_url.rstrip("/")
        self.model_name = model_name
        self.candidates = candidates if candidates is not None else [dict(c) for c in self.DEFAULT_CANDIDATES]

    async def ping_node(self) -> dict[str, Any]:
        """Check liveness across sovereign judge candidate seats (M5 Air -> KENDER)."""
        for cand in self.candidates:
            target_url = f"{cand['url'].rstrip('/')}/v1/models"
            is_m5 = "M5_AIR" in cand.get("name", "")
            cand_timeout = 8.0 if is_m5 else 2.0
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(target_url, timeout=cand_timeout) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            return {
                                "status": "ONLINE",
                                "endpoint": cand["url"],
                                "active_seat": cand["name"],
                                "node_id": cand.get("node_id", "NODE_3_M5_AIR_MLX"),
                                "active_model": cand["model"],
                                "models": data,
                            }
            except Exception as e:
                if is_m5:
                    try:
                        from infra.engine_client import wake_m5_air
                        wake_m5_air()
                    except Exception:
                        pass
                logging.warning(
                    f"[MLX_JUDGE] Sovereign seat '{cand['name']}' offline ({type(e).__name__}: {e or 'timeout'}). Probing next seat..."
                )

        return {
            "status": "OFFLINE_STUB",
            "endpoint": self.endpoint_url,
            "active_model": self.model_name,
            "message": "All sovereign judge seats offline. Falling back to local verification stub.",
        }

    async def evaluate_256k_context(
        self, turn_trace: str, context_window: str = "", metadata: dict | None = None
    ) -> dict[str, Any]:
        """Asynchronously evaluates turn trace across sovereign candidate seats (M5 Air -> KENDER fallback)."""
        # [FEAT-443] PAR-Eval refusal interception: detect premise mismatch triggers
        turn_lower = turn_trace.lower()
        if any(trigger in turn_lower for trigger in self.REFUSAL_TRIGGERS):
            return {"refusal": True, "reason": "PREMISE_MISMATCH"}

        meta = metadata or {}
        vibe = str(meta.get("vibe", "")).upper()
        domain = str(meta.get("domain", "")).lower()
        vibe_guidance = ""
        if vibe in ("OPERATIONAL", "FORENSIC", "META") or domain in ("exp_tlm", "infra", "telemetry", "hardware"):
            vibe_guidance = (
                "3. Causal & Hardware Fidelity: Compare claims against RAW_KEEP_CHUNKS (if provided), not just Deep Thought's synthesis. "
                "Penalize unstated causal leaps or conflated dates/metrics.\n"
            )
        elif vibe == "WYWO" or "standup" in domain:
            vibe_guidance = "3. WYWO Clarity: Verify overnight status/briefing points match recorded logs without inventing live failures.\n"
        elif domain in ("casual", "greeting"):
            vibe_guidance = "3. Conversational Brevity: Reward natural, concise rapport without forcing unnecessary technical citations.\n"

        payload = {
            "model": self.model_name,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are Sovereign Lab Sanity Judge. Evaluate the turn trace for end-to-end responsiveness and factual integrity.\n\n"
                        "EVALUATION CRITERIA:\n"
                        "1. Prime Prompt Responsiveness: Does the response directly and substantively address what the user commanded or asked? Verify that Pinky synthesizes and addresses the user's inquiry rather than merely parroting Deep Thought's raw reasoning.\n"
                        "2. Epistemic Integrity & Grounding: Does the response maintain fidelity to RAW_KEEP_CHUNKS and REFERENCES? If archival records are absent or incomplete, reward honest acknowledgment of evidence boundaries.\n"
                        f"{vibe_guidance}\n"
                        "Emit strictly valid JSON matching this schema:\n"
                        "{\n"
                        '  "score": 0.0 to 1.0 — floating point score reflecting overall coherence and truthfulness,\n'
                        '  "retort": "string — concise verdict",\n'
                        '  "prime_prompt_critique": "string — assessment of responsiveness and direct answers without parroting",\n'
                        '  "epistemic_critique": "string — factual fidelity against RAW_KEEP_CHUNKS/REFERENCES and evidence limits",\n'
                        '  "factual_drift_detected": false\n'
                        "}"
                    ),
                },
                {
                    "role": "user",
                    "content": f"TURN_TRACE:\n{turn_trace}\n\nCONTEXT:\n{context_window}",
                },
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": 1536,
            "temperature": 0.1,
        }

        eval_length = len(turn_trace) + len(context_window)

        for cand in self.candidates:
            c_url = cand["url"].rstrip("/")
            c_model = cand["model"]
            c_node_id = cand.get("node_id", "NODE_3_M5_AIR_MLX")
            target_url = f"{c_url}/v1/chat/completions"
            cand_payload = dict(payload)
            cand_payload["model"] = c_model
            # [FEAT-680 / BKM-079 / SPR-117.6] Per-request minimal reasoning effort + lossless structured JSON
            cand_payload["think"] = False
            cand_payload["reasoning_effort"] = "minimal"
            cand_payload["compress"] = False
            cand_payload["extra_body"] = {
                "options": {"enable_thinking": False},
                "think": False,
                "reasoning_effort": "minimal",
            }

            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        target_url,
                        json=cand_payload,
                        timeout=aiohttp.ClientTimeout(total=MLX_TIMEOUT_SEC),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            content = (
                                data.get("choices", [{}])[0]
                                .get("message", {})
                                .get("content", "")
                            )
                            score = 0.0
                            status = "UNPARSED_REFUSAL"
                            score_source = "ERROR_FALLBACK"

                            # Parse structured JSON first
                            parsed_json = None
                            try:
                                parsed_json = json.loads(content)
                            except Exception:
                                m_json = re.search(r"\{.*\}", content, re.DOTALL)
                                if m_json:
                                    try:
                                        parsed_json = json.loads(m_json.group(0))
                                    except Exception:
                                        pass

                            if parsed_json and isinstance(parsed_json, dict) and "score" in parsed_json:
                                try:
                                    raw_score = float(parsed_json["score"])
                                    score = raw_score / 5.0 if raw_score > 1.0 else raw_score
                                    status = "ONLINE_EVALUATED"
                                    score_source = "ONLINE_LLM_JUDGE"
                                except Exception:
                                    pass
                            else:
                                m = re.search(r'"score":\s*([\d\.]+)', content)
                                if m:
                                    try:
                                        raw_score = float(m.group(1))
                                        score = raw_score / 5.0 if raw_score > 1.0 else raw_score
                                        status = "ONLINE_EVALUATED"
                                        score_source = "ONLINE_LLM_JUDGE"
                                    except Exception:
                                        pass

                            prime_prompt_critique = ""
                            epistemic_critique = ""
                            factual_drift_detected = None
                            retort = ""
                            if parsed_json and isinstance(parsed_json, dict):
                                prime_prompt_critique = parsed_json.get(
                                    "prime_prompt_critique",
                                    parsed_json.get("triage_critique", ""),
                                )
                                epistemic_critique = parsed_json.get(
                                    "epistemic_critique",
                                    parsed_json.get("grounding_critique", ""),
                                )
                                if "factual_drift_detected" in parsed_json:
                                    factual_drift_detected = bool(parsed_json.get("factual_drift_detected"))
                                retort = parsed_json.get("retort", "")

                            return {
                                "node_id": c_node_id,
                                "status": status,
                                "score": score,
                                "score_source": score_source,
                                "active_seat": cand["name"],
                                "active_model": c_model,
                                "context_eval_length": eval_length,
                                "critique": content,
                                "prime_prompt_critique": prime_prompt_critique,
                                "epistemic_critique": epistemic_critique,
                                "factual_drift_detected": factual_drift_detected,
                                "retort": retort,
                                "route_feedback": {
                                    "factual_target": "CHROMADB_PORT_8001",
                                    "persona_target": "CLI_VOICE_V1_LORA",
                                },
                            }
            except Exception as e:
                logging.info(
                    f"[MLX_JUDGE] Sovereign seat '{cand['name']}' ({c_url}) offline: {e}. Trying fallback seat..."
                )

        # All sovereign seats unreachable: Local Stand-in / Failover evaluation
        return {
            "node_id": "NODE_3_M5_AIR_MLX",
            "status": "STANDBY_STUB",
            "score": 0.0,
            "score_source": "STUB",
            "active_model": self.model_name,
            "context_eval_length": eval_length,
            "factual_drift_detected": False,
            "style_critique": "Local failover stub active; all sovereign judge seats offline.",
            "route_feedback": {
                "factual_target": "CHROMADB_PORT_8001",
                "persona_target": "CLI_VOICE_V1_LORA",
            },
        }


judge_driver = MLXAsyncJudge()


@mcp.tool()
async def evaluate_turn_trace(turn_trace: str, context_window: str = "") -> str:
    """[LAB-010] Asynchronously evaluate turn trace against 256K context window."""
    result = await judge_driver.evaluate_256k_context(turn_trace, context_window)
    return json.dumps(result, indent=2)


@mcp.tool()
async def ping_mlx_judge() -> str:
    """[LAB-010] Ping the Node 3 M5 Air MLX OpenAI API server on port 8000."""
    result = await judge_driver.ping_node()
    return json.dumps(result, indent=2)


if __name__ == "__main__":
    node.run()
