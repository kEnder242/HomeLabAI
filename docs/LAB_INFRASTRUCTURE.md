# Lab Infrastructure: The Physical Floor
**Role: [LAB] - Silicon Laws & Environment Anchors**

> [!IMPORTANT]
> **PURPOSE:** This is the technical ledger for the physical environment.
> **[LAB]**: Hardware specs, mount points, absolute local paths, and environment-specific playbooks (e.g., Turing-specific breakthroughs).

## 📍 Physical Storage & Mounts
| Mount Point | Label | Capacity | Purpose |
| :--- | :--- | :--- | :--- |
| `/` | `rpool` | ~40GB | System OS, Configs, Logs. **High Pressure.** |
| `/home` | `rpool` | ~600GB | User data, Venvs. **High Pressure.** |
| `/speedy` | `speedy` | 150GB | **High-Speed Btrfs SSD.** Primary home for LLM weights. |
| `/mnt/2TB` | `2TB` | 2TB | Bulk storage (Ext4). |
| `/media/jallred/jellyfin` | `jellyfin` | 4TB | Media & Cold Archive (Ext4). |

## 🛠️ Tool Availability
*   **Migration**: `rsync`, `rclone` (configured for GDrive).
*   **Monitoring**: `nvidia-smi` (v550+), `df -h`, `lsblk`, `NVIDIA DCGM` (Continuous Telemetry).
*   **Automation**: `systemd` (`lab-attendant.service`).

## ⚙️ Hardware Characteristics
*   **Host**: `z87-Linux` (Native).
*   **GPU**: NVIDIA RTX 2080 Ti (11GB VRAM).
    *   **Architecture**: Turing (`sm_75`).
    *   **Constraint**: No native `bfloat16` support for fused kernels (use `float16` for Liger).
*   **Network**: Tailscale MagicDNS active.

## 📡 Transport Layer & Systemd Service Topology (V2)
| Unit / Protocol | Type | Scope | Port / Path | Purpose & Role |
| :--- | :--- | :--- | :--- | :--- |
| **Prometheus Exporter** | Service | `system` | `:8000` | Real-time hardware telemetry exporter (`hw_temp`, `package_power`, `cpu_load`). |
| **`chroma-server.service`** | Service | `user` | `:8001` | Persistent ChromaDB HTTP Vector Database (5 collections). |
| **`headroom-proxy.service`** | Service | `user` | `:8787` | Headroom Token Optimization Proxy for subagents. |
| **`opencode.socket`** | Socket | `user` | `0.0.0.0:4096` | Public Scale-to-Zero LAN Web UI Gateway (`http://192.168.1.238:4096/`). |
| **`opencode-proxy.service`** | Service | `user` | `:4096` ➔ `:4097` | Systemd Socket Proxy (`StopWhenUnneeded=true`, proxies 4096 to 4097). |
| **`opencode-core.service`** | Service | `user` | `127.0.0.1:4097` | Core OpenCode/Codex REST engine (`Headroom wrap codex serve`). |
| **`field-notes.service`** | Service | `system` | `:9001` | Python HTTP Server serving the Field Notes static dashboard. |
| **`acme-pager.service`** | Service | `system` | `:8501` | Neural Pager Streamlit activity log dashboard. |
| **`field-notes-nightly.timer`** | Timer | `system` | `02:00 AM` | Nightly 2:00 AM maintenance sweep triggering `field-notes-nightly.service` (`nightly_forge.py`). Note intake runs in Step 7 (`mass_scan.py --once` / `nibble_v2.py`) until 05:00 AM cutoff. |
| **vLLM Engine** | OpenAI API | `local` | `:8088` | Unified 3B Base Model inference (`llama-3.2-3b-instruct-awq`). |
| **Acme Foyer & Bicameral Hub** | HTTP / WS | `system` | `:8765` | Lab Attendant Foyer (REST `/status`, `/wake`, `/hard_reset`, `/ambient_recall`) & Bicameral WebSocket Coordination. |

## 🔗 Critical Symlinks
*   `~/Dev_Lab/models/hf_downloads` -> `/speedy/models` (In progress).

---

## 🚀 Infrastructure Playbooks

### LAB-001: Silicon Bringup (Hardware & Service Restoration)
**Objective**: Restore the Lab environment from a powered-off or crashed state.

1.  **Hardware/Driver Audit**:
    *   Execute `nvidia-smi`.
    *   **Success**: Driver version (e.g., 550+) and CUDA (e.g., 12.4+) reported.
    *   **Failure**: If "could not communicate with driver," perform kernel/driver maintenance and reboot.

2.  **The Invariant Sensory Core (EarNode)**:
    *   **Action**: Verify `EarNode` (NeMo) is responsive before starting cognitive engines.
    *   **Logic**: Sensing is the invariant constant of the Lab; reasoning is secondary.

3.  **Orchestrator Liveliness (`lab-attendant`)**:
    *   **Action**: `acme_attendant lab_heartbeat`
    *   **Verification**: Should return JSON with `[BOOT_HASH]`.
    *   **Autonomous Safety**: Employs the **Parallel Assassin [FEAT-119]** logic (`SIGKILL` + 2s kernel settle) to autonomously clear port 8765/8088 contention, eliminating manual `pkill` requirements.

4.  **Lab Server Ignition**:
    *   **Action**: `acme_attendant lab_start`
    *   **Logic**: Triggers the **Resident Handshake Gate [FEAT-165]**, blocking until all nodes are resident.
    *   **Verification**: `acme_attendant lab_status` (Watch for `[READY] Lab is Open`).

5.  **Uplink Verification**:
    *   `tail -f HomeLabAI/server.log` 
    *   Handshake via `intercom.py`.

### LAB-002: vLLM 0.16.0 Breakthrough Recipe (Turing/RTX 2080 Ti)
**Objective**: Maintain high-fidelity vLLM residency on 11GB Turing hardware without Ray/NCCL deadlocks.

#### 🍼 Baby Step 1: Residency & Inference Verified (Llama-1B)
*   **Goal**: Prove the stock v0.16.0 binary can pass the "333MiB Wall" and generate text.
*   **The Special Sauce**: `NCCL_SOCKET_IFNAME=lo` was the final missing piece, stabilizing the internal ZMQ handshakes.
*   **The Breakthrough Command**:
    ```bash
    NCCL_SOCKET_IFNAME=lo NCCL_P2P_DISABLE=1 VLLM_ATTENTION_BACKEND=XFORMERS \
    nohup ./.venv_vllm_016/bin/python3 -m vllm.entrypoints.openai.api_server \
        --model /speedy/models/Llama-3.2-1B-Instruct \
        --dtype float16 \
        --enforce-eager \
        --gpu-memory-utilization 0.5 \
        --max-model-len 4096 \
        --port 8088 > manual_vllm_step1.log 2>&1 &
    ```
*   **Result**: ✅ **SUCCESS**. VRAM reached 6.5GB. Coherent text ("*Pong*") verified via port 8088.

#### 🍼 Baby Step 2: Architecture Scar (Qwen-3B)
*   **Goal**: Upgrade to the "Unity" target (3B model).
*   **The Command**:
    ```bash
    NCCL_SOCKET_IFNAME=lo NCCL_P2P_DISABLE=1 VLLM_ATTENTION_BACKEND=XFORMERS \
    nohup ./.venv_vllm_016/bin/python3 -m vllm.entrypoints.openai.api_server \
        --model /speedy/models/Qwen2.5-3B-Instruct \
        --dtype float16 \
        --enforce-eager \
        --gpu-memory-utilization 0.5 \
        --max-model-len 4096 \
        --port 8088 > manual_vllm_step2.log 2>&1 &
    ```
*   **Result**: ❌ **FAILURE**. EngineCore failed with `KeyError: 'layers.0.mlp.gate_up_proj.weight'`.
*   **SCAR: Architecture Sensitivity**: vLLM 0.16.0's V1 engine is aggressive about weight-key naming. Qwen2.5 weights in `/speedy/models` lack the gate/up projection mapping expected by the v0.16.0 `Qwen2ForCausalLM` loader.

#### 🍼 Baby Step 4: SML Restoration & Phi-3.5-AWQ (The Fidelity Ladder)
*   **Goal**: Restore the "Small/Medium/Large" tiering using Turing-optimized models.
*   **Model Selection**: Standardized on **AWQ** for 3B+ models to ensure KV cache headroom.
*   **SNAG: Zombie VRAM Pressure**: Encountered a state where `nvidia-smi` reported 333MiB, but vLLM detected only 2.86GB free. This was caused by "Ghost" multiprocessing or ZMQ buffer residues from previous failed ignitions.
    *   **FIX**: A total **Silicon Purge** (`sudo fuser -kv /dev/nvidia0`) is mandatory if switching model architectures (e.g., Llama -> Phi).
*   **SNAG: FP16 Weight Pressure**: Verified that **Phi-3.5-mini (FP16)** is incompatible with 11GB vLLM v1. Its ~8GB weight footprint leaves < 1GB for KV cache after engine overhead.
    *   **FIX**: Pull and use **AWQ** versions for all models > 1B parameters.
*   **Result**: ✅ **SUCCESS**. Verified a three-tier Fidelity Ladder:
    *   **LARGE**: Llama-3.2-3B-AWQ (Verified ~6.5GB)
    *   **MEDIUM**: Phi-3.5-mini-AWQ (Verified ~5.5GB)
    *   **SMALL**: Llama-3.2-1B-FP16 (Verified ~4.5GB)

*   **SCAR: The WebSocket Hang (Mar 3, 2026)**: Attempting to `await ws.recv()` inside a synchronous shell command without a global timeout blocks the Agent turn. If the model chooses a tool instead of a direct response, the script hangs forever, triggering the CLI watchdog.
*   **STRATEGY: The Loopback Moat (127.0.0.1 vs 0.0.0.0)**:
    *   **Dev/Transitory**: Bind to `127.0.0.1` to ensure internal stability and zero external exposure during refactors. This aligns with the `lo` breakthrough (LAB-002) by preventing physical IP handshake traps.
    *   **Production**: Bind to `0.0.0.0` for appliance-grade reachability across the Bicameral network (Linux <-> Windows), secured via Cloudflare/Zero-Trust.
*   **Mandate**: Use "Trigger-Poll-Observe" pattern via Attendant registers and Trace Delta Capture.
*   **SCAR: The Physical IP Trap**: Without `NCCL_SOCKET_IFNAME=lo`, vLLM attempts handshakes on the physical NIC (192.168.x.x). On the Z87 board, this overhead causes a race condition that results in the process silently exiting during the ZMQ/NCCL initialization phase.
*   **SCAR: The HF Shadow-Lookup**: All local model paths **must be absolute** (starting with `/`). If a relative path is used, vLLM 0.16.0 defaults to a HuggingFace repository lookup and triggers an `OSError` crash.
*   **SCAR: The Watchdog Reaper**: The vLLM v1 core requires a ~45s warmup. If the parent CLI tool terminates before this completes, the background engine is often reaped unless decoupled via `nohup` or `systemd`.

### LAB-005: Modular Hub Architecture (v4.8 Refactor)
**Objective**: Decouple the monolithic `acme_lab.py` into specialized managers to improve maintainability and residency efficiency.

1.  **Sensory Layer (`SensoryManager`)**:
    *   **Role**: Handles binary audio buffers, VAD (Voice Activity Detection), and EarNode (NeMo) residency.
    *   **Invariant**: EarNode must be loaded **before** any cognitive nodes to claim contiguous VRAM.
2.  **Cognitive Layer (`CognitiveHub`)**:
    *   **Role**: Encapsulates reasoning logic, tool extraction, and node dispatching.
    *   **Feature**: Employs robust regex-based JSON extraction to handle banter-wrapped tool calls.
3.  **Observability Layer (Montana Protocol)**:
    *   **Role**: Centralized in `src/infra/montana.py`.
    *   **Function**: Reclaims log visibility from third-party libraries and injects the 4-part fingerprint `[BOOT_HASH : COMMIT : ROLE : PID]` into all streams.

4.  **Validation Checkpoints**:
    *   **The Settle Window**: 15s mandatory silicon settle during Ignition and Shutdown.
    *   **The Wall**: Pass 333MiB VRAM usage within 20s.
    *   **Residency**: Pass 6000MiB+ VRAM allocation.
    *   **Warmup**: FlashInfer attention warmup must complete (approx 45s).
    *   **Inference**: Verify with "Narf! Ping" completion.

5.  **Reaping Protocol**:
    *   **Logic**: [FEAT-316.1] SIGTERM -> 2s Settle -> SIGKILL.
    *   **Goal**: Ensure clean handle release by the NVIDIA kernel driver.

### LAB-003: The Unity Pattern (Multi-LoRA Residency)
**Objective**: Optimize multi-agent residency on the 11GB Turing budget.

> [!IMPORTANT]
> **Unity vs. SML**: The Unity Pattern (Single Active Foundation) should NOT be conflated with the **SML (Small/Medium/Large) Fallback** logic. 
> 1. **Unity** ensures that at any given moment, all active nodes share the *current* resident foundation to save VRAM. 
> 2. **SML** provides the resilience ladder to *switch* the entire foundation (the Unity base) to a different tier (e.g., 3B to 1B) during mode transitions (e.g., Text-Only to Voice Gateway).

1.  **Architecture**: The full Bicameral Mind (Pinky, Brain, Architect, Archive) should target a shared VRAM footprint using a **Unified Base Model** (e.g., Llama-3.2-3B) via vLLM 0.16.0.
2.  **Fast-Switching**: Leverage `--enable-lora` to swap node personas (Brain_v1, Pinky_v1) without reloading base weights.
3.  **SCAR: Windows Model Isolation**: Windows (Node 'Brain') does NOT need to sync with Linux models. Attempting to force identical weight sets across the bridge is a performance trap. Windows should leverage the RTX 4090's capacity for Mixtral/Llama-70B independently of the Linux resident tiering.

### LAB-004: vLLM Multi-LoRA Manifest
**Objective**: Hardcode model and adapter paths for consistent Turing residency.

1.  **Verified Foundation Paths**:
    *   **LARGE/MEDIUM**: `/speedy/models/llama-3.2-3b-instruct-awq`
    *   **SMALL**: `/speedy/models/Llama-3.2-1B-Instruct`
2.  **Adapter Path**: `/speedy/models/adapters/`.
    *   `brain_v1`: Strategic strategic adapter.
    *   `pinky_v1`: Intuitive gateway adapter.
3.  **Registration**: All models must be registered in `infrastructure.json` with absolute paths to prevent "Weight Volatility."

### LAB-006: ICM Hybrid Memory Pipeline (Daemon Embedding & Async Extraction)
**Objective**: Optimize persistent memory ingestion during high-density OpenAgent developer subagent runs.

1.  **Architecture**: Decouple synchronous tool calls from ONNX model cold-starts. Vector embeddings are generated via the resident ChromaDB daemon (`http://localhost:8001`), avoiding 2GB process spikes.
2.  **Deferred Queueing**: Tool outputs are logged to `pending_queue.jsonl` instantly and vectorized asynchronously via `icm extract-pending` during session pauses or idle windows.
3.  **Efficiency**: Eliminates 100%+ CPU spikes and 1.8GB-2.0GB RAM allocations per subagent turn while retaining 100% cross-session memory integrity.


### LAB-007: ChromaDB HTTP Vector Daemon (Port 8001)
**Objective**: Maintain a persistent background ChromaDB vector service for sub-second embedding retrieval and git pre-commit hook synchronization.

1.  **Architecture**: Managed via systemd user service `chroma-server.service` (`ExecStart=chroma run --path ~/AcmeLab/chroma_db --port 8001`).
2.  **Resource Limits**: Configured with `MemoryHigh=1G` and `MemoryMax=1.5G` to guarantee non-disruptive memory residency on host `z87-Linux`.
3.  **Circuit Breaker Integration**: Configured with `StartLimitIntervalSec=60s` and `StartLimitBurst=3` (BKM-038). All client scripts (`sync_chroma_dna.py`, `archive_node.py`, `refine_gem.py`) implement a graceful `try HttpClient(port=8001) except Exception: PersistentClient(...)` failover.

### LAB-008: Headroom Token Optimization Proxy (Port 8787)
**Objective**: Intercept subagent LLM tool outputs to compress context by 60–90% before dispatching queries to model providers.

1.  **Architecture**: Managed via systemd user service `headroom-proxy.service` (`ExecStart=python -m headroom.cli proxy --port 8787`).
2.  **Resource Limits**: Configured with `MemoryHigh=500M` and `MemoryMax=1000M` to maintain lightweight memory residency.
3.  **Circuit Breaker Integration**: Configured with `StartLimitIntervalSec=60s` and `StartLimitBurst=3` (BKM-038).

### LAB-009: Field Notes Intake Architecture & Sparse Daytime Cadence (Story 110.4 / FEAT-416)
**Objective**: Maintain zero-concurrency overnight maintenance scheduling (BKM-099) while enabling responsive, non-blocking note intake without 24/7 background daemons.

1.  **Zero 24/7 Background Daemons**: Continuous background daemon `field-notes-nibbler.service` is permanently retired to prevent unmanaged CPU churn and avoid tripping the Lab Attendant's idle timer.
2.  **Sparse Daytime Intake Cadence (Story 110.4 / BKM-086)**:
    *   **Architecture**: `Portfolio_Dev/field_notes/nibble_v2.py` is tuned to execute outside of nightly in bounded, sparse batches (default `limit=2` chunks per invocation).
    *   **Foyer Intercom Socket Preemption**: Daytime execution is protected against conversational interference via `check_foyer_intercom_active()`, which probes established TCP sockets on port 8765 (`ss -t state established '( sport = :8765 or dport = :8765 )'`) and `/tmp/foyer_intercom.lock`. If an interactive session is detected, Nibbler yields instantly.
    *   **Silicon Memory & Zero Host Spilling**: As certified in Sprint 110 (Stories 110.18–110.20 / `moe-cuda-rpc`), the 35B parameter model does **NOT** remain resident in host system (DDR3) memory. It resides 100% inside the 23GB dedicated dual-GPU pool (RTX 2080 Ti 10GB CUDA + Intel Arc B580 12GB RPC) with `--no-host`. Nibbler operates with a lightweight ~30MB memory footprint and yields only if available host RAM drops below 0.8 GB.
3.  **Nightly Maintenance Sweep (`field-notes-nightly.timer`)**:
    *   **Architecture**: Managed via systemd timer `field-notes-nightly.timer` (`OnCalendar=*-*-* 02:00:00`) triggering oneshot service `field-notes-nightly.service` (`nightly_forge.py`). Heavy GPU LoRA training and diamond gem refinement (`refine_gem.py`) remain strictly quarantined to this window (`FEAT-416`).
    *   **Intake & Mass Scan (Excised from Nightly per SPR-112.1)**: Nibbler and `mass_scan.py` are strictly disabled during overnight maintenance and transitioned exclusively to daytime batch execution. Step 7 now performs only lightweight historical journal-to-DNA bridging, eliminating morning VRAM contention and paging stalls.
    *   **Thermal Soak Cooldown & Host Swap Recycling (Story 111.22 / FEAT-416 / SPR-112.1)**: During the 30-minute quiet settling window (02:00–02:30 AM) while VRAM is quiesced (Foyer in `/sleep`), the forge executes `flush_swap_residency()` (restarting `headroom-proxy.service` to purge remote NVSHMEM swap) and `flush_host_swap()` (`vm.drop_caches=3` followed by local `swapoff -a && swapon -a`), recycling host SSD swap before model re-ignition.
    *   **State & Queue**: Tracks progress in `Portfolio_Dev/field_notes/data/chunk_state.json` and `queue.json`. Logs to stdout and `pinky.log` (with `pinky_v2.log` symlinked for backward compatibility).

### LAB-010: Apple M5 Inference Node Integration & Async Judge Protocol
**Objective**: Integrate Node 3 (Apple M5 MacBook Air 10-Core CPU, 32GB Unified Memory) into the Round Table topology as an ultra-fast Metal-accelerated OpenAI-compliant REST provider and asynchronous 131K sanity judge.

1.  **Node Hardware & Network Identity**:
    *   **Host**: Apple M5 MacBook Air (10-Core CPU, 32 GB Unified Memory).
    *   **Primary IP**: `192.168.1.46` (Wired Ethernet `en5` over Orbi Netgear RBR760 router).
    *   **Remote Admin SSH**: `ssh jasons-air@192.168.1.46`.
2.  **Active Software Stack & Ports**:
    *   **oMLX v0.8.5 Daemon (Loopback)**: `http://127.0.0.1:8000/v1` (`/Users/jallred/LLM/.venv-omlx-0.8.5/bin/omlx serve`, loopback-bound per oMLX 0.8.5 non-loopback `--api-key` policy).
    *   **Headroom Proxy (LAN Gateway)**: `http://192.168.1.46:8002/v1` (`control_api.py` `0ff4cd0`, `affine8` 8-bit KV Cache, 128k context, dynamic model alias `default` → `Tess-4.5-26B-A3B-oQ3e`, rollback aliases `bonsai2`, `27b`; exposes `GET /metrics` + `last_telemetry`, `normalize_chat_payload()` defaulting legacy suppress flags & `response_format` to `reasoning_effort: "minimal"`, and `preserve_thinking` on `POST /thinking`).
    *   **Active Model**: `Tess-4.5-26B-A3B-oQ3e` (`migtissera/Tess-4.5-26B-A3B` text-only `oQ3e` MoE 3B-active in `12.2 GB` on disk / **`12.68 GB` resident RAM** with active **`incoai/Inkling-2-Mini-DFlash2` (`drafter: "dflash2"`)** — `0.24–0.25s` warm TTFT, `33–44 tok/s`, up to `95.6%` accept / `4.14 tok/cycle`; bundled DSpark MTP retained as instant `POST :8002/drafter` toggle).
    *   **Open-WebUI Dashboard**: `http://192.168.1.46:3000` (Port 3000 visual management UI).
3.  **Paths & Environment Relaunch Recipes**:
    *   **oMLX v0.8.5 Service**: `~/M5-Local-oMLX/omlx_service.sh` (`com.jallred.omlx.service` + `com.jallred.omlx.control`, parallel rollback venv `.venv-omlx` `0.6.4`).
    *   **Open-WebUI Venv**: `OPENAI_API_BASE_URL="http://127.0.0.1:8000/v1" WEBUI_AUTH=False ~/.venv-webui/bin/open-webui serve --port 3000 --host 0.0.0.0`
    *   **Model Storage**: `~/.omlx/models/Tess-4.5-26B-A3B-oQ3e` & `~/.cache/huggingface/hub/`
4.  **Async 131K Evaluation & Two-Lane Feedback Loop**:
    *   Driven by `src/nodes/mlx_judge_node.py`. Evaluates full 131K turn traces asynchronously without delaying initial response streaming.
    *   **Factual/Archive Feedback**: Corrections route to ChromaDB (`:8001`) and `refine_gem.py`.
    *   **Style/Persona Feedback**: Retorts route to offline LoRA dataset (`cli_voice_v1`).
### LAB-011: OpenAgent Swarm Service Topology (Ports 4096/4097 & Scale-to-Zero)
**Objective**: Maintain high-fidelity local OpenAgent swarm delegation with Scale-to-Zero idle proxying and zero orphan port collisions.

1.  **Architecture**:
    *   **Core Engine (`opencode-core.service`)**: Managed as a systemd user service executing `/usr/local/bin/headroom wrap codex -- serve --port 4097 --hostname 127.0.0.1 --mdns false`.
    *   **Public Gateway (`opencode.socket` + `opencode-proxy.service`)**: Listens on `0.0.0.0:4096` (`TriggerLimitIntervalSec=0`) and proxies incoming LAN traffic on `http://192.168.1.238:4096/` to `127.0.0.1:4097`.
2.  **Scale-to-Zero Behavior**: `opencode-proxy.service` uses `StopWhenUnneeded=true` and `--exit-idle-time=5m` to gracefully release socket proxies when idle.
3.  **Strict Lifecycle Mandate**: All service lifecycles MUST be managed strictly via systemd (`systemctl --user start|stop|restart opencode-core.service`). Manual execution of `codex serve` or background CLI daemons (`&`, `nohup`) outside of systemd is strictly prohibited to prevent orphan process collisions on port 4097.
4.  **Cgroup Hard Memory Shield (Desktop Protection)**: `opencode-core.service` enforces `MemoryMax=1.8G`, `MemorySwapMax=0`, and `OOMScoreAdjust=1000`. This strictly forbids OpenCode from spilling into physical disk swap. If OpenCode exceeds 1.8GB RAM, systemd terminates it cleanly in milliseconds, preserving 100% desktop/RDP stability.

### LAB-012: Dual-Channel Agent Context Architecture (ICM Hook + CLaRa DNA MCP)
**Objective**: Guarantee that all builder agents (AGY, OpenAgent) automagically receive grounded FEAT specs, BKM protocols, and infrastructure playbooks in their prompt context before every turn — while maintaining on-demand tool access for deep exact-ID lookups.

1.  **Automagic Context Injection Channel (ICM Hook)**:
    *   **Engine**: ICM (`/home/jallred/.local/bin/icm`) configured via `~/.config/icm/config.toml` (`provider = "chroma"`, `chroma_url = "http://localhost:8001"`).
    *   **Hook**: Registered under `BeforeAgent` in `~/.gemini/antigravity-cli/settings.json` (`icm hook prompt`).
    *   **Behavior**: Executes semantic vector similarity searches against ChromaDB `:8001` on every prompt, automagically prepending top matching context to the prompt before turn generation.
2.  **On-Demand Tool Bridge Channel (CLaRa DNA MCP Server)**:
    *   **Engine**: `clara-dna` FastMCP server (`HomeLabAI/src/mcp/clara_dna_mcp_server.py`) using `chromadb.HttpClient` on port `8001`. Zero VRAM, zero GPU, <1MB RAM.
    *   **Registration**: Registered in `~/.gemini/config/mcp_config.json` (AGY) and `HomeLabAI/.opencode.json` (OpenAgent).
    *   **Tools**: Exposes `query_dna()`, `get_protocol()`, and `list_collections()`.
3.  **Response Transparency Badge Protocol (UI Feedback Loop)**:
    *   **Rule**: Every builder agent response renders a compact top-level header summarizing ambient memories and active CLaRa anchors (e.g. `> 🧠 **Active Memory**: [ICM: ...] • [CLaRa: ...]`).
    *   **Purpose**: Provides immediate real-time verification that semantic memory retrieval is active and healthy on every turn, allowing rapid feedback and anchor tuning without polluting terminal stderr/stdout streams.

### LAB-013: ICM Embedding Model Swap (The Real 2GB Memory Reclaim)
**Objective**: Eliminate the ~2GB resident RAM footprint of `icm serve` by swapping the embedding model weights from the multilingual behemoth to a lightweight English model. This was the *actual* memory-pressure fix — the store data (memories.db) was only ~10MB, and no amount of curation reclaimed the resident weights.

1.  **The One-Liner**: Edit `~/.config/icm/config.toml`, set `[embeddings] model = "Xenova/bge-small-en-v1.5"`, then `systemctl --user restart opencode-core.service` (icm is a child of `codex serve`, no standalone unit).
2.  **The Core Logic (Critical Key Distinction)**:
    *   `[embeddings]` (**PLURAL**) = the model weights loaded in-process by `icm serve`.
    *   `[embedding]` (**SINGULAR**) = the storage provider (`provider = "chroma"`, `chroma_url = "http://localhost:8001"`).
    *   These are DIFFERENT keys. Changing `[embedding]` does nothing to the resident model.
3.  **The Measured Result (cold boot)**: `icm serve --compact` RSS **2.07 GB → 16 MB**. Entire `opencode-core` cgroup **3.2 GB → 1.1 GB**, swap.current → 0.
4.  **The Trigger**: `memory.swap.current` climbing past the 3.0G cgroup limit; `icm serve` RSS ~2GB even after a clean service restart (proving resident weights, not accumulated garbage).
5.  **The Scars / Gotchas**:
    *   Model is loaded at **boot only** — config changes are inert until `opencode-core.service` restarts.
    *   **Dimension mismatch symptom**: if the running server still has old weights (768-dim) and writes into a store expecting new dims (384-dim), you get `Dimension mismatch for inserted vector... Expected 384 dimensions but received 768`. This is the tell that a restart is pending, NOT a store corruption.
    *   Tradeoff: `bge-small-en` is English-focused. If multilingual recall is ever needed, use `intfloat/multilingual-e5-small` (same shrink principle, keeps languages).

### LAB-014: ZFS Dataset Quotas (Disk Guardrails on rpool)
**Objective**: Prevent "disk full" incidents from runaway Steam updates (~doubles on patch) and model downloads. The disk-analog of the cgroup MemoryMax shield — implemented natively in ZFS, no daemon needed.

1.  **The One-Liner**:
    ```bash
    sudo zfs set quota=200G    rpool/USERDATA/home_xu2wtk/steam
    sudo zfs set refquota=380G rpool/USERDATA/home_xu2wtk
    ```
2.  **The Core Logic**:
    *   `quota` = dataset + its children (recursive bucket). Used on the leaf `steam` dataset.
    *   `refquota` = the dataset's OWN referenced data only (children excluded). Used on `home_xu2wtk` so Steam's 200G bucket doesn't count against home's cap.
    *   Combined ceiling ≈ 580G on the 736G pool, leaving real headroom vs. the "just under the disk" trap.
3.  **The Math Lesson (the trap avoided)**: A naive `refquota=450G` on home is *above* the pool's physically-free space (~278G) — it would never trigger before the pool itself hits ENOSPC, making it a fake guardrail. Quotas must be sized against **taxable pool space** (pool size − OS/swap/snapshot reserve), not the raw disk number.
4.  **The Trigger**: Steam patch doubling a 61G game (HL:Alyx / ELDEN RING) transiently; model downloads into `~/.cache/` filling home.
5.  **The Scars**: Both reversible via `sudo zfs set quota=none <ds>` / `refquota=none`. Existing data is untouched — quotas only block *new* writes over the line.

### LAB-015: sanoid Snapshot Rotation (Home Only, Steam Excluded)
**Objective**: Automated rollback safety net for `/home` via ZFS snapshots with retention — cheap, diff-based, and explicitly NOT covering Steam (game files are a re-downloadable cache).

1.  **The One-Liner**: `sudo apt-get install -y sanoid` → write `/etc/sanoid/sanoid.conf` → `sudo systemctl enable --now sanoid.timer`.
2.  **The Core Logic (config)**:
    ```ini
    [rpool/USERDATA/home_xu2wtk]
        use_template = production
        recursive = no          # ← Steam is a CHILD dataset; this keeps it untouched
        hourly = 24
        daily = 14
        weekly = 8
        autosnap = yes
        autoprune = yes
    ```
    *   Steam double-locked: `recursive = no` in config **plus** `sudo zfs set com.sun:auto-snapshot=false rpool/USERDATA/home_xu2wtk/steam` (survives future recursive configs).
    *   `sanoid.service` (take snapshots) runs on a 15-min tick; materialization only at hourly/daily/weekly boundaries. `sanoid-prune.service` runs after and enforces retention.
3.  **The Base Anchor**: `rpool/USERDATA/home_xu2wtk@base-20260805-221656` — the "base = now" marker. All autosnaps diff from it.
4.  **The Trigger**: The 10:38 AM freeze incident family — the exact "dev'ed a venv into oblivion" / "bad update" moments that previously meant full rebuild.
5.  **The Scars**:
    *   Config file must use the **full dataset name** (`rpool/USERDATA/...`), not the abbreviated `home_xu2wtk` — sanoid matches literals.
    *   Distro package creates `/etc/sanoid/` lazily; `tee` to it fails on first run if the dir doesn't exist.
    *   Service runs with `TZ=UTC` (distro unit) — snapshot names carry UTC timestamps; don't be confused by the hour offset.

### LAB-016: ICM Raw Tool-Output Capture — Root Cause & Disable
**Objective**: Stop ICM's memory store from re-bloating with garbage. The recurring "986 garbage entries" purge loop was caused by raw agent tool-output capture — NOT the ignore-rule deficiency everyone assumed.

1.  **The One-Liner**: Two-file fix —
    *   `~/.config/icm/config.toml`: replace ineffective `auto_extract = false` with `[extraction] enabled = false / extract_every = 1000000 / store_raw = false`.
    *   `~/.claude/settings.json`: replace `PostToolUse` command `icm hook post` with `true` (no-op). Backup at `settings.json.bak-icm-capture-20260805212406`.
2.  **The Core Logic**: `icm serve --compact` (opencode MCP) was auto-storing **every agent tool call's raw output** as a memory, namespaced by cwd-derived topic (`context-Dev_Lab`). Proven live: merely reading a config file created a memory entry. `auto_extract=false` only disabled the *synchronous LLM summary path* — the raw capture gate is `[extraction] enabled / extract_every / store_raw` (binary source: `if (toolCallCount < EXTRACT_EVERY) return`).
3.  **The Trigger**: `icm` health audit showing 5 topics flagged; store re-bloating 186 → garbage within days of a 986-entry purge.
4.  **The Scars / Nuance**:
    *   `icm_memory_store` / `icm store` (explicit MCP path) is SEPARATE and still works — that's the intended way to persist knowledge.
    *   The running `icm serve` caches config; disable only takes effect after service restart (same restart gotcha as LAB-013).
    *   This is a **hygiene** fix, not a RAM fix — it stops the *write* disease; the 2GB was never the data (see LAB-013).

### LAB-017: Memory Shield Stack (cgroup Limits + SSH Resilience)
**Objective**: Contain agent/editor memory hogs inside cgroup fences so swap storms never freeze the desktop or kill SSH — the layered defense proven during the 10:38 AM freeze forensics.

1.  **The One-Liner (drop-ins, persistent across reboot)**:
    ```bash
    # opencode-core.service.d/20-memory-limits.conf   + code-server@.service.d/20-memory-limits.conf
    [Service]
    MemoryHigh=3.0G    # opencode: 1.5G for code-server
    MemoryMax=3.5G     # opencode: 2.0G for code-server
    MemorySwapMax=3.0G # opencode: 1.0G for code-server
    ```
    Live-apply without restart: `sudo systemctl set-property --runtime <unit> MemoryMax=... MemoryHigh=... MemorySwapMax=...`
2.  **The Core Logic (the three layers that keep SSH alive)**:
    *   **`ssh.socket` socket-activation** — sshd spawns only per-connection; tiny footprint; the listener is kernel-level and unkillable by OOM.
    *   **`systemd-oomd`** — on pressure, kills the biggest offenders in systemd-managed cgroups. Points the knife at the whale, not your sshd.
    *   **cgroup limits on opencode/code-server** — pressure stays local to the slice instead of consuming the whole box.
3.  **The Trigger**: `memory.swap.current` near cap; mouse/RDP freezing under swap reclaim (the original 10:38 AM symptom).
    *   VS Code's Remote-SSH processes are per-connection (`~/.vscode-server/`, `--enable-remote-auto-shutdown`) and communicate via `/tmp/code-*` sockets.
    *   `code-tunnel.service` is an active **systemd user unit** (`~/.config/systemd/user/code-tunnel.service` -> `/home/jallred/.vscode/cli/code-tunnel.service`), managing the persistent Microsoft Dev Tunnel named `z87-linux` (cluster: `usw2`) with dedicated state in `~/.vscode/cli/`. It was previously mislabeled as a phantom unit because audits checked `/etc/systemd/system/` (system scope) rather than `systemctl --user`.
    *   Auth: `KbdInteractiveAuthentication no`, no PasswordAuthentication override = key-only, root off — the reason the SSH lifeline is safe to rely on.
4.  **`lab-attendant.service` Cgroup Fence (`[LAB-103]` / Nov 13, 2026 Verified)**:
    *   Drop-in `/etc/systemd/system/lab-attendant.service.d/50-memory-limit.conf` enforces `MemoryHigh=3.5G` and `MemoryMax=4.0G` across the entire attendant slice (`acme_foyer_v5`, `acme_ignition_v5`, 5 resident nodes, `ggml-rpc-server`, and `llama-server`).
    *   **Sufficiency Post-`LAB-122`:** Steady-state anonymous heap across all 10 processes is only **~`738 MiB`** (`anon`); the remaining **`~2.69 GiB`** reported in `Memory: 3.4G` is clean, instantaneously evictable `mmap` file page cache (`file`) from `-lm auto`, confirming `3.5G / 4.0G` is sufficient while actively protecting the host from any future inference leak.

### LAB-018: claude-mem Removal & Memory Manager Standardization
**Objective**: Canonize the record from sprint-49 forensics — the root cause of the "OpenCode eats 4GB" / recurring freeze incidents was the claude-mem plugin, and the durable fix is removal + ICM standardization. Documented here as the actual reproduction commands, including the two install locations.

1.  **The One-Liner (the actual kill commands)**:
    ```bash
    rm -rf ~/.config/opencode/plugins/*claude-mem*   # opencode plugin glob
    rm -rf ~/.opencode/plugins/ ~/Dev_Lab/.opencode/plugins/
    rm -rf ~/.claude-mem/ ~/.cache/opencode/node_modules/
    pkill -f "claude-mem"
    ```
    Designate **ICM (`icm`)** as the sole compiled memory manager. **FINAL STATE (2026-08-05)**: removal fully executed and verified — zero `claude-mem` refs in all live configs (`~/.claude/settings.json` `enabledPlugins` dict entry removed + all 6 hooks stripped; opencode/AGY configs never referenced it), plugin dirs (`~/.claude/plugins/cache/thedotmack/claude-mem`), data (`~/.claude-mem`), and node_modules cache all gone; daemon tree (bun + uv + chroma-mcp) killed. Backup: `~/.claude/settings.json.bak-claudemem-20260805224615`.
2.  **The Core Logic / TWO install locations (the gotcha)**: claude-mem registers as BOTH an opencode plugin AND a Claude-Code plugin. The brute-force commands clear `~/.config/opencode/plugins/`, `.opencode/plugins/`, and the node_modules cache — **but a second install lives in `~/.claude/plugins/cache/thedotmack/claude-mem/`**, registered in `~/.claude/settings.json`. If that stays, its daemon (`worker-service.cjs --daemon` under bun) respawns the `chroma-mcp` bun+uv+python tree and it survives the opencode-side purge — still resident eating RAM. **Check via `pgrep -af claude-mem`**; if the `~/.claude/plugins/cache` daemon is present, `rm -rf ~/.claude/plugins/cache/thedotmack/claude-mem` + remove its entry from `~/.claude/settings.json` and restart the client.
3.  **Why it mattered**: claude-mem launched duplicate Python 3.13 `chroma-mcp` vector servers AND Bun workers allocating **73GB virtual address space per tool output event**. Physical RAM hit 95%, triggering swap-reclaim on `/dev/sda5` and freezing RDP/gnome-shell *before* the hard OOM threshold. Post-removal OpenCode footprint: ~4GB → 74MB.
4.  **The Trigger**: The 10:38 AM freeze + recurring 2GB+ RSS in sprints 47-49, traced to claude-mem's per-tool-output worker spawning.
5.  **The Scars**:
    *   Remove BOTH registrations (opencode plugin + `~/.claude/settings.json` Claude plugin), not just the opencode dirs.
    *   Killing the plugin while the daemon is already running requires an explicit `pkill`, `rm -rf` of the cache dir alone doesn't stop the live tree.
    *   `delegate.py` auto-starts `opencode-core.service` before dispatch (scale-to-zero left it down → `[SESSION_FAILED] Connection refused` on 4097).
    *   Full forensics in `SPRINT_PLAN_SPR_49_0.md` §4 — entry is the cross-reference canonicalization.

### LAB-019: AGY Ambient Memory & Knowledge Hook (CLaRa-DNA ChromaDB :8001 Micro-Bridge)
**Objective**: Bridge the Antigravity CLI (AGY) and OpenCode runtime to both ICM (Infinite Context Memory) and CLaRa-DNA (ChromaDB port 8001) using AGY's native lifecycle hook engine (`hooks.json`) and a resident CLaRa-DNA micro-bridge on port 8001 (per Sprint 88 §4), eliminating static prompt cruft while dynamically volunteering relevant memory, recent sprint decisions, and full BKM/FEAT/WIS bodies on every turn.

1.  **The One-Liner (hook configuration & registration)**:
    ```json
    // ~/.gemini/config/hooks.json or .agents/hooks.json
    {
      "ambient-memory-and-knowledge": {
        "enabled": true,
        "PreInvocation": [
          {
            "type": "command",
            "command": "/home/jallred/.gemini/config/scripts/ambient_hook.sh"
          }
        ]
      }
    }
    ```
2.  **The Core Logic & Architecture (The 4 Operational Tiers)**:
    *   **Tier 1: Turn-Boundary Gating & Transcript Inspection**:
        *   AGY's `PreInvocation` triggers on every intermediate planning step. The hook inspects `transcript.jsonl` and strictly executes semantic search only when the immediate prior event is `USER_INPUT`. On intermediate tool iterations, it exits in <1ms without touching databases.
    *   **Tier 2: Resident ChromaDB Vector & Embedding Domain (Port 8001)**:
        *   Vector embeddings (`FastEmbed`), ChromaDB HNSW collections (`behavioral_dna`, `feature_dna`, `wisdom_dna`, `inspiration_dna`, `rdna`, `loop_dna`, `sprint_dna`), and SQLite memory caches live 24/7 in CPU RAM within the ChromaDB service domain (`chroma-server.service` / CLaRa daemon on port 8001). Completely decoupled from LLM inference routers (Foyer :8765).
    *   **Tier 3: Dynamic Relative Cluster Distance Banding (Sprint 95/96 & Sprint 48/72)**:
        *   Adaptive dynamic distance gating: admitted if $d \le 0.76$, relative cluster neighbor within $+0.08$ of $d_{min}$ ($d \le d_{min} + 0.08, d < 0.82$), or keyword overlap ($d \le 0.80$). Injects full uncropped markdown bodies and SQLite memory summaries.
    *   **Tier 4: Transparent Grounding Breadcrumbs**:
        *   Injects a standardized top-level breadcrumb header (`> 🧬 **Grounding**: [BKM-xxx] [FEAT-yyy] (N hits • Xms)`) allowing operator and agent to verify retrieval health deterministically without conversational commentary.
3.  **Why It Mattered**:
    *   Eliminated ~900ms Python/ONNX cold start latency per tool iteration, delivering $<50\text{ms}$ recall.
    *   Eliminated token bloat from repeated prompt context injection across intermediate tool loops.
    *   Preserves full uncropped technical instruction bodies directly at the point of action.
4.  **The Scars & Gotchas**:
    *   `PreInvocation` in AGY is per-*model invocation*, NOT per-turn. Turn-boundary gating is mandatory to prevent execution thrash.
    *   Never proxy ambient memory hooks through transitory LLM cognitive routers (Foyer :8765) whose lifecycles are tied to VRAM allocations and model reloads. All vector embeddings and ambient recall belong to the 24/7 resident ChromaDB service domain on port 8001.

### LAB-020: Cloudflare Zero Trust Ingress, Argo Tunnel & API Infrastructure
**Objective**: Document the Cloudflare edge networking topology, Argo Tunnel daemon, Zero Trust Access ingress routing, and API authentication credentials for `jason-lab.dev`.

1.  **Argo Tunnel & Ingress Routing Topology**:
    *   **Daemon Unit**: `systemd` service `cloudflared.service`
    *   **Tunnel UUID**: `7e416f2e-b7dc-4088-937f-ee6ca913dcbb`
    *   **System Config**: `/etc/cloudflared/config.yml`
    *   **User Config**: `/home/jallred/.cloudflared/config.yml`
    *   **Subdomain Ingress Mapping**:
        *   `monitor.jason-lab.dev` ➔ `http://localhost:3000` (Grafana / Prometheus; protected by Zero Trust Access App `55dd5cb8-bda0-488a-953c-1ff21928b78c`)
        *   `code.jason-lab.dev` ➔ `http://localhost:8080` (code-server / IDE; protected by Zero Trust Admin-Only Access App `973bd1b0-51f1-4155-b146-7b36eee6354f`)
        *   `notes.jason-lab.dev/attendant/` ➔ `http://localhost:8765` (Foyer WebSocket `/attendant/ws` & REST/telemetry API; `[FEAT-463]`)
        *   `notes.jason-lab.dev/grafana/` ➔ `http://localhost:3000` (Same-origin Grafana subpath `GF_SERVER_SERVE_FROM_SUB_PATH=true` for Zero-Trust-safe iframes without cross-site `X-Frame-Options: DENY`)
        *   `notes.jason-lab.dev` ➔ `http://localhost:9001` (Field Notes Dashboard; protected by Zero Trust Access App `8a77121a-5cd3-4f3e-aaf0-4df2cd07cfe1`)

2.  **API Identifiers & Key/Token Locations**:
    *   **Cloudflare Account ID**: `c58aa4580ff695cce2f611177d2173a5`
    *   **Zone ID (`jason-lab.dev`)**: `c560564464f6202dde62e8e67649f79c`
    *   **Notes Access App ID (`notes.jason-lab.dev`)**: `8a77121a-5cd3-4f3e-aaf0-4df2cd07cfe1` (Precedence 1 VIP Fast-Pass + Precedence 2 Doorbell Knock; Story 75.5)
    *   **Monitor Access App ID (`monitor.jason-lab.dev`)**: `55dd5cb8-bda0-488a-953c-1ff21928b78c` (Mirrors `notes.jason-lab.dev` P1 VIP Fast-Pass + P2 Doorbell Knock; `same_site=none` for embedded Grafana iframes; Story 117.22)
    *   **Active Cloudflare REST API Token (Bearer)**: `/home/jallred/.secrets/cloudflare_token` (`chmod 0600`, `Gemini z87` token; overridable via `CLOUDFLARE_API_TOKEN` / `CF_API_TOKEN` env var).
        *   *Never use `Portfolio_Dev/monitor/secrets.json` for Cloudflare — that file is PagerDuty-only (`PAGERDUTY_ROUTING_KEY`).*
        *   *Other external token files in `/home/jallred/.secrets/` (all untracked): `cloudflare_token`, `bitbucket_token`, `hf_token` (see also `LAB-124` for `/home/jallred/.config/homelab/`).*
    *   **Tunnel Credentials File**: `/home/jallred/.cloudflared/7e416f2e-b7dc-4088-937f-ee6ca913dcbb.json`
    *   **Origin Certificate & Embedded Token**: `/home/jallred/.cloudflared/cert.pem`
        *   *Contains base64 Argo Tunnel Token scoped for DNS routing & tunnel lifecycle.*
    *   **Authoritative Utility Scripts & Zero Trust Access Audit**:
        *   **`Portfolio_Dev/field_notes/utils/list_access_logins.py`** (`[SCR-106]`) — Primary Zero Trust login auditor. Automatically loads `/home/jallred/.secrets/cloudflare_token` and queries `/accounts/{account_id}/access/users` (unique user registry + latest login timestamps), `/access/logs/access_requests` (last 24h access events on free tier), `/access/apps`, plus local Foyer ledgers. *(Supersedes deleted legacy `Portfolio_Dev/monitor/scan_cloudflare.py` and `HomeLabAI/src/debug/*cf*.py`.)*

### LAB-021: Cross-Node Ambient Memory Mesh & Tailscale ClaraDB Ingress
**Objective**: Enable remote client nodes (e.g. M5 MacBook Air) running Antigravity CLI / AGY to securely access ClaraDB (port 8001) and shared ICM ambient memory over Tailscale without public exposure.

1. **Topology & Host Addressing**:
   * **Host Workstation (z87-Linux)**: `100.122.230.81` (Tailscale) / `127.0.0.1` (Local).
   * **Remote Node (M5 Air)**: `100.101.45.10` (Tailscale).
   * **Daemon Unit**: `chroma-server.service` on port `8001`.
2. **Hardening Standard**:
   * ChromaDB server binds strictly to `127.0.0.1` and `100.122.230.81` (never `0.0.0.0`).
   * Remote `icm_hook.py` on client nodes uses 200ms socket pre-check (`probe_tcp`) against `100.122.230.81:8001`, falling back to local/cached state on network partition without blocking CLI turn latency.
3. **Workspace Customization Tracking**:
   * Lifecycle hook definitions tracked in repository Git under `.agents/hooks.json` and `.agents/scripts/icm_hook.py` (mirrored to `HomeLabAI/config/hooks/`).

### LAB-115: Headroom Proxy, TurboQuant KV Compression & Silicon Reasoning Control Protocol
**Objective**: Formalize the cross-node silicon API topology, port assignments, TurboQuant 4-bit KV cache compression bounds, and reasoning/thinking control mechanisms for Node KENDER and Apple M5 Air.

1. **Silicon Node Port Map & Endpoints**:
   * **Node Brain (Apple M5 Air / `192.168.1.46`)**:
     * **Raw oMLX v0.8.5 Daemon**: Loopback `127.0.0.1:8000` (`omlx serve`) running `Tess-4.5-26B-A3B-oQ3e` (`oQ3e` MoE 3B-active, `12.68 GB` resident RAM, `affine8` KV, active `Inkling-2-Mini-DFlash2` `dflash2` drafter with bundled DSpark toggle; `bonsai2` retained as instant rollback).
     * **Headroom Proxy**: Port `8002` (`http://192.168.1.46:8002/v1`) — **Mandatory LAN harness entrypoint** (`BKM-047`/`BKM-051`). Routes dynamic `"default"` model alias, manages prompt prefill buffers via selective `headroom.compress()` (auto-bypassed for OpenCode/agentic tool-calling payloads, string & list-structured code blueprints, and structured `response_format` via `should_skip_headroom_compress()` in `control_api.py` `0ff4cd0` and client `"options": {"compress": false}` / `X-Headroom-Compress: off`), `affine8` 8-bit KV quantization (~`2.3 GB` at 128k), live `GET /metrics` telemetry, and `normalize_chat_payload()` reasoning normalization (`preserve_thinking: false`, `temp=0.25`, `repeat_penalty=1.0`) under `--memory-guard-gb 28` (`24.6 GB` soft guard).
     * **Context & Output Limits**: 131,072 context window / 24,576 output ceiling.
     * **Reasoning Profile**: `oMLX v0.8.5` binds `enable_thinking: true` globally and ignores per-request `think: false` / `reasoning_effort: "none"` on `Tess-4.5`; **`reasoning_effort: "minimal"`** is the verified per-request lever for real-time triage, Judge, and L3 workers (mapped automatically by `normalize_chat_payload()` on `:8002` while preserving explicit `low`/`medium`/`high`/`xhigh`; `preserve_thinking: false` protects KV prefix cache).
   * **Node KENDER (Windows RTX 4090 24GB / `192.168.1.26`)**:
     * **Ollama Engine**: Port `11434` (`http://192.168.1.26:11434`) running `hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q3_K_XL` or `qwen3.8:nothink`.
     * **LiteLLM Kender Gateway**: Port `11435` (`http://127.0.0.1:11435/v1`) — **Mandatory harness entrypoint on Host Linux** (`LAB-116`/`BKM-079`). Managed via systemd service `litellm-kender.service` using `/home/jallred/Dev_Lab/HomeLabAI/config/litellm_kender.yaml`. Translates OpenAI `/v1/chat/completions` directly to Ollama's native `/api/chat` with `extra_body.options.enable_thinking: false` and root `"think": false`. Eliminates reasoning deadlocks and JSON payload truncation at the gateway layer.
     * **Context & Output Limits**: 131,072 context window (128k) / 8,192 output ceiling.
     * **Reasoning Profile**: Hardware/gateway suppressed (`think: false`). Emits clean completion text, structured JSON, and tool calls immediately without prompt-level adversarial instructions.

2. **Inverted Role Prohibition (Hardware Asymmetry Invariant)**:
   * **Never Swap Kender and Air**: Kender (RTX 4090) provides fast tensor prefill and high decode throughput suited for **Layer 2 Conductor (Atlas)**. M5 Air provides massive unified memory headroom (131k context with $>20\text{ GB}$ free RAM above model weights) suited for **Layer 3 Worker (Junior)** holding large multi-file ASTs.
   * Swapping them degrades L2 turnaround and risks 24GB CUDA OOM on L3 multi-file diffs.

3. **OpenAgent / Harness Invariant**:
   * All OpenAgent / OpenCode config mappings in `opencode.json` must target:
     * **Node Brain**: `http://192.168.1.46:8002/v1` (Headroom Proxy) rather than raw port 8000.
     * **Node KENDER**: `http://127.0.0.1:11435/v1` (LiteLLM Gateway) rather than raw port 11434.

### LAB-116: LiteLLM Kender Gateway & Native Ollama API Protocol
**Objective**: Intercept and eliminate internal `<think>` reasoning emissions from Qwen 3.8 / local GGUF models on Node KENDER via host-resident LiteLLM gateway, eliminating prompt hacks and preventing reasoning loop deadlocks.

1. **Architecture & Topology**:
   * **Host Workstation (z87-Linux)**: Port `11435` (`http://127.0.0.1:11435/v1`).
   * **Daemon Unit**: `litellm-kender.service` (Systemd User Unit: `/home/jallred/.config/systemd/user/litellm-kender.service`).
   * **Upstream Target**: Node KENDER Ollama (`http://192.168.1.26:11434`).
   * **Implementation**: `HomeLabAI/config/litellm_kender.yaml` (LiteLLM proxy routing to `ollama_chat/atlas:27b` and `ollama_chat/hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q3_K_XL`).

2. **Interception & Sanitization Logic**:
   * **Gateway Declarative Translation**: Inbound OpenAI `/v1/chat/completions` requests are translated to Ollama's native `/api/chat` endpoint with `extra_body.options.enable_thinking: false` and root `"think": false`.
   * **Direct JSON & Streaming**: Full transparency preserved: tool calls and structured JSON emit immediately with sub-second TTFT and zero reasoning token exhaustion.
   * **Passthrough**: Forwards `/v1/models` directly to Ollama.

### LAB-117: M5 Air `Tess-4.5-26B-A3B-oQ3e` Serving & Headroom Port Routing Standard
**Objective**: Codify the serving baseline, memory topology, and routing requirements for Node Brain (Apple Silicon M5 Air 32GB).

1. **Hardware & Serving Baseline (Upgraded 2026-12-04 from Bonsai 2 `PQ2_0`; DFlash2 winner certified `cbb34d6` / `0ff4cd0`):**
   * **Model**: `Tess-4.5-26B-A3B-oQ3e` (`migtissera/Tess-4.5-26B-A3B`, local `oQ3e` text-only MoE 3B-active + active **`incoai/Inkling-2-Mini-DFlash2` (`drafter: "dflash2"`)** winner; bundled DSpark MTP available via `POST :8002/drafter`; `bonsai2` retained as `<10s` rollback).
   * **Quantization & KV Format**: `oQ3e` (`12.2 GB` on disk: 8-bit attn/embed, 6-bit `lm_head`, 3-bit MoE experts) with **`affine8` 8-bit KV cache** (`~1.15 MB` per 64-tok block → `~2.3 GB` at 128k). Actual resident RAM **`12.68 GB`** with `dflash2` (`-0.42 GB` vs DSpark `13.10 GB`), leaving **`~11.9 GB` headroom** to the `24.6 GB` oMLX soft guard (`28.0 GB` kernel wired limit), warm TTFT **`0.24–0.25s`**, decode **`33–44 tok/s`** (`95.6%` accept / `4.14 tok/cycle`).
   * **Sampling & Thinking Defaults**: Tool/JSON-safe defaults (`temperature=0.25`, `top_p=0.95`, `repetition_penalty=1.0`, `preserve_thinking=false`); **`reasoning_effort: "minimal"`** is the verified per-request lever for real-time triage, Judge (`max_tokens=1536`), and L3 workers (enforced client-side in `loader.py` and normalized server-side by `normalize_chat_payload()` on `:8002` since `Tess-4.5` ignores `think: false` / `reasoning_effort: "none"` under global `enable_thinking: true`).
   * **Prefill & Cache Tuning**: `omlx 0.8.5` (`--initial-cache-blocks 2048`, `--hot-cache-max-size 2GB`, NAX banded attention; `_DFLASH_BATCHED_MODEL_TYPES` patched in `.venv-omlx-0.8.5` for `"inkling2"`/`"inkling2_loop"`) with NVMe SSD prefix cache spillover (`/Users/jallred/.cache/dflash/prefix_l2`).

2. **Routing & Client Invariant**:
   * Internal orchestrators and sovereign judge nodes (`mlx_judge_node.py`) MUST route requests to port `8002` (`http://192.168.1.46:8002/v1`).
   * Port 8002 engages `control_api.py` (`0ff4cd0`) sidecar with **selective** Headroom compression and live `GET /metrics` telemetry: `headroom.compress()` compresses long conversational/RAG prompts, while `should_skip_headroom_compress()` + client `"options": {"compress": false}` (`opencode.json`) automatically bypass compression on OpenCode/agentic tool-calling requests, string & list-structured OpenAI code blueprints, and structured `response_format` payloads so verbatim code and JSON schemas are never mangled.
   * **Anti-Truncation Standard**: Client-side prompt lobotomies (arbitrarily clipping prompts to 32k/64k) are strictly forbidden. The combination of `oQ3e` weights + `affine8` 8-bit KV cache (`~2.3 GB` at 128k), `2048` initial cache blocks, and selective Headroom compression natively supports full 128k–131,072 token context ingestion (superseding the Sprint 108.0 `PQ2_0` Bonsai 2 baseline).

3. **Resource & Safety Limits**:
   * Configured with `MemoryHigh=250M` and `MemoryMax=500M` to maintain negligible memory footprint (~40MB resident).
   * Upstream timeout configured to 300s to support heavy prefill without premature client dropouts.

### LAB-118: Xorg File Descriptor Starvation, Crash-Recovery GDM Net & PRIME Telemetry
**Objective**: Prevent desktop crashes and remote RDP lockout caused by file descriptor exhaustion (`EMFILE` = Errno 24) on `DMA_BUF_IOCTL_EXPORT_SYNC_FILE`, establish automated session re-arming via GDM `TimedLogin`, and deploy dedicated FD usage telemetry.

1. **The Forensic Autopsy (The 16:47 Crash Family)**:
   * **Symptom**: Desktop session terminated after 5+ days uptime, dropping to GDM login greeter on `tty1`. `gnome-remote-desktop` was terminated, disabling remote RDP access.
   * **RAM vs FD Distinction**: Physical RAM was 51% available (8.1GB free) and swap was 76% free (12GB free). This was **not** a RAM/swap exhaustion incident (`LAB-011`/`LAB-017` cgroups performed as designed).
   * **The Smoking Gun**:
     ```log
     Failed to get prime fd for bo prime/546
     DMA_BUF_IOCTL_EXPORT_SYNC_FILE ioctl failed (24)
     ```
     Errno 24 is `EMFILE` ("Too many open files").
   * **Mechanism**: In hybrid PRIME offload, the monitor is plugged into the motherboard (Intel HD 4600), while 3D rendering (Steam, games, Chromium) runs on the discrete GPU (RTX 2080 Ti). Rendered frames are passed via DMA-BUF, and in-flight GPU fences are exported as anonymous sync file descriptors (`anon_inode:[sync_file]`). Over 5 days of multi-head rendering, FDs hit the archaic soft limit of `1024`. When Steam closed, mass context unbinding requested FD #1025, returning `EMFILE`. Mesa Gallium (`libgallium-25.2.8`) called `abort()` inside `driUnbindContext()`, throwing `SIGABRT` (Signal 6), crashing Xorg, and dropping the user session.

2. **The 3-Layer Defense & Crash Recovery Net**:
   * **GDM Timed Login Recovery Net (`FEAT-685`)**: Configured `/etc/gdm3/custom.conf` with:
     ```ini
     AutomaticLoginEnable=True
     AutomaticLogin=jallred
     TimedLoginEnable=True
     TimedLogin=jallred
     TimedLoginDelay=60
     ```
     Unlike single-shot `AutomaticLogin` (which stops after first session exit), `TimedLogin` pauses 60s after any crash or logout (safety window to prevent login loops) and automatically re-authenticates `jallred`, re-launching `gnome-remote-desktop` and restoring RDP access.
   * **File Descriptor Ceiling Elevation**:
     * `/etc/systemd/system/gdm.service.d/override.conf`: `LimitNOFILE=1048576`
     * `/etc/systemd/system.conf.d/10-nofile.conf` & `/etc/systemd/user.conf.d/10-nofile.conf`: `DefaultLimitNOFILE=65536:1048576`
     * `/etc/security/limits.d/99-nofile.conf`: `soft nofile 65536`, `hard nofile 1048576`
     * Live-elevated active Xorg PID via `prlimit --nofile=65536:1048576`.
   * **Passive Telemetry Logger (The FD Logger)**:
     * Script: `HomeLabAI/src/infra/xorg_fd_logger.sh` (executable).
     * Systemd Timer: `xorg-fd-logger.timer` running every 10 minutes.
     * Output Ledger: `Dev_Lab/xorg_fd_usage.log`.
     * Tracks open FDs, soft/hard limits, sync files (`anon_inode:[sync_file]`), DRM devices (`/dev/dri/*`), and sockets. Operates completely out-of-band without touching `status.html`.

3. **Hardware Topology & Root Cause Eradication**:
   * Physical monitor cable plugged into motherboard (Intel i915) forces cross-GPU DMA-BUF synchronization over PCIe bus.
   * Moving display cable directly to discrete GPU (2080 Ti or future Intel ARC) makes rendering and display GPU the same device, eliminating cross-GPU sync FDs entirely.
   * Maintaining dynamic DRM KMS detection (zero hardcoded BusIDs in `xorg.conf`) ensures pulling the GPU for troubleshooting automatically falls back to onboard graphics without breaking boot.

---

## LAB-119: Intel Arc B580 ReBAR Root-Port Rescan Hook & Multi-GPU Topology

* **Incident / Milestone**: Intel Arc Battlemage (B580) Resizable BAR enablement on Haswell Z87 motherboard alongside NVIDIA RTX 2080 Ti.
* **Date**: November 4, 2026.
* **Root Cause Convergence**:
  * Intel Arc GPUs incorporate an integrated PCIe switch (`8086:e2ff`) whose upstream port has an 8MB prefetchable `BAR0`.
  * The Linux kernel PCI core refuses to expand a root port bridge window that already contains an assigned device BAR (`pcieport ... was not released (still contains assigned resources)`), throwing `-ENOSPC` when the `xe` driver attempts to resize the 16GB `BAR2`.
  * Removing the root port (`echo 1 > /sys/bus/pci/devices/<RP>/remove`) and rescanning (`echo 1 > /sys/bus/pci/rescan`) in early `initramfs` allows the kernel to allocate both the 8MB switch BAR0 and the 16GB BAR2 simultaneously into the 64-bit MMIO aperture above 4GB.
* **Firmware & OS Deployment Details**:
  * **Initramfs Hook**: Installed `/etc/initramfs-tools/scripts/init-premount/arc-rebar` (from Rod Burlamaqui's `Intel-ARC-Rebar`), executable. Non-blocking with automatic safe rollback.
  * **Safety Net**: Created `/boot/initrd.img-6.14.0-36-generic.bak` prior to `update-initramfs -u`.
  * **Kernel Cmdline**: `pci=realloc panic=10` verified active in `/etc/default/grub` and `/proc/cmdline`.
  * **Boot Order Governance**: `GRUB_DEFAULT=0` locked to `Ubuntu 24.04.4 LTS` (entry 0); EFI `BootOrder: 0002,0003,0004` (`Boot0002* ubuntu` active). No boot order mutation.
* **Physical Hardware & DRM Topology**:
  * **Slot 1 (Gray, CPU x16 / Root Port 00:01.0)**: Intel Arc B580 (`03:00.0`).
  * **Slot 2 (Black, CPU x8 / Root Port 00:01.1)**: NVIDIA RTX 2080 Ti (`05:00.0`).
  * **Root Port Isolation**: Root ports `00:01.0` and `00:01.1` are distinct; resetting `00:01.0` does not affect the 2080 Ti.
  * **Display Cable Routing**: HDMI cable connected directly to Arc B580 (`card0-HDMI-A-6: connected`), establishing Arc as primary KMS/Xorg display master and freeing the RTX 2080 Ti as a 100% headless CUDA compute device.
* **Documentation Synchronization**:
  * Sourced into Google Doc ReBAR ledger: `ENGINEERING_LEDGER_Z87_REBAR` (`1MeEjvUt1k01S-JwLssM-j_Xoq4BFwfbvY6z3AU50sTc`), Sections 24 & 24.5.

---

## LAB-120: Linux Early CPIO ACPI DSDT Override for Haswell ReBAR

* **Incident / Milestone**: Zero-Flash 472GB ACPI DSDT Host Bridge Aperture Injection via Linux Early CPIO Initramfs Upgrade.
* **Date**: November 4, 2026.
* **Context & Architectural Discovery**:
  * Prior motherboard BIOS brick was caused by Haswell 8-series platform DXE limitations: the memory controller GCD does not map MMIO above DRAM during early POST, causing early firmware freeze before GOP (video) initialization when forcing 64-bit BAR allocation.
  * Historical AML injection failed due to inserting bytecode at offset `0x150F` (inside `Method (_CRS)`), corrupting the AML execution stream (`AE_AML_BAD_OPCODE`).
  * Motherboard physical flashing permanently avoided: ASUS Z87-PLUS remains on the stable, boot-proven semi-patched BIOS with NVRAM Above 4G Decoding enabled (`0x2FE=01`, `0x2FF=01`).
* **Implementation Details (Zero-Flash Path A)**:
  * Extracted live ACPI DSDT from `/sys/firmware/acpi/tables/DSDT`.
  * Precision-injected 46-byte `QWordMemory` descriptor (Min: `0x0000000A00000000` [40GB], Max: `0x0000007FFFFFFFFF` [512GB], Length: `0x0000007600000000` [472GB aperture]) at offset `0x1509` inside `BUF0` right before `EndTag` (`79 00`).
  * Recalculated buffer sizes (468 -> 514 bytes), updated package lengths for `BUF0` and `Device (PCI0)`, incremented OEM revision (`0x31 -> 0x32`), and recalculated checksum (`0x51`). Verified with `iasl -d` (0 errors, 0 warnings).
  * Generated uncompressed CPIO archive `/boot/acpi_override.cpio` containing `kernel/firmware/acpi/DSDT.aml`.
  * Prepended archive to `/boot/initrd.img-6.14.0-36-generic` alongside Rod Burlamaqui's `arc-rebar` hook.
* **Verification & Operational Safety**:
  * GRUB default entry 0 maintained (`Ubuntu 24.04.4 LTS` on `6.14.0-36-generic`).
  * Backup fallback initrd preserved at `/boot/initrd.img-6.14.0-36-generic.bak`.
  * Sourced into Google Doc ReBAR ledger: `ENGINEERING_LEDGER_Z87_REBAR` (`1MeEjvUt1k01S-JwLssM-j_Xoq4BFwfbvY6z3AU50sTc`), Section 25.
* **Permanent `update-initramfs` Persistence & Watchdog Sentinel (Dec 2, 2026 — Sprint 116.15 Post-Mortem)**:
  * **Incident (Nov 30 13:29 PST Regression)**: `update-initramfs` regenerated `/boot/initrd.img-6.14.0-36-generic`, silently overwriting the manual Nov 4 prepend and dropping `/boot/acpi_override.cpio`. Rebooting at `Nov 30 13:36` booted stock BIOS DSDT rev `0x31` (`arc-rebar: skip reason=no-mmio-window-above-4g`, `xe: Small BAR device`, BAR2 `256 MiB` instead of `16 GiB`). Vulkan inference still functioned via `xe`'s small-BAR page bounce path, but local `:8088` prefill collapsed **6.5×** (`12.8s -> 83.2s`, `~25 t/s`) and triggered Dec 1 `xe` 5s GT0 `vk::DeviceLostError` timeouts.
  * **Permanent Fix**: Installed idempotent, atomic Ubuntu initramfs post-update hook at `/etc/initramfs/post-update.d/99-acpi-override-rebar` (version-controlled source: `HomeLabAI/docs/99-acpi-override-rebar`), invoked automatically by `/usr/sbin/update-initramfs` (`run-parts --arg="$version" --arg="$initramfs"`) on every kernel or initramfs rebuild. Verified re-prepended (`60,928B` + `77,091,276B` = `77,152,204B`) and idempotent on repeat runs.
  * **Automated Regression Sentinel**: Added `check_arc_b580_rebar()` (Check 10) to `HomeLabAI/src/infra/standalone_accountability_watchdog.py` (unit-tested in `HomeLabAI/src/tests/test_standalone_accountability_watchdog.py`), reading `/sys/bus/pci/devices/0000:03:00.0/resource` BAR2 and alerting loudly if BAR2 ever drops below `16 GiB`.
  * **Authoritative Scripts & Files Inventory (ReBAR Stack)**:
    * `/boot/acpi_override.cpio` — Uncompressed early CPIO archive containing patched DSDT rev `0x32` (`kernel/firmware/acpi/DSDT.aml`, 472GB 64-bit MMIO window).
    * `/etc/initramfs/post-update.d/99-acpi-override-rebar` — Permanent Ubuntu `update-initramfs` hook (canonical repo copy: `HomeLabAI/docs/99-acpi-override-rebar`).
    * `/etc/initramfs-tools/scripts/init-premount/arc-rebar` — Root-port `00:01.0` remove/rescan hook (Rod Burlamaqui's `Intel-ARC-Rebar`).
    * `/etc/initramfs-tools/scripts/init-top/force_arc_rebar` — Early initramfs Arc ReBAR trigger.
    * `/boot/initrd.img-6.14.0-36-generic` (active, with early DSDT CPIO) & `/boot/initrd.img-6.14.0-36-generic.bak` (untouched Nov 4 fallback).
    * `/etc/default/grub` — `GRUB_DEFAULT=0`, `GRUB_CMDLINE_LINUX_DEFAULT="pci=realloc panic=10"`.
    * `/etc/udev/rules.d/71-arc-b580-pm.rules` — Keeps Arc B580 (`0x8086:0xe20b`) PCIe PM `on` and sets `xe` GuC `job_timeout_ms=10000` / `preempt_timeout_us=10000000` (kernel max).
    * `HomeLabAI/src/infra/standalone_accountability_watchdog.py` (`check_arc_b580_rebar()`) — Daily 06:00 AM BAR2 ≥ 16 GiB watchdog check.
  * **Post-Reboot / Post-Update Verification Commands**:
    * `lspci -vv -s 03:00.0 | grep "Region 2"` (expect `[size=16G]`, NOT `[size=256M]`)
    * `journalctl -k -b | grep -iE "ACPI: DSDT|arc-rebar|Small BAR|BAR 2"` (expect DSDT rev `00000032` and zero `Small BAR device`)
    * `cpio -it < /boot/initrd.img-$(uname -r) 2>/dev/null` (expect `kernel/firmware/acpi/DSDT.aml`)

---

## LAB-121: Intel Arc B580 Xe Driver & Silicon Verification (16GB ReBAR, Mesa 25.2 Vulkan 1.4, Dual-GPU Topology)

* **Incident / Milestone**: Live Silicon Certification of Intel Arc B580 16GB Resizable BAR, Xe Kernel Driver, and Vulkan 1.4 stack.
* **Date**: November 4, 2026.
* **Silicon & Kernel Verification**:
  * **Kernel Driver**: Native `xe` driver active on kernel `6.14.0-36-generic`.
  * **Memory Aperture**: BAR2 allocated at physical address `0xc00000000` (48GB line) with full `[size=16G]`.
  * **Graphics API**: Mesa 25.2.8 active with native Vulkan 1.4 (`apiVersion = 1.4.318`, `BMG G21`).
  * **DRM Topology**: Mapped to `card0` / `renderD129` with physical HDMI display connected (`card0-HDMI-A-6`).
* **Software Ecosystem & Inference Readiness**:
  * **Virtual Environment**: `/home/jallred/intel_ai_venv` staged with `torch 2.8.0+xpu`, `intel_extension_for_pytorch 2.8.0` (IPEX), and `oneccl`.
  * **Compute Driver Trajectory**: System-level `libze-intel-gpu1` is at legacy version 23.43 (Noble baseline), which precedes Battlemage hardware support. Upgrading oneAPI Level Zero / Compute-Runtime to 24.45+ enables PyTorch XPU / OpenVINO hardware acceleration.
  * **Dual-GPU Allocation Strategy**:
    * **Intel Arc B580 (16GB)**: Primary display master, QuickSync AV1/HEVC media transcoding for Jellyfin/streaming, and large-context OpenVINO/IPEX inference (>11GB models).
    * **NVIDIA RTX 2080 Ti (11GB)**: Headless dedicated CUDA inference host for `vLLM` EngineCore.
* **Documentation Synchronization**:
  * Google Doc ReBAR ledger: `ENGINEERING_LEDGER_Z87_REBAR` (`1MeEjvUt1k01S-JwLssM-j_Xoq4BFwfbvY6z3AU50sTc`), Section 26.

---

## LAB-122: Zero-Host-Allocation Hybrid Inference Topology & Direct VRAM Ingestion Standard

* **Objective**: Eliminate host RAM exhaustion and disk swap ballooning during dual-GPU heterogeneous inference (NVIDIA RTX 2080 Ti CUDA + Intel Arc B580 Vulkan loopback RPC).
* **Date**: November 7, 2026.
* **Root Cause & The Memory Trap**:
  * Specifying `-lm none` in `llama-server` disables memory mapping and forces POSIX anonymous heap `malloc()` for all model weights. On a 15GB DDR3 host running a 22GB GGUF model, this forced the Linux kernel to swap out 6.9+ GB of process memory to disk (`/dev/sda5`, `/speedy/swapfile`), degrading system responsiveness and causing severe thrashing.
* **The Zero-Host Standard**:
  1. **Mandate `-lm auto`**: Forces NVMe memory mapping (`mmap`). Model weights are streamed directly from SSD to device VRAM without persistent host heap duplication. Unneeded host pages remain clean and are evicted instantly under memory pressure without disk swap allocation.
  2. **Enforce `--no-host` (`LLAMA_ARG_NO_HOST=1`)**: Bypasses secondary host-side fallback buffer allocation for tensors resident in GPU `DEVICE_LOCAL` VRAM.
  3. **RPC Boundary Separation**: Intel Arc B580 is isolated in `ggml-rpc-server` on loopback port 50052 (`build_vulkan/bin/ggml-rpc-server -d Vulkan0 -p 50052`), maintaining ~54MB host footprint.
  4. **Port 8088 Liveness Gate**: Launchers (`start_vllm.sh`) must verify `curl -s http://127.0.0.1:8088/v1/models` before initiating engine ignition to prevent duplicate background instance spawning.
  5. **Tensor-Split & Single-Slot Context Governance (Nov 13, 2026 Delta)**: `moe-cuda-rpc` (`CUDA0,RPC0`, `-sm layer`) requires proportional weight ratio `-ts 10,12` (`10/22 = 45.45%` on RTX 2080 Ti, `12/22 = 54.55%` on Arc B580) with `--parallel 1` (`n_ctx: 32768` single slot). Attempting `-ts 11,11` (`50%`) triggers `cudaMalloc` OOM (`10,545 MiB` weights + `~575 MiB` desktop overhead > `11,264 MiB` physical VRAM), and `-ts 11,12` (`47.83%`) leaves unsafe compute headroom.
* **Measured Silicon Metrics**:
  * `llama-server` Host RSS: Clamped to ~600 MB (from >10 GB thrash).
  * `llama-server` Swap: Clamped to ~127 MB (from 6,900 MB).
  * Turing CUDA Prefill: **96.4 tok/s**.
  * Autoregressive Generation: **32.5 tok/s**.
  * **Nov 13, 2026 Live Delta (`--parallel 1`, `-ts 10,12`, `lab-attendant.service`)**:
    * `llama-server` Host RSS: **525 MB**, Swap: **125 MB**; RTX 2080 Ti VRAM: **10,653 MiB** idle / **11,105 MiB** active.
    * Host Swap Envelope (`5.2 GiB` total): **3.9 GiB** `zram0` (compressed desktop/background pages: `python`, `steamwebhelper`, `agy`, `litellm`, `gnome-shell`, `firefox`) + **1.4 GiB** disk swap (`sda5` + `/speedy/swapfile`), leaving **9.5 GiB** physical DDR3 available.
    * Live HTTP Decode: **31.82 tok/s** (prose, TTFT `690.1 ms`), **34.44 tok/s** (coding, TTFT `409.7 ms`).
  * **Dec 3, 2026 Active Model Migration Delta (`SPR-116.16` — `MiniCPM5-15B-A2.5B-Q8_0` + `--parallel 2`)**:
    * **Active Model:** `/speedy/models/gguf/MiniCPM5-15B-A2.5B-Q8_0.gguf` (`15.97 GB` full 8-bit sparse MoE, 15B total / 2.5B active, 28 layers, GQA `32Q/2KV`), config-driven from `HomeLabAI/config/infrastructure.json` via `src/engine_ctl.sh` (`--alias "MiniCPM5-15B-A2.5B,local,unified-base"`).
    * **Engine Binaries:** Compiled upstream `llama.cpp` (`45b8962`, native `LLM_ARCH_MINICPM5_MOE`) side-by-side at `/home/jallred/hybrid_engine/llama.cpp-next` (`build_cuda` `CC 75 + RPC` + `build_vulkan` `ggml-rpc-server`). Legacy Nov 4 `/home/jallred/hybrid_engine/llama.cpp` binaries and `/speedy/models/gguf/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf` remain intact for instant 1-config rollback.
    * **Topology & Concurrency:** `-dev CUDA0,RPC0 -sm layer -ts 10,12 -lm auto --no-host -c 65536 --parallel 2 -b 2048 -ub 512 -ctk q8_0 -ctv q8_0 --reasoning off` (two full `32,768`-token concurrent slots — allowing Pinky Voice + Coherence Critic simultaneous execution).
    * **Measured Live Metrics (with 16GB ReBAR active):** Cold boot `121s` (vs ~`200s`); RTX 2080 Ti VRAM **`8,593 / 11,264 MiB` (`76.3%`, `2.67 GB` free)**; single-slot prefill **`983.9 tok/s`** (`3,989` tok) & decode **`25.5 tok/s`**; parallel-2 simultaneous wall **`6.73s`** (`37.9 tok/s` combined decode, `1,620.4 tok/s` peak prefill); live Round Table Stage 1→5 **`30.9s`** (Brain `4.3s`); live archive dream **`22.1s`** (`0.95` Sovereign Judge, `factual_drift_detected=False`); **0 kernel `xe`/CUDA/OOM errors**. Future VRAM/KV/split tuning tracked under `TODO-014` in `Portfolio_Dev/00_FEDERATED_STATUS.md`.

---

## LAB-123: Heterogeneous Silicon Media Isolation & Dynamic DRM Alignment Standard

* **Objective**: Isolate media server hardware acceleration (Jellyfin QSV) to the Intel Arc B580 with 0 MB NVIDIA VRAM allocation, and eliminate silent subtitle transcode failures caused by kernel DRM render-node enumeration swaps.
* **Date**: November 8, 2026.
* **Architectural Boundaries**:
  * **NVIDIA RTX 2080 Ti (11GB)**: 100% reserved for LLM inference (vLLM / llama.cpp / Foyer on port 8088/8765). Media servers are forbidden from touching CUDA or NVENC.
  * **Intel Arc B580 (16GB)**: Primary display server, Steam Remote Play adapter, and dedicated QuickSync (`qsv`) transcode engine for Jellyfin. Also serves Vulkan layer offload via loopback RPC port 50052 for heterogeneous LLM inference.
* **The Root Cause (The DRM Node Swapping Trap)**:
  * Render node numbers (`/dev/dri/renderD*`) are not fixed; the Linux kernel assigns them according to driver initialization completion order during boot.
  * Historically: Haswell iGPU = `renderD128`, Arc B580 = `renderD129`, NVIDIA 2080 Ti = `renderD130`.
  * After driver reload / reboot: Haswell iGPU = `renderD128`, NVIDIA 2080 Ti = `renderD129`, Arc B580 = `renderD130`.
  * Jellyfin's `/var/lib/jellyfin-data/config/config/encoding.xml` was statically pinned to `/dev/dri/renderD129`. When subtitle burning forced video transcoding, Jellyfin passed the NVIDIA GPU to Intel's `iHD` QuickSync driver, causing an immediate FFmpeg I/O crash.
* **Current State**:
  * `encoding.xml` configured for Intel QuickSync (`qsv`) on live Arc B580 node (`/dev/dri/renderD130`).
  * Subtitle burning transcode benchmarked at **16.1x speed** (`av1_qsv`) with 0 MB NVIDIA VRAM impact.
  * Modernized `Portfolio_Dev/field_notes/jellyfin_autotune.py` to resolve `/dev/dri/by-path/pci-0000:03:00.0-render` via `os.path.realpath()`, idempotently updating `encoding.xml`.
  * Mode-aware ignition audit implemented in `manager.py` to suppress false-alarm `[VLLM_LORA_DEGRADED]` alerts during MoE boot.
* **Next Actions / Planned Execution**:
  1. **Boot Automation**: Register `jellyfin_autotune.py` in systemd (`jellyfin-drm-sync.service` or `lab-boot-sentinel.service`) to auto-sync `encoding.xml` before Jellyfin accepts playback sessions.
  2. **Udev Rule Modernization**: Install `/etc/udev/rules.d/92-jellyfin-arc.rules` mapping PCI `0000:03:00.0` to a persistent symlink (`/dev/dri/arc_render`).
  3. **Multi-Tenancy Validation**: Verify simultaneous 4K AV1 subtitle burning while port 8088 serves high-throughput MoE speculative decoding.

---

### LAB-119: Centralized Timeout & Headroom Governance ([FEAT-685])
* **Objective**: Centralize fragmented system timeouts and execution headroom into a single characterized, modifiable configuration home with zero documentation duplication across supporting artifacts.
* **Feature Pointer**: [`Portfolio_Dev/FeatureTracker.md:[FEAT-685]`](file:///home/jallred/Dev_Lab/Portfolio_Dev/FeatureTracker.md#L4239)
* **Canonical Configuration**: [`HomeLabAI/config/lab_accountability_thresholds.json:timeouts`](file:///home/jallred/Dev_Lab/HomeLabAI/config/lab_accountability_thresholds.json#L21-L28)
* **Related Protocols**: [`HomeLabAI/docs/Protocols.md:BKM-101`](file:///home/jallred/Dev_Lab/HomeLabAI/docs/Protocols.md#L2078) (Shakedown), `BKM-024` (Live Verification), `BKM-062` (Ground Truth)
* **Architectural Boundaries & Pointers**:
  * **Round Table Pipeline Headroom**: `round_table_deliberation_max_wait_sec` (120s) in `lab_accountability_thresholds.json` sets the ceiling for end-to-end deliberation across Foyer, Brain, and Deep Thought.
  * **Watchdog Execution Buffer**: `watchdog_probe_subprocess_timeout_sec` (140s) provides the sub-process wrapper headroom for `standalone_accountability_watchdog.py` (`[FEAT-619]`).
  * **Engine Warmup Soak**: `engine_warmup_timeout_sec` (90s) in `src/nodes/loader.py` (`[FEAT-462]`) governs the anchor warmup retry loop, preventing false crash flags during nightly engine restarts.
  * **Foyer Protocol Probes**: `foyer_greeting_probe_timeout_sec` (5s), `foyer_inject_timeout_sec` (10s), `foyer_status_timeout_sec` (5s).
* **Anti-Duplication Standard**: Supporting feature documents and sprint files must point directly to `lab_accountability_thresholds.json:timeouts` and this section rather than duplicating narrative timeout blocks.


---

## LAB-124: Externalized Known-Passwords Secret Store & Sanitization Code Map ([BKM-061], [LOOP-006])

* **Objective**: Keep all literal leaked/historical credentials strictly outside git repositories and `field_notes/data/` (which syncs to `www_deploy`), while wiring deterministic backup scrubbing and escape tripwire auditing across the lab.
* **Date**: November 16, 2026.
* **External Secret Files (Untracked, `chmod 0600`)**:
  * **Known Passwords Store**: `/home/jallred/.config/homelab/known_passwords.json` (JSON `{"known_passwords": [...]}` sorted longest-first; overridable via `HOMELAB_KNOWN_PASSWORDS_FILE`).
  * **Keep Sync App Credentials**: `/home/jallred/.config/homelab/keep_sync.json` (JSON `{"password": "...", "password_spaces": "..."}`; overridable via `KEEP_APP_PASSWORD` / `KEEP_APP_PASSWORD_SPACES`).
* **Known Code Areas & Consumers**:
  * [`Portfolio_Dev/field_notes/scrub_all_passwords.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/scrub_all_passwords.py) — `_load_known_passwords()` loads `KNOWN_PASSWORDS` from `known_passwords.json`; `sanitize_with_tripwire()` combines `KNOWN_PASSWORDS` with syntactic rules (`curl_userpass`, `url_basic_auth`, `setx_export`, `jfrog_api_key`, `cli_option_secret`), returning `(sanitized_text, escaped, matched_rules)`.
  * [`Portfolio_Dev/field_notes/nibble_v2.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/nibble_v2.py) — Primary LLM layer uses `P5_Hybrid_Semantic_Syntactic`; calls `sanitize_with_tripwire()` on `summary`, `evidence`, and `trigger_context`, logging any backup catch (`escaped=True`) to `Portfolio_Dev/field_notes/data/sanitization_escape_ledger.jsonl` (`[LOOP-006]`).
  * [`Portfolio_Dev/field_notes/sweep_p5_escapes.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/sweep_p5_escapes.py) — Read-only `P5` + `sanitize_with_tripwire()` batch scanner over `20*.json` and `public_benchmarks.json`.
  * [`Portfolio_Dev/field_notes/test_nibbler_escape_tripwire.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/test_nibbler_escape_tripwire.py) — Escape-canary verification suite for `sanitize_with_tripwire()` and watchdog tripwire detection.
  * [`Portfolio_Dev/field_notes/export_public_benchmarks.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/export_public_benchmarks.py) — Calls `sanitize_text()` when exporting `public_benchmarks.json`.
  * [`HomeLabAI/src/infra/standalone_accountability_watchdog.py`](file:///home/jallred/Dev_Lab/HomeLabAI/src/infra/standalone_accountability_watchdog.py) — `check_sanitization_tripwire()` audits `sanitization_escape_ledger.jsonl` over the last 24h and flags `DEGRADED` on escapes.
  * [`HomeLabAI/src/debug/keep_sync.py`](file:///home/jallred/Dev_Lab/HomeLabAI/src/debug/keep_sync.py) — Reads Google Keep app password from `keep_sync.json` / environment variables.

## LAB-125: Externalized Private Feedback & Coaching Sentinels ([BKM-061], [VIBE-008], [LOOP-006])

* **Objective**: Maintain complete source-code and git-history privacy by externalizing personal managerial critique, developmental feedback, and private coaching phrases outside all repositories and public lakehouse files.
* **Date**: November 16, 2026.
* **External Sentinel Store (Untracked, `chmod 0600`)**:
  * **Focal Negative Sentinels**: `/home/jallred/.config/homelab/focal_negative_anchors.json` (JSON `{"negative_patterns": [...]}`).
* **Architecture & Invariant Rules**:
  * **Git-Tracked Code & Docs Blindness**: Repository source files (`nibble_v2.py`, `build_focal_draft_mapping.py`, `FeatureTracker.md`, sprint plans) MUST contain ONLY generic structural headers (`AREAS FOR IMPROVEMENT`, `Results Coaching`, `Behaviors Coaching`, `Rating: ...`). Verbatim employee feedback quotes are strictly forbidden in git history.
  * **Synthetic Canaries Only in Tests**: All unit and regression suites (`test_nibbler_escape_tripwire.py`) must use synthetic canary personas (`CanaryUser`) rather than actual personnel critique.
  * **Runtime Dynamic Ingestion**: Local processing pipelines dynamically ingest `~/.config/homelab/focal_negative_anchors.json` at runtime, merging private sentinels with generic structural rules.
* **Known Code Areas & Consumers**:
  * [`Portfolio_Dev/field_notes/nibble_v2.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/nibble_v2.py) — `_get_focal_coaching_rules()` dynamically loads external negative patterns; `audit_focal_coaching_tripwire()` executes post-LLM drop/suture evaluation under `[VIBE-008]`.
  * [`Portfolio_Dev/field_notes/build_focal_draft_mapping.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/build_focal_draft_mapping.py) — `load_negative_patterns()` combines generic headers with external sentinels to construct `focal_draft_mapping.json`.
  * [`Portfolio_Dev/field_notes/test_nibbler_escape_tripwire.py`](file:///home/jallred/Dev_Lab/Portfolio_Dev/field_notes/test_nibbler_escape_tripwire.py) — `run_focal_coaching_tripwire_test()` uses synthetic canary records to certify tripwire behavior without privacy leakage.

## LAB-126: Dual-Homed Network Precedence, AX210 Microcode Hangs & Powerline Jitter Mitigation Standard

* **Objective**: Guarantee reliable dual-homed connectivity across heterogenous lab nodes (Node KENDER RTX 4090, Node M5 Air, local z87 host), preventing high-jitter/isolated Ethernet-over-Powerline links from starving inference gateways when Intel AX210 Wi-Fi cards experience driver/microcode crashes.
* **Date**: November 25, 2026 (Updated November 30, 2026 — Strong AP BSSID Pinning & Active Rev-78 Microcode Step-Back; **Tentative Update December 9, 2026 — ARP Flux Remediation & Wired Precedence Trial**).
* **The Failure Cascade (Original Nov 25 Diagnosis + Dec 9 ARP Flux Hypothesis)**:
  1. **Intel AX210 Microcode Hang & 802.11v Mesh Steering Crash**: The onboard Intel Wi-Fi 6 AX210 PCI card (`wlp8s0`, `0000:08:00.0`, loading `iwlwifi-ty-a0-gf-a0-89.ucode`) periodically encounters a known Linux kernel microcode/firmware crash (`NMI_INTERRUPT_UMAC_FATAL`), especially when 802.11v mesh steering (`WNM: Preferred List Available`) bounces the stationary desktop between 5 GHz APs (`94:18:65:74:9A:38` vs weaker `94:18:65:75:7A:C8`):
     ```text
     kernel: iwlwifi 0000:08:00.0: Failed to send the temperature measurement command (err=-5)
     kernel: iwlwifi 0000:08:00.0: 0x00000071 | NMI_INTERRUPT_UMAC_FATAL
     kernel: iwlwifi 0000:08:00.0: Microcode SW error detected. Restarting 0x0.
     kernel: iwlwifi 0000:08:00.0: Scan failed! ret -5
     ```
  2. **Carrier Loss & Silent Route Demotion**: As `wlp8s0` enters a dormant/failed state, NetworkManager removes the default route for `192.168.1.238`.
  3. **Ethernet over Powerline Fallback & Linux ARP Flux Self-Sabotage (Dec 9 Finding)**: When both `eno1` (`74:d0:2b:2c:4f:c1`, `192.168.1.240`) and `wlp8s0` (`74:3a:f4:34:12:a5`, `192.168.1.238`) shared `192.168.1.0/24` under Linux's default weak-host ARP model (`arp_ignore=0`, `arp_announce=0`) and strict `rp_filter`, `wlp8s0` answered `eno1`'s own DHCP Address Conflict Detection (ACD) probes every 12h (`conflict detected for IP address 192.168.1.240 with host 74:3A:F4:34:12:A5`), stripping IPv4 from `eno1` and causing asymmetric-MAC flapping. We now **suspect** that ARP flux + strict `rp_filter` accounted for much of the apparent "powerline jitter" and Kender isolation originally attributed solely to the powerline wire.
  4. **Mesh Inference Starvation & Nightly Probe Failure**: If `eno1` loses IPv4 or drops Kender reachability (`Errno 113: No route to host`), Foyer's multi-stage deliberations fall back to `STANDBY_STUB` (score `0.0`), causing morning round-table watchdog probes (`probe_round_table_accountability.py`) to fail under `[FEAT-665]` and report misleading `http://127.0.0.1:8765` loopback errors.
* **Architectural Invariant: Dual-Homed ARP Isolation & Tentative Route Metrics (`nmcli`, Dec 9, 2026)**:
  * **Permanent ARP Flux Fix (`/etc/sysctl.d/99-dual-home-arp.conf`):** Enforce `arp_ignore=1`, `arp_announce=2`, and `rp_filter=2` across `all`, `default`, `eno1`, and `wlp8s0` so both NICs cleanly hold separate leases on `192.168.1.0/24` without self-colliding during ACD renewals.
  * **Active Route Metric Trial (TENTATIVE — Pending Multi-Day Soak & Steam Transfer Validation):**
    * Wired (`Wired connection 1` on `eno1`, `192.168.1.240`): metric **`50`** (primary default route).
    * Wi-Fi (`jason 2` on `wlp8s0`, `192.168.1.238`): metric **`100`** (hot standby automatic failover; previously saw `18 MB/s` Steam ceiling at `-73 dBm` / `272 Mb/s` PHY).
    * *Initial post-ARP-fix benchmark (Dec 9):* `eno1` measured `5.15 ms` avg / `0.75 ms` jitter to router (`5×` lower jitter than `wlp8s0`'s `3.70 ms`), `5.82 ms` baseline to Kender (`:11434` `HTTP 200` in `54 ms`), `8.07 ms` to `1.1.1.1`, and `0%` packet loss with zero ARP conflicts.
  * **Recommendations & Rollback Gate (TENTATIVE):**
    * **Promote to Permanent** if sustained Steam LAN transfers exceed Wi-Fi (`> 18 MB/s`) AND overnight `06:00 AM` watchdog probes pass cleanly across several nights without `eno1` carrier flaps or Kender timeouts.
    * **Rollback Precedence (Keep ARP Sysctl)** if true AC powerline noise/carrier flapping resurfaces: revert `eno1` behind Wi-Fi (`sudo nmcli con modify "Wired connection 1" ipv4.route-metric 150 && sudo nmcli dev reapply eno1`, optionally guarded by a 60s `systemd-run --on-active=60s` dead-man rollback) while keeping `/etc/sysctl.d/99-dual-home-arp.conf` permanently active.
* **Immediate Operational Remediation**:
  * Power-cycle PCI card firmware registers by reloading the kernel modules without rebooting:
    ```bash
    sudo modprobe -r iwlmvm iwlwifi && sleep 2 && sudo modprobe iwlwifi
    ```
  * Verify carrier reassociation and dual-homed route precedence:
    ```bash
    nmcli dev status
    ip route show | grep default
    # Expected: default via 192.168.1.1 dev wlp8s0 proto dhcp src 192.168.1.238 metric 100
    ```
* **Permanent Hardening Strategies (Applied)**:
  1. **Kernel Driver Clamps (`/etc/modprobe.d/iwlwifi.conf`)**:
     * Enforced `options iwlwifi power_save=0 uapsd_disable=1` and `options iwlmvm power_scheme=1` to force the MAC and MVM engine into full active performance scheme (`1=active` vs default `2=balanced`).
  2. **NetworkManager Wi-Fi Power Saving Disabled**:
     * Set `802-11-wireless.powersave = 2 (disable)` across all Wi-Fi profiles (`jason`, `jason 1`, `jason 2`, `jason 3`), preventing NetworkManager from issuing 802.11 sleep commands to `wpa_supplicant`.
  3. **PCIe Runtime Power Management Clamped (`/etc/udev/rules.d/70-wifi-pm.rules`)**:
     * Codified permanent udev rule: `ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x2725", ATTR{power/control}="on"`, preventing the kernel PCIe subsystem from placing the AX210 into D3hot/D3cold sleep states.
  4. **Strong AP BSSID Pinning (`nmcli`)**:
     * Pinned the primary 5 GHz Wi-Fi profile (`jason 2`) to the strongest local mesh AP BSSID (`94:18:65:74:9A:38`, Ch 40 / 5200 MHz, +13–17 dB stronger than sibling node `94:18:65:75:7A:C8`):
       ```bash
       sudo nmcli con modify "jason 2" 802-11-wireless.bssid 94:18:65:74:9A:38
       ```
     * Prevents `wpa_supplicant` from acting on 802.11v `WNM: Preferred List Available` steering hints that bounced `z87-Linux` onto the weaker AP and triggered `NMI_INTERRUPT_UMAC_FATAL` firmware crashes.
  5. **AX210 Microcode Step-Back to Rev 78 & Firmware Package Hold (Applied)**:
     * Moved bleeding-edge microcode symlinks `/lib/firmware/iwlwifi-ty-a0-gf-a0-{79,81,83,84,86,89}.ucode.zst` aside to `/lib/firmware/disabled-ax210-ucode/` so kernel `6.14.0-36-generic` deterministically loads known-stable **`78.3bfdc55f.0` (`ty-a0-gf-a0-78.ucode`)** (verified not bundled in initramfs).
     * Pinned firmware packages via `sudo apt-mark hold linux-firmware linux-firmware-intel-wireless` so `unattended-upgrades` cannot restore rev-89 symlinks.
  6. **Automated Attendant Recovery Watchdog**:
     * Documented tripwire in `lab-attendant.service` or systemd network monitor: if `dmesg` reports `iwlwifi.*err=-5` and `wlp8s0` loses carrier, trigger automatic module reload to restore mesh inference before the 06:00 AM accountability probe.

## LAB-127: Asynchronous Pre-Triage Silicon Priming & Holistic Wake-on-LAN Pipeline ([FEAT-688])

* **Objective**: Maintain seamless macOS Apple Silicon (Node 3 / M5 Air) reasoning availability without user-facing latency or isolated script-level sleep hacks.
* **Date**: November 30, 2026.
* **Architecture & Flow**:
  1. **Fire-and-Forget Ingress Dispatch**: At turn entry in `CognitiveHub.step_pre_triage()` (Stage 1), the engine fires an unacknowledged UDP broadcast Magic Packet (`port 9`, MAC `00:e0:4c:0a:0b:ad`) via `infra.engine_client.wake_m5_air()`. Dispatch takes `< 1ms` and is gated by a 30s cooldown throttle to prevent network packet spam.
  2. **Asynchronous Dark Wake Overlap**: While pre-triage (CLaRa-DNA vector search), Speculative Triage Relay (racing Kender and Local vLLM), and RAG retrieval execute, M5 Air completes macOS Dark Wake in the background (~3–6 seconds).
  3. **Zero-Delay Fallback Invariant**: Speculative triage never waits or blocks on M5 Air. If M5 Air is not already responsive, the Dual-Check Gate (`SOCKET_TIMEOUT_S = 0.2`) fails in 200ms and immediately dispatches Kender / Local vLLM with zero added latency.
  4. **Downstream Opportunism**: Downstream stages (Step 5 Deep Thought synthesis and Step 7 MLX Judge) opportunistically utilize M5 Air if awake, while standalone watchdog probes execute cleanly without artificial `time.sleep()` hacks.

