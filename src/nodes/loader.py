# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import asyncio
import datetime
import json
import logging
import os
import queue
import socket
import threading
import time
from pathlib import Path

import aiohttp
import requests
from infra.pager_relay import trigger_pager
from mcp.server.fastmcp import FastMCP

# Paths
LAB_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHARACTERIZATION_FILE = os.path.expanduser(
    "~/Dev_Lab/Portfolio_Dev/field_notes/data/vram_characterization.json"
)
INFRA_CONFIG = os.path.join(LAB_DIR, "config", "infrastructure.json")
FIELD_NOTES_DATA = os.path.expanduser("~/Dev_Lab/Portfolio_Dev/field_notes/data")
ROLE_TOKENS_PATH = os.path.join(LAB_DIR, "config", "role_tokens.json")

# [SPR-41_5] Tool Log Archive: Append-only record of all tool executions
TOOL_LOG_PATH = os.path.join(LAB_DIR, "tool_log.md")


def get_unified_base_model():
    """[FEAT-030 / LAB-003] Read config/infrastructure.json and resolve the active unified base model."""
    try:
        if os.path.exists(INFRA_CONFIG):
            with open(INFRA_CONFIG, "r") as f:
                data = json.load(f)
                eng = data.get("inference_engine", {})
                mode = eng.get("mode", "moe-cuda-rpc")
                if mode != "vllm":
                    mode_model = eng.get(mode.replace("-", "_"), {}).get("model")
                    if mode_model:
                        return mode_model
                manifest = data.get("model_manifest", {})
                unified_key = manifest.get(
                    "local-unified-base",
                    manifest.get("unified-base", "MiniCPM5-15B-A2.5B"),
                )
                return manifest.get(unified_key, unified_key)
    except Exception:
        pass
    return "MiniCPM5-15B-A2.5B"


# [FEAT-660] Universal Bicameral Context Fencing (Anti-Unrolling Invariant)
UNIVERSAL_CONTEXT_FENCE = (
    "CONTEXT FENCING: Stay relevant to the primer and the actors before you. "
    "Limit topics you talk about to topics in the conversation. "
    "Do not inject unprompted background history or meta-explanations of your persona."
)


# [FEAT-435] Evergreen Career Compass Memory Ledger
def get_career_compass_bedrock() -> str:
    """[FEAT-434 / FEAT-075 / BKM-023] Load Career Compass Tier 1 Anchor Map Bedrock.
    Preserved with exact byte-level parity (SHA256: 10bbbf8e107428a11d510be0bb637b9a0a65c58141f8ac773c7bf57adf27428b).
    """
    career_compass_path = os.path.expanduser(
        "~/Dev_Lab/Portfolio_Dev/field_notes/data/career_compass.json"
    )
    if os.path.exists(career_compass_path):
        try:
            with open(career_compass_path) as f:
                compass_data = json.load(f)
                tier_1_map = compass_data.get("tier_1_anchor_map", {})
                bullets = []
                for era, era_bullets in tier_1_map.items():
                    bullets.append(
                        f"• {era.replace('_', ' ').title()}: "
                        + "; ".join(era_bullets[:2])
                    )
                return "\n[CAREER_COMPASS_BEDROCK]:\n" + "\n".join(bullets)
        except Exception as e:
            logging.warning(f"Failed to load career compass bedrock: {e}")
    return ""


class BicameralNode:
    """
    [FEAT-145.2] Bicameral Node: Standardized thin MCP orchestration proxy for
    local/remote LLM nodes. Nodes hold no resident model state -- all inference is
    delegated over REST to headless engines (vLLM / oMLX / Ollama).
    Supports Multi-LoRA routing, lazily-resolved Liger-Kernels (opt-in only), and
    Engine Health reporting. Startup footprint is stdlib + FastMCP + aiohttp.
    """

    def __init__(self, name, system_prompt):
        # [FEAT-253] Dynamic Role Discovery: Support --role override for shadow failover
        import sys

        if "--role" in sys.argv:
            try:
                idx = sys.argv.index("--role")
                if idx + 1 < len(sys.argv):
                    name = sys.argv[idx + 1]
                    # [FIX] Pop consumed args to prevent MCP crash
                    sys.argv.pop(idx + 1)
                    sys.argv.pop(idx)
            except ValueError:
                pass

        # [FEAT-220] Service Handshake: Consume session token and tag process title
        self.session_token = "LOCAL_ONLY"
        if "--session" in sys.argv:
            try:
                idx = sys.argv.index("--session")
                if idx + 1 < len(sys.argv):
                    self.session_token = sys.argv[idx + 1]
                    # [FIX] Pop consumed args to prevent MCP crash
                    sys.argv.pop(idx + 1)
                    sys.argv.pop(idx)
            except ValueError:
                pass

        title = f"[{name.upper()}:{self.session_token}]"
        try:
            import setproctitle

            setproctitle.setproctitle(title)
        except ImportError:
            sys.argv[0] = title

        self.name = name.lower()

        # [FEAT-210 / FEAT-145.2] Thin-Proxy Kernel Policy (LAB-003):
        # Acme Lab nodes are MCP orchestration proxies. Every completion is delegated
        # over REST to a headless engine (vLLM :8088, oMLX :8000/8002, Ollama :11434),
        # so no torch module is ever constructed in this process. Patching Liger kernels
        # here is therefore a no-op that merely duplicates the PyTorch + Transformers
        # runtime across every node process (~2.2 GB RAM / 1.8 GB swap across 5 nodes).
        # Kernel application is NEVER eager: it is opt-in via LAB_ENABLE_LIGER=1 and
        # resolved lazily inside apply_liger_kernels() so the import cost is only ever
        # paid by a process that actually performs local inference.
        # DISABLE_EAR=1 remains an authoritative kill switch for the CI/CD fast-path.
        self._liger_requested = (
            os.environ.get("LAB_ENABLE_LIGER") == "1"
            and os.environ.get("DISABLE_EAR") != "1"
        )

        now_str = datetime.datetime.now().strftime("%Y-%m-%d (%A)")
        now_year = datetime.datetime.now().year
        # [FEAT-434 / SPR-110] Identity bedrock without static career compass leak
        self.IDENTITY_BEDROCK = (
            "[FOCUS]: You are assisting an experienced silicon validation and platform telemetry engineer. "
            "Prioritize the user's technical domain — their engineering history, tools, and projects — in all responses. "
            "Your role is to surface relevant facts, dates, and evidence from the archive.\n"
            f"[OPERATIONAL_CONTEXT]: Runtime: Z87-Linux (Acme Lab). Current Date: {now_str} (Year: {now_year}). Peer nodes available for consensus: Brain, Deep Thought."
        )
        # [FEAT-404] Context Starvation Protocol definition
        self.CONTEXT_VALIDITY = (
            "[CONTEXT_VALIDITY]: If you are asked to analyze, summarize, or reference a specific historical topic or GEM ID, "
            "but the provided context is thin/empty and you have no active tools to retrieve evidence, "
            "you are FORBIDDEN from generating placeholder facts. "
            "You must output the exact token: [ERROR: CONTEXT_STARVED]."
        )
        self.system_prompt = self.IDENTITY_BEDROCK + "\n\n" + system_prompt
        self.mcp = FastMCP(name)
        self._last_brain_prime = 0
        self.brain_online = True
        self._engine_cache = None
        self._last_probe = 0
        self._probe_ttl_success = 300  # 5 Minutes [FEAT-206]
        self._probe_ttl_failure = 15  # 15 Seconds [FEAT-206]

        # Load configs
        self.vram_config = self._load_json(CHARACTERIZATION_FILE)
        self.infra = self._load_json(INFRA_CONFIG)

        # [BKM-015] Role Token Registry: Config-driven LoRA overrides
        # Tokens and their LoRA targets live in config/role_tokens.json — single source of truth.
        self.role_tokens = self._load_json(ROLE_TOKENS_PATH)

        # Identity
        node_cfg = self.infra.get("nodes", {}).get(self.name, {})
        self.primary_host = node_cfg.get("primary", "localhost")
        self.fallback_host = node_cfg.get("fallback")
        self.local_fallback = node_cfg.get("local_fallback")
        self.candidate_hosts = [
            h for h in [self.primary_host, self.fallback_host, self.local_fallback] if h
        ]
        self.active_host = self.primary_host
        self.lora_name = node_cfg.get("lora_name")
        self.use_lora = node_cfg.get("use_lora", True)

        # [Task 6.1] Physics: Single Telemetry Relay Thread
        self.telemetry_queue = queue.Queue()
        self._start_telemetry_relay()

        @self.mcp.tool()
        async def think(
            query: str,
            context: str = "",
            tools: list = None,
            behavioral_guidance: str = "",
            internal: bool = False,
            stream_channel: str = None,
            temperature: float = 0.0,
            repetition_penalty: float = 1.1,
            use_lora: bool = True,
            response_format: dict = None,
            request_id: str = "default",
            max_tokens: int = 1500,
            reasoning_effort: str = None,
        ) -> str:
            """
            [FEAT-240.2] The Relay Pattern: Standard-compliant 'Thinking' turn.
            Supports real-time token yielding to the Hub for internal waterfall streaming.
            """
            system_override = self.system_prompt
            if tools:
                system_override += "\n\n" + self.CONTEXT_VALIDITY
            if behavioral_guidance:
                system_override += f"\n\n[BEHAVIORAL_GUIDANCE]:\n{behavioral_guidance}"

            # [SPR-41_5] Log tool call to tool_log.md archive
            params_preview = f'query="{query[:80]}"'
            if tools:
                params_preview += f", tools_count={len(tools)}"
            if context:
                params_preview += f", context_len={len(context)}"
            self.append_to_tool_log("think", params_preview)

            full_response = ""
            # [PROTECTED_PIPE: FEAT-233 / BKM-102] DO NOT BUFFER INTO MONOLITHIC STRING. Internal streaming only; UI pop enforced at WebSocket boundary.
            # [FEAT-361 / BKM-098 / FEAT-678] Universal Emission-to-Presentation Mapping:
            # Deterministically route tokens to explicit external presentation channels.
            # Structured schemas and scratchpads route to 'crosstalk'.
            stream_source = self.name
            if stream_channel:
                channel_tag = stream_channel
                is_internal_stream = (stream_channel != "voice" and stream_channel != "primary")
            elif internal or bool(response_format):
                channel_tag = "crosstalk"
                is_internal_stream = True
            else:
                channel_tag = "primary"
                is_internal_stream = False

            # [FEAT-307] Sanitary Filter: Redirect turn-level noise to stderr
            # This is critical to prevent logs from breaking the stdio MCP transport.
            import sys
            from contextlib import redirect_stdout

            with redirect_stdout(sys.stderr):
                # Pass sampling parameters for small model stability
                # [FEAT-339] Use LoRA by default, but allow override for stability
                # [FEAT-519] Forward max_tokens cap (e.g. 128 for triage) to prevent context overflow
                async for token in self.generate_response(
                    query,
                    context,
                    system_override=system_override,
                    max_tokens=max_tokens,
                    source_name=stream_source,
                    temperature=temperature,
                    repetition_penalty=repetition_penalty,
                    use_lora=use_lora,
                    tools=tools,
                    response_format=response_format,
                    request_id=request_id,
                    reasoning_effort=reasoning_effort,
                ):
                    if "The local engine is warming its anchors" not in token:
                        full_response += token

                    self._broadcast_token(
                        token,
                        stream_source,
                        request_id=request_id,
                        channel=channel_tag,
                        is_internal=is_internal_stream,
                    )

                # [FEAT-233.7] Signal completion
                self._broadcast_token(
                    "",
                    stream_source,
                    final=True,
                    request_id=request_id,
                    channel=channel_tag,
                    is_internal=is_internal_stream,
                )

            return full_response

    async def create_message(
        self,
        query: str,
        context: str = "",
        tools: list = None,
        behavioral_guidance: str = "",
        response_format: dict = None,
        request_id: str = "default",
    ):
        """
        [FEAT-240.2] Native Sampling Bridge (Streaming).
        Returns an async generator of tokens.
        """
        system_override = self.system_prompt
        if tools:
            system_override += "\n\n" + self.CONTEXT_VALIDITY
            tool_desc = "\n".join([f"- {t}" for t in tools])
            system_override += f"\n\n[HUB_TOOLS]: You have access to these steering tools via the Hub:\n{tool_desc}"
        if behavioral_guidance:
            system_override += f"\n\n[BEHAVIORAL_GUIDANCE]:\n{behavioral_guidance}"

        return self.generate_response(
            query,
            context,
            system_override=system_override,
            source_name=self.name,
            response_format=response_format,
        )

    def apply_liger_kernels(self) -> bool:
        """
        [FEAT-210 / FEAT-145.2] Opt-in, strictly-local kernel application (LAB-003).

        This is the ONLY sanctioned entry point for Liger/Torch kernel patching. The
        import is resolved inside this function body, never at module import time and
        never from __init__(), so a thin-proxy node that never performs local inference
        never pays the PyTorch + Transformers resident-memory cost.

        Returns True if kernels were applied, False if the dependency is unavailable or
        the feature is not explicitly enabled. Callers MUST treat a False return as a
        benign no-op: node startup must never fail because of an optional ML extra.
        """
        if not self._liger_requested:
            return False

        try:
            # Strictly lazy: torch/transformers are NOT in sys.modules until this runs.
            from liger_kernel.transformers import (
                apply_liger_kernel_to_llama,
                apply_liger_kernel_to_qwen2,
            )

            apply_liger_kernel_to_qwen2()
            apply_liger_kernel_to_llama()
            logging.debug(f"[{self.name}] Liger kernels applied (Qwen + Llama).")
            return True
        except Exception as e:
            logging.warning(f"[{self.name}] Liger application failed: {e}")
            return False

    def _load_json(self, path):
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _resolve_best_model(self, available_models, engine_type, running_model=None):
        """[FEAT-080] Dynamic selection based on host capability."""
        # [FEAT-320] Adaptive Priority: If a model is already running on remote Ollama, use it.
        if (
            running_model
            and self.name in ["brain", "thought"]
            and self.primary_host != "localhost"
        ):
            logging.info(
                f"[{self.name}] Adaptive Priority: Adopting running model '{running_model}'"
            )
            return running_model

        # [FEAT-339] Tier Resolution: Default to UNIFIED if no environment override
        env_mod = os.environ.get(f"{self.name.upper()}_MODEL") or "UNIFIED"

        model_map = self.vram_config.get("model_map", {})
        if env_mod in model_map:
            m = model_map[env_mod].get(engine_type.lower())
            # Path/Serving-name matching for VLLM
            if engine_type == "VLLM":
                if "local-unified-base" in available_models:
                    return "local-unified-base"
                if "unified-base" in available_models:
                    return "unified-base"
                if m in available_models:
                    return m
            elif m in available_models or not available_models:
                return m

            logging.warning(
                f"[{self.name}] Tier {env_mod} ({m}) NOT FOUND on host. Available: {available_models}"
            )

        if available_models:
            # Fallback to serving name if found
            if "local-unified-base" in available_models:
                return "local-unified-base"
            if "unified-base" in available_models:
                return "unified-base"

            # [FIX] Filter out non-chat models (embeddings) from fallback
            chat_candidates = [
                m
                for m in available_models
                if not any(x in m.lower() for x in ["nomic", "embed", "bert", "ranker"])
            ]
            if chat_candidates:
                # Prefer known high-fidelity models for Architect
                for fav in ["llama3.1:8b", "llama3.2:3b", "gemma"]:
                    for c in chat_candidates:
                        if fav in c.lower():
                            return c
                return chat_candidates[0]

            # If ONLY non-chat models exist, return None to trigger downshift
            return None

        return "llama3.2:3b"

    def _resolve_host(self, host_name: str) -> str:
        """[FEAT-255.7] Dynamic Resolution with [FEAT-265] Discovery."""
        if not host_name or host_name in ["localhost", "127.0.0.1", "z87-Linux"]:
            target = "127.0.0.1"
            return target

        # [Task 6.5] Dynamic Discovery for Host IP
        host_cfg = self.infra.get("hosts", {}).get(host_name, {})
        ip_hint = host_cfg.get("ip_hint")
        if ip_hint:
            return ip_hint

        try:
            # Try dynamic DNS resolution
            res = socket.gethostbyname(host_name)
            return res
        except Exception:
            return "127.0.0.1"

    def _resolve_primary_host(self):
        """[FEAT-255.7] Dynamic Resolution with [FEAT-265] Discovery."""
        return self._resolve_host(self.primary_host)

    async def _probe_single_host(self, target_host: str, session: aiohttp.ClientSession):
        """[FEAT-582] Probes an individual host endpoint and returns (success, cache_dict, message)."""
        resolved_ip = self._resolve_host(target_host)
        host_cfg = self.infra.get("hosts", {}).get(target_host, {})
        if target_host in ["localhost", "127.0.0.1", "z87-Linux"]:
            engine_type = os.environ.get("LAB_MODE", "VLLM")
            status_path = os.path.join(LAB_DIR, "status.json")
            if os.path.exists(status_path):
                try:
                    with open(status_path, "r") as f:
                        status = json.load(f)
                        engine_type = status.get("mode", engine_type)
                except Exception:
                    pass

            port = 8088 if engine_type == "VLLM" else 11434
            base_url = f"http://{resolved_ip}:{port}"
        elif target_host == "M5_AIR":
            engine_type = "OMLX"
            # [Story 108.41 / FEAT-680] Route through Headroom proxy port (8002) for token compression & thinking suppression
            port = host_cfg.get("headroom_port", host_cfg.get("mlx_port", 8000))
            base_url = f"http://{resolved_ip}:{port}"
        else:
            engine_type = "OLLAMA"
            port = host_cfg.get("ollama_port", 11434)
            base_url = f"http://{resolved_ip}:{port}"

        models_url = (
            f"{base_url}/v1/models"
            if engine_type in ("VLLM", "OMLX")
            else f"{base_url}/api/tags"
        )

        # [FEAT-685 / LAB-119] Resolve centralized probe timeout per seat or global baseline
        probe_timeout = 15.0
        seats_cfg = self.infra.get("seats", [])
        seat_match = next((s for s in seats_cfg if s.get("id") == target_host or s.get("name") == target_host), None)
        if seat_match and "probe_timeout_sec" in seat_match:
            probe_timeout = float(seat_match["probe_timeout_sec"])
        else:
            try:
                cfg_path = (
                    Path(__file__).resolve().parent.parent.parent
                    / "config"
                    / "lab_accountability_thresholds.json"
                )
                if cfg_path.exists():
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        cfg_data = json.load(f)
                        probe_timeout = float(
                            cfg_data.get("timeouts", {}).get(
                                "node_vocal_probe_timeout_sec", 15.0
                            )
                        )
            except Exception:
                pass

        try:
            async with session.get(models_url, timeout=probe_timeout) as r:
                if r.status != 200:
                    return False, None, f"Engine {engine_type} on {target_host} unreachable (Status {r.status})"
                data = await r.json()

                available = []
                max_model_len = 16384
                if engine_type == "VLLM":
                    model_objs = data.get("data", [])
                    available = [m["id"] for m in model_objs]
                    if model_objs and "max_model_len" in model_objs[0]:
                        max_model_len = model_objs[0]["max_model_len"]
                    probe_url = f"{base_url}/v1/chat/completions"
                    probe_model = (
                        "local-unified-base"
                        if "local-unified-base" in available
                        else "unified-base"
                    )
                    probe_payload = {
                        "model": probe_model,
                        "messages": [
                            {"role": "user", "content": "Respond with SUCCESS."}
                        ],
                        "max_tokens": 10,
                    }
                    try:
                        async with session.post(probe_url, json=probe_payload, timeout=probe_timeout) as pr:
                            if pr.status != 200:
                                pr_err = await pr.text()
                                return False, None, f"Engine VLLM on {target_host} not vocal: {pr_err}"
                    except Exception as pe:
                        return False, None, f"Engine VLLM vocal probe failed: {pe}"
                elif engine_type == "OMLX":
                    model_objs = data.get("data", [])
                    available = [m["id"] for m in model_objs]
                    max_model_len = 262144
                    probe_model = host_cfg.get(
                        "default_model",
                        available[0] if available else "default",
                    )
                    probe_url = f"{base_url}/v1/chat/completions"
                    probe_payload = {
                        "model": probe_model,
                        "messages": [
                            {"role": "user", "content": "Respond with SUCCESS."}
                        ],
                        "max_tokens": 10,
                    }
                    try:
                        async with session.post(probe_url, json=probe_payload, timeout=probe_timeout) as pr:
                            if pr.status != 200:
                                pr_err = await pr.text()
                                return False, None, f"Engine oMLX on {target_host} not vocal: {pr_err}"
                    except Exception as pe:
                        return False, None, f"Engine oMLX vocal probe failed: {pe}"
                else:
                    available = [m["name"] for m in data.get("models", [])]
                    max_model_len = 32768

                running_model = None
                if engine_type == "OLLAMA" and target_host != "localhost":
                    try:
                        ps_url = f"{base_url}/api/ps"
                        async with session.get(ps_url, timeout=2) as ps_r:
                            if ps_r.status == 200:
                                ps_data = await ps_r.json()
                                models = ps_data.get("models", [])
                                if models:
                                    running_model = models[0].get("name")
                                    logging.info(
                                        f"[{self.name}] Adaptive Link: Adopting active model '{running_model}' on {target_host}"
                                    )
                    except Exception:
                        pass

                target = self._resolve_best_model(
                    available, engine_type, running_model=running_model
                )

                if target.startswith("/") and available:
                    if target not in available:
                        for am in available:
                            if am == "unified-base" or am in target:
                                target = am
                                break

                cache_entry = {
                    "url": (
                        f"{base_url}/v1/chat/completions"
                        if engine_type in ("VLLM", "OMLX")
                        else f"{base_url}/api/chat"
                    ),
                    "model": target,
                    "type": engine_type,
                    "available": available,
                    "max_model_len": max_model_len,
                    "host": target_host,
                }
                return True, cache_entry, f"Online: {target} ({engine_type}) on {target_host}"
        except Exception as e:
            return False, None, str(e)

    async def ping_engine(self, force=False):
        """[FEAT-192 / FEAT-582] Checks if backend engines are responsive with tiered candidate fallback."""
        if not force and self._engine_cache and self._engine_cache.get("type") != "NONE":
            if time.time() - self._last_probe < self._probe_ttl_success:
                return True, "Cached"

        last_error = "No candidates configured"
        try:
            async with aiohttp.ClientSession() as session:
                for candidate in self.candidate_hosts:
                    ok, cache_dict, msg = await self._probe_single_host(candidate, session)
                    if ok and cache_dict:
                        self._engine_cache = cache_dict
                        self.active_host = candidate
                        self._last_probe = time.time()
                        logging.info(f"[{self.name}] [FEAT-582] Active engine established on {candidate}: {msg}")
                        return True, msg
                    last_error = msg
                    logging.warning(
                        f"[{self.name}] [FEAT-582] Host '{candidate}' unreachable: {msg}. Trying next candidate..."
                    )
        except Exception as e:
            last_error = str(e)
            logging.error(f"[{self.name}] ping_engine probe loop exception: {e}")

        # Check if error is transient warming
        err_msg = last_error.lower()
        if any(
            k in err_msg
            for k in [
                "transfer",
                "reset",
                "disconnected",
                "incomplete",
                "refused",
                "eof",
                "connect call failed",
                "cannot connect",
                "clientconnectorerror",
            ]
        ):
            wait_time = getattr(self, "_handshake_backoff", 2)
            logging.warning(
                f"[{self.name}] Larynx warming across candidates... (Retrying in {wait_time}s: {last_error})"
            )
            await asyncio.sleep(wait_time)
            self._handshake_backoff = min(wait_time * 2, 10)
            return False, "WARMING"

        self._handshake_backoff = 2
        self._engine_cache = {"type": "NONE"}
        self._last_probe = time.time()
        fail_msg = f"All candidate engines unreachable for {self.name} ({self.candidate_hosts}): {last_error}"
        trigger_pager(fail_msg, source=self.name, severity="ERROR")
        return False, fail_msg


    async def prewarm(
        self,
        query: str,
        static_context: str = "",
        request_id: str = "default",
    ) -> bool:
        """[FEAT-684 / Story 112.190 Test 1] Asynchronous Static Anchor Pre-Fill Dispatch."""
        if not self._engine_cache or self._engine_cache.get("type") == "NONE":
            ok, _ = await self.ping_engine(force=False)
            if not ok or not self._engine_cache:
                return False

        engine = self._engine_cache
        target_url = engine.get("url")
        model = engine.get("model")
        engine_type = engine.get("type")

        # Assemble static anchor prefill payload
        system_prompt = self.system_prompt
        if static_context:
            system_prompt = f"{system_prompt}\n\n[STATIC_ANCHORS]:\n{static_context}"

        try:
            async with aiohttp.ClientSession() as session:
                if engine_type in ("VLLM", "OMLX"):
                    payload = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": f"[USER_QUERY]: {query}\n[PREWARM_ANCHOR]"},
                        ],
                        "max_tokens": 1,
                        "temperature": 0.0,
                        "enable_thinking": False,
                        "think": False,
                    }
                    async with session.post(
                        target_url,
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=45.0),
                    ) as resp:
                        if resp.status == 200:
                            logging.info(
                                f"[{self.name}] [PREWARM] Pre-warmed static anchors on {engine.get('host')} for req {request_id}"
                            )
                            return True
                elif engine_type == "OLLAMA":
                    payload = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": f"[USER_QUERY]: {query}\n[PREWARM_ANCHOR]"},
                        ],
                        "stream": False,
                        "options": {"num_predict": 1, "temperature": 0.0},
                    }
                    async with session.post(
                        target_url,
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=45.0),
                    ) as resp:
                        if resp.status == 200:
                            logging.info(
                                f"[{self.name}] [PREWARM] Pre-warmed static anchors on Ollama ({engine.get('host')}) for req {request_id}"
                            )
                            return True
        except Exception as e:
            logging.debug(f"[{self.name}] [PREWARM] Prewarm probe non-critical failure: {e}")
        return False


    async def generate_response(
        self,
        query,
        context="",
        metadata=None,
        system_override=None,
        max_tokens=1500,
        disable_tools=False,
        source_name=None,
        temperature=0.2,
        repetition_penalty=1.1,
        use_lora=True,
        tools=None,
        response_format=None,
        request_id="default",
        reasoning_effort=None,
    ):
        """Standard interface for LLM calls across the bicameral mind (Async Generator)."""
        # [FEAT-462] Warming Anchor Hold-The-Line Loop
        if (
            not self._engine_cache
            or self._engine_cache.get("type") == "NONE"
            or (time.time() - self._last_probe > self._probe_ttl_success)
        ):
            ok, msg = await self.ping_engine(force=True)
            if not ok:
                if (
                    msg == "WARMING"
                    or "connection failed" in msg.lower()
                    or "connect call failed" in msg.lower()
                ):
                    prefix = "Narf! " if self.name == "Pinky" else ""
                    yield f"{prefix}The local engine is warming its anchors right now. Re-connecting momentarily!"

                    # [FEAT-462] Hold the line and retry ping_engine for configurable warmup timeout
                    warmup_timeout = 90.0
                    try:
                        cfg_path = (
                            Path(__file__).resolve().parent.parent.parent
                            / "config"
                            / "lab_accountability_thresholds.json"
                        )
                        if cfg_path.exists():
                            with open(cfg_path, "r", encoding="utf-8") as f:
                                cfg_data = json.load(f)
                                warmup_timeout = float(
                                    cfg_data.get("timeouts", {}).get(
                                        "engine_warmup_timeout_sec", 90.0
                                    )
                                )
                    except Exception:
                        pass

                    warmed = False
                    step_delay = 3.0
                    iterations = max(1, int(warmup_timeout / step_delay))
                    for _ in range(iterations):
                        await asyncio.sleep(step_delay)
                        ok, msg = await self.ping_engine()
                        if ok:
                            warmed = True
                            logging.info(
                                f"[{self.name}] [FEAT-462] Engine warm-up complete! Resuming generation."
                            )
                            break

                    if not warmed:
                        yield f"\n[{self.name}] Engine failed to finish warming within {int(warmup_timeout)}s. Please retry momentarily."
                        return
                else:
                    yield f"Error: {msg}"
                    return

        engine = self._engine_cache
        if engine.get("type") == "NONE":
            yield "Error: No engine online."
            return

        # [BKM-015] Role Token Resolution: Scan query for config-driven role tokens
        # to dynamically select LoRA adapter. Config file is the single source of truth.
        role_lora_override = (
            None  # None = no token, "" = base model, str = adapter name
        )
        if self.role_tokens:
            for token, lora_target in self.role_tokens.items():
                if token in query:
                    query = query.replace(token, "").strip()
                    role_lora_override = lora_target if lora_target is not None else ""
                    label = role_lora_override if role_lora_override else "BASE"
                    logging.debug(
                        f"[{self.name}] Role token '{token}' -> LoRA: '{label}'"
                    )
                    break

        # [FEAT-254.2] Metadata Displacement: Context shifts from system to user
        # This prevents 3B models from confusing system data with their core identity.
        user_context = ""
        if context:
            # [MASKING] Convert technical metrics into qualitative design stances
            # This prevents the model from citing "Fuel: 0.80" in its response.
            masked = context
            try:
                # Extract numerical fuel if present
                import re

                fuel_match = re.search(r"FUEL: ([\d\.]+)", context)
                if fuel_match:
                    f_val = float(fuel_match.group(1))
                    stance = "Surface"
                    if f_val > 0.3:
                        stance = "Standard"
                    if f_val > 0.6:
                        stance = "Deep"
                    if f_val > 0.8:
                        stance = "Architect"
                    masked = masked.replace(fuel_match.group(0), f"Resonance: {stance}")
            except Exception:
                pass

            masked = masked.replace("ROUTE:", "Flow:").replace("ROLE:", "Identity:")
            user_context += f"[SYSTEM_DESIGN_STANCE]:\n{masked}\n\n"

        # [FEAT-488] Role-Slot Isolation: Keep behavioral guidance (STANCE,
        # GROUNDING_PROTOCOL, vibe guidance) strictly in the SYSTEM role slot.
        # Previously this guidance was extracted out of system_override and
        # displaced into the user query as [GUIDANCE_FRAME]; 3B base models then
        # echoed the uppercase headers (GROUNDING_PROTOCOL:/[STANCE]:) as markdown
        # structure. Only masked operational *data* (context) is displaced to the
        # user slot (FEAT-254.2) — never the instruction set.
        system_prompt = system_override or self.system_prompt
        if system_override and "[BEHAVIORAL_GUIDANCE]:" in system_override:
            parts = system_override.split("[BEHAVIORAL_GUIDANCE]:")
            system_prompt = parts[0].strip()
            if len(parts) > 1 and parts[1].strip():
                system_prompt += f"\n\n[BEHAVIORAL_GUIDANCE]:\n{parts[1].strip()}"

        if user_context:
            # [Task 20.5] Append context to end to preserve prefix hash
            query = f"{query}\n\n---\n[DYNAMIC_CONTEXT]:\n{user_context}"

        if engine["type"] in ("VLLM", "OMLX"):
            # [SAFETY] Dynamic context ceiling auto-discovered from active vLLM model metadata
            MAX_CONTEXT = engine.get("max_model_len", 16384)
            SAFE_CEILING = max(1000, MAX_CONTEXT - 384)
            SAFE_PROMPT_HEADROOM = max(800, MAX_CONTEXT - 884)
            est_prompt_tokens = int((len(system_prompt) + len(query)) / 3.8)

            # If prompt alone exceeds prompt headroom, dynamically truncate excess context
            if est_prompt_tokens > SAFE_PROMPT_HEADROOM:
                allowed_chars = int(
                    (SAFE_PROMPT_HEADROOM - len(system_prompt) / 3.8) * 3.8
                )
                if allowed_chars > 200:
                    query = query[-allowed_chars:]
                    est_prompt_tokens = int((len(system_prompt) + len(query)) / 3.8)
                    logging.warning(
                        f"[{self.name}] [FEAT-431] Dynamically truncated excess context to {est_prompt_tokens} tokens for {MAX_CONTEXT} vLLM window."
                    )

            if est_prompt_tokens + max_tokens > SAFE_CEILING:
                clamped_max = max(150, SAFE_CEILING - est_prompt_tokens)
                if clamped_max < max_tokens:
                    warn_msg = f"Context Ceiling Clamp: Clamped max_tokens from {max_tokens} to {clamped_max} (Prompt: ~{est_prompt_tokens} tokens) for {MAX_CONTEXT} context limit."
                    logging.warning(f"[{self.name}] {warn_msg}")
                    trigger_pager(warn_msg, source="VLLM", severity="WARNING")
                    max_tokens = clamped_max

            is_omlx = engine["type"] == "OMLX"
            effective_effort = reasoning_effort or ("minimal" if is_omlx else "low")
            effective_rep_pen = 1.0 if (is_omlx and response_format) else repetition_penalty
            payload = {
                "model": engine["model"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": query},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
                "repetition_penalty": effective_rep_pen,
                "stream": True,
                "stream_options": {"include_usage": True},
                "stop": [
                    "\nUser:",
                    "\nPinky:",
                    "\n[PINKY]",
                    "\nBrain:",
                    "\n[BRAIN]",
                    "\nHuman:",
                    "\n---\n\n**Visible Consensus**",
                    "\n\n**Visible Consensus**:",
                    "Conversation has concluded",
                ] + (["</thought>", "</think>"] if self.name.lower() == "thought" else []),
                # [FEAT-680 / BKM-079 / SPR-117.6] Thinking control: oMLX Tess-4.5 uses
                # reasoning_effort="minimal" per-request; vLLM/llama-server honors enable_thinking=False.
                "chat_template_kwargs": {"enable_thinking": False},
                "enable_thinking": False,
                "think": False,
                "reasoning_effort": effective_effort,
                "extra_body": {
                    "reasoning_effort": effective_effort,
                    "reasoning": 0,
                    "enable_thinking": False,
                },
            }
            if is_omlx and response_format:
                payload["compress"] = False
            # [BKM-015] Active LoRA: role token override takes priority over static config
            active_lora = self.lora_name
            if role_lora_override is not None:
                active_lora = role_lora_override if role_lora_override else None
            # [Story 111.23] Configurable use_lora flag: role override takes precedence over static node config
            use_lora_effective = getattr(self, "use_lora", True) if role_lora_override is None else bool(role_lora_override)
            if active_lora and use_lora and use_lora_effective:
                if active_lora in engine.get("available", []):
                    payload["model"] = active_lora
                else:
                    engine_name = engine.get("type", "engine")
                    logging.warning(
                        f"[{self.name}] LoRA '{active_lora}' not active on {engine_name}. Using base: {engine['model']}"
                    )

            # [Task 9.2] Enforce explicit JSON schema if provided
            if response_format:
                payload["response_format"] = response_format
            # [Task 19.7.1] Guided JSON Tool Calling (Option B)
            elif tools and not disable_tools:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "tool_call",
                        "schema": {
                            "type": "object",
                            "properties": {
                                "thought": {
                                    "type": "string",
                                    "description": "Your internal thought process and reasoning.",
                                },
                                "tool_name": {
                                    "type": "string",
                                    "description": "The name of the tool to use",
                                },
                                "arguments": {
                                    "type": "object",
                                    "description": "Arguments for the tool",
                                },
                            },
                            "required": ["thought"],
                        },
                    },
                }
        else:
            payload = {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": query},
                ],
                "stream": True,
                "think": False,
                "options": {
                    "temperature": temperature,
                    "num_predict": max_tokens,
                    "repeat_penalty": repetition_penalty,
                    "enable_thinking": False,
                    "stop": [
                        "\nUser:",
                        "\nPinky:",
                        "\n[PINKY]",
                        "\nBrain:",
                        "\n[BRAIN]",
                        "\nHuman:",
                        "\n---\n\n**Visible Consensus**",
                        "\n\n**Visible Consensus**:",
                        "Conversation has concluded",
                        "</thought>",
                        "</think>",
                    ],
                },
            }
            # [FEAT-344] Ollama Niceness: Only send model if explicitly configured.
            # If null/empty, Ollama uses the currently resident model.
            if engine.get("model"):
                payload["model"] = engine["model"]

        self._mirror_trace("send", payload, url=engine["url"], metadata=metadata)

        # [FEAT-T20.1] Token timing instrumentation
        full_response = ""
        token_count = 0
        ttft_ms = 0.0
        t0 = time.time()
        first_token = True
        stream_meta = {
            "first_token_time": None,
            "usage_completion_tokens": None,
            "usage_prompt_tokens": None,
        }
        try:
            stream_iter = (
                self._stream_vllm(engine["url"], payload, stream_meta=stream_meta)
                if engine["type"] in ("VLLM", "OMLX")
                else self._stream_ollama(engine["url"], payload, stream_meta=stream_meta)
            )
            async for token in stream_iter:
                if first_token and token:
                    ttft_ms = (time.time() - t0) * 1000.0
                    first_token = False
                full_response += token
                token_count += 1
                yield token

            duration_s = time.time() - t0
            self._mirror_trace("recv", full_response)

            # [FEAT-T20.1] Use stream_meta for authoritative TTFT and token count
            if stream_meta["first_token_time"] is not None:
                ttft_ms = (stream_meta["first_token_time"] - t0) * 1000.0
            final_tokens = stream_meta["usage_completion_tokens"] or token_count
            final_prompt_tokens = int(stream_meta["usage_prompt_tokens"] or 0)

            # [FEAT-T20.1] Emit telemetry event for hub collection
            self._emit_telemetry(
                request_id=request_id,
                ttft_ms=ttft_ms,
                total_tokens=final_tokens,
                duration_s=duration_s,
                engine_type=engine.get("type", ""),
                model=engine.get("model", ""),
                prompt_tokens=final_prompt_tokens,
            )
        except Exception as e:
            logging.error(f"[{self.name}] Generation failed: {e}")
            err_str = str(e)
            if (
                "Connect call failed" in err_str
                or "vLLM connection" in err_str
                or "ClientConnectorError" in err_str
                or "Connection failure" in err_str
            ):
                prefix = "Narf! " if self.name == "Pinky" else ""
                yield f"{prefix}The local engine is warming its anchors right now. Re-connecting momentarily!"
            else:
                yield f"Egad! Logic failure: {e}"

    def _start_telemetry_relay(self):
        """[FEAT-233.2] Dedicated thread for non-blocking token delivery."""
        # [FEAT-T20.1] Telemetry callback — wired by cognitive_hub after init
        self._on_telemetry = None

        def _relay_worker():
            while True:
                item = self.telemetry_queue.get()
                if item is None:
                    break
                try:
                    # In V5, Foyer is at 8765
                    requests.post(
                        "http://localhost:8765/stream_ingest", json=item, timeout=0.5
                    )
                except Exception:
                    pass
                self.telemetry_queue.task_done()

        threading.Thread(target=_relay_worker, daemon=True).start()

    def _broadcast_token(
        self,
        token,
        source_name,
        final=False,
        request_id="default",
        channel="primary",
        is_internal=False,
    ):
        """Threaded fire-and-forget relay via persistent worker."""
        payload = {
            "text": token,
            "source": source_name,
            "final": final,
            "request_id": request_id,
            "channel": channel,
            "is_internal": is_internal,
        }
        self.telemetry_queue.put(payload)

    def append_to_tool_log(self, tool_name, params_preview="", output_link=""):
        """[FEAT-411] Structured Append-Only Tool Log Archive with atomic writes."""
        try:
            os.makedirs(os.path.dirname(TOOL_LOG_PATH), exist_ok=True)
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
            parts = [f"- [{timestamp}] [{self.name}] called {tool_name}"]
            if params_preview:
                parts.append(f"with params {params_preview}")
            if output_link:
                parts.append(f"-> Output at [{output_link}](file://{output_link})")

            # Atomic write: .tmp + os.replace
            tmp_path = f"{TOOL_LOG_PATH}.tmp"
            with open(tmp_path, "a") as f:
                f.write(" ".join(parts) + "\n")
            os.replace(tmp_path, TOOL_LOG_PATH)
        except Exception as e:
            logging.error(f"[TOOL_LOG] Failed to append to tool log: {e}")

    def _emit_telemetry(
        self,
        request_id,
        ttft_ms,
        total_tokens,
        duration_s,
        engine_type,
        model,
        prompt_tokens=0,
    ):
        """[FEAT-T20.1] Fire telemetry callback if wired by hub."""
        # [SPR-41_5] Log generation completion to tool_log.md with trace link
        trace_path = os.path.join(LAB_DIR, "logs", f"trace_{self.name}.json")
        params_preview = (
            f"request_id={request_id}, tokens={total_tokens}, duration={duration_s}s"
        )
        self.append_to_tool_log("think", params_preview, output_link=trace_path)

        if callable(self._on_telemetry):
            try:
                self._on_telemetry(
                    {
                        "node": self.name,
                        "request_id": request_id,
                        "ttft_ms": round(ttft_ms, 2),
                        "prompt_tokens": int(prompt_tokens or 0),
                        "total_tokens": total_tokens,
                        "duration_s": round(duration_s, 3),
                        "engine_type": engine_type,
                        "model": model,
                    }
                )
            except Exception as e:
                logging.debug(f"[{self.name}] Telemetry emit failed: {e}")

        # HTTP POST to Foyer Router for decoupled processes
        payload = {
            "node": self.name,
            "request_id": request_id,
            "ttft_ms": round(ttft_ms, 2),
            "prompt_tokens": int(prompt_tokens or 0),
            "total_tokens": total_tokens,
            "duration_s": round(duration_s, 3),
            "engine_type": engine_type,
            "model": model,
        }

        def _send_http():
            try:
                import requests

                requests.post(
                    "http://localhost:8765/telemetry_ingest", json=payload, timeout=1.0
                )
            except Exception:
                pass

        import threading

        threading.Thread(target=_send_http, daemon=True).start()

    async def _stream_vllm(self, url, payload, stream_meta=None):
        """[FEAT-233] vLLM token generator."""
        async with aiohttp.ClientSession() as session:
            try:
                async with session.post(url, json=payload, timeout=120) as r:
                    if r.status != 200:
                        err = await r.text()
                        # [FEAT-431] Reactive 400 Context Overflow Fallback Retry
                        if r.status == 400 and (
                            "context length" in err.lower()
                            or "input_tokens" in err.lower()
                        ):
                            logging.warning(
                                f"[{self.name}] [FEAT-431] vLLM 400 Context Overflow caught! Truncating context by 25% and retrying once..."
                            )
                            try:
                                messages = payload.get("messages", [])
                                if messages and len(messages) > 1:
                                    last_msg = messages[-1].get("content", "")
                                    truncated_len = int(len(last_msg) * 0.75)
                                    messages[-1]["content"] = last_msg[-truncated_len:]
                                    payload["messages"] = messages
                                    payload["max_tokens"] = max(
                                        150, payload.get("max_tokens", 500) - 100
                                    )
                                    async with session.post(
                                        url, json=payload, timeout=120
                                    ) as r_retry:
                                        if r_retry.status == 200:
                                            async for line in r_retry.content:
                                                if line:
                                                    decoded = line.decode(
                                                        "utf-8"
                                                    ).strip()
                                                    if decoded.startswith("data: "):
                                                        if "[DONE]" in decoded:
                                                            break
                                                        try:
                                                            data = json.loads(
                                                                decoded[6:]
                                                            )
                                                            token = data["choices"][0][
                                                                "delta"
                                                            ].get("content", "")
                                                            if token:
                                                                yield token
                                                        except Exception:
                                                            continue
                                            return
                            except Exception as retry_ex:
                                logging.error(
                                    f"[{self.name}] [FEAT-431] Reactive 400 retry failed: {retry_ex}"
                                )

                        logging.error(f"[{self.name}] vLLM Error {r.status}: {err}")
                        trigger_pager(
                            f"vLLM Stream Error ({r.status}): {err}",
                            source="VLLM",
                            severity="ERROR",
                        )
                        yield f"Error: vLLM returned {r.status}: {err}"
                        return

                    async for line in r.content:
                        if line:
                            decoded = line.decode("utf-8").strip()
                            if decoded.startswith("data: "):
                                if "[DONE]" in decoded:
                                    break
                                try:
                                    data = json.loads(decoded[6:])
                                    if (
                                        stream_meta is not None
                                        and isinstance(data.get("usage"), dict)
                                    ):
                                        usage = data["usage"]
                                        if usage.get("completion_tokens") is not None:
                                            stream_meta["usage_completion_tokens"] = int(
                                                usage["completion_tokens"]
                                            )
                                        if usage.get("prompt_tokens") is not None:
                                            stream_meta["usage_prompt_tokens"] = int(
                                                usage["prompt_tokens"]
                                            )
                                    choices = data.get("choices") or []
                                    if choices:
                                        delta = choices[0].get("delta") or {}
                                        reasoning = delta.get("reasoning_content") or ""
                                        content = delta.get("content") or ""
                                        if (
                                            (reasoning or content)
                                            and stream_meta is not None
                                            and stream_meta.get("first_token_time")
                                            is None
                                        ):
                                            stream_meta["first_token_time"] = time.time()
                                        if content:
                                            yield content
                                except Exception:
                                    continue
            except aiohttp.ClientPayloadError as pe:
                logging.error(f"[{self.name}] Payload Error (vLLM Crash?): {pe}")
                yield f"Error: Engine communication broken ({pe})"
            except Exception as e:
                logging.error(f"[{self.name}] vLLM Connection failed: {e}")
                err_str = str(e)
                if any(
                    k in err_str
                    for k in [
                        "Connect call failed",
                        "vLLM connection",
                        "ClientConnectorError",
                        "Connection failure",
                        "Cannot connect to host",
                    ]
                ):
                    prefix = "Narf! " if self.name == "Pinky" else ""
                    yield f"{prefix}The local engine is warming its anchors right now. Re-connecting momentarily!"
                else:
                    yield f"Error: vLLM connection failed: {e}"

    async def _stream_ollama(self, url, payload, stream_meta=None):
        """[FEAT-233] Ollama token generator."""
        async with aiohttp.ClientSession() as session:
            try:
                async with session.post(url, json=payload, timeout=120) as r:
                    if r.status != 200:
                        err = await r.text()
                        logging.error(f"[{self.name}] Ollama Error {r.status}: {err}")
                        yield f"Error: Ollama returned {r.status}"
                        return
                    async for line in r.content:
                        if line:
                            try:
                                data = json.loads(line.decode("utf-8"))
                                token = data.get("message", {}).get("content", "")
                                if token:
                                    if (
                                        stream_meta is not None
                                        and stream_meta.get("first_token_time") is None
                                    ):
                                        stream_meta["first_token_time"] = time.time()
                                    yield token
                                if data.get("done"):
                                    if stream_meta is not None:
                                        if data.get("prompt_eval_count") is not None:
                                            stream_meta["usage_prompt_tokens"] = int(
                                                data["prompt_eval_count"]
                                            )
                                        if data.get("eval_count") is not None:
                                            stream_meta["usage_completion_tokens"] = int(
                                                data["eval_count"]
                                            )
                                    break
                            except Exception:
                                continue
            except aiohttp.ClientPayloadError as pe:
                self._engine_cache = None
                logging.error(f"[{self.name}] Payload Error (Ollama Crash?): {pe}")
                yield f"Error: Engine communication broken ({pe})"
            except Exception as e:
                self._engine_cache = None  # [FEAT-084] Clear cache on error
                logging.error(f"[{self.name}] Stream failed: {e}")
                err_str = str(e)
                if any(
                    k in err_str
                    for k in [
                        "Connect call failed",
                        "ClientConnectorError",
                        "Connection failure",
                        "Cannot connect to host",
                    ]
                ):
                    prefix = "Narf! " if self.name == "Pinky" else ""
                    yield f"{prefix}The local engine is warming its anchors right now. Re-connecting momentarily!"
                else:
                    yield f"Error: Stream failed: {e}"

    def _mirror_trace(self, phase, data, url=None, metadata=None):
        """[FEAT-078] Neural Trace: Persists black-box payloads for auditability."""
        try:
            lab_root = os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )
            log_dir = os.path.join(lab_root, "logs")
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, f"trace_{self.name}.json")
            mode = "a"
            entry = {
                "phase": phase,
                "timestamp": time.time(),
                "data": data,
                "metadata": metadata,
            }
            if url:
                entry["url"] = url
            with open(log_path, mode) as f:
                f.write(json.dumps(entry, indent=2) + "\n")
        except Exception:
            pass

    async def call_remote_tool(
        self, target_node: str, tool_name: str, parameters: dict
    ) -> str:
        logging.info(f"[{self.name}] Requesting remote tool: {target_node}.{tool_name}")
        return json.dumps(
            {
                "error": "Cross-node tool calling is in DESIGN. Use 'ask_brain' for delegation.",
                "suggestion": f"I cannot reach {target_node} directly.",
            }
        )

    def run(self):
        self.mcp.run()
