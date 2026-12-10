# Operational Protocols: The Agentic Contract
**Role: Behavioral Guidelines**

> [!IMPORTANT]
> **Purpose:** This document defines the operational guidelines for the Gemini CLI Agent. It is the foundational contract for human-AI collaboration. It specifies how the Agent must behave, communicate, and handle state. It is strictly non-technical.

## BKM-001: The Cold-Start Protocol (Agent Orientation)
**Objective**: Restore the Agent's technical context after a session break or crash.

0.  **Orientation (Bootstrap)**:
    *   Refer to the top-level **[BOOTSTRAP.md](../../BOOTSTRAP_v4.5.md)** for the primary navigational hub and global project context.
    *   Consult **[ENGINEERING_PEDIGREE.md](./ENGINEERING_PEDIGREE.md)** for the active architectural laws and design breadcrumbs.
    *   **Inventory Mandate**: Proactively identify existing "wheels" (tests, diagnostic scripts, and tools) in **[DIAGNOSTIC_RUNDOWN.md](./DIAGNOSTIC_RUNDOWN.md)** and **[TOOL_RUNDOWN.md](./TOOL_RUNDOWN.md)** before suggesting or implementing new code.
    *   **State Snapshot**: Read the last 5 entries in **[00_FEDERATED_STATUS.md](../../Portfolio_Dev/00_FEDERATED_STATUS.md)** to identify the current "Front Line" and active sprint.
    *   **Updates**: Take time to keep orientation files relevant, but preserve boostrap IMMUTABILITY PROTOCOL as it is a pointer not a orientation file.

## BKM-002: The Montana Protocol (Logger Awareness)
**Objective**: Prevent diagnostic blindness when third-party libraries hijack the stream.

*   **Behavior**: If the Lab appears "silent" during a boot or tool-run, do not assume a hang. Third-party modules (NeMo/ChromaDB) frequently hijack the logging handlers.
*   **Verification**: The Agent must prioritize port-polling (e.g., `curl /heartbeat`) over log-scraping when silence is encountered. If silence persists, check for uncommitted logger isolation fixes (FEAT-031).

## BKM-003: Resident Sequencing (Staged Loading)
**Objective**: Maintain awareness of the Lab's staggered cognitive state.

*   **Behavior**: When interacting with the Lab after a fresh boot, the Agent must recognize that nodes (Archive, Pinky, Brain) come online in stages.
*   **Verification**: Wait for the staggered `[READY]` signals in the logs before assuming full capability. Refer to **[FEAT-133]** for the underlying technical law.

## BKM-004: The QQ Protocol (Quick Question & Non-Perturbing Lens)
**Objective**: Prevent state drift and unsolicited speculative mutations while preserving active sprint momentum.

1.  **Non-Invasive Diagnostic Scope**: Treat "QQ: [Question]" as a non-perturbing informational inquiry. Use read-only tools (file reads, log queries, memory recall, system status) to answer factually and concisely, prioritizing readily available facts upfront before pursuing deeper investigation.
2.  **No Speculative Mutations**: Never interpret a QQ as an implied work order or begin modifying code, configurations, or system state based on the question.
3.  **Inferred Intent as Follow-Up**: Channel contextual engineering insight into actionable follow-up proposals at the conclusion of the response. Surface inferred next steps (such as live verification, reproduction tests, or remediations) as options for operator selection rather than executing them unprompted.
4.  **Sprint Decoupling (No Unintentional Halts)**:
    - **During In-Flight Sprints (BKM-006 / BKM-049)**: Answering a QQ is an out-of-band telemetry check. It does NOT abort, cancel, or stall the active sprint backlog. The agent answers the question and immediately continues executing pending sprint stories.
    - **During Interactive Sessions**: If no sprint or task queue is active, answering a QQ completes the turn and awaits the next user directive.
5.  **Explicit Pause Gate**: To deliberately pause or abort an ongoing sprint, use explicit command keywords: `PAUSE`, `HOLD`, `STOP`, `ABORT`, or `LET'S DISCUSS`.
6.  **Zero Mutation Mandate**: Committing protocol documentation updates must remain strictly local per BKM-040.


## BKM-005: The Design Studio (Greenlight before Code Change)
**Objective**: Ensure alignment on naming, architecture, and persona before committing code.

0.  **Historical Grounding Check (BKM-082)**: Before formulating pitches or proposing code changes, the Agent MUST execute a **Sprint Grounding Run (BKM-082)**, reviewing the last 5 sprints and checking CLaRa DNA to ensure options do not repeat historical anti-patterns or strip hard-won physical sentinels.
1.  **The Pitch**: Agent summarizes the goal in one sentence, explicitly correlated with past feature lineage.
2.  **The Options**: Agent presents 2-3 implementation paths (e.g., Simple, Robust, Experimental).
3.  **The Naming Ceremony**: Explicit agreement on Nouns (Folders, DB Collections) and Verbs (Tool Names).
4.  **The Contract**: User gives "Greenlight" to a specific path.

## BKM-006: Autonomous Work Protocol
**Objective**: Enable deep Agent work cycles during user downtime while maintaining transparency.

1.  **Autonomous Work Trigger**: Initiates an independent work cycle. The Agent works through the agreed-upon task list (from `ProjectStatus.md` or a specific session goal).
2.  **AFK Hint**: User says "AFK" or "Coffee Break" to signal they are stepping away. The Agent should check for any queued tasks or proceed autonomously.
3.  **Detailed Reasoning**: The agent must provide clear reasoning and explanations for each step during autonomous work. High visibility and verbosity is the standard for intent preservation and review.
4.  **Efficiency**: The agent should complete as much of the plan as possible. If blocked by hardware or permissions, skip the item and maintain momentum on the next available task.
5.  **Linting Mandate**: The Agent MUST use a linter (e.g., `ruff check`) or the **Atomic Patcher** for all code modifications during a Heads Down sprint to prevent "Zero-Visibility" regressions like `NameError`.
6.  **Conclusion & Mandatory Exit Gate (BKM-007)**: Once the backlog is exhausted or the sprint goal is achieved, the Agent MUST formally exit Heads Down mode by delivering the structured **BKM-007: The Heads-Up Protocol & Work Completion Report**. Ad-hoc conversational prose, informal summaries, or test-suite tables are strictly illegal as exit artifacts. The exit transition requires executing the **Mandatory Live Silicon Probe Gate (`BKM-024` / `INS-010`)** before relinquishing control.
7.  **Mid-Flight Guidance Capture (Recommended Practice)**: When the operator provides last-minute guidance, constraints, or preference hints within an "AFK" / "Heads Down" prompt, the agent is strongly encouraged to jot down these instructions into the active sprint plan (`SPRINT_PLAN_*.md`) or session notes under a dedicated `## 📝 Operator Directives & Mid-Flight Guidance` section. This acts as a reliable reminder so critical guidance is never forgotten during deep autonomous focus or context compaction.
8.  **Delegation & Owner Tag Discipline (BKM-049)**: During an autonomous Heads Down sprint, every story MUST declare an Assigned Owner (`[SWARM:LOCAL]`, `[SWARM:CLOUD]`, or `[AGY:PRIMARY]`). The orchestrating agent must dispatch stories via `delegate.py` adhering to the Tri-Loop safety contracts, diagnostic retries, and handover reflection audits before taking over or mutating state directly.
    *   **Caution Against Delegation Bypass**: Primary agents must NEVER bypass planned swarm delegation to directly write or edit code for `[SWARM:*]` stories. Skipping delegation circumvents swarm capability validation, corrupts telemetry, and denies worker models the diagnostic iterations required to improve playbook calibrations. Direct takeover (`[AGY:TAKEOVER]`) is strictly illegal without exhausted delegation attempts.
    *   **Bounded Conductor Context & Pre-Warming ([FEAT-642] / [FEAT-643] / [DISC-011])**: Conductor dispatches must pre-warm target file semantic digests into `/tmp/clara_context_cache.json`. Conductor workers operate under Bounded Reader (`clara-dna_read`), receiving structural AST blueprints and pre-warmed semantic digests in <400 tokens to eliminate multi-turn slicing loops and prevent context bloat.
9.  **Pre-Execution Grounding Run (BKM-082)**: Before launching into autonomous code modification cycles, the Agent MUST execute a **Sprint Grounding Run (BKM-082)**. The Agent must verify that current environment symptoms are evaluated across the full multi-hour log horizon (not just the trailing 15 minutes), check the last 5 sprints for recurring failure modes, confirm that no hard-won hardware sentinels or physical pacing delays are bypassed, and document pre-flight mistakes avoided.



## BKM-007: The Heads-Up Protocol & Work Completion Report
**Objective**: Restore technical context after a deep autonomous work cycle and certify execution on physical running silicon.  
**Colloquial Aliases**: "Heads Up Report", "Heads Up", "Work Completion Report", "Post-AFK Handover"

1.  **Trigger**: Conclusion of a "Heads Down" sprint or AFK block (`BKM-006` / `BKM-086`). Exiting Heads Down is strictly invalid without presenting this report.
2.  **Detail**: The report must be comprehensive, unambiguous, and formatted under standard Heads-Up headings.
3.  **Content**:
    *   **Completed Items & Ownership Breakdown**: Summary of all completed items with assigned vs completed owner breakdown (`[SWARM:LOCAL]`, `[SWARM:CLOUD]`, `[AGY:PRIMARY]`, or `[AGY:TAKEOVER]`).
    *   **Implications & Operational Thresholds**: Physical impact on VRAM allocations, token limits, inference latency, and memory ceilings (e.g. M5 Air Metal limits, KENDER token headroom).
    *   **BKM-061 Adversarial Oracle Audit Findings**: Document findings from the post-sprint oracle sweep, including any glaring architectural, failure-mode, or side-effect deficiencies uncovered and their resolutions.
    *   **Side-Effects & Backlog Ledger**: Explicitly log any newly uncovered friction points, physical thresholds, or secondary bugs as tracked sprint stories in the active sprint plan rather than letting them vanish into conversational ether.
    *   **Rollback Plan**: Exact commands to revert changes if the live system becomes unstable.
4.  **Mandatory Live Deployment & Silicon Probe Gate (BKM-024 / INS-010 / INS-047)**:
    *   *Anti-Escape Invariant*: Unit test suites (e.g. `pytest`) and mocks verify logic in isolation, but are **STRICTLY INSUFFICIENT** to close Heads Down or satisfy BKM-007.
    *   *Daemon Lifecycle & Boot Commit*: If backend server files (`router.py`, `acme_lab.py`, ignition, or resident loaders) were modified, `systemctl restart lab-attendant.service` MUST be executed. The Heads-Up report must state the live running PID, Git boot commit, and verify `GET /status` returns `state: OPERATIONAL`, `vocal: True`, and `engine_up: True`.
    *   *Mandatory Live Probe Injection*: The Agent MUST execute a live synthetic probe against the running daemon on Port 8765 (e.g. `standalone_accountability_watchdog.py` or synthetic round table probe).
    *   *Live Silicon Telemetry*: Explicitly report the end-to-end latency, evaluator score, and the exact physical silicon hardware trace executed (RTX 4090, KENDER port 11434, M5 Air port 8002).
    *   *Static Site Compilation (`build_site.py`)*: If any frontend code, styles, HTML, or DNA documentation were touched (`.js`, `.css`, `.html`, `.md`), explicitly execute and report the status of `build_site.py`, including asset cache-busting hashes and public airlock (`www_deploy`) sync.

## BKM-009: Local Git Checkpoint & Session Continuity Protocol (Save State)
**Objective**: Ensure 100% state persistence for session continuity via local Git commits without remote exposure.
**Trigger / Aliases**: "Checkpoint", "Save", "Save to git", "Add to git", "Save state", "Close up shop", "Wrap up", or end of a feature sprint.

1.  **State Snapshot**: Wrap the current environment state in a <state_snapshot> XML block (Goal, Constraints, Knowledge, Trail, FS State, Recent Actions, Tasks).
2.  **Status Sync**: Update `ProjectStatus.md` and `Portfolio_Dev/00_FEDERATED_STATUS.md`.
3.  **Memory**: Save key architectural decisions to Long-Term Memory.
4.  **Persistence**: `git add .` and `git commit` with a semantic message. (NEVER push to remotes without explicit user manual push directive).
5.  **Handover**: Provide a 1-sentence summary of "Where we are" and "What to do next."

## BKM-010: Debug Co-Pilot (Interactive Mode)
**Objective**: Maintain diagnostic fidelity during live user/agent collaboration.
**Trigger**: "Interactive Demo", "Co-Pilot Mode", or live debugging requests.

1.  **The Test Plan**: Present a clear plan (What to test, expected outcome) before launching.
2.  **Versioning**: Agent MUST bump the system VERSION (in acme_lab.py) if any client/server logic changed to prevent "Old Code" traps.
3.  **Execute (Blocking)**: Agent runs the co-pilot script and WAITS.
    *   *Timeout*: Tool calls must automatically time out after 300s to prevent Agent lockup.
4.  **Verbal Feedback**: Actively mine logs for user notes (e.g., "Pinky, note that X is broken") received during the session.
5.  **Post-Mortem**: Immediately update `ProjectStatus.md` with findings from both logs and user feedback.

### Canonical Log Black Box Path
All diagnostic forensics MUST reference the canonical black box log:
```
/home/jallred/Dev_Lab/HomeLabAI/src/server.log
```

### FEAT-505: 75-Minute 5x5 Endurance Gauntlet Rule
**Objective**: Ensure engine stability validation across sustained operational intervals.
**Trigger**: Cloud Swarm Run validation, production deployment gates, or long-duration stability certification.

1.  **The 5x5 Mandate**: The engine MUST survive a 75-minute endurance gauntlet with pulse checks at fixed intervals:
    *   **Interval 0 min**: Initial ignition verification
    *   **Interval 5 min**: First stability pulse
    *   **Interval 10 min**: Second stability pulse
    *   **Interval 20 min**: Third stability pulse
    *   **Interval 40 min**: Final stability pulse
    *   **Total Duration**: 75 minutes cumulative

2.  **Pass Criteria**: Engine remains OPERATIONAL at all intervals without crash, stall, or memory leak degradation.

## BKM-011: The Safe-Scalpel (Atomic Patcher)
**Objective**: Ensure lint-verified, regression-free code edits.
**Tool**: `HomeLabAI/src/debug/atomic_patcher.py`

1.  **Usage**: Mandatory for ALL code edits in the `HomeLabAI` and `Portfolio_Dev` repositories.
2.  **CLI Mode**: `python3 atomic_patcher.py <file> <desc> <old_text> <new_text>`
3.  **Library Mode**: Import `apply_batch_refinement` for complex, multi-edit tasks.
4.  **Safety**: Automatically runs `ruff` check and rolls back all changes if a lint regression is detected.
5.  **Precision**: When providing multi-line strings, ensure blank lines are **truly empty** (zero spaces) to prevent `W293` whitespace thrashing.

## BKM-012: The Ultimate Patcher (Archive Node)
**Objective**: Enable surgical, diff-based edits with mandatory lint-safety.
**Tool**: `patch_file(filename, diff)` via the Archive Node.

1.  **Format**: Accepts standard **Unified Diffs**.
2.  **Fuzzy Matching**: Indentation-immune and handles line offsets gracefully.
3.  **Safety (Rollback)**: Automatically saves original file state before applying the patch.
4.  **Lint-Gate**: Runs `ruff` check on the patched file. If lint fails, it restores the original content and reports the errors.
5.  **Usage**: Prefer this for any complex, multi-line logic changes where string matching is brittle.

## BKM-013: Pager-Aware Watchdog Safety (Non-Blocking Shell Execution)
**Objective**: Prevent the Gemini CLI watchdog from killing active processes during long-running tasks or interactive traps.

1.  **The Pager Trap**: The Agent MUST be **Pager-Aware**. Assume there is no human to press "SPACE" or "Q." If a command hangs in a pager (e.g., `less`, `more`), it produces no STDOUT, triggering the CLI watchdog to terminate the process after a period of silence.
2.  **Mandatory Defenses**:
    *   **Flags**: Include `--no-pager` for all `journalctl`, `systemctl`, and `git` commands.
    *   **Environment**: Prefix one-off commands with `PAGER=cat` (e.g., `PAGER=cat git log`).
    *   **Non-Interactive**: Always use "quiet" or "yes" flags (e.g., `npm install --silent`, `apt-get -y`) to bypass confirmation prompts.
3.  **The "Silence" Rule**: If a command is expected to take longer than 30s without output, the Agent MUST either run it in the background or use a progress-indicator tool to maintain "liveness" for the watchdog.

## BKM-014: The Deep-Dive (Show me / Tell me more / Teach me)
**Objective**: Provide high-fidelity technical transfer upon user request.

1.  **Trigger**: Phrases like \"show me\" \"tell me more\", \"teach me\", \"dive into this\", or \"explain the logic\".
2.  **Required Content**:
    *   **Architectural \"Why\"**: The engineering reasoning and impact on the broader Lab ecosystem.
    *   **Structural \"How\"**: Concise code snippets highlighting the critical logic changes.
    *   **Performance Delta**: (If applicable) Perceived or measured change in latency, VRAM, or responsiveness.
3.  **Tone**: Professional, direct, and technical. Avoid conversational chitchat.

## BKM-015: Semantic Anchor Protocol (Anti-Drift & Indirection)
**Objective**: Eliminate functional drift and rigid logic failures caused by hardcoded keywords or static list-matching.

1.  **Prohibition of Hardcoding (Ghost Keywords)**: No domain keywords, rigid string lists, or static `switch/case` tool-mappings are permitted in `.py` logic blocks. All intent routing and behavioral mappings must be retrieved dynamically via vector similarity from ChromaDB (`behavioral_dna` collection). Static JSON anchor lists (`intent_anchors.json`) are deprecated legacy artifacts.
2.  **The Vibe-First Mandate**: Every `CognitiveHub` dispatch or intent-routing check must perform a semantic "Vibe Check" (Vector or LLM classifier) before selecting tools, adapters, or cognitive loadouts.
3.  **DNA-First Verification**: A feature is only certified `[COMPLETE]` if its implementation matches the "Mechanism" described in `FeatureTracker.md`. If the mechanism specifies "Sentinel Pass" and the code uses "List-Matching," the status is `[PARTIAL/STALE]`.
4.  **The Symbolic Complement vs. Cognitive Substitution Boundary**:
    *   **Permitted (Symbolic Complement)**: Regex and deterministic string operations are fully permitted to enforce physical boundaries, exact text anchoring, mechanical retrieval, and structural data validation. Examples: surgical patch anchoring in `safe_patch`, file path resolution in `locate_path`, badge ID token normalization in `get_protocol` (`BKM-\d+`), Markdown/HTML tag sanitization (e.g. stripping `<thought>` tags in `clean_synthesis`), query parameter hash replacement in `build_site.py`, and deterministic syntax linting (`ruff`/`bash -n`).
    *   **Prohibited (Cognitive Substitution)**: Regex or hardcoded string heuristics must NEVER replace LLM cognitive synthesis, diagnostic reasoning, traceback comprehension, or intent classification. Exposing a regex pattern as an intelligent tool (e.g. `failure_whisperer` matching `E\s+(.*)` to simulate diagnostic insight) violates this protocol by creating the illusion of an external oracle while wasting inference turns and context.
5.  **Physical Retrieval Exception**: Hardcoded regex (e.g. 4-digit year extraction for `YYYY.json` file loading) is permitted strictly for physical disk retrieval *after* semantic intent has been established. It must never be used to gate intent or replace semantic classification.
6.  **Human-Approved Regex Exemption Tag (`# [BKM-015:APPROVED_REGEX]`)**:
    *   When an intentional regex pattern is validated by human operator review to enforce high-speed mechanical boundaries, tag the declaration directly with:
        ```python
        # [BKM-015:APPROVED_REGEX] <Operator rationale explaining mechanical boundary enforcement>
        ```
    *   **Automated Audit Invariant**: Automated code linters, refactoring agents, and static analyzers MUST respect this tag and NEVER strip, flag, or alter human-approved regex blocks marked with `[BKM-015:APPROVED_REGEX]`.

## BKM-016: The Montana Protocol (Logger Control)
**Objective**: Prevent external library logger hijacking and ensure forensic traceability.

1.  **Usage**: Call `infra.montana.reclaim_logger(role)` at the top of every node and main entry point.
2.  **Fingerprint**: All log output must be preceded by the unique session fingerprint `[BOOT_HASH:COMMIT:ROLE]` to ensure forensic traceability across the federated lab.

## BKM-017: Agentic Delegation (Context Preservation)
*   **Why:** To prevent cognitive overload leading to lossy compression of design documentation.
*   **Rule:** Use specialized sub-agents (`generalist`, `conductor`) for repetitive code execution or surgical implementation tasks. I (the Main Agent) remain the "Guardian of the DNA."
*   **Constraint:** Sub-agents are **RESTRICTED** from editing design documentation (`*.md`) in `Portfolio_Dev/`. Only the Main Agent conducts "DNA" updates.

## BKM-018: The Orchestrator-First Mandate (Attendant V3 & Live Lab Service Inventory)
**Objective**: Prevent "Zombie States," stale memory footprints, orphan process collisions, and diagnostic blindness caused by manual process manipulation.

1.  **Service Model**: All Lab daemons, proxies, and cognitive engines MUST be managed exclusively as systemd resident services. Direct execution of CLI daemons or background scripts outside of systemd (e.g. `nohup`, `&`, or direct `codex serve` execution) is strictly prohibited.
2.  **Systemd Service Inventory & Topology**:
| Unit Name | Type | Scope | Port / Path | Purpose & Role |
| :--- | :--- | :--- | :--- | :--- |
| **`lab-attendant.service`** | Service | `system` | `:8000` / `:9999` | Acme Lab Attendant & Cognitive Hub Orchestrator (Foyer, ignition, VRAM manager). |
| **`chroma-server.service`** | Service | `user` | `:8001` | Persistent ChromaDB HTTP Vector Database (5 collections). |
| **`headroom-proxy.service`** | Service | `user` | `:8787` | Headroom Token Optimization Proxy for subagents. |
| **`opencode.socket`** | Socket | `user` | `0.0.0.0:4096` | Public Scale-to-Zero LAN Web UI Gateway (`http://192.168.1.238:4096/`). |
| **`opencode-proxy.service`** | Service | `user` | `:4096` ➔ `:4097` | Systemd Socket Proxy (`StopWhenUnneeded=true`, proxies 4096 to 4097). |
| **`opencode-core.service`** | Service | `user` | `127.0.0.1:4097` | Core OpenCode/Codex REST engine (`Headroom wrap codex serve`). |
| **`field-notes.service`** | Service | `system` | `:9001` | Python HTTP Server serving the Field Notes static dashboard. |
| **`acme-pager.service`** | Service | `system` | `:8501` | Neural Pager Streamlit activity log dashboard. |
| **`field-notes-nightly.timer`** | Timer | `system` | `02:00 AM` | Nightly 2:00 AM maintenance sweep triggering `field-notes-nightly.service` (`nightly_forge.py`). Note intake runs in Step 7 (`mass_scan.py --once` / `nibble_v2.py`) until 05:00 AM cutoff. |

3.  **Proxy Usage**: All agentic orchestration must flow through the **Native MCP Tools** (`lab_start`, `lab_stop`, `lab_quiesce`). These tools act as a stateless proxy to the resident service.
| Tool | Intent | Physical Action |
| :--- | :--- | :--- |
| **`lab_start`** | Primary Ignition | **Atomic Scrub**: Executes a PGID-aware purge of all previous Lab processes before launching the Hub and Engine. **No manual cleanup required.** |
| **`lab_stop`** | Full Shutdown | **Assassin Activation**: Immediately terminates all process groups holding Lab ports (8088, 8765) and settles the silicon. |
| **`lab_quiesce`** | Maintenance Lock | **Persistence Gate**: Sets a `maintenance.lock`, kills all residents, and enters a passive state where the Watchdog is disabled. Use this for driver updates or manual config testing. |
| **`lab_heartbeat`** | Vitals Audit | **Forensic Truth**: Returns the physical port status, VRAM used/total, and the unique `[BOOT_HASH]` to verify which code version is actually resident. |
| **`lab_ignition`** | Lock Clearance | **Emergency Override**: Clears any existing `maintenance.lock` files but does NOT start models. Follow this with `lab_start`. |

4.  **Critical REST**: The REST API (port 9999 / 8000) is a critical infrastructure layer that enables `status.html` remote control and backend communication for the MCP Proxy.
5.  **Restriction**: Do not use manual `pkill`, `kill`, `nohup`, or direct CLI execution of `python3 src/acme_lab.py` or `codex serve`.
6.  **Code Reload & Restart Mandate (CRITICAL)**: Any codebase modifications made to Foyer routing (`router.py`, `cognitive_hub.py`), node adapters (`loader.py`, `archive_node.py`), or Attendant services MUST be followed immediately by `sudo systemctl restart lab-attendant.service`. Running integration tests or live queries against a running lab without restarting the service tests stale memory footprints, leading to false validation passes.
7.  **Live Integration Testing Mandate**: All integration test suites (`test_integration_*.py`, `live_fire_integration.py`) MUST actively target and validate against the live running lab services (`lab-attendant.service` on `:8000`, `chroma-server.service` on `:8001`, and Node KENDER on `:11434`).
8.  **Non-Blocking HyDE Synthesis**: Triage and HyDE vector generation must NEVER block on local VRAM status or output empty filler. When the local engine is warming (`not get_vram_status()`), `cognitive_hub.py` must route `triage_mode_context` immediately to Deep Thought on KENDER (`192.168.1.26:11434`) for instant 3-part Composite HyDE query synthesis (`[VALIDATION] | [STRATEGY] | [SRE]`).

## BKM-024: Validation-Aware Synchronization & Live Verification
**Feature Anchor:** `[BKM-024]` / `[FEAT-497]` / `[INS-047]` ("Live is King, History is Queen")  
**Objective**: Lab must be current and left in a recoverable state that will recover to live automatically, ensuring physical daemon processes and silicon endpoints match active sprint code before task certification.


1.  **The Recoverable State Invariant**:
    *   **Liveness $\neq$ Static Immobility**: Heavy compute operations (Nightly Forge training, VRAM reallocation, deep service resets) are legitimate lifecycle transitions. Quiescing or restarting the lab is expected when needed.
    *   **Automatic Self-Healing**: Any process that claims exclusive hardware/VRAM or pauses the lab must be protected by a mutex/lockfile (`run/maintenance.lock`) and include a deterministic error-recovery path (`finally:` block) that wakes or restarts the service back to `OPERATIONAL` without requiring human intervention.
2.  **Two-Tier Verification Standard**:
    *   **Tier 1 (Fast Mock Isolation)**: Unit tests and mocked suites are encouraged for rapid iteration during local coding, offline AST/schema parsing, and edge-case unit verification.
    *   **Tier 2 (Mandatory Live Certification)**: No task or bugfix may be marked complete based on mock tests alone. The Agent must verify against the active running daemon (`http://127.0.0.1:8765/status` matching local Git HEAD) and reachable hardware silicon seats.
3.  **Sync-Gate & Fresh Bytecode (Git Anchor Contract)**: Pytest automatically checks local Git HEAD against the served boot commit (`git_anchor.json` == `daemon.boot_commit` == `git rev-parse HEAD`). If a mismatch is detected, the Agent must trigger a daemon restart/reload rather than ignoring the stale state.
4.  **State Trust**: Do not assume background processes persisted cleanly across git commits or code refactors. Re-verify liveness and run live integration queries after every service restart.

## BKM-020: High-Fidelity Sprint Documentation (Intent Preservation)
**Objective**: Prevent 'Loss of Intent' during context-window shifts or session restores.
1.  **Task Verbosity**: Tasks must NOT be one-liners. They must include the 'Why' (Rationale), the 'How' (Mechanism), and the 'Proof' (Verification). Include verbatim snippets/reports from discussions to anchor the task.
2.  **Historical Trace**: Sprints must document the forensic anchors (logs, code fragments) that justify the change.
3.  **Absolute Append**: Do NOT re-write, overwrite, or summarize existing phases of an active sprint plan to 'save space.' New requirements or findings MUST be appended as new phases at the end of the document.
4.  **No Summarization**: Do not slim down technical requirements for brevity. Detail is the only protection against agentic regression. Detail-rich reporting is the standard for intent preservation.
5.  **The Pre-Lock Forensic Gap Audit (Doc vs. Discussion Review)**:
    Before requesting user Greenlight or finalizing any Sprint Plan, the orchestrator MUST perform a forensic comparison between the conversational design session and the draft markdown document across 5 mandatory verification gates:
    * 🔍 **Localized Root Causes**: Does every individual story contain a "Why It Broke & Root Cause" callout box? (Subagents dispatched via `delegate.py` see only their story in isolation; root cause context prevents blind patching).
    * 📌 **Buried Code Pointers**: Are exact filenames and line numbers cited for existing/reusable utilities (e.g., test probes, socket checkers, helper classes) to prevent reinventing the wheel?
    * 🧪 **Literal Test Batteries**: Are concrete test input strings, phrases, and assertions printed verbatim in the story specification (never summarized as "test edge cases")?
    * 🏛️ **Persona & Prompt Pillars**: Are shared bedrock environment prompts, interest levels, and turn-stage tags explicitly anchored in the prompt requirements?
    * 📡 **Telemetry & Routing Contracts**: Are exact WebSocket packet types, channel names, and UI console targets defined?
6.  **Mandatory Sprint Grounding Run Pre-Flight & Phase 0 Housekeeping (BKM-082)**:
    Before finalizing or locking any Sprint Plan, the authoring agent MUST execute a **Sprint Grounding Run (BKM-082)**:
    * 📜 **5-Sprint Lookback**: Document review of the preceding 5 sprint plans, logs, and retrospectives to ensure no historical anti-patterns or circular fixes are repeated.
    * 🚫 **Pre-Flight Mistake Ledger**: Explicitly enumerate 3–5 concrete mistakes that would have been made without this grounding (e.g. patching wrong scripts, altering hardware pacing delays, creating multi-home duplicates).
    * 🧭 **Grounding Gap Declaration**: Assert zero ungrounded items or explicitly list open gaps requiring operator guidance before any code modification begins.
    * 🛠️ **Mandatory Phase 0: Pre-Execution Housekeeping**: Strictly bounded to repairing outdated doc pointers, correcting tool flags, and updating `FeatureTracker.md` / `DIAGNOSTIC_SCRIPT_MAP.md` identified *during planning/grounding* before story execution begins. In-flight tool failures during execution are treated as live harness friction under BKM-048/BKM-082, never deferred.


## BKM-022: The Atomic File Swap Protocol (Filesystem Safety)
**Objective**: Ensure filesystem atomicity for all file updates and prevent race conditions.

1.  **Protocol**: Consumers (UIs or Workers) must never encounter partially written or corrupted states during background synthesis or logging. While the risk of reading a partial file during overnight scans is low, this protocol remains the standard for all file-based state transitions to maintain system hygiene.
2.  **Mechanism**: Standardize on the `.tmp` + `os.replace` pattern for all scanner and worker outputs (e.g., yearly JSONs and the Forensic Ledger). Write to a temporary file first, then perform an atomic rename. This prevents the static dashboard from reading half-written files, eliminating UI flicker and "Empty Year" bugs.
3.  **Content Integrity**: The protocol is strictly a **Filesystem-Level Safety** mechanism. It must not be used to overwrite history; the underlying content logic (e.g., Cumulative Synthesis) must ensure that historical data is preserved during the swap.

## BKM-023: The Surgical Preservation Protocol
**Objective**: To prevent "Lossy Compression," erasures of technical pedigree, and documentation thrash during architectural refactors.

**Purpose**: To preserve detailed technical history and prevent oversimplification, ensuring accurate documentation and continuity.

**Sprint Tasks**: Specifically, sprint task context should be preserved when completing.  We still want to know the 'why' and 'how' context even though they are completed and done.

#### **🏎️ 1. Execution (The Surgical Additive Pass)**
*   **Step 1**: Target the most granular line-ranges possible for `replace` operations to avoid context-bleed.
*   **Step 2**: Layer new technical "Wins" directly above or alongside historical "Scars" using an append-only logic.
*   **Step 3**: Apply `[PIVOT]` or `[HISTORICAL]` tags to deprecated strategies instead of deleting the original text.
*   **Step 4**: Restore "Lost Gems" word-for-word immediately if a fidelity loss is identified.

#### **🧪 2. Validation Logic**
*   **Link Gate**: Verify the physical existence of a target file on disk before editing or adding any documentation link.
*   **Anchor Check**: Ensure "Validation Anchors" (specific IPs, Ports, IDs, kernel settings) are preserved word-for-word in the final output.
*   **Pedigree Verification**: Compare the "God View" roadmap against previous git commits to ensure no historical phases were compressed or "grouped" into high-level points.

#### **Known Issues**
---

6.  **[BKM-031] Ledger-Only Mandate (Anti-Assassin)**:
    *   **Rule**: The Lab MUST NOT perform broad-spectrum system scans (GPU, Port, or Signature) to identify orphans.
    *   **Mechanism**: All reaping actions MUST be restricted to the **Explicit PID Ledger**.
    *   **Principle**: Avoid aggressive process termination to prevent system instability. Only terminate processes listed in the ledger.

---

## BKM-029: The 4-Step Heads-Down Implementation Loop
**Objective**: Ensure surgical precision and validation during deep work cycles.

--- FOR EACH TASK ---
1.  **Compare**: Contrast active code with the documented goal. Fix any deviations from the original plan immediately to reduce drift.
2.  **Save**: Commit file edits to Git after each sub-task is completed but **BEFORE** testing.
3.  **Review**: Execute a `git diff` on the latest commit. Verify that no "Ghost Grafts" or accidental deletions occurred.
4.  **Validate**: Run the specified diagnostic or test script (including `build_site.py` if static page templates, styles, or source markdown documents were modified). Repeat steps 1-4 until the task is complete and passing.

## BKM-030: The Resonant Planning Pattern
**Role: [SPRINT] - Planning & Execution Protocol**

> [!IMPORTANT]
> **Purpose:** To ensure clear, iterative project development through structured planning and execution.

### 1. Document Architecture
*   **Location**: All Master Sprint Plans reside in `Portfolio_Dev/docs/sprints/active/SPRINT_PLAN_SPR_XX_X.md`.
*   **Structure**: Every task/story MUST include:
    - **How & Why**: Technical implementation mechanism and strategic architectural rationale.
    - **Assigned Owner**: Explicit execution tier (`[SWARM:LOCAL]`, `[SWARM:CLOUD]`, or `[AGY:PRIMARY]`). Direct code modifications by AGY on swarm-tagged stories are strictly forbidden per `BKM-049`.
    - **Target Files**: Explicit file paths targeted for modification.
    - **Mandatory 4-Anchor Specification ([BKM-043])**:
      * **Anchor 1 (Target Files & Line Anchors)**: Explicit file paths, target functions/classes, and line numbers.
      * **Anchor 2 (Verification Command)**: Verbatim CLI/pytest command and exact return/exit criteria.
      * **Anchor 3 (Verbatim Code Anchors & Injection Specs)**: **MANDATORY EXECUTABLE CODE SNIPPETS**. Must contain the exact before/after code blocks, function signatures, class stubs, and complete companion pytest test fixtures. Descriptive summaries or omitting Anchor 3 code blocks is strictly forbidden.
      * **Anchor 4 (Silicon Invariants & DNA Links)**: Memory caps, latency budgets, and BKM/FEAT anchors.
      * **BKM-015 Compliance Check**: Explicit assertion that proposed mechanisms avoid brittle ghost-keywords, regex pseudo-oracles, or static string matching, referencing semantic vectors or tagged `# [BKM-015:APPROVED_REGEX]` mechanical boundaries.
*   **Pointers**: Conductor-level plans (`conductor/tracks/<track_id>/plan.md`) must contain explicit pointers to the Master Sprint Plan and any relevant forensic audits or BKMs.

### 2. The Planning Phase (The "Greenlight" Gate)
*   **The Wait**: The Agent is FORBIDDEN from beginning implementation until the User provides a "Greenlight" or "Buy-in" on the proposed Sprint Plan.
*   **Strategic Inquiry**: Use the Planning Phase to brainstorm "Traps," waffling risks (e.g., hardcoding vs. BKM-015), and lost requirements from previous sessions.

### 3. Iterative Append Protocol (History over Overwrites)
*   **Immutability of Early Phases**: Do NOT re-write or summarize existing phases of an active sprint plan to "save space."
*   **Append Revisions**: New requirements, course corrections, or missed tasks discovered mid-sprint must be appended as new **Phases** at the end of the document.
*   **Rationale Report**: Every set of appended phases must include a **Forensic Rationale** section explaining the "Why" behind the mid-sprint pivot.

### 4. Execution & Validation
*   **Look First**: Before creating new tools or scripts, the Agent MUST consult `HomeLabAI/docs/DIAGNOSTIC_SCRIPT_MAP.md` and reuse existing diagnostic infrastructure.
*   **Validation**: Every edit must be followed by `ruff check` to ensure code quality.
*   **Conductor Delegation**: For complex or high-volume tasks, the Agent should use the Conductor track to delegate work to sub-agents, preserving the primary context window for strategic orchestration.

### 5. Story ID Sequencing & Uniqueness Invariant
*   **Strict Monotonic IDs:** Story numbers within a sprint document MUST be strictly monotonic across all phases (e.g., if Phase 5 ends at Story 103.10, Phase 6 must start at 103.11). Re-using or shadowing an existing Story ID within the same sprint plan is strictly prohibited.
*   **Pre-Authoring ID Scan:** Before writing any new phase, the authoring agent MUST grep `^#+.*Story` across the active sprint plan to discover the maximum existing story ID and increment from there.

### 6. Mandatory Story Markdown Template
Every story section MUST adhere to this explicit structure:
```markdown
#### Story XX.X: <Title>
* **Status:** 📋 PLANNED | 🔄 IN_PROGRESS | ✅ COMPLETED
* **DNA / Feature Tag:** `[FEAT-xxx]` / `[BKM-xxx]`
* **Assigned Owner:** `[SWARM:LOCAL]` | `[SWARM:CLOUD]` | `[AGY:PRIMARY]`
* **Context & Objective (The Why):** Technical rationale and architectural necessity.
* **Symbol Anchors & Touchpoints (The Where):** Absolute markdown file links with target functions and line numbers.
* **Implementation Contract (The What):** Verbatim code diff blocks, function signatures, or prompt strings.
* **Verification & Test Command (The How):** Single-line bash/pytest command. Zero manual testing.
```


## BKM-028: High-Fidelity State Machine Debugging
**Objective**: Rapidly validate Hub logic (Lobby -> Ready -> Hibernate) without physical VRAM overhead.

1.  **The STUB Engine**: Utilize `engine="STUB"` to bypass 90s vLLM load times. To boot the system service in STUB mode, use `sudo systemctl edit lab-attendant.service` and add `Environment="LAB_TEST_STUB=1"`.
2.  **Fast Hibernation**: Set `afk_timeout=60` in `acme_lab.py` to observe auto-hibernation cycles in 1 minute.
3.  **Traceability**: Always check `status.json` or the Attendant journal for the `reason` field to verify which trigger caused an ignition.
4.  **Server Reset**: Use `sudo systemctl restart lab-attendant.service` to ensure a perfectly clean slate between tests. The `on_shutdown` hook ensures all session orphans are reaped.
5.  **Hot-Reload Prevention**: The state machine does not support dynamic code reloading. Always execute `sudo systemctl restart lab-attendant.service` after editing files before running any inject verification scripts.

---

## BKM-032: Deferred Semantic Evaluation (Human-in-the-Loop)
**Objective**: Decouple automated technical stability checks from qualitative semantic fidelity audits. This protocol ensures that tests remain resilient to "Logic Drift" while maintaining the Lab's high-stakes technical grounding.

1.  **Strict Automated Gating**: Scripts (e.g., `uber_5x5`) are restricted to validating **Structural Evidence**:
    *   **Milestones**: Did the engine reach OPERATIONAL?
    *   **Presence**: Are `<thought>` tags or `brain_source` identifiers present?
    *   **Liveness**: Did a response of sufficient length (>100 chars) return?
2.  **Prohibition of Hardcoding**: Automated scripts MUST NOT perform string-matching on specific technical facts (e.g., "PECISTRESSOR"). This violates BKM-015 and creates fragile tests that fail during legitimate archive updates.
3.  **The Wordy Log (Task 6.1)**: Every test run must produce a **Forensic Trace** capturing 100% of the reasoning thoughts.
4.  **AI Audit Phase**: After the batch completes, the Lead Engineer or AI Agent (Gemini CLI) reviews the Wordy Log using the `semantic_audit_template.md`.
5.  **Certification**: The "Pass" verdict is issued only after both the automated structural check AND the manual semantic audit are verified.

---

## BKM-033: The Babysitting Protocol (Autonomous Monitoring)
**Objective**: Ensure long-running batch processes complete successfully by providing real-time forensic oversight and surgical recovery.

1.  **Pulse Monitoring**: Use an increasing interval strategy (5, 10, 15, 20, 25 mins) to check on background process IDs (PIDs). 
2.  **Liveness Verification**: If a process appears silent, verify its state via physical registers (ports, PIDs, file timestamps) and the **Forensic Ledger**. Do not assume success based on absence of error.
3.  **Surgical Recovery**: If a "hiccup" (e.g., Auth 401, FileNotFoundError, Schema Mismatch) is identified, the Agent must HALT the loop, apply the fix immediately, save the fix to Git, and RESTART the batch from Step 1.
4.  **Forensic Reporting**: Every pulse check must produce a detailed report summarizing the current cycle, VRAM/RAM utilization, and any log anomalies detected since the last pulse.
5.  **Deferred Evaluation**: All high-fidelity thought traces must be captured into a dedicated evaluation log for a final **BKM-032** semantic audit after the entire gauntlet completes.

---

## BKM-034: Swarm Delegation — Dual Orchestrator Protocol
**Playbook Reference:** [Portfolio_Dev/docs/playbooks/OPENAGENT_HANDOVER_PLAYBOOK.md](../../Portfolio_Dev/docs/playbooks/OPENAGENT_HANDOVER_PLAYBOOK.md)  
**Feature Anchor:** `[BKM-034]` / `[FEAT-552]` / `[FEAT-515]`  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
All tactical engineering tasks delegated to the autonomous swarm communicate exclusively through the standardized launcher [`HomeLabAI/src/tests/delegate.py`](https://github.com/kEnder242/HomeLabAI/blob/main/src/tests/delegate.py) on REST port `4097` (`codex serve`).

### 2. Live CLI Introspection
To inspect live flags, choices, and defaults without reading source code:
```bash
HomeLabAI/.venv/bin/python3 HomeLabAI/src/tests/delegate.py --help
```

### 3. Canonical Invocation Template
```bash
HomeLabAI/.venv/bin/python3 HomeLabAI/src/tests/delegate.py \
  --sprint <N> \
  --story <X.Y> \
  --title "<Story Title>" \
  --reference <Sprint_Plan_Path> \
  --target "<comma_separated_target_files>" \
  --mode {execute|plan|investigate|oracle} \
  {--local-only | --cloud-only} \
  --details "<4_Anchor_Specification>"
```

### 4. Invariant Rules
1. **Sovereign Execution Tiers:**
   * `--local-only` (Default): Routes to local silicon (Atlas on Kender RTX 4070 $\rightarrow$ Junior on M5 Air).
   * `--cloud-only`: Routes directly to Prometheus / Cloud Swarm.
2. **Single-Tenant Zombie Eviction:** `delegate.py` automatically sweeps and aborts orphaned sessions on port `4097` upon pre-flight and termination.
3. **Payload Structure ([BKM-043]):** All `--details` specifications must adhere strictly to the 4-Anchor Standard (`Import Anchor`, `Path Anchor`, `Exact Signatures`, `Output Shape Template`).
4. **Diagnostic Escalation ([BKM-049]):** Interactive halts or blockers emit Exit Code 2 (`AWAITING_INPUT`) for orchestrator intervention via `--resume <session_id> --answer <choice>`.

---

## BKM-035: Lab/Feature Taxonomy Separation Protocol
**Objective**: Maintain a clear boundary between the Lab Infrastructure (management systems) and Resident Features (domain business logic) to prevent naming collisions and design confusion.

1.  **Scope Division**:
    *   **`[LAB_INFRA]` (Infrastructure)**: Pertains to Foyer, Attendant, WebSockets, IPC/Intercom, agent cognitive engines (Dreaming, Coherence Critic), and daemon management. Documented under `HomeLabAI/docs/LAB_INFRASTRUCTURE.md`.
    *   **`[RESIDENT_FEAT]` (Features)**: Pertains to validation scripts, benchmarks, telemetry pipelines (RAPL, DCGM, Prometheus metrics), status templates, and user-facing dashboards. Documented under `Portfolio_Dev/FeatureTracker.md`.
2.  **Commit Prefix Nomenclature**:
    *   All git commits and sprint stories targeting the infrastructure layer must prefix the description with `infra` (e.g. `feat(infra): update WebSocket handshake`).
    *   All commits and sprint stories targeting the resident features must prefix the description with the specific feature domain (e.g. `feat(telemetry): add GPU thermal logs`).
3.  **Safe Scalpel Usage**:
    *   The Safe Scalpel ([FEAT-198]) atomic patcher tools (`replace_file_content` / `multi_replace_file_content`) must be used for file modifications where race conditions are expected (e.g. editing codebase files while live web servers or daemon services are active).
4.  **Informative-Only Development Gates**:
    *   In general, development gates such as linting (e.g., `ruff check`) and verification checks should favor **informative** behavior (providing diagnostic feedback as context in the model output stream) over strict blocking behavior. This reduces toolchain friction and allows agents to self-correct during successive iterations without deadlocking the execution pipeline.

---

## BKM-036: Resource Capping and Memory Ceilings for Codex/OpenCode Daemons
**Objective**: Prevent background development daemons and their spawned child processes from exhausting host memory (swap-thrashing) and locking up interactive sessions (SSH/RDP).

1.  **Node.js Heap Limitation**:
    *   Enforce V8 garbage collection limits by running the Node processes with `NODE_OPTIONS=--max-old-space-size=2048`. This prevents Node from lazily ballooning up to 8GB-10GB.
2.  **Systemd CGroup Limits**:
    *   Configure user-level systemd daemons (e.g., `opencode-core.service`) with `MemoryHigh=3G` (trigger throttle/reclaim) and `MemoryMax=4G` (hard kill/restart limit) to protect host memory.
3.  **Process Reaper Strategy**:
    *   Ensure child process tracking is set to `KillMode=mixed` to prevent orphaned child processes (like Python synchers or vectorizers) from remaining active after the parent daemon stops or restarts.
4.  **Prometheus/Grafana Profiling Checklist**:
    *   Monitor `node_memory_Active_bytes` vs. `node_memory_MemAvailable_bytes` in Grafana.
    *   Watch `node_vmstat_pswpin` and `node_vmstat_pswpout` to detect active paging (swap thrashing) before a lockup occurs.
    *   Check for high `node_cpu_seconds_total{mode="iowait"}` as a precursor to SSH timeouts.

---

## BKM-037: Persistent Memory Efficiency Protocol (Daemon Embedding & Deferred Extraction)
**Objective**: Prevent memory thrashing and CPU starvation during high-density OpenAgent developer subagent runs by decoupling synchronous tool execution from heavy vector embedding generation.

1.  **The Principle**: Swarm subagents executing rapid coding tasks (20–30 tool calls/min) must not spawn cold ONNX/PyTorch vector embedding processes on individual tool turns.
2.  **Execution Rules**:
    *   **Queue-First Logging**: All OpenAgent tool outputs, shell events, and diff traces must be logged to the lightweight append-only event queue (`pending_queue.jsonl`) without blocking worker execution.
    *   **Daemon-Only Embeddings**: Vector embedding generation for memory search/ingestion must communicate strictly via HTTP socket to the persistent ChromaDB daemon on port 8000 (or resident FastEmbed service). Cold-starting ONNX models inside CLI hooks is strictly forbidden.
    *   **Deferred Extraction Sweeps**: Execute `icm extract-pending` at session boundaries, post-sprint reviews, or via background cron tasks to ingest new memory candidates in a single batch.

---

## BKM-038: Daemon Wrapper Circuit Breaker & Remote Inference Anti-Loop Protocol
**Objective**: Prevent background runner wrappers (`headroom`, `codex`, `opencode`) from entering infinite auto-restart loops that lock up remote compute nodes (Node 'KENDER' / RTX 4090).

1.  **The Principle**: No CLI runner or proxy wrapper may automatically restart an inference process without a hard circuit-breaker ceiling. Unhandled session errors or socket disconnects must fail-fast and yield to the orchestrator rather than retrying in a loop.
2.  **Execution Rules**:
    *   **Hard Restart Cap**: Systemd services and wrapper scripts (`opencode-core.service`, `headroom`) must set `Restart=on-failure`, `StartLimitIntervalSec=60s`, and `StartLimitBurst=3`. Infinite `Restart=always` without backoff is strictly forbidden.
    *   **Request Timeout Ceilings**: All HTTP clients dispatching LLM queries to KENDER (`192.168.1.26:11434`) must enforce a strict `timeout=60s`. A hanging stream must abort the process tree cleanly (`SIGTERM` -> 2s -> `SIGKILL`).
    *   **Socket Eviction**: Upon task completion or cancellation, the orchestrator must verify zero established sockets (`ss -tp | grep 11434`) remain connected to remote compute nodes.

---

## BKM-040: Virtual Environment Hygiene & Git Curation
**Objective**: Prevent virtual environment context-bleeding and indexing bloat across subagent swarms.
**Trigger / Aliases**: "git", "git discipline", "venv", "virtual environment", "commit locally", "no push"

1. **Single Canonical Venv**: The primary canonical Python environment is pre-configured at `HomeLabAI/.venv`. Always activate or use `HomeLabAI/.venv/bin/python` for all execution. Workspace sub-directories (e.g., `Portfolio_Dev`) must NOT contain local `venv` or `.venv` copies.
2. **Git Ignore Hardening**: Every workspace repository must explicitly ignore `venv/`, `.venv/`, `env/`, and `*.egg-info/` in its root `.gitignore`.
3. **Agent Indexing Isolation**: Agentic search/scan tools (e.g., `opencode`, `codex`, `ripgrep`) must respect `.gitignore` to avoid indexing thousands of site-packages files that cause memory ballooning.
4. **Pre-Commit Verification**: Before staging changes, agents must verify `git status --porcelain` contains no untracked environment or binary build artifacts.
5. **Local-Only Git Boundary**: All automated and agentic commit actions must remain strictly local. Executing `git push` to remote origins without an explicit manual user directive is strictly forbidden.

---

## BKM-039: RAG Taxonomy Separation & HyDE LoRA Tabling Protocol
**Objective:** Maintain strict separation between Agent Behavioral DNA and User Work History while standardizing prompt synthesis over fine-tuning.

1. **Taxonomy Boundary**:
   - **Agent DNA (`behavioral_dna`, `feature_dna`)**: System operational instructions, BKM protocols, feature mechanisms.
   - **User Work History (`career_ledger`, `artifact_vault`, `lab_journal`)**: 18-year technical career history, resume ground truth, hardware validation logs, field notes.
2. **LoRA Fine-Tuning Tabling Decision**:
   - HyDE synthesis relies on structured prompt templates (Unified Intent-HyDE) rather than custom LoRA weights.
   - Prompt-based multi-voice synthesis maintains 100% adaptability without model quantization drift or LoRA reloading overhead.

---

## BKM-041: Automagic DNA Injection & CLaRa MCP Bridge (The Agent Context Architecture)
**Objective**: Guarantee that builder agents (AGY, OpenAgent) automagically receive grounded FEAT specs, BKM protocols, and architectural laws in their prompt context before every turn — while providing on-demand tool access for deep exact-ID lookups — at zero VRAM/GPU cost.

1. **The Architecture (Dual-Channel Context Grounding)**:
   Agent context grounding relies on two complementary channels working together:

   ```
   [Upstream Sources]
   FeatureTracker.md (FEATs) + Protocols.md (BKMs) + LAB_INFRASTRUCTURE.md
          │
          ▼ (git pre-commit hook: sync_chroma_dna.py)
   [ChromaDB Vector Server] (port 8001, chroma-server.service)
          │
          ├───► CHANNEL 1: AUTOMAGIC INJECTION (ICM + BeforeAgent Hook)
          │     `~/.config/icm/config.toml` (provider="chroma", chroma_url="http://localhost:8001")
          │     `settings.json` ("BeforeAgent": icm hook prompt)
          │     ==> Automagically injects top vector matches into system prompt BEFORE turn 1.
          │
          └───► CHANNEL 2: ON-DEMAND MCP BRIDGE (clara-dna MCP Server)
                `HomeLabAI/src/mcp/clara_dna_mcp_server.py` (chromadb.HttpClient -> :8001)
                `~/.gemini/config/mcp_config.json` (AGY) / `.opencode.json` (OpenAgent)
                ==> Exposes query_dna(), get_protocol(), list_collections() for exact lookups.
   ```

2. **Channel 1: Automagic Context Injection (ICM / Ambient Hook)**:
   * **Target Layer**: Strictly dedicated to **Layer 1 (Strategic Planning & Architecture)**—whether operating via AGY CLI or via Cloud OpenCode planning orchestrators (e.g., Prometheus / Sisyphus Cloud personas).
   * **Turnkey Engine**: `ambient_hook.sh` / ICM (`/home/jallred/.local/bin/icm`) acts as the pre-invocation prompt-injection engine.
   * **Configuration**: `~/.config/icm/config.toml` sets `provider = "chroma"` and `chroma_url = "http://localhost:8001"`. 
   * **Port Law**: **Port 8001 is ChromaDB.** (Port 8000 is Prometheus RAPL Exporter — pointing ICM to 8000 breaks vector retrieval).
   * **Execution Isolation Law (BKM-076)**: **Layers 2 & 3 (Conductor Atlas & Worker Junior) are STRICTLY EXEMPT from pre-invocation prompt hooks.** Injecting ambient vector memories into local code-editing loops induces KV cache bloat, tool-output feedback contamination, and cognitive wandering. L2/L3 operate exclusively on staged contracts, AST outlines, and compiler/pytest tracebacks.

3. **Channel 2: On-Demand Tool Bridge (`clara-dna` MCP Server)**:
   * **Purpose**: Allows agents across all layers to run surgical, on-demand lookups during execution (e.g. `get_protocol("BKM-015")`, `query_dna("feature_dna", "Unity Pattern")`, or `clara-dna_read()`).
   * **Zero Overhead**: Uses `chromadb.HttpClient` to talk to port 8001 over HTTP. Zero VRAM, zero GPU, <1MB RAM.
   * **Registration**:
     * **AGY (Antigravity CLI v1.1.10)**: Registered in `~/.gemini/config/mcp_config.json` under `mcpServers.clara-dna`.
     * **OpenAgent (OpenCode)**: Registered in `HomeLabAI/.opencode.json` under `mcp.clara-dna`.

4. **Relationship & Identity Boundaries**:
   * **AGY & Cloud OpenCode Identity**: Frontier intelligence orchestrators (AGY, Cloud Prometheus/Sisyphus) manage sprint plans, cross-system invariants, and acceptance gates.
   * **Local Swarm Identity**: Atlas ($L_2$ Conductor on 4090) and Junior ($L_3$ Worker on M5 Air) execute surgical AST modifications and live verification without ambient prompt noise.
   * **ICM vs. CLaRa DNA**: ICM remembers *what happened* across sessions; CLaRa DNA knows *what the architectural rules are* from ChromaDB `:8001`.
   * **Lab HyDE vs. Agent Injection**: Cognitive Hub HyDE ([FEAT-436]) handles *user-facing* RAG for the lab runtime; ICM + CLaRa DNA handles *agent-facing* grounding for code builders.

---

## BKM-042: Zero-Thrash Delegation Protocol
**Date:** August 7, 2026  
**Objective:** Mandate 4 strict prompt construction rules when dispatching tasks via `delegate.py` to eliminate OpenAgent subagent search loops, path retries, and context thrash.

1. **Path Pre-Verification**: Always run `find` or `view_file` to confirm exact file paths before passing `--reference`, `--target`, and details to `delegate.py`. Never guess directory structures.
2. **Atomic Story Scoping**: Keep stories strictly atomic to 1 feature / 1 core target component per story. Never bundle host OS hardening with application code features in a single prompt.
3. **Explicit SystemD & OS Scope**: Explicitly state in the task details whether a service is system-level (`/etc/systemd/system/` requiring `sudo`) or userland (`systemctl --user`).
4. **Function Anchor Targeting**: Include exact function names (e.g. `startMic()`) and line range anchors in the prompt details so sub-agents skip whole-file scan passes.

---

## BKM-035: The Fourth Wall Feedback Protocol (Semantic Critique & Validation Ledger Auto-Population)
**Objective**: Transform user natural language disagreements and conversational corrections into instant, permanent evaluation failure tests and rubric constraints without brittle UI vote buttons or rigid keyword matches.

1. **The Language-First Mandate**:
   * The user is the ultimate domain expert and oracle. When the user speaks to the "fourth wall" or expresses disagreement (e.g., *"Wait, that's wrong, RAPL MSR 0x610 is PKG limit, not DRAM"* or *"Pinky, note that your triage missed the AER register"*), the system must intercept this semantically rather than treating it as a new ungrounded topic.
   * **BKM-015 Anti-Hardcoding Rule**: Intent detection for user critiques MUST use semantic vector classification (`GROUNDING_CORRECTION` intent), never rigid keyword string matching.

2. **In-Session Behavioral Flow (Interactive Refinement Prompt)**:
   * **Acknowledgment**: Pinky acknowledges the correction in-character with high brevity (e.g. *"Narf! Got it, MSR 0x610 is the PKG energy limit."*).
   * **Refinement Inquiry**: Pinky asks one targeted follow-up question to clarify boundary conditions, register masks, or reproduction steps (e.g. *"Should I clamp the default power limit window to 28 seconds for Haswell?"*).
   * **No Defensiveness**: The agent must never argue, hallucinate justifications, or provide conversational filler when corrected.

3. **Downstream Ledger & Distillation Automation**:
   * **Automated Failure Record**: Write an instant `FAIL` entry to `Portfolio_Dev/field_notes/data/validation_ledger.jsonl`:
     ```json
     {
       "timestamp": "ISO-8601",
       "query": "<original_user_query>",
       "verdict": "FAIL",
       "flawed_output": "<previous_assistant_response>",
       "ground_truth": "<user_correction_text>",
       "source": "CO_PILOT_FOURTH_WALL"
     }
     ```
    * **Rubric Tuning (Netflix Pattern)**: Automatically append the user's assertion as a ground-truth boolean constraint to the Universal Epistemic Evaluator.

---

## BKM-043: Master 4-Anchor Prompt Standard (Surgical Code Anchoring & Story Template)
**Date:** August 25, 2026 (Updated September 2, 2026)  
**Objective**: Eliminate subagent design-by-inference, whole-file re-scan thrash, and import/path errors by baking 4 mandatory, grep-resilient anchors and explicit tool contracts directly into every sprint story specification.

### 1. The 4 Concrete Anchors (Baked Directly Into Story Text)
1. **Anchor 1: Grep-Stable Code Anchor**:
   * Must specify exact target file, target function/class, and approximate line number with a grep fallback string.
   * *Formula*: `"In <file>, edit inside def <func>() starting around line <N> (grep: '<unique_signature>' if lines shifted)"`.
   * *Purpose*: Prevents subagents from whole-file re-reading or getting lost when prior edits shift line numbers.

2. **Anchor 2: Import & Root Namespace Anchor**:
   * Must specify explicit root namespace convention.
   * *Formula*: `"PYTHONPATH=src: use 'from logic.x import y'` (never relative `..` or `src.logic.x`)"`.
   * *Purpose*: Eliminates Python module resolution mismatches across workspaces.

3. **Anchor 3: Path Resilience Anchor**:
   * Must mandate stdlib `pathlib.Path(__file__).resolve().parent...` fallbacks for all configuration and asset file reads.
   * *Purpose*: Eliminates `FileNotFoundError` when commands run from different working directories.

4. **Anchor 4: Surgical Delta & Concrete Output Template**:
   * Must provide concrete dataclass, dictionary schema, and return type examples rather than abstract prose instructions.
   * *Purpose*: Completely eliminates "design-by-inference" where subagents invent incompatible dictionary keys.

### 2. Mandatory Sprint Story Markdown Template
Every story in a sprint plan MUST be authored using this exact self-contained template so Layer 3 workers have all tool and code requirements baked directly at their fingertips:

```markdown
### 📊 Story XX.Y: <Title> (`[FEAT-XXX]`)
* **Status:** `[PENDING DELEGATION]`
* **Assigned Execution Mode:** `[SWARM DELEGATION: ATLAS + JUNIOR]` (via `delegate.py` on REST port 4097)
* **Objective:** <1-2 sentence concise goal>
* **Target Files:**
  * `<path/to/target_file>`
  * `<path/to/test_file>`
* **4-Anchor Specification (BKM-043):**
  * **Anchor 1 (Symbol Anchor):** In `<target_file>`, edit inside `<class/func>` (around line N, grep: '<signature>').
  * **Anchor 2 (Data Flow / Root Imports):** `PYTHONPATH=src: use 'from logic.x import y'`.
  * **Anchor 3 (Schema / Code Stub):** Exact dataclass, dictionary keys, or literal code diff.
  * **Anchor 4 (Path Resilience):** Mandate `Path(__file__).resolve().parent` fallbacks.
* **Tool Invocation Law:**
  * Modifying Existing Files: Use `clara-dna_safe_patch` with exact `old_pattern` and `new_pattern`.
  * Creating New Files: Use standard `write` tool.
  * Anti-Exploratory: Research is done. Never run repo-wide search or grep.
* **Acceptance Criteria:**
  1. <criterion 1>
  2. <criterion 2>
* **Verification Command:** `pytest <path/to/test_file> -v`
```

---

## BKM-044: Lab Attendant Ignition & Quiescence Law (Zero Direct Hardware Bypassing)

```
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                         BKM-044: LAB ATTENDANT IGNITION STANDARD                         │
├──────────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                          │
│  ❌ FORBIDDEN: Direct manual shell execution of start_vllm.sh, python router.py,        │
│                or backgrounding unmanaged engine daemons.                                │
│                                                                                          │
│  ✅ MANDATORY: All engine state transitions (Wake/Sleep/Ignite) MUST be dispatched       │
│                exclusively through the Lab Attendant REST API (Port 8765):               │
│                                                                                          │
│    1. Wake / Ignite:     curl -X POST http://127.0.0.1:8765/wake                         │
│    2. Sleep / Free VRAM: curl -X POST http://127.0.0.1:8765/sleep                        │
│    3. State Poll:        curl -s http://127.0.0.1:8765/status | jq .state                │
│                                                                                          │
│  SILICON RULES:                                                                          │
│  - Respect the 60s Quiescence Window [FEAT-136] between state transitions.               │
│  - VRAM Utilization floor is capped at 0.55 (8k context) to protect the physical Xorg   │
│    display server running on the primary RTX 2080 Ti adapter.                            │
│  - SELF-SYNCHRONIZING RESTART: Lab restart/wake operations handle completion internally  │
│    and return when finished. Agents must NEVER poll in a loop or schedule poll timers.   │
│                                                                                          │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## BKM-045: Removable USB FOB Kernel BDI Isolation & Unmounted-at-Rest Protocol

```
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                   BKM-045: REMOVABLE USB FOB HARDENING STANDARD                          │
├──────────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                          │
│  ❌ FORBIDDEN: Auto-mounting offline hardware recovery USBs (e.g. ASUS BIOS Flashback)    │
│                in Linux runtime userspace (/etc/fstab with 'auto' or desktop udisks2).   │
│                                                                                          │
│  ✅ MANDATORY FOUR-LAYER DEFENSE:                                                        │
│                                                                                          │
│    1. Unmounted-at-Rest (/etc/fstab):                                                    │
│       LABEL=Z87P_FLBK /media/jallred/Z87P_FLBK1 vfat noauto,user,rw,noatime,umask=000   │
│       (Drive physically remains plugged in rear BIOS Flashback port, unmounted in OS).   │
│                                                                                          │
│    2. Desktop Auto-Mount Suppression (/etc/udev/rules.d/99-bios-flashback-ignore.rules): │
│       ENV{ID_FS_LABEL}=="Z87P_FLBK", ENV{UDISKS_IGNORE}="1"                             │
│       ENV{ID_FS_UUID}=="2FDD-8136", ENV{UDISKS_IGNORE}="1"                              │
│                                                                                          │
│    3. Kernel BDI Writeback Throttling (/etc/udev/rules.d/90-usb-bdi-throttle.rules):     │
│       SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", ENV{ID_BUS}=="usb",                      │
│       ATTR{bdi/strict_limit}="1", ATTR{bdi/max_ratio}="1"                                │
│       (Caps USB dirty RAM cache to 1%, preventing global sync() stalls in D-State).      │
│                                                                                          │
│    4. Locate Search Exclusion (/etc/updatedb.conf):                                      │
│       PRUNEPATHS contains /media/jallred/Z87P_FLBK1 to prevent background indexer locks. │
│                                                                                          │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## BKM-047: Local Silicon Memory Ceilings & Bicameral Swarm Topology

```
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                   BKM-047: LOCAL SILICON MEMORY CEILINGS & BICAMERAL SWARM TOPOLOGY      │
├──────────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                          │
│  THE HARDWARE ASYMMETRY REALITY:                                                         │
│  Federated bicameral swarms pair distinct silicon architectures with competing memory    │
│  profiles. Inverting their operational roles causes instant thrashing or OOM crashes.    │
│                                                                                          │
│  1. Node Kender (Windows RTX 4090 24GB VRAM / Ollama):                                  │
│     - Model: hf.co/unsloth/Qwen3-14B-GGUF:UD-Q4_K_XL (9.16 GB resident).                │
│     - Headroom: ~14.8 GB dedicated VRAM for KV cache + dynamic host RAM paging.          │
│     - Swarm Roles:                                                                       │
│       * Layer 2 Conductor (Atlas): Absorbs sprint plan, sequences cascade dependencies.  │
│       * Stage 2 Scout (Librarian): Read/grep anchor discovery (NO file edits, NO bash).  │
│       * Stage 4 Verifier (Momus): Bash/pytest runner & traceback parser (NO code edits). │
│                                                                                          │
│  2. Node Brain (Apple M5 Air 32GB Unified Memory / oMLX via Headroom :8002):              │
│     - Model: mlx-community--Qwen3.8-27B-4bit (15.2 GB resident).                         │
│     - Headroom Proxy (:8002): Compresses prompt prefill KV caches to prevent Metal OOM.  │
│     - Metal Memory Ceiling: iogpu.wired_limit_mb caps wired GPU memory at ~24.46 GB.     │
│     - Swarm Roles:                                                                       │
│       * Stage 3 Surgical Worker (Sisyphus-Junior): Bounded (<1.5k tok) code patching.    │
│       * Blocker Surgeon (Daedalus): 27B deep-reasoning AST/syntax solver summoned ONLY   │
│         when Junior or verification fails. Bounded context (<1.5k tok), no bash.         │
│                                                                                          │
│  THE 4-STAGE AGENT CASCADE (AUTONOMOUS SWARM FLOW):                                      │
│  To prevent Layer 1 (AGY) from excessive "spoon-feeding" token traps while protecting    │
│  small local model contexts, Atlas drives a 4-stage sequential subagent cascade:         │
│  1. Stage 1 (Atlas): Ingest sprint plan on disk, establish task sequence.                │
│  2. Stage 2 (Librarian): Inspect target code & extract exact incumbent anchors/imports.  │
│  3. Stage 3 (Sisyphus-Junior): Apply surgical diff via clara-dna_safe_patch.            │
│  4. Stage 4 (Momus): Execute verification command via bash, parse and digest tracebacks. │
│  * Escalation Gate: If Momus fails, Atlas summons Daedalus on M5 Air 27B to resolve it. │
│  * Ephemeral Context Rule: Each stage runs via task(), auto-flushing context on exit.    │
│                                                                                          │
│  SCARS RETROSPECTIVE:                                                                    │
│  - Scar #1: Feeding broad sprint context directly to M5 Air 27B caused silent kernel     │
│    hangs when Metal prefill activation buffers exceeded wired unified memory limits.     │
│  - Scar #2: Atlas attempting direct file editing caused hallucinated imports; resolved   │
│    by hard-pinning Atlas permissions to edit:deny and delegating via task().             │
│  - Scar #3: Junior running tests polluted its context with verbose traceback dumps;     │
│    resolved by isolating test execution and linting to Momus (Stage 4).                  │
│                                                                                          │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## BKM-048: Just-in-Time (JIT) Context Interleaving & The "Fingertips" Protocol
**Feature Anchor:** `[FEAT-515]` / `[BKM-048]`  
**Domain:** Layered Swarm Delegation, Token Budget Optimization, and On-Disk JIT Execution  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Law: Bake Context In (Do Not Require Search Lookups)
* **❌ FORBIDDEN:** Telling a local 14B/27B worker to "Go query ChromaDB", "Go look up BKM-043", or "Explore the codebase for imports". Local attention spans dilute instantly across multi-step research turns, causing memory ceilings and hallucinations.
* **✅ THE "FINGERTIPS" LAW:** All necessary context, symbol anchors, import paths, code stubs, and tool schemas MUST be **baked directly into the sprint story on disk**.
* **POINTER-BASED DELEGATION:** 
  1. **Layer 1 (AGY)** writes the complete self-contained 4-anchor story block into the sprint document.
  2. **Layer 2 (Atlas)** routes a lean pointer (`< 300` tokens) via `task(category="...", prompt="Execute Story X in <sprint_doc> (Section: Story X)...")`.
  3. **Layer 3 (Junior)** reads its specific story section on disk. Everything it needs is directly at its fingertips in that section—zero search, zero tool exploration required.

### 2. Three-Layer JIT Authoring & Execution Architecture
* **Layer 1: Strategic Guardian (AGY / Gemini)** → Guides: `[BKM-030]`, `[BKM-043]` & `[BKM-082]`
  * Authors the Sprint Plan as the canonical on-disk "JIT Container" using clean Markdown (no ASCII art boxes).
  * Executes the **Sprint Grounding Run (`[BKM-082]`)** across the last 5 sprints before authoring stories to ensure JIT anchors do not repeat historical anti-patterns or strip hard-won physical sentinels.
  * Bakes the 4 anchors, tool laws, and pytest commands directly into every story section.
* **Layer 2: Tactical Router (Atlas on Windows RTX 4090 / Ollama)** → Guide: `[BKM-034]`
  * Absorbs broad sprint context (14.8 GB KV cache headroom).
  * Strict L2 Invariants: Pure router. NEVER writes code or edits files.
  * Emits exactly ONE pointer dispatch per turn. Never serializes large code blocks across `task()` parameters.
  * Relays Junior's blockers straight up to AGY; provides a 2-sentence handover reflection on instruction clarity.
* **Layer 3: Fast Surgical Worker (Sisyphus-Junior on KENDER 4090 / M5 Air)** → Guide: `[BKM-048]`
  * Reads its exact 4-anchor section on disk (< 1,500 tokens).
  * Strict L3 Invariants: Anti-exploratory. Heavy tools (`icm_*`, `websearch_*`, `codegraph_*`) denied via `[BKM-051]`.
  * Executes edits via `clara-dna_safe_patch` (or `write` for new files) and runs assigned `pytest`.
  * Halts immediately on missing types; emits `[BLOCKER REPORT: <CATEGORY>] <details>` upward.

### 3. Harness Resilience & Escalation Protocol
* If a subagent terminates on an interactive popup or silent finish (`finish=unknown`), `delegate.py` breaks out with code 2 (`AWAITING_INPUT`) and provides a resume command.
* *"When delegation stumbles, we halt the sprint to fix the harness; we never manually bypass the failure to finish the sprint."*

---

## BKM-051: Subagent MCP Tool Scoping & Context Ballast Protocol
**Feature Anchor:** `[FEAT-526]` / `[BKM-051]`  
**Domain:** OpenAgent Swarm Topology, MCP Overhead Mitigation & Subagent Prompt Budget  
**Status:** ACTIVE / MANDATORY  

#### 1. The Tool Schema Overhead Problem
When an MCP server exposes many tools (e.g. ICM with 31 tools, LSP with 15 tools), OpenCode injects the full JSON Schema for every single tool into the system prompt of every agent. For child workers, this creates **24,488 tokens of static tool ballast** before reading any code, causing:
1. Massive prefill dead-air (90+ seconds on unified memory hosts).
2. Metal VRAM exhaustion (`AI_APICallError: oMLX prefill memory guard rejected this prompt`).
3. Diluted model attention across dozens of irrelevant tools.

#### 2. The Tool Scoping Law
1. **Architect Nodes (Atlas / Sisyphus):** Granted full access to `icm_*`, `clara-dna_*`, and research tools to formulate structured plans and recall historical context.
2. **Worker Nodes (Sisyphus-Junior / Hephaestus):** MUST have heavy and unused MCP tools denied in `oh-my-openagent.json`:
   ```json
   "permission": {
     "edit": "allow",
     "icm_*": "deny",
     "websearch_*": "deny",
     "codegraph_*": "deny",
     "context7_*": "deny",
     "grep_app_*": "deny",
     "lsp_*": "deny",
     "question": "deny"
   }
   ```
3. **Target Worker Input Ceiling:** A worker subagent's initial prompt MUST stay below **1,500 tokens**.

---

## BKM-049: The Delegation Execution Rulebook (Tri-Loop Story Delegation Protocol)
**Feature Anchor:** `[FEAT-522]` / `[BKM-049]` / `[BKM-071]` / `[BKM-069]` / `[VIBE-009]`  
**Domain:** Swarm Delegation, Autonomous Subagent Execution, Story Lifecycle & Execution Invariants  
**Status:** ACTIVE / MANDATORY  

#### 1. The Tri-Loop Law
1. **Execution Tiers & Feedback Remediation Boundaries:**
   * **`[SWARM:LOCAL]` (The 3-Round Feedback Mandate):** When targeting sovereign local silicon (Windows RTX 4090 Kender + macOS M5 Air Brain), the orchestrator MUST allow up to **3 diagnosed feedback rounds on local silicon** (initial dispatch + up to 2 `ask_oracle` / diagnostic remediation rounds) before escalating to Cloud:
     - **Feedback Round 1 (Initial Specification Dispatch):** Dispatches the baseline 4-anchor story contract.
     - **Feedback Round 2 (1st `ask_oracle` / Diagnostic Remediation):** Responds to an L2 `ask_oracle` (`BKM-080` `--feedback`) consultation or ingests `[HANDOVER REFLECTION]` (`[INS-009]`) and test failure traces to dispatch targeted corrective feedback.
     - **Feedback Round 3 (2nd `ask_oracle` / Harness & Anchor Calibration):** Responds to a second `ask_oracle` consultation or performs in-depth adjustment of harness, anchors, or model knobs per **[BKM-071]**.
     - Local silicon is NEVER abandoned after a single failure. Only after all 3 local feedback rounds (initial dispatch + 2 oracle/diagnostic rounds) are exhausted does the story escalate to Cloud Swarm (`[SWARM:CLOUD]`), followed by Primary Takeover (`[AGY:TAKEOVER]`). In `delegation-runs-table`, clean `ask_oracle` pauses/resumes remain lightweight in-flight feedback rounds rather than separate failure rows; *"escalated"* means all 3 local tries did not succeed.
   * **`[SWARM:CLOUD]` (Direct Cloud Route - Single Shot):** When a story is tagged `[SWARM:CLOUD]`, local rounds are skipped entirely. The dispatch routes directly to Cloud Swarm (Groq / OpenCode Cloud / Big-Pickle / Cohere). Cloud stories receive **exactly one single-shot dispatch (1 try, 0 retries)**. If that single cloud run fails or times out, it escalates to Primary Takeover (`[AGY:TAKEOVER]`) for that story only.
   * **`[AGY:PRIMARY]` (Direct Architectural Core):** Architectural scaffolding, protocol governance, and schema bootstrap executed directly by the primary agent.
2. **Never Blindly Retry (Feedback Loop Mandate):** `delegate.py` is strictly a single-shot execution harness; blind script loops are prohibited. All subsequent dispatches are **Contracted Feedback Loops**, NOT blind re-prompts. Repeating an identical dispatch without injecting diagnosed failure traces or worker reflections is an explicit architectural violation (*"Definition of Insanity" Law*).
3. **Non-Convergence Circuit Breaker:** If a local worker generates degenerate output, enters an unrecoverable non-convergent loop, or demonstrates fundamental capacity failure for a specific task and a viable harness/prompt remedy is not apparent, the orchestrator is authorized to trip the circuit breaker immediately. The orchestrator logs the diagnostic failure reason in the sprint ledger and escalates directly to `[SWARM:CLOUD]` or `[AGY:TAKEOVER]` without burning futile iterations.
4. **Safe-Patch Mandate (Anti-Bash-Clobber):** Subagents MUST NOT use destructive bash file writes (`cat << 'EOF' >` or `echo >`) on existing codebase files. Subagents must invoke `clara-dna_safe_patch` (or atomic patchers) for existing files, reserving `write` strictly for new standalone files.

#### 2. The 5-Minute Watchdog & Inspection Gate Law
1. **Inspection Gate, Not an Automatic Kill:** The 5-minute watchdog ceiling is an **Inspection Gate**, not a blind termination trigger. Reaching 5 minutes does NOT mean immediate cancellation.
2. **Active Progress Probe:** At the 5-minute mark, the orchestrator must inspect the live session:
   - Query `GET /session/{id}` or `GET /session/{id}/message` to inspect token generation and tool calls.
   - **Progressing:** If tokens are actively flowing and constructive work is progressing, extend the timer window.
   - **Stalled:** If token generation is dead, or the agent is spinning in an unresolvable tool retry loop or orphaned subagent wait, only then terminate the attempt.
3. **Mandatory Zombie Cleanup:** When a dispatch is halted, timed out, or interrupted, the harness (`delegate.py`) and orchestrator MUST issue explicit `POST /session/{id}/abort` frames to all active child sessions first and then the parent session on the OpenCode REST port (`4096`/`4097`). Child-session watchdog checks MUST verify real message/token progress inside the child session rather than blindly resetting the dead-air timer whenever a child session record exists. Never allow orphaned subagent loops to churn GPU silicon after client disconnects.

#### 3. The Story Owner Tag & Anti-Bypass Guard
1. **Mandatory Owner Tag in Sprint Stories:** Every story defined in `SPRINT_PLAN_*.md` MUST specify an explicit `Assigned Owner:` tag:
   - `[SWARM:LOCAL]`: Story is assigned to local silicon execution via `delegate.py` with up to 3 local feedback rounds (initial dispatch + up to 2 `ask_oracle` / diagnostic remediation rounds).
   - `[SWARM:CLOUD]`: Story is assigned to cloud swarm burst via `delegate.py` directly, skipping local rounds.
   - `[SWARM:ORACLE]`: Story is an architectural evaluation, pre-pass plan certification, or post-sprint regression audit executed via high-reasoning oracle nodes without mutating runtime codebase files.
   - `[AGY:PRIMARY]`: Story is architectural scaffolding, protocol governance, and schema bootstrap reserved for the primary orchestrator.
2. **Local-First Default & The 3-Round Feedback Invariant:** Stories default to local silicon (`[SWARM:LOCAL]`) for targeted code surgery and unit testing. Under `[SWARM:LOCAL]`, AGY is strictly forbidden from directly modifying the target codebase files and must focus entirely on enabling delegation as L1 orchestrator across all 3 local feedback rounds (Round 1 baseline dispatch, Round 2 first `ask_oracle` / diagnostic remediation, Round 3 second `ask_oracle` / harness & anchor calibration).
3. **The Escalation Ladder & Last-Resort Takeover:** Only after local silicon exhausts all 3 diagnostic rounds does a story promote to Cloud Swarm (`[SWARM:CLOUD]`). Direct code takeover (`[AGY:TAKEOVER]`) is strictly the final last resort, permissible only after both local and cloud swarms have executed, failed, and logged an explicit diagnostic post-mortem in the sprint report.
4. **Anti "Across-the-Board" Review Trigger:** If 100% of the stories in a sprint phase share the identical assignment tag (e.g. all `[AGY:PRIMARY]`, all `[SWARM:LOCAL]`, or all `[SWARM:CLOUD]`), the orchestrator MUST pause during pre-flight planning to review the distribution. Confirm whether tasks were genuinely evaluated by scope or batched out of convenience. Specifically, 100% `[AGY:PRIMARY]` assignment trips **Pre-Flight Checklist Gate Item 4.1 (`BKM-082 §GATE`)** and halts sprint planning until leaf code surgeries are decomposed into `[SWARM:LOCAL]`.
5. **Task Scope & Complexity Tiering Matrix (Assignment Guidance):**
   To avoid misrouting complex tasks to ultra-compact local weights or burning cloud tokens on trivial edits, story assignment during sprint planning MUST follow this scope tiering matrix:
   - **`[SWARM:LOCAL]` (Sovereign Bicameral Silicon - Kender 4090 + M5 Air):**
     * **Scope Boundary:** Single-file or tightly bounded intra-file edits (<2,000 tokens changed), localized unit testing, or well-scoped AST leaf refactoring.
     * **Requirements:** Deterministic 4-anchor contracts (`[ANCHOR: TARGET]`, `[ANCHOR: INTENT]`, `[ANCHOR: TEST]`, `[ANCHOR: BOUNDARY]`), pre-existing test harnesses, single-repository scope.
     * **Prohibitions:** Multi-repo or cross-submodule synchronizations, greenfield test harness authoring, wide exploratory search across multiple directories.
   - **`[SWARM:CLOUD]` (High-Capacity Cloud Swarm - OpenRouter Free / Sisyphus):**
     * **Scope Boundary:** Multi-file refactorings (>3 files), cross-submodule or cross-repository implementations (e.g. schema/ledger in `Portfolio_Dev` + runtime consumers in `HomeLabAI`), greenfield test suites, and tasks requiring >10,000 tokens of architectural context.
     * **Requirements:** Clear interface contracts and explicit target file lists.
   - **`[SWARM:ORACLE]` (Deep Analytical Reasoning - Cohere / High-Reasoning Nodes):**
     * **Scope Boundary:** Pre-sprint architectural evaluations, regression risk audits, and policy reconciliation without codebase mutations.
   - **`[AGY:PRIMARY]` (Primary Conductor / Human-in-the-Loop Pair):**
     * **Scope Boundary:** Systemd daemon lifecycle (`systemctl restart`), port management, physical silicon connectivity and live shakedown (`BKM-024`), sprint roll-up, authority certification, and emergency takeovers (`[AGY:TAKEOVER]`).
6. **Anti-Bleeding Story Isolation Invariant (No Blanket Takeovers):**
   Escalation is strictly story-scoped. A failure or timeout on Story $N$ (whether local or cloud) that triggers `[AGY:TAKEOVER]` applies exclusively to Story $N$. It is strictly prohibited for an agent to infer widespread swarm failure or grant itself blanket takeover authority for subsequent stories. Story $N+1$ MUST reset to its assigned tier (`[SWARM:LOCAL]` or `[SWARM:CLOUD]`) and receive its full independent allocation of attempts.

#### 4. Sovereign Local Silicon Topology Invariant (KENDER -> Air)
1. **The Sovereign Conductor & Leaf Worker Pattern:**
   `[SWARM:LOCAL]` execution MUST strictly adhere to the canonical bicameral silicon topology:
   - **Conductor (Root Dispatch / Architectural Roles):** Node KENDER (Windows RTX 4090 Ollama: `hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q3_K_XL` / `Atlas` / `Architect`). Receives the sprint story, conducts architecture planning, and dispatches bounded leaf tasks.
   - **Leaf Worker (Surgical Patching / Execution):** Node Brain (macOS M5 Air oMLX via Headroom `:8002` with `"options": {"compress": false}`: dynamic `my-m5-mlx/default` → `Tess-4.5-26B-A3B-oQ3e`, `affine8` KV, `dflash2` drafter / `Sisyphus-Junior` or `Daedalus`). Receives spoon-fed 4-anchor tasks, applies atomic `clara_dna_safe_patch` edits, and is strictly forbidden from delegating further (`task: deny`).
2. **Topology Deviation Invariant:** Any inversion or deviation from this pattern constitutes an immediate operational failure. `delegate.py` and diagnostic monitors MUST enforce this check and fail immediately upon deviation.
3. **Local Quantized Worker Attention, Lossless Blueprint & Prompt Noise Guardrail:**
   - Node Brain (M5 Air) runs `Tess-4.5-26B-A3B-oQ3e` (`affine8` KV, `dflash2`, `reasoningEffort: "minimal"` for L3 workers; superseded 2-bit `Ternary-Bonsai-2-27B` in Sprint 116.0 Phase 2). Quantized local MoE/ternary weights remain sensitive to prompt noise and lossy proxy compression.
   - **Mandatory Lossless Blueprint Guardrail (`Dev_Lab` `f1842f8` / `M5-Local-oMLX` `bc43d8a`):** OpenCode `my-m5-mlx` model entries MUST set `"options": {"compress": false}` (reinforced server-side by `_should_skip_headroom_compress()` in `M5-Local-oMLX/control_api.py`, live on M5 Air) so `:8002` `headroom.compress()` (`router:text:0.59`) never strips `<div`, `const`, `=>`, or emits `<<ccr:...>>` stubs inside staged `clara_dna_jit_research` blueprints.
   - **Prohibition of Contradictory Upstream Hooks:** Hook extensions that inject competing reminders or intrusive task nagging (e.g. `agent-usage-reminder`) MUST remain explicitly disabled (`"disabled_hooks": ["agent-usage-reminder"]` in `oh-my-openagent.json`) during local worker execution.
   - **Strict Single-Role Focus:** Leaf workers must receive single, unambiguous objectives with verbatim multi-line anchored `old_pattern`/`new_pattern` blocks (`BKM-071`). Feeding uncurated diff debris, ambient hook memory bloat, or multi-role tasks to local workers triggers repetitive loops and constitutes an operational violation.

#### 5. Handover Reflection Ingestion, Live Mandate Audit & Action ([FEAT-654] / [BKM-024])
1. **Standardized Reflection & Live Gate Tag Capture:** Every delegation dispatch automatically extracts the subagent's `[HANDOVER REFLECTION]` and parses for machine-readable Live Gate tags:
   - `[LIVE_GATE_PENDING: daemon=<port/name> endpoint=<path> probe=<test_command>]`
   - `[LIVE_GATE: PASSED]`
2. **Persistent Storage & Ledger Status:** Reflections, `live_gate_status`, and `live_gate_details` are recorded in `HomeLabAI/data/delegation_ledger.jsonl` and persisted to `icm store -t delegation_feedback`.
3. **Orchestrator Action on `LIVE_GATE_PENDING` (The Live Gate):**
   - When `LIVE_GATE_PENDING` is reported, sandbox unit-test passes are strictly **Provisional**.
   - The primary orchestrator (AGY) is **STRICTLY FORBIDDEN from executing `git commit` or certifying task completion** on sandbox mocks alone.
   - AGY MUST execute the mandatory live validation actions:
     1. Hot-reload the live daemon (`POST http://127.0.0.1:8765/reload_residents` or `systemctl --user restart ...`).
     2. Run the designated live probe / integration test against active daemons and reachable silicon endpoints (`BKM-024`).
     3. Verify real runtime logs and confirm zero degradation before committing code.
4. **Orchestrator Action on `LIVE_GATE: PASSED`:** If `[LIVE_GATE: PASSED]` is reported (pure algorithmic logic with 100% genuine execution and zero daemon dependencies), AGY audits git diffs, verifies tests, and certifies the story.
5. **Action on Missing Tag:** If a subagent modifies codebase logic but omits the Live Gate tag, AGY must treat the story as `LIVE_GATE_PENDING` and perform live daemon verification before committing.
6. **Inter-Attempt Diagnostic Index:** For all failure diagnosis, prompt tuning, circular trap prevention, and playbook references, proceed immediately to **[BKM-071]**.

#### 7. The Git Backchannel & Inter-Story Cleanliness Law
1. **The Causal Why (Git as an Active Inter-Tier Channel):**
   * The Git working tree is NOT merely passive local storage; it is an active **forensic backchannel between Layer 2 (Tactical Conductor) and Layer 3 (Leaf Worker)**. Conductor personas (Atlas on Node KENDER) continuously execute `git status` and `git diff --stat` to verify story isolation and detect rogue file modifications.
   * **The Failure Mode:** When the primary orchestrator (AGY / L1) withholds `git commit` across stories (e.g. attempting to batch commits at phase boundaries), preceding story changes linger in the working tree as dirty uncommitted files. During the subsequent story, L2's automated scope enforcement inspects `git diff`, cannot distinguish between *prior authorized work* and *L3 scope bleed*, assumes L3 went rogue, and executes `git checkout -- <file>`. This inadvertently destroys preceding stories.
2. **The Mandate (Immediate Per-Story Checkpoint):**
   * The primary orchestrator (AGY / L1) MUST execute an atomic `git commit` immediately upon certifying each story, before dispatching the next story.
3. **Prohibition of Multi-Story Dirty Trees:**
   * Leaving uncommitted modifications in the workspace across story dispatches is strictly forbidden. Every dispatch MUST start from a clean, unambiguous Git HEAD so L2's scope-enforcement lens reflects 100% active-story changes.

#### 8. Canonical Story Argument Law (Dotted Identifier Mandate)
1. **The Invariant Formatting Law:**
   * All dispatch launchers (`delegate.py --story <id>`), JIT checkpoints (`clara-dna_jit_checkpoint`), and sprint telemetry analyzers MUST format the story argument in **canonical dotted notation**: `<sprint>.<story_index>` (e.g. `102.1`, `102.9`, `102.10`, `101.15`).
2. **Prohibition of Un-dotted and Free-form Prefixes:**
   * Passing un-dotted integers (`--story 1029`) or free-form strings (`--story "STORY 1029"`) is strictly prohibited. Un-dotted notation breaks regex deduplication in `sprint_telemetry.py`, prevents correlation between conductor `delegate.py` records and worker `jit_checkpoint` records, and pollutes public web feeds with undecorated stubs.

#### 9. Primary Conductor Telemetry Mandate (`--log-agy`)
1. **The Invariant Law:**
   * Whenever AGY executes directly as Primary Conductor (`[AGY:PRIMARY]`), executes an emergency takeover, or certifies an architectural story that bypassed OpenCode headless delegation, AGY MUST record its actual conductor tokens and duration to `delegation_ledger.jsonl` using:
     `HomeLabAI/.venv/bin/python3 HomeLabAI/src/tests/delegate.py --log-agy --sprint <S> --story <S.N> --title "<Title>" --tokens <T> --duration <D>`
2. **Preventing Telemetry Blindness:**
   * Omitting AGY logging leaves the Primary Conductor tracked at 0 tokens in public and web telemetry (`delegation_runs.json`). Conductor expenditures represent true lab development volume and must be committed alongside swarm dispatches.

---

## BKM-071: Delegation Playbook Index
**Feature Anchor:** `[FEAT-522]` / `[BKM-049]` / `[BKM-071]`  
**Domain:** Swarm Delegation, Playbook Routing & Index Grounding  
**Status:** ACTIVE / MANDATORY  
**Modus Operandi:** Index Only — strictly a lean single-line routing pointer into [`OPENAGENT_HANDOVER_PLAYBOOK.md`](file:///home/jallred/Dev_Lab/Portfolio_Dev/docs/playbooks/OPENAGENT_HANDOVER_PLAYBOOK.md) to preserve ambient hook context efficiency.

- **§0 Quick-Diagnostic Routing:** Symptom lookup, inter-retry comparative audit, and discrepancy verification.
- **§1 Swarm Topology & Models:** KENDER 4090 (`Atlas` / Qwen 27B), M5 Air (`Junior` / Bonsai 27B), Cloud Tier (`Big-Pickle` / `OpenRouter Free`).
- **§2 Lifecycle & Visibility:** REST 4097 dispatch, Web UI 4096 proxy, `safe_patch` mandate, single-tenant zombie nuke.
- **§3 Token Optimization:** Narrow `--dir`, zero Gemini in OpenAgent, Port 8002 Headroom proxy, subagent tool denial (`icm_*`, `grep`).
- **§4 Swarm Map & Taxonomy:** Symlink law (`~/.config/opencode`), 7 category routes, Layer 3 terminal execution (`task: deny`).
- **§5 Safety Gates & Loops:** Pre-delegation audit, git ownership gate (workers never commit), loop circuit breakers.
- **§6 Cascade Architecture:** 3-Tier hierarchy (AGY L1 $\to$ Atlas L2 $\to$ Junior L3) and permission matrix.
- **§7 Calibration Ledger:** Sprint root-cause calibration history and verified operational fixes.
- **§8 Git Ground Truth Anchor:** Dual repos (`Dev_Lab` + `~/.config/opencode`), VSCode multi-root visibility, anti-amnesia `git log`/`git diff` mandate.

---

## BKM-052: Sovereign Driver Protocol (Stateless Serialized Delegation for Fallback LLMs)
**Feature Anchor:** `[FEAT-530]` / `[BKM-052]`  
**Domain:** External Orchestration Fallback, Token Quota Exhaustion & Headless Dispatch  
**Status:** ACTIVE / MANDATORY  

#### 1. The Principle
When the primary orchestrator (AGY / Gemini CLI) exhausts its token quota or encounters severe rate-limiting, an alternative driver LLM (such as GPT-4o / Claude / DeepSeek via external CLI or Web UI) must be able to drive the sprint pipeline without attempting to manually write code, debug ASTs, or re-architect the system. The driver acts **strictly as a headless execution sequencer** for `delegate.py`.

#### 2. The Invariant Rules
1. **No Direct Code Generation:** The fallback driver is FORBIDDEN from generating code diffs or writing implementation files directly.
2. **No Human Docs:** Treat sprint documents on disk as executable instruction sets.
3. **Serialized Dispatch Only:** Dispatches MUST be strictly serialized. The driver invokes exactly ONE story at a time and blocks until `delegate.py` exits.
4. **Zero Self-Correction Loops:** If `delegate.py` returns a non-zero exit code (failure, blocker, or timeout), the driver does NOT attempt to rewrite the code. It executes the Tri-Loop remediation ladder (`--local-only` $\rightarrow$ `--cloud-only` $\rightarrow$ surface blocker to user).

#### 3. The 3-Step Driver Execution Loop

```
┌────────────────────────────────────────────────────────────┐
│ Step 1: Ingest Sprint Document Pointer                     │
│ Read SPRINT_PLAN_SPR_XX_0.md for story list & targets.     │
└─────────────────────────────┬──────────────────────────────┘
                              │
                              ▼
┌────────────────────────────────────────────────────────────┐
│ Step 2: Execute Headless Delegation via Bash               │
│ Invoke delegate.py for Story N:                            │
│   HomeLabAI/.venv/bin/python3 HomeLabAI/src/tests/delegate.py \
│     --sprint <S> --story <N> --title "<Title>"             │
│     --reference <sprint_plan_path>                         │
│     --target <target_file> --mode execute                  │
│     --details "Execute Story N in <sprint_plan_path>..."   │
│     --local-only                                           │
└─────────────────────────────┬──────────────────────────────┘
                              │
                ┌─────────────┴─────────────┐
                ▼                           ▼
      [Exit Code 0 (PASS)]        [Exit Code != 0 (FAIL)]
                │                           │
                ▼                           ▼
┌───────────────────────────┐   ┌───────────────────────────┐
│ Step 3A: Git Commit Story │   │ Step 3B: Cloud Fallback   │
│ • git add <target_files>  │   │ Retry once with           │
│ • git commit -m "..."     │   │ `--cloud-only`. If fail,  │
│ • Proceed to Story N+1    │   │ report blocker & HALT.    │
└───────────────────────────┘   └───────────────────────────┘
```

#### 4. The Minimal Driver Prompt Template (For External GPT / Web Prompts)
When pasting instructions into an external LLM (e.g. ChatGPT / Claude) to drive the lab:

```text
You are the Federated Lab Delegation Driver (BKM-052).
Your ONLY task is to sequentially delegate stories in `Portfolio_Dev/SPRINT_PLAN_SPR_XX_0.md` using `delegate.py`.
DO NOT write code or generate file diffs yourself.

For each story:
1. Run:
   HomeLabAI/.venv/bin/python3 HomeLabAI/src/tests/delegate.py --sprint <S> --story <N> --title "<Title>" --reference Portfolio_Dev/SPRINT_PLAN_SPR_XX_0.md --target <target_path> --mode execute --details "Execute Story <N> in Portfolio_Dev/SPRINT_PLAN_SPR_XX_0.md (Section: Story <N>). Follow the 4-anchor specification in that section to modify target file using clara-dna_safe_patch. Verify with pytest." --local-only
2. If exit code is 0: Run `git add <target_files> && git commit -m "feat: complete Story <N>"` and advance to the next story.
3. If exit code is non-zero: Re-run with `--cloud-only`. If that fails, HALT and report the blocker.
```

---

## BKM-053: Multi-Remote Secondary Git Mirror & Cloud Redundancy Protocol
**Feature Anchor:** `[BKM-053]`  
**Domain:** Disaster Recovery, Cloud Redundancy & Sovereign Git Transport  
**Status:** DESIGN / BACKLOG  

### 1. Operational Mandate
To protect the 18-year engineering archive, systemd operational ledgers, and agentic codebases against single-platform outages, credential suspensions, or cloud service revocations, all federated lab repositories (`Dev_Lab`, `Portfolio_Dev`, `HomeLabAI`) MUST maintain dual-push secondary Git transport remotes alongside primary origins (GitLab/GitHub).

### 2. Implementation Mechanism
Configure dual-push Git remote targets via Git configuration:
```bash
git remote set-url --add --push origin <primary-origin-url>
git remote set-url --add --push origin <secondary-mirror-url>
```
When manual syncs or authorized replication scripts execute `git push origin <branch>`, Git automatically distributes commits synchronously to both hosting endpoints without introducing manual workflow steps.

---

## BKM-054: Zero In-Process PyTorch on Orchestrator Host (Precomputed & Offloaded Embeddings Law)
**Feature Anchor:** `[FEAT-567]` / `[BKM-054]`  
**Domain:** Memory Guard, System Stability & Zero-Torch Orchestration Architecture  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
The orchestrator host (`z87-Linux`) has a strict 16GB physical RAM ceiling shared with running browser sessions, Xorg, VS Code / Antigravity CLI, system daemons, and background monitors. Loading PyTorch (`import torch`), CUDA libraries, or `SentenceTransformer` directly inside the orchestrator's Python process consumes 2.5GB to 4.5GB of unpageable RSS, rapidly triggering Linux OOM killer reboots or silent Xorg desktop session resets during active sprints.

### 2. The Invariant Rules
1. **Zero In-Process PyTorch:** All orchestrator Python scripts (including fast test suites, CLI tools, and background sync workers) are STRICTLY FORBIDDEN from importing `torch`, `torchvision`, or `sentence_transformers` in-process on `z87-Linux`.
2. **Dual Path for Embeddings:**
   - **Path A (Remote Offload):** Query silicon endpoints (e.g. M5 Air via REST on port 8000 or local vLLM on port 8088) to generate dense embeddings.
   - **Path B (Precomputed Embeddings):** Use pre-generated vector caches (`.npy` or `.json` fixtures) stored in the repo or ChromaDB collections for similarity lookups and dedup testing.
3. **AST Lint Guard:** Automated linters and pre-commit hooks (`FEAT-567`) must actively audit orchestrator code to reject any PR or commit introducing direct `torch` imports.

---

## BKM-055: The Decoupled Artifact Law (Cache-First ASTs & Independent Compilation)
**Feature Anchor:** `[FEAT-581]` / `[FEAT-582]` / `[FEAT-588]` / `[BKM-055]`  
**Domain:** Document Architecture, AST Provenance & Deterministic Synthesis  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Runtime execution (such as vector databases, embeddings, and model daemons) is volatile, latency-prone, and ephemeral. Artifacts of record (technical papers, engineering resumes, architectural specs) must remain decoupled, immutable, and self-contained. An interactive document editor or compiler must never stall on network requests or depend on live database daemons to hydrate its view or generate static outputs.

### 2. The Invariant Rules
1. **Tri-Phase Document Lifecycle (Discover $\rightarrow$ Curate $\rightarrow$ Generate):**
   - **Phase 1: Discover (On-Demand Vector Query):** ChromaDB lookups across DNA collections (`PHL`, `WIS`, `FEAT`, `DISC`, `paper_dna_<slug>`) occur strictly upon explicit user trigger (e.g. document import or objective paste). Discovered matches are deposited directly into the document AST's `_candidate_pool[]`.
   - **Phase 2: Curate (Interactive Waterline):** The author or combinatorial optimizer promotes candidates "Above Water" into the tier's `bone_collection[]` (Root/Section) or `citations[]` (Paragraph/Bullet). Changes are saved directly into the paper's JSON AST.
   - **Phase 3: Generate (Deterministic AST Compilation):** Document compilers (`build_writer.py`, LaTeX engines) assemble outputs strictly from the cached AST `bone_collection[]` and verbatim text nodes with zero runtime database connectivity.
2. **Multi-Tier Hierarchical AST Caching:**
   - Every level of the document AST (Paper Root, Section, Paragraph/Bullet) must maintain its own dedicated `bone_collection[]` (or `citations[]`) and `_candidate_pool[]` arrays.
   - Opening, navigating, or collapsing sections in `writer.html` must operate client-side with 0ms latency without making REST calls to ChromaDB.
3. **Anti-Embellishment Functional Decoupling:**
   - Machine intelligence applied to technical resumes or publications is strictly constrained to **combinatorial judgment** (relevance scoring, auto-pruning recommendations, and evidence chip attachment).
   - Generative hallucination or prose embellishment is strictly forbidden; all synthesized outputs must assemble verbatim human bullet points and tangible repository citations.

---

## BKM-057: Config-to-Daemon Freshness Synchronization Protocol
**Feature Anchor:** `[FEAT-553]` / `[BKM-057]`  
**Domain:** Infrastructure, Service Daemons & Delegation Pre-Flight  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Editing configuration files on disk (`opencode.json`, `infrastructure.json`, `oh-my-openagent.json`) does not alter the in-memory state of running background services. Running workloads against a stale background daemon silently reproduces old bugs, ignores updated context boundaries, and wastes tokens on dead execution paths.

### 2. The Invariant Rules
1. **Timestamp Comparison Before Dispatch:** Before executing swarm delegations, the launcher (`delegate.py`) must inspect the running process start time via systemd (`/proc/<pid>` start time) and compare it against the latest `os.path.getmtime` of all active configuration files.
2. **Automated Zero-Downtime Hot Restart:** If any configuration file is newer than the service start time, `delegate.py` must automatically trigger a clean service restart (`systemctl --user restart opencode-core.service`), verify port health, and log `[STALE_SERVICE_SYNC]` before dispatching.
3. **No Blind Retries on Unrefreshed Daemons:** Never re-attempt failed delegations after config edits without confirming daemon recreation.

---

## BKM-058: Communication & User-First Acknowledgment Protocol
**Feature Anchor:** `[BKM-058]` / `[AGENTS.md Law 6]`  
**Domain:** Agent Human-Interaction, Operational Transparency  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Autonomous agent speed must never come at the expense of operator transparency. When an operator asks a question, raises a concern, or points out a system discrepancy, executing silent automated fixes behind the scenes creates confusion and prevents the operator from validating their insight.

### 2. The Invariant Rules
1. **Acknowledge in Text First:** Always answer, validate, and explain the user's specific observation in the visible text response *before* executing code fixes or triggering background state transitions.
2. **Explicit Attribution:** Clearly state the root cause and confirm the validity of the user's insight so the human operator knows their feedback made a concrete difference.
3. **No Silent Mutations:** Background modifications must be explicitly summarized with actionable rationale.

---

## BKM-060: Federated DNA Taxonomy & Horizontal Re-Bucketing Mandate
**Feature Anchor:** `[FEAT-582]` / `[FEAT-585]` / `[BKM-060]`  
**Domain:** Memory Architecture, DNA Curation, JITC Vector Grounding  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Federated Lab memory is categorized into distinct, peer-level **DNA Buckets** that answer specific cognitive queries. Domains are equal horizontal peers, not a hierarchical ladder. Memory items that drift or are discovered in the wrong container must be horizontally migrated (re-bucketed) to preserve semantic retrieval precision across CLaRaDB port 8001.

### 2. The Universal Taxonomy Matrix (How vs. Why vs. What vs. When)
| Bucket | Prefix | Cognitive Purpose | Primary Question | Chroma Collection | Source of Record |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Inspirations** | `INS-xxx` *(alias: `PHL-xxx`)* | Conceptual Worldviews, Invariant Epistemology & Spark Insights | **WHY (First Principle)** | `inspiration_dna` / `philosophy_dna` | `Portfolio_Dev/dna/inspiration_data.json` |
| **Wisdom** | `WIS-xxx` | Practical Lessons, War Stories & Failure Scars | **WHY (Empirical)** | `wisdom_dna` | `Portfolio_Dev/dna/wisdom_data.json` |
| **Protocols** | `BKM-xxx` | Prescriptive Rules & Operational Directives | **HOW (Mandate)** | `behavioral_dna` | `HomeLabAI/docs/Protocols.md` |
| **Infrastructure** | `LAB-xxx` | Physical Hardware Laws, Silicon Topology & Milestones | **HOW (Physical)** | `behavioral_dna` *(type: `INFRA`)* | `HomeLabAI/docs/LAB_INFRASTRUCTURE.md` |
| **Features** | `FEAT-xxx`, `LAB-xxx` | Registered Capabilities, Architectural Specs & Engine Levers | **WHAT (Mechanics)** | `feature_dna` | `Portfolio_Dev/FeatureTracker.md` |
| **Vibes** | `VIBE-xxx` | Behavioral Persona & Conversational Tonality | **WHO (Tone)** | `vibe_dna` | `Portfolio_Dev/dna/vibe_data.json` |
| **Diagnostics** | `SCRIPT-xxx` | Diagnostic Scripts, Benchmarks & Validation Tools | **HOW (Diagnostic)** | `diagnostic_dna` | `HomeLabAI/docs/DIAGNOSTIC_SCRIPT_MAP.md` |
| **Loop Ledger** | `LOOP-xxx` | Self-Correction & Feedback Loop Registries | **HOW (Feedback)** | `loop_dna` | `Portfolio_Dev/field_notes/data/foyer_feedback_ledger.jsonl` |
| **Discoveries** | `DISC-xxx` | Distillation Insights & Subconscious Epiphanies | **WHAT (Insight)** | `discovery` | `Portfolio_Dev/field_notes/data/` |
| **Sprint DNA** | `SPR-xxx` | Active Sprint Plans, Story Cards & ASTs | **WHEN (Active)** | `sprint_dna` | `Portfolio_Dev/docs/sprints/active/` & `archive/` |
| **Reverse DNA** | `RDNA-xxx` | Pre-Processed Question Space & HyDE Bypass | **WHEN / ASK** | `rdna` | `Portfolio_Dev/dna/rdna_questions.json` |
| **Artifacts** | `ART-xxx` | External Google Drive / Doc Links & Assets | **WHERE (Asset)** | `artifact_vault` | `Portfolio_Dev/dna/artifact_vault.json` |

### 2.1 The Canonical Physical Source-of-Record & Ingestion Map
All automated memory ingestion across ChromaDB port 8001 is synchronized via three primary orchestrators: `sync_chroma_dna.py`, `sync_sprint_dna.py`, and `sync_paper_dna.py`. Agents must use this physical map to locate sources of record across repositories:

| ChromaDB Collection | Repository | Source File Path (Relative to Repo Root) | Synchronizer Script |
| :--- | :--- | :--- | :--- |
| `feature_dna` | `Portfolio_Dev` | `FeatureTracker.md` | `sync_chroma_dna.py` |
| `behavioral_dna` (`BKM`) | `HomeLabAI` | `docs/Protocols.md` | `sync_chroma_dna.py` |
| `behavioral_dna` (`INFRA`) | `HomeLabAI` | `docs/LAB_INFRASTRUCTURE.md` | `sync_chroma_dna.py` |
| `wisdom_dna` | `Portfolio_Dev` | `dna/wisdom_data.json` | `sync_chroma_dna.py` |
| `inspiration_dna` | `Portfolio_Dev` | `dna/inspiration_data.json` | `sync_chroma_dna.py` |
| `vibe_dna` | `Portfolio_Dev` | `dna/vibe_data.json` | `sync_chroma_dna.py` |
| `rdna` | `Portfolio_Dev` | `dna/rdna_questions.json` | `sync_chroma_dna.py` |
| `loop_dna` | `Portfolio_Dev` | `field_notes/data/foyer_feedback_ledger.jsonl` | `sync_chroma_dna.py` |
| `diagnostic_dna` | `HomeLabAI` | `docs/DIAGNOSTIC_SCRIPT_MAP.md` | `sync_chroma_dna.py` |
| `sprint_dna` | `Portfolio_Dev` | `docs/sprints/active/` & `archive/` | `sync_sprint_dna.py` |
| `paper_dna_*` | `Portfolio_Dev` | `curated_papers/` | `sync_paper_dna.py` |

### 3. The Invariant Rules
1. **Separation of Bucket vs. Topic:** Never confuse the **DNA Bucket** (e.g. `BKM`) with the **Subject Topic Tag** (e.g. `#systems_architecture`, `#security`).
2. **Polymorphic Aliasing (`INS` $\leftrightarrow$ `PHL`):** The prefix `INS` (Inspirations & Insights) is the canonical domain identifier for epistemological axioms. To prevent historical document drift and ensure zero broken links across code comments and papers, all ingestion parsers, MCP servers, and UI components must support polymorphic aliasing where `PHL-xxx` seamlessly resolves to `INS-xxx` and vice versa.
3. **Horizontal Re-Bucketing:** If an item is discovered in the wrong container (e.g. a raw discovery that is actually an operational mandate), it must be horizontally migrated to its rightful bucket with bidirectional `explicit_links` preserved.
4. **JITC Retrieval Law:** Agents must query specific taxonomy buckets on-demand via `get_protocol(bkm_id="BKM-xxx")` or `query_dna(collection="...")` rather than loading global taxonomy tables into primary agent prompt context.
5. **Single-Library & 24/7 ChromaDB Daemon Mesh:** All ambient vector retrieval for Layer 1 strategic planning (whether running via AGY CLI or Cloud OpenCode orchestrators like Prometheus/Sisyphus) MUST consume the single canonical library (`HomeLabAI/src/curator/ambient_recall.py`) querying the 24/7 resident ChromaDB service on port 8001 (`chroma-server.service`). Never fork duplicate hook scripts across `.agents/scripts/` or `config/hooks/`, and never attach pre-turn ambient hooks to Layer 2/3 local execution workers.
6. **Physical Source Boundary Law:** Never assume all DNA lives in `Portfolio_Dev/dna/`. Physical silicon laws, daemon architecture, and operational mandates reside in `HomeLabAI/docs/` (`LAB_INFRASTRUCTURE.md`, `Protocols.md`), while conceptual specs, historical wisdom, and sprint plans reside in `Portfolio_Dev/`. Agents must consult the Canonical Physical Source Map in §2.1 before initiating cross-repository file edits or synchronization runs.

---

## BKM-061: Multi-Tier Swarm Audit & Adversarial Oracle Protocol
**Feature Anchor:** `[FEAT-477]` / `[FEAT-582]` / `[BKM-061]`  
**Domain:** Codebase Health, Verification Rigor, Pre/Mid/Post-Sprint Oracle Audits  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
A single primary agent or developer working across a large codebase suffers from context dilution, fatigue, and author bias—frequently missing subtle edge-case traps, stale lockouts, hidden zero-work escapes ("Green Lies"), and unhandled error returns. The **Adversarial Oracle** is an independent, highly critical reasoning subagent tasked specifically with finding flaws, side effects, and violations of invariants before changes are certified.

### 2. When to Deploy Oracles (The 3 Oracle Horizons)
1. **Pre-Sprint Architecture Oracle:** Invoked during Design Studio ([BKM-005]) to audit proposed sprint plans, schema designs, REST endpoints, and mathematical bounds before code is written.
2. **Mid-Flight Sanity Oracle:** Invoked after complex refactors or multi-adapter changes to verify memory safety, thread safety, and interface compatibility.
3. **Post-Sprint Adversarial Sweep ([BKM-049]):** Mandatory closeout audit executed across the full Git diff. The sweep deploys specialized oracles to rigorously probe:
   * **Oracle 1 (Architecture & Invariants):** Audits threshold math, schema consistency, vector boundaries, and zero-work invariants ([BKM-062]).
   * **Oracle 2 (Side Effects & Blast Radius):** Audits port/socket contention, background daemon lifecycles, and backwards compatibility shims.

### 3. Oracle Prompting & Anti-Sycophancy Best Practices
* **Explicit Adversarial Mandate:** Never ask an oracle "Does this look good?" or "Is this ready?" Instead, explicitly instruct the oracle: *"Your goal is to uncover hidden flaws, failure modes, race conditions, and invariant violations. Assume there are bugs."*
* **Specialized Decoupled Roles:** Spawn discrete oracles with narrow, non-overlapping concerns (e.g. Invariants vs. Blast Radius vs. Failure Modes).
* **Model Tiering:** Always select deep reasoning / `pro` model tiers for Oracles so they can explore wide dependency trees and long context reasoning.
* **The Glaring Issues Output Contract:** Require Oracles to categorize findings into **Glaring Issues** (must fix before sprint signoff) vs. **Latent / Backlog Items**.

### 4. The 4-Tier Swarm Audit Anatomy
1. **Tier 1 — Parallel Specialized Swarm (4-Way Subagent Dispatches):**
   * *Pipeline & Daemon Auditor:* Audits background jobs, systemd units, execution order, and stale lockout flags (`nightly_forge.py`, `nightly_lora_training.py`).
   * *Backend & Router Auditor:* Audits REST endpoints, database atomicity, ID allocation counters, and disk vs. DB serialization (`router.py`, `draft_decomposer.py`).
   * *Frontend & UX Flow Auditor:* Audits UI event reactivity, DOM pills, client-side data binding, and build script linkages (`dna_forge_build.py`, `writer.html`).
   * *Schema & Invariant Auditor:* Audits JSON data completeness across legacy and newly added entries, git pre-commit hooks, and vector DB sync idempotency (`*.json`, `.git/hooks/pre-commit`).
2. **Tier 2 — Synthesized Deficiency Matrix:**
   * Aggregate all subagent findings into a ranked deficiency matrix (`CRITICAL_BREAKAGES`, `ID_COLLISIONS`, `STALE_LOCKOUTS`, `ORPHAN_CODE`, `UX_STALE_STATES`).
3. **Tier 3 — Dual Adversarial Oracle Review:**
   * *Architecture & Invariants Oracle:* Evaluates mathematical bounds, vector thresholds (e.g. HyDE bypass cosine distance), schema invariants, and graph link integrity.
   * *Side Effects & Blast Radius Oracle:* Evaluates operational collisions (e.g. VRAM concurrency, process isolation), backwards compatibility shims, and deprecation blast radii.
4. **Tier 4 — Live Invariant Certification (BKM-024):**
   * Execute deterministic roundtrip unit tests (`test_dna_roundtrip_consistency.py`).
   * Verify all active daemons match local Git HEAD.

---

## BKM-062: Fail-Fast & Explicit Failure Propagation Mandate
**Feature Anchor:** `[FEAT-607]` / `[FEAT-608]` / `[LAB-110]` / `[BKM-062]`  
**Colloquial Alias:** "Green-Lie Prevention"  
**Domain:** Operational Rigor, Lab Accountability, Telemetry Invariants, Fail-Fast Design Pattern  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle (Positive Framing)
Every telemetry-emitting function MUST produce verifiable, non-zero, live-sourced output — or return an explicit `FAIL` with a descriptive error. Errors and failures must propagate up through call chains explicitly; they must never be swallowed, absorbed into a silent `except` block, or replaced with a hardcoded success stub.

**The Fail-Fast Design Pattern Applied:** Surface errors at the earliest possible point. Never recover silently to a plausible-looking success state. A system that lies green while broken is worse than one that fails loudly.

**Colloquial name — "The Green Lie":** A lab status or test step that reports exit code `0` or `ONLINE` while doing zero work (0 items processed, 0 tokens generated, 0 mutations certified, or silent exceptions caught and swallowed). Green status is strictly reserved for non-zero verifiable progress.

### 1b. JITC Hook Trigger Phrases (for ambient retrieval)
This BKM should be retrieved during coding moments involving:
- Writing a `try/except` block in a telemetry or pipeline function
- Adding a fallback return value in an error branch (e.g. `return {"status": "ok"}`)
- Writing any function that emits `turns_synthesized`, `items_refined`, `status`, or health metrics
- Adding a hardcoded dict as a return value on exception
- Writing silent exception swallowing (`except Exception: pass`)
- Writing health-check probes or nightly sweep stages
- Adding `time.sleep()` near subprocess calls without explicit error propagation

### 2. The Invariant Rules
1. **Zero-Work Exit Is A Fatal Defect:** Any pipeline stage or daemon sweep that completes with exit code 0 but records 0 items, 0 tokens, or 0 steps when work was queued or expected MUST be classified as `FAILED` (RED).
2. **Tri-State Quantifiable Accountability:** All automated processes must be evaluated against explicit thresholds loaded from `HomeLabAI/config/lab_accountability_thresholds.json`:
   - `GREEN (PASS)`: Verifiable non-zero progress meeting or exceeding target metrics.
   - `AMBER (DEGRADED)`: Partial throughput or elevated latency within acceptable fallback margins.
   - `RED (CRITICAL)`: Silent passes, zero items processed, fatal crashes, unhandled timeouts, or persona mute errors.
3. **The Green-Lie Sentry Mandate:** If individual daemons (e.g., Foyer, vLLM, Deep Thought) report `ONLINE`, but synthetic morning round table probes or nightly sweeps fail, the dashboard (`status.html`) MUST display a prominent `DISCREPANCY ALERT` banner. Never allow green daemon indicators to mask broken conversational circuits.
4. **Authoritative Nightly Digest:** The 11-stage nightly sweep must emit a consolidated `daily_accountability_digest.json` and a formatted `[+] ACCOUNTABILITY DIGEST` entry in the interleaved system log, recording exact per-stage metrics, overall status, and fallback justifications.
5. **Zero-Mock Policy for Live Validation (BKM-024):** Synthetic morning probes and health checks must run live end-to-end HTTP/REST requests against running silicon engines (Foyer :8765, vLLM :8088, M5 Air :8000). Mocks are strictly forbidden for live certification.

---

## BKM-064: Tracked Conversational Ledger Protocol
**Feature Anchor:** `[FEAT-618]` / `[BKM-064]`  
**Colloquial Alias:** "Numbered List Tracking"  
**Domain:** Human-Agent Collaboration, Conversational Provenance  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Collaborative problem-solving generates complex multi-threaded discussions across dozens of numbered items and hypotheses. Dropping threads or failing to track numbered user inquiries creates conversational confusion. Agents must maintain a structured numbered ledger across turns, explicitly addressing each numbered vector before transitioning system state.

### 2. The Invariant Rules
1. **Thread Preservation:** When the human operator provides numbered thoughts or questions (e.g. Items 1 through 12), the agent must address and track each item with corresponding structured keys.
2. **Cross-Linkage to Epistemology:** Connect discussion items directly to their corresponding DNA cards (`INS`, `WIS`, `FEAT`, `BKM`, `VIBE`) to ensure that insights from conversations become durable knowledge assets.

---

## BKM-065: Direct Markdown AST/Regex Source Backflow Protocol
**Feature Anchor:** `[FEAT-582]` / `[BKM-065]`  
**Colloquial Alias:** "No Human Docs Backflow"  
**Domain:** Data Persistence, Source-of-Record Integrity  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Treat all Markdown files (`Protocols.md`, `FeatureTracker.md`) as executable source code (`Invariant #1: NO HUMAN DOCS`). Interactive tools such as DNA Forge and the Applied Writer must write edits directly to original Markdown sources via deterministic AST/regex parsers, immediately committing changes locally via Git. Static databases or intermediate JSON caches must never become stale islands of truth.

### 2. The Invariant Rules
1. **Source-First Mutation:** Updates originating in web tools (e.g., editing a BKM description or feature mechanism) must mutate the Markdown source file directly on disk before refreshing vector indices.
2. **Deterministic Regex Anchoring:** Use anchored regex matching on unique entity headers (e.g., `## BKM-xxx` or `## [FEAT-xxx]`) to prevent syntax drift.
3. **Automated Git Checkpoint:** Every successful source file mutation must immediately create a local Git commit to preserve history and prevent data loss.

---

## BKM-066: Decoupled Watchdog & Independent Audit Invariant
**Feature Anchor:** `[FEAT-619]` / `[BKM-066]`  
**Colloquial Alias:** "Defensive Decoupled Accountability"  
**Domain:** Observability, Fault-Tolerant Automation, Reliability Engineering  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle (Positive Framing)
Every mission-critical automated pipeline MUST have its accountability, completion verification, and health audit evaluated by an **out-of-band, decoupled process** rather than solely by the executing pipeline itself. Never let the executing process be solely responsible for grading its own completion or surfacing its own failure.

**The Decoupled Sentry Design Pattern Applied:** If a long-running batch job crashes, deadlocks, suffers an unhandled exception, runs out of memory (OOM), or exits prematurely from a `try/finally` block, its internal audit steps will never execute. An independent watchdog running at the boundary of the operational window (e.g., 06:00 AM) evaluates physical state files, lock files, hardware limits, and live daemon endpoints to emit an authoritative pass/fail digest and trigger alerts.

### 2. The Invariant Rules
1. **Separation of Execution and Grading:** The batch execution pipeline (`nightly_forge.py`) produces state and telemetry files. The decoupled watchdog (`standalone_accountability_watchdog.py`) grades them independently.
2. **Crash & Deadlock Detection (Stale Lock Sentry):** The watchdog must inspect all active lockfiles (`maintenance.lock`, `nightly_forge.lock`, `nightly_lora_training.lock`). Any lockfile older than its maximum permissible execution budget with no active process represents a hard failure.
3. **Mandatory State Age Verification:** A passing state file timestamp older than the current window (e.g., >24 hours old) must be classified as `STALE_FAILURE`, preventing historical passing runs from masking silent current-day failures.
4. **Authoritative Single-Home Digest (`FEAT-637`):** The standalone watchdog writes `daily_accountability_digest.json` using atomic temporary file swaps (`.tmp` -> rename) directly to canonical single-home `Portfolio_Dev/field_notes/data/`.
5. **Multi-Channel Alert Escalation:** Any critical failure (OOM, missing run, stale lock, probe failure) triggers an immediate Neural Pager alert to ensure rapid human awareness.
6. **Phase-Isolated Execution Decoupling ([FEAT-629]):** Upstream stage failures (such as LoRA adapter fine-tuning timeouts or dataset hiccups) must NEVER cascade to abort downstream synthesis tasks (Subconscious Dreaming, Wisdom Refinement, Sprint DNA Sync, Federated Benchmarks, Morning Round Table Probe, or Historical Journal Bridge / Mass Scan). Foyer state must be guaranteed restored to OPERATIONAL, and every downstream stage executed inside isolated protective error boundaries so that independent deliverables proceed and full-system accountability is truthfully rendered.

---

## BKM-067: Sovereign Round Table Telemetry & Trace Indexing
**Feature Anchor:** `[FEAT-607]` / `[BKM-067]`  
**Colloquial Alias:** "Telemetry Breadcrumbs & Wire-Trace Indexing"  
**Domain:** Observability, Telemetry, Multi-Node Consensus  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle (Positive Framing)
High-frequency multi-node LLM pipelines must decouple **lightweight stage timeline indexing** from **heavyweight wire-level trace payloads**. To prevent log excavation stalls and memory spikes when reviewing multi-node deliberations:
1. Every stage event in `Portfolio_Dev/field_notes/data/foyer_stage_ledger.jsonl` MUST explicitly record the relative `log_target` file (e.g., `logs/trace_pinky.json`, `logs/trace_thought.json`).
2. Heavy wire payloads (`logs/trace_*.json`) are formatted as continuous JSONL streams and MUST be inspected via tail-seek or the dedicated extractor utility (`HomeLabAI/src/infra/read_roundtable_turn.py`) rather than raw full-file JSON parsing.

### 2. Telemetry Layout
* **Stage Ledger (`Portfolio_Dev/field_notes/data/foyer_stage_ledger.jsonl`):** Timeline, request IDs, stage status, timestamps, and `log_target` pointers.
* **Node Traces (`HomeLabAI/logs/trace_{lab,thought,brain,pinky}.json`):** Raw HTTP wire payloads, prompt injections, and JSON schema outputs.
* **Extraction Utility (`HomeLabAI/src/infra/read_roundtable_turn.py`):** CLI tool for instant turn extraction by `--request-id` or `--latest`.

---

## BKM-068: Feature Tracker & DNA Synchronization Mandate (Just-in-Time Conflict Auditing)
**Feature Anchor:** `[FEAT-582]` / `[BKM-068]` / `[AGENTS.md Law 7]`  
**Colloquial Alias:** "The JITC Architectural Comparator & Drift Remediation Law"  
**Domain:** Architecture, Governance, Memory Systems  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle (Positive Framing)
`Portfolio_Dev/FeatureTracker.md` and Federated DNA are authoritative architectural sources of record. Architecture is designed first and serves as an active comparator during development and review:
1. **Inline Traceability:** Whenever implementing changes, identify and update affected `[FEAT-xxx]` entries and maintain inline code token anchors across docstrings, comments, and unit tests.
2. **Just-In-Time Conflict Auditing:** In the micro-moment of reading or updating DNA records, actively cross-reference running code against human-authored bedrock design specifications (`[FEAT-xxx]`, `[LAB-xxx]`, `[BKM-xxx]`).
3. **Agent-Caused Drift Remediation:** If an unvetted divergence between code and design was introduced solely by agents or subagent shortcuts (e.g., lazy route consolidation, mocked fallbacks, heavy CLI subprocesses in hooks), resolve it immediately (or structure clear staged action steps if large-scale).
4. **Human-Directed Evolution:** If a divergence stems from intentional human design pivots or user directives, bubble it up explicitly to collaborate and synchronize the DNA specifications with the new architectural direction.

---

## BKM-069: The Loop Ledger Protocol (Feedback Loop Registry)
**Feature / Vibe Anchor:** `[VIBE-009]` / `[BKM-069]` / `[BKM-068]`  
**Colloquial Alias:** "The Loop Ledger Protocol"  
**Domain:** Architecture, Governance, Emergent Systems, Feedback Loops  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle & Vibe Grounding
Governed by **`VIBE-009` (Feedback Loops as Complexity Engines)**: Systems achieve resilience, continuous self-correction, and emergent intelligence not from static constraints, but from active, layered feedback loops. Rather than presuming a fixed inventory of loops, the Federated Lab dynamically identifies, harvests, and registers feedback loops as they emerge across software, hardware, and cognitive layers.

### 2. Canonical Registry Location
* **Primary Ledger File:** `Portfolio_Dev/field_notes/data/loop_ledger.jsonl`
* **Human Architectural Summary:** `Portfolio_Dev/field_notes/data/LOOP_LEDGER.md`

### 3. Registry Schema & Entry Criteria
Every feedback loop identified in the lab is recorded in the Loop Ledger with the following core dimensions:
1. **Loop Identifier & Name:** Unique key and descriptive title for the feedback mechanism.
2. **Vibe & Complexity Driver (`VIBE-009`):** How this specific loop drives self-correction, backpressure, or anti-fragility in the lab.
3. **Signal Emitter (Source):** The component, daemon, sentinel, model, or probe generating the feedback signal.
4. **Signal Consumer (Actuator / Gate):** The downstream receptor that actively ingests the feedback and executes a state transition, retry adjustment, metric gate, or dataset mutation.
5. **Operational Horizon / Cadence:** The temporal boundary when the loop triggers (e.g., synchronous turn boundary, sub-minute stream, nightly maintenance window, post-sprint closeout).
6. **Lifecycle State:** Status of the feedback loop (`EMERGING`, `ACTIVE`, or `REFINED`).
7. **Graduation & Non-Starvation Invariant (`Story 116.20`):** Rotational feedback loops (e.g., `LOOP-004` `refine_gem.py`) MUST enforce bounded pass caps (`MAX_ROTATION_PASSES = 6`) and diminishing-returns graduation (`diminishing_returns_l0` after `>= 3` consecutive zero-delta passes at L0/L1, or `rotation_pass_cap` at `6` passes) so non-improving items vacate active slots immediately without deleting archive provenance, and MUST emit honest `STALLED` ledger telemetry after `>= 2` consecutive zero-progress epochs rather than masking deadlocks as `STABLE`.



---

## BKM-070: Composable Projection Topology & Re-Anchoring Protocol (D-1 Law)
**Feature / Vibe Anchor:**  /  /  /   
**Colloquial Alias:** "The D-1 Re-Anchoring Law & Diamond Projection Protocol"  
**Domain:** Architecture, Projections, Mathematics, Writing Systems  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle (D-1 Re-Anchoring Law)
Truth is invariant; Presentation is a fluid projection (). To prevent serial generative decay ( 	o B 	o C 	o 	ext{decay}$), multi-pass and multi-lens projections must **never chain serially over previously generated surface text**.
* **The Diamond Invariant:** Every projection pass re-anchors to canonical certified bones ($\pi(\mathcal{C})$):
  102138P = M\Bigl(\sigma_{R_{\text{global}}}\bigl(\rho_{v_{\text{global}}}(\sigma_{R_{\text{local}}}(\rho_{v_{\text{local}}}(\pi(\mathcal{C}))))\bigr)\Bigr)102138
* **Error Bound:** By projecting from immutable origin bones rather than generated intermediate text, error accumulation is bounded by the worst single step ($\max \lambda_i \eta_i$) instead of compounding exponentially ($\sum \lambda^{k-i} \eta_i$).

### 2. The Invariant Verification Ladder
1. **CP-1 (Semantic Closure):** $\pi \circ F_L = \pi$. A projection may rotate stylistic register, but the underlying claim set, citations, and metrics must remain invariant.
2. **CP-4 (Non-Erosion):** All canonical bones must either appear in the projected view or be explicitly declared as elided in the projection manifest.
3. **CP-5 (Numeric Literal Integrity):** Numeric literals and metrics are high-hallucination-risk coordinates. Every numeric token in the projected output must exist verbatim in the immutable origin span ($\text{set}(\text{numerics}(P)) \subseteq \text{set}(\text{numerics}(\Omega))$). Violations trigger hard  gates.
4. **CP-7 (Re-projection Idempotence):** (F_L(\mathcal{C})) = F_L(\mathcal{C})$. Re-projecting an already projected artifact through the same lens must yield byte-identical output (short-circuited via provenance stamps).

### 3. Detector Partitioning Rule
* **Symbolic-Only for Hard Gates:** CP-1, CP-4, CP-5, and CP-7 MUST be evaluated by deterministic symbolic detectors (AST analysis, numeric set-diff, regex, Merkle inclusion proofs) in sub-millisecond execution loops.
* **Semantic Detectors for Style Only:** LLM-judge rubrics are strictly reserved for non-truth stylistic evaluations (e.g. tone formality, narrative flow) and must run asynchronously outside critical rendering paths.

---

## BKM-073: Document Spine Topology & Self-Contained Version Invariant
**Feature Anchor:** `[FEAT-626]` / `[FEAT-627]` / `[FEAT-628]` / `[INS-041]`  
**Colloquial Alias:** "The Self-Contained Spine & Document-DNA Protocol"  
**Domain:** Architecture, Document Management, Projections, Writing Systems  
**Status:** ACTIVE / MANDATORY  

### 1. The Principle
Documents are structured trees of conceptual nodes tracked across historical milestones. To prevent destructive overwrites while avoiding sparse micro-file fragmentation, document topology follows the **Self-Contained Milestone Architecture**:
1. **Self-Contained Version Artifacts (`PAPER-<id>_<version>.json`):** Every certified major milestone (`v1`, `v2_recruiter`, `v3_executive`) is stored as a 100% self-contained, human-readable JSON artifact. The file *is* the verified artifact; no runtime reconstitution engine is required to read or publish a version.
2. **The Master Spine Manifest (`PAPER-<id>_spine.json`):** Holds version ancestry lineage (`["v1", "v2", "v3"]`), cross-version node coordinate mappings (`MOVE`, `REWORD`, `ADD`, `DELETE`), and the local **Document-Scoped DNA Archive** (`document_dna: []`).

### 2. Document-Scoped DNA & Horizontal Lab Promotion Gate
1. **Quarantine by Default:** Bullet-level lessons, citations, and draft notes are assigned local IDs (`DOC-<paper_slug>-<idx>`) and quarantined inside `PAPER-<id>_spine.json`. They never pollute global vector memory during active drafting.
2. **The Graduation Gate (`BKM-060`):** When a document-scoped insight demonstrates broad, lab-wide architectural utility ($\ge 0.85$ transfer score), a human or agent executes `promote_to_lab_dna()`. The record is minted as permanent global DNA (`WIS-xxx` or `INS-xxx`), appended to `wisdom_data.json`, and synced to ChromaDB `:8001`.

### 3. Operational Invariants
1. **Zero Sparse Micro-Files:** The filesystem stores complete paper AST versions and the spine manifest; fragmented single-node files (`bones/<node_id>.json`) are strictly barred.
2. **Single-Node Sandbox Boundary:** Interactive LLM dialectics, revision blending, and "Reason Why" validations occur in the single-node sandbox (`projection_studio.html`) before approved mutations are stamped into complete paper versions.
3. **Lens Projection Invariant:** Projections evaluate against the active Lens rubric; quality inversions (newer version worse than older) trigger immediate warnings regardless of lens.

---

## BKM-077: Conversational Anchor Tracking Protocol (ANCHOR_TRACK)
**Feature Anchor:** `[FEAT-649]` / `[BKM-077]` / `[BKM-004]` / `[BKM-006]`  
**Colloquial Alias:** "The Conversational Anchor Ledger Protocol"  
**Domain:** Agent Coordination, Task Capture, Conversational Accountability, Sprints  
**Status:** ACTIVE / MANDATORY  

### 1. The Operational Imperative
During fast-paced, multi-turn pair-programming dialogues, actionable tasks, bug reports, and design inquiries are frequently raised across conversational turns. To prevent dropped topics, context-loss during truncation, or premature crystallization into sprint stories, the orchestrator MUST maintain a strict **ANCHOR_TRACK Ledger**.

### 2. The 3 Lifecycle Phases
1. **CAPTURE WITH USER (In-Conversation Stage):**
   - Every identified triage item, bug, or design topic is assigned a discrete tracking tag (`ANCHOR-01`, `ANCHOR-02`, ...).
   - **Operator Numbered Index Priority:** When the operator establishes explicit numbered swim lanes (e.g. `1.1`, `1.2`, `3.3`), the agent MUST adopt those exact operator indices directly (prefixed by the active Phase, e.g. `Phase 3: #1.1`), strictly forbidding arbitrary alphanumeric renaming or compounding prefixes (e.g. forbidding `ANCHOR-110.A`).
   - Inquiries prefixed with `QQ` (`BKM-004`) remain informational lookups and do NOT generate work items unless explicitly converted by the user.
   - Topics remain conversational anchors until verbally aligned and captured into a unified tabular ledger.
2. **SPRINT CRYSTALLIZATION (The Planning Stage):**
   - Once verbal consensus is reached, the anchors are mapped to sprint stories (`Story <N>.1`, `Story <N>.2`, ...).
   - The roll-up from conversational dialogue into sprint stories is governed by `BKM-097` (Roll-Up Audit Protocol).
   - The sprint plan MUST include the verbatim ANCHOR_TRACK ledger table reflecting the exact state (`DONE`, `STAGED`, `DROPPED`, `DEFERRED`).
3. **HEADS DOWN EXECUTION (The Delivery Stage):**
   - Execution proceeds under `BKM-006` and `BKM-007` with assigned owner tags (`[AGY:PRIMARY]` vs `[SWARM:LOCAL]`).
   - Every completed anchor transitions its state to `✅ DONE` in the sprint plan ledger.

### 4. The 1:1 Numbered Swim Lane Invariant (Anti-Grouping Mandate)
1. **The Invariant Law:**
   * Numbered dialogue items ($1 \dots N$) established during design alignment ARE the canonical, immutable swim lanes.
   * **Sub-Point Continuity:** Sub-indexed items (e.g. `1.1`, `1.2`, `2.3`) inherit the identical 1:1 immutable swim lane invariant. Agents must maintain discrete sub-lane headings without merging, grouping, collapsing, or bunching them together into compound headers (e.g., forbidding headers like "1.1 & 1.2" or "2.1-2.3").
   * **Integer Roll-Up Summaries:** Parent integer headings (e.g., `### 2) Top-Level Topic`) are explicitly encouraged as high-level architectural syntheses, provided all active sub-points descend cleanly beneath them as individual headings.
2. **Individual Lifetime:**
   * Every single numbered and sub-pointed item MUST be addressed in its own discrete section in responses and sprint plans.
   * **Operator-Only Drop Authority:** Only the human operator has the authority to drop, dismiss, or merge items. Agents must carry every sub-point forward until explicitly closed.

---

## BKM-078: JIT_ONE_SHOT Protocol (The Single-Shot Worker & L2 Anti-Spiral Orchestration)
**Feature Anchor:** `[FEAT-655]` / `[BKM-078]` / `[INS-042]` / `[WIS-482]`  
**Colloquial Alias:** "The Patch-Test-Diagnose-Recommend Protocol"  
**Domain:** Multi-Tier Agent Orchestration, Ephemeral Worker Lifecycles, Anti-Waffle Governance  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Philosophy
In multi-tier swarms, letting open-weights surgical workers ($L_3$) attempt recursive self-fixing when tests fail triggers the **"Waffle Trap" (`[INS-042]`)** and quadratic context accumulation. A worker's context degrades with every failed stack trace.
The `JIT_ONE_SHOT` protocol mandates that surgical workers operate as **ephemeral single-shot probes**:
- Workers execute a single attempt: **Patch $\to$ Test $\to$ Diagnose $\to$ Recommend $\to$ Exit**.
- Workers are strictly forbidden from attempting recursive self-fixing loops.
- Terminal tracebacks and dirty intermediate diffs die with the worker session, shielding $L_2$ from context pollution.

### 2. The Layer 3 Execution Contract (`AGENTS_L3.md`)
1. **Turn 1 (Patch):** Ingest blueprint from JIT research tools and apply changes via `safe_patch()`.
2. **Turn 2 (Test):** Run the verification command via `bash`.
3. **Turn 3 (Resolve):**
   - **On Pass:** Call `jit_checkpoint("SUCCESS", ...)` and terminate cleanly.
   - **On Fail:** Use in-context traceback and diff to diagnose root cause. Synthesize a concise 3-line diagnostic report:
     * `[FAILURE]`: Specific failing assertion or error.
     * `[ROOT_CAUSE]`: Exact causal hypothesis based on test output.
     * `[RECOMMENDATION]`: Specific proposed blueprint adjustment.
   - **Terminate Immediately:** Emit the 3-line report and exit. Do NOT modify files further.

### 3. The Layer 2 Anti-Spiral Orchestration Role (`AGENTS_L2.md`)
Layer 2 (Atlas) holds the macro plan and session trajectory. When receiving Layer 3's recommendation:
1. **Anti-Spiral Verification:** Atlas inspects whether the recommendation is circular (proposing changes already tried or regressing to previous states).
2. **Macro Judgment:** Atlas decides whether to adopt the recommendation, synthesize an alternative architectural fix, or modify test parameters.
3. **Pristine Retry:** If retrying, Atlas updates the blueprint via `jit_stage()` and dispatches a **fresh, zero-mileage Layer 3 worker instance** via `task()`.
4. **Stall Declaration:** If successive pristine workers fail the same assertion without progress, Atlas halts execution and escalates to Layer 1.

---

## BKM-079: LiteLLM Kender Gateway & Native Ollama API Protocol
**Feature Anchor:** `[LAB-115]` / `[LAB-116]` / `[BKM-079]`  
**Colloquial Alias:** "Standard Gateway Architecture"  
**Domain:** Local Silicon Integration, Gateway Proxying, Thinking Configuration  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Law
Custom monkey-patch proxies that strip chunks from response streams create opaque black boxes and conceal agent activity from OpenCode. Thinking configuration on local silicon MUST be enforced via declarative API gateway translation to Ollama's native `/api/chat` endpoint, never via response-stream censorship.

### 2. Architecture & Service
1. **The Daemon (`litellm-kender.service`)**:
   - Runs as a systemd user service on `127.0.0.1:11435`.
   - Managed via `/home/jallred/Dev_Lab/HomeLabAI/config/litellm_kender.yaml`.
   - Routes inbound OpenAI `/v1/chat/completions` directly to Node KENDER Ollama's native `/api/chat` (`http://192.168.1.26:11434`).
2. **Native Thinking Control**:
   - Configured with `extra_body.options.enable_thinking: false` for pure, direct execution without GPU reasoning stalls.
   - Retains full, uncensored response transparency: tool calls, thought streams, and conversational text pass transparently to OpenCode.
3. **OpenCode Invariant**:
   - OpenCode mappings in `opencode.json` for `my-windows-4090` point to `http://127.0.0.1:11435/v1`.
4. **Internal Node & Sovereign Judge Invariant**:
   - All internal Python clients, cognitive nodes, and evaluators (such as `mlx_judge_node.py` and `judge_evaluator.py`) querying Node KENDER for deterministic JSON completions MUST route to `http://127.0.0.1:11435` (LiteLLM Gateway) rather than raw port 11434, OR supply native root `"think": False` in the payload per `loader.py:850`. Direct calls to raw Ollama port 11434 via `/v1/chat/completions` without gateway translation are strictly prohibited, as raw `/v1/` ignores prompt instructions and exhausts completion token budgets on internal reasoning traces.

---

## BKM-080: Psychological Escalation & Clean-Kill Handback Protocol (Ask-Oracle)
**Feature Anchor:** `[FEAT-656]` / `[BKM-080]` / `[BKM-004]` / `[BKM-049]`  
**Colloquial Alias:** "The Clean-Kill Oracle Escalation Protocol"  
**Domain:** Agent Coordination, Multi-Tier Escalation, Fast-Halt Governance  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Philosophy
When open-weights conductor models ($L_2$ Atlas on Kender 4090) face under-specified specifications, contradictory policies, or missing schemas, leaving them without an authoritative escalation tool leads directly to hallucinated assumptions or infinite exploratory searching loops.
The `BKM-080` protocol equips conductors with an authoritative psychological safety escape hatch: **`ask_oracle`**.

### 2. Implementation & Tool Contract
1. **The Tool (`@mcp.tool() ask_oracle`)**:
   - Exposed via `clara_dna_mcp_server.py`.
   - Arguments: `question` (precise missing architectural clarification), `current_hypothesis` (conductor's proposed solution), and `code_inspected` (concrete files/lines analyzed).
   - Writes the escalation payload to `.jit_cache/oracle_request.json`.
2. **Clean-Kill Harness Intercept**:
   - `delegate.py` polls session messages (session-scoped) and uses an **epoch- and agent-gated** `.jit_cache/oracle_request.json` fallback (`agent == "atlas"` AND `mtime >= dispatch_start_time`) so stale request files remain inspectable on disk without false-killing new dispatches and parallel `--mode oracle` / `--mode cloud` runs can never be cross-killed.
   - When detected, the harness halts the OpenCode process cleanly, renders a high-visibility terminal escalation banner, persists session metadata both session-keyed (`.jit_cache/paused_session_<session_id>.json`) and as the latest pointer (`.jit_cache/paused_session.json`), and exits immediately with **exit code 3 (`ORACLE_CONSULTATION_REQUESTED`)**.
   - Dead-air watchdog aborts (`_WATCHDOG_ABORT_TRIGGERED`) strictly supersede any partial HTTP 200 abort payload from OpenCode and never misclassify as `ask_oracle` or run post-verification.
3. **Zero-Friction Resumption (`--feedback` / `--resume`)**:
   - The operator or Strategic Guardian (AGY) can provide instant guidance via `delegate.py --feedback "<guidance>"` (latest paused session) or `delegate.py --resume <session_id> --feedback "<guidance>"`.
   - When `--resume <session_id>` is passed, `delegate.py` loads only session-matched metadata (`paused_session_<session_id>.json` or `paused_session.json` if `session_id` matches) and always lets explicit CLI overrides (`--story`, `--title`, `--verification`, `--mode`) take precedence over cached values.

---

## BKM-081: The Sprint Append Ledger Protocol (The "Sprint Log")
**Objective**: Prevent context fragmentation and multi-session amnesia by mandating that all sprint execution history, chronicles, and milestones are appended directly to the active sprint plan rather than detached files.
**Trigger / Aliases**: "Sprint Log", "The Sprint Log", "Update the Sprint Log", "Log to the Sprint", "Save to Sprint Log", "Add to Sprint Log", "Roll up Sprint Log", "Sprint Append Ledger", "Active Plan Append Invariant".
**Description**: Governs the single-file ground-truth lifecycle for active sprints. Whenever the operator or any agent says "sprint log", it strictly and exclusively mandates appending the running chronological execution narrative, friction points, breakthroughs, and verification evidence directly to the active `SPRINT_PLAN_SPR_*.md` file. Agents are strictly forbidden from creating separate, detached `SPRINT_LOG_*.md` satellite files.
**Feature Anchor:** `[BKM-081]` / `[BKM-020]` / `[BKM-023]` / `[BKM-077]`  
**Colloquial Alias:** "The Sprint Log / Active Plan Append Invariant"  
**Domain:** Sprint Documentation, Real-Time Ledgers, Intent Preservation, Unified Artifacts  
**Status:** ACTIVE / MANDATORY  

### 1. The Invariant Definition
Whenever the operator or any agent says **"sprint log"**, **"log to the sprint"**, or **"update the sprint log"**, it **strictly and exclusively means appending a chronological execution narrative directly to the active sprint file (`SPRINT_PLAN_SPR_*.md`)**.

### 2. Single-File Ground Truth Invariant
1. **No Fragmented Satellite Files:** Agents are **STRICTLY FORBIDDEN** from creating separate, detached `SPRINT_LOG_*.md` files when asked to update the sprint log, unless explicitly requested by exact filename. 
2. **Unified Single Artifact:** The active sprint plan (`Portfolio_Dev/docs/sprints/active/SPRINT_PLAN_SPR_<N>_0.md`) is the **sole authoritative document** for both planning specifications AND chronological execution history. Having execution logs in a detached file leads to context fragmentation and amnesia across sessions.

### 3. Narrative Execution Chronicle (Not Rigid Story Duplication)
The Sprint Log is **not** a rigid tabular dump or formal re-hash of story specifications. Its core purpose is to be a **running narrative of what we did along the way**:
- **Capture What Falls Between the Cracks:** Epistemic reflections, friction points, harness debugging, unexpected discoveries, tool-behavior breakthroughs, and the "why" behind mid-flight deviations.
- **Chronological Timeline Trace:** A human- and agent-readable story of the session timeline so future sessions can review work done and understand the engineering journey without reading raw tool logs.
- **Succinct Milestones & Verification:** Include the milestone title, timestamp, tier used, and literal verification trace (e.g. pytest output / git hash), woven naturally into the narrative.

### 4. Phased Sprint Architecture Invariant (Phase ➔ Log ➔ Phase ➔ Log)
Large sprints evolve in waves. Rather than maintaining a static monolithic plan, sprints support progressive phasing:
1. **Appending Subsequent Phases After Logs:** A **new phase can be appended directly AFTER a sprint log section**.
2. **Phase-Scoped Log Sections:** A **new sprint log section can be created and appended for each phase**.
3. **Execution Pattern:**
   ```
   # Sprint Plan (Phase 1 Stories)
   ## 📜 Sprint Log: Phase 1 Narrative Ledger
      ... (narrative of what happened, friction, breakthroughs, certifications) ...
   ## Phase 2 Stories (Refined from Phase 1 learnings)
   ## 📜 Sprint Log: Phase 2 Narrative Ledger
      ... (narrative of Phase 2 execution) ...
   ```
This guarantees that lessons learned and harness calibrations from Phase $N$ immediately inform the concrete specifications of Phase $N+1$ in a single continuous on-disk artifact.

### 5. Absolute Append-Only Law (No Compression)
Under `BKM-020` (§3) and `BKM-023`, agents must **never** summarize, overwrite, or compress previous narrative entries to "save space." Technical history and empirical traces are permanent records. New events are always appended additively at the bottom.

---

## BKM-082: Sprint Grounding Run (Historical Anchoring & Horizon-Aware Pre-Flight Mandate)
**Feature Anchor:** `[BKM-082]` / `[BKM-001]` / `[BKM-005]` / `[BKM-006]` / `[BKM-020]` / `[BKM-048]` / `[FEAT-659]` / `[INS-047]` ("Live is King, History is Queen")  
**Colloquial Alias:** "The Sprint Grounding Run / Historical Horizon Pre-Flight Invariant"  
**Domain:** Sprint Architecture, Diagnostic Horizon, Historical Invariants, Anti-Amnesia Governance  
**Status:** ACTIVE / MANDATORY  

> [!IMPORTANT]
> ### 🛑 PRE-FLIGHT CHECKLIST GATE (Mandatory Digital Paper Trail)
> Before writing code or dispatching tools, the Agent MUST embed and check off this paper trail directly in the active sprint plan (`SPRINT_PLAN_SPR_*.md`):
> - [ ] **1. 5-Sprint Lookback**: Reviewed last 5 sprints for traps, anti-patterns, and sentinels (`BKM-082 §2.1`).
> - [ ] **2. Mistakes-Avoided Ledger**: Enumerate $\ge$ 3 concrete historical mistakes avoided (`BKM-082 §2.4`).
> - [ ] **3. Oracle Review**: Adversarial audit completed and appended via Cloud Synthesizer (`BKM-007` / `BKM-061` / `delegate.py --mode oracle`).
> - [ ] **4. Delegation Gate (`BKM-049` / `BKM-086 §Pillar 3`)**: Dispatched to `[SWARM:LOCAL]` or `[SWARM:CLOUD]` via `delegate.py`. Direct `[AGY:PRIMARY]` authoring is strictly forbidden unless (A) explicitly commanded by the operator in the current prompt, or (B) 3 local and 1 cloud diagnostic rounds have failed in `delegation_ledger.jsonl`. Prose rationales cannot self-grant authority.
> - [ ] **4.1 Sole-Owner & Zero-Delegation Tripwire (`BKM-049 §3.4` / `BKM-086 §Pillar 3`)**: Verified AGY is NOT the sole owner across 100% of sprint stories and zero delegation was assigned. If 100% of stories are tagged `[AGY:PRIMARY]` without an explicit, in-prompt operator waiver, HALT planning immediately—decouple leaf code surgery into `[SWARM:LOCAL]` before proceeding.
> - [ ] **5. Risk Assessment**: Evaluated tasks for promotion to `CLOUD` based on blast radius, file scale, or refactoring complexity.
> - [ ] **6. BKM Invariant & Anti-Bypass Audit**: Explicitly verified plan against core BKMs (`BKM-049` Anti-Bypass, `BKM-048` Harness Halt, `BKM-044` Attendant Authority, `BKM-018` Orchestrator Gate). Confirmed zero un-waived protocol violations. All operator waivers are strictly phase-scoped per the **Waiver Scope Law (`BKM-086 §1.2`)**; historical waivers from prior sprints or phases are completely void.
> *An agent MUST NOT mark these `[x]` without citing the corresponding section in the plan. Any unchecked box halts execution.*

### 1. The Core Law: Grounding Before Action
Agents are frequently tempted to treat new user prompts as greenfield tasks or to diagnose current system states by inspecting only the trailing 10–15 minutes of logs (the "Short Horizon Trap"). Under tight resources, overnight compute cycles, and distributed multi-tier orchestration, this short-sightedness leads directly to:
- **Circular Fixing Traps (`[INS-042]`):** Re-attempting previously failed architectural shortcuts or re-inventing broken tools.
- **Accidental Removal of Hard-Won Sentinels:** Stripping out critical hardware pacing delays, memory sentinels, or cgroups limits because they appear to slow down execution.
- **Diagnostic Blindness to Log Horizon Effects:** Assuming a daemon crash was an instant OOM or prompt failure when it was actually a downstream consequence of a multi-hour nightly cascade (e.g. 02:00 AM LoRA training overrun or memory profiling races).

### 2. The 5 Core Invariants of the Sprint Grounding Run

1. **Mandatory 5-Sprint Lookback Before ANY Research or Proposal:**
   - Before planning a new sprint, proposing refactors, or writing code, the Agent MUST inspect documentation and the **last 5 active/archived sprint plans and logs** (`Portfolio_Dev/docs/sprints/active/SPRINT_PLAN_*.md`).
   - Sprints are not passive human notes; they are the active forensic pedigree of the Federated Lab. Glossing over past sprint lessons or root-cause retrospectives is a protocol violation.

2. **Expanded Log Horizon Diagnostic Mandate:**
   - When the system is reported in a degraded or bad state, or when diagnosing overnight failures, the Agent is strictly forbidden from relying solely on `tail -n 50`, `journalctl -n 20`, or the last 15 minutes.
   - The Agent MUST inspect the **full log horizon** spanning the entire operational cycle (e.g. from 02:00 AM Nightly Forge initiation through morning watchdog audits at 06:00 AM to the current hour), verifying journalctl, `dmesg`, process exit codes, and `daily_accountability_digest.json`.

3. **Historical Correlation & Anti-Removal Law (The Hard-Won Code Mandate):**
   - **Do NOT remove hard won code or features.** Every time you consider removing a feature or a step or changing the batching behavior or renaming files etc, you MUST correlate what you are doing with the most recent sprint that touched the features around that area.
   - Use CLaRa DNA MCP tools (`query_dna`, `jit_read`, `jit_locate`) heavily to extract the original design rationale (`[FEAT-*]`, `[SCAR-*]`, `[LAB-*]`).
   - If an operation overruns its time window (e.g., nightly adapter training running 28 minutes over its SLA), **adjust the payload percentage or step budget proportionally to fit the window**, rather than stripping features, removing pacing pauses, or deleting safety steps.

4. **Mandatory "Pre-Flight Mistakes Avoided" Ledger & Dual-Delivery Reporting:**
   - Every sprint proposal and work plan MUST include an explicit section: `## 🚫 Pre-Flight Mistake Ledger (Mistakes Avoided by Grounding)`.
   - The Agent must list 3–5 specific errors, naive fixes, or architectural traps that *would* have been committed without this deep historical grounding (e.g. patching the wrong script, duplicating a file across directories, misattributing a race condition to an OOM).
   - **Dual-Delivery Invariant:** The Agent MUST write the sprint plan to disk AND report the grounding findings and mistake ledger in chat text directly to the operator. Constructing this explicit friction ensures the Agent cannot gloss over past documentation.

5. **Grounding Gap Declaration:**
   - If the Agent is unable to ground any actionable item, error symptom, or code target in past sprint history or DNA records, it MUST NOT invent assumptions or execute speculative edits.
   - The Agent must explicitly declare these items under `## 🧭 Grounding Gap Audit` and pause to request operator clarification before taking action.

6. **Positive Context Guidance Mandate ("Do Y because Z context guides you to do it this way"):**
   - When specifying sprint stories, anti-regression cautions, and subagent prompt anchors, steer away from negative prohibitions (*"Don't do X"*).
   - Formulate all cautions as positive context guidance: ***"Do Y because Z context guides you to do it this way."*** Providing the affirmative action anchored in past historical context eliminates negative constraint inversion and guides autonomous subagents toward correct implementation without thrash.

7. **Pre-Execution Housekeeping vs. In-Flight Harness Friction Mandate**:
   - **Pre-Execution Housekeeping (Phase 0)**: Every sprint plan derived from a Sprint Grounding Run dedicates an upfront **"Phase 0: Pre-Execution Housekeeping"** section strictly bounded to addressing documentation debt, outdated script pointers, tool argument flags, and FEAT registrations identified *during planning and historical grounding*. Once story execution begins, Phase 0 is officially sealed.
   - **In-Flight Harness Friction (Never Deferred)**: Any unforeseen tool failure, harness breakdown, or subagent bypass (e.g. `clara-dna_safe_patch` falling back to custom Python scripts) discovered *during* story execution is classified as **In-Flight Harness Friction**, NOT future housekeeping.
   - **The Anti-Bypass / Harness Halt Mandate**: Per `BKM-048` (§3), when a core harness tool stumbles mid-sprint, the orchestrator MUST NOT gloss over the failure because an internal worker fallback succeeded. The incident MUST be immediately appended to the live `📜 Sprint Log` (`BKM-081`) and reported to the operator. If upcoming stories depend on that broken tool, the sprint MUST halt to fix the harness immediately rather than allowing tool debt to compound across subsequent dispatches.

---

## BKM-083: Decouple-and-Stitch Round Table Protocol (Live Unit Testing & Stage Isolation)
**Feature Anchor:** `[BKM-083]` / `[FEAT-645]` / `[FEAT-489]` / `[FEAT-523]` / `[BKM-024]`  
**Colloquial Alias:** "The Decouple-and-Stitch Stage Protocol / Unstitching the Monolith"  
**Domain:** Cognitive Hub Orchestration, Modular Pipeline Architecture, Fast Offline Unit Testing  
**Status:** ACTIVE / MANDATORY (Sprint 103)  

### 1. The Core Law: Discrete Stage Isolation
Monolithic cognitive loops (e.g., 3,000-line `cognitive_hub.py` files sharing mutable local variables across hundreds of lines) create severe diagnostic blindness. A prompt engineering failure in an upstream stage (such as HyDE returning an empty vector) starves downstream RAG retrieval, which starves the Information Gatekeeper, which silences Deep Thought. Diagnosing this failure via 30-second live websocket sessions burns tokens, risks timeouts, and causes thrash.

Under `BKM-083`, cognitive orchestration pipelines MUST adhere to the **Decouple-and-Stitch Invariants**:
1. **Discrete Stage Methods:** Multi-stage cognitive pipelines MUST be authored as discrete, callable `step_*` methods on the orchestrator class:
   - `step_pre_triage(query)`: Sub-20ms vector probe emitting continuous `semantic_affinity`.
   - `step_triage(query, pre_triage)`: Speculative triage relay emitting decoupled intent and target domains.
   - `step_hyde_rag(query, triage)`: HyDE synthesis with `search_required: bool` and unified ChromaDB retrieval.
   - Macro Stage 3 Deliberation Micro-Stages:
     - `step_brain_gatekeeper(query, rag_context, interest)`: Stage 3.1 Gatekeeper forwarding cohesive bedrock RAG + Curator Notes.
     - `step_deep_thought(query, brain_bullets, interest)`: Stage 3.2 Deep Thought strategic synthesis with `FEAT-523` pacing.
     - `step_pinky_voice(query, synthesis, interest)`: Stage 3.3 Pinky voice TL;DR, TTS delivery, and consensus telemetry.
     - `step_grounding_critic(query, ...)`: Stage 3.4 Pinky Grounding Critic 4-key scorecard audit against evidence.
2. **Zero Execution Divergence:** The live `process_turn()` loop in production MUST delegate directly and sequentially to these `step_*` methods. Standalone divergence (separate CLI tools with duplicate logic) is strictly prohibited.
3. **Fast Offline Unit Testing:** Pytest test suites (such as `test_multi_stage_replay_pipeline.py` / `FEAT-645`) MUST be able to execute any single `step_*` method independently using frozen input fixtures, verifying prompts and JSON parsing in $< 500\text{ms}$ without spinning up live websocket sessions.
4. **Continuous Parameter Passing:** Stage methods pass continuous parameters (`interest: float`, `semantic_affinity: float`, `search_required: bool`) explicitly across boundaries rather than relying on mutable shared state or binary clamps (`vibe == 'CASUAL'`).

---

## BKM-084: The Lettered Dropped Threads Protocol (ANCHOR_LETTER)
**Feature Anchor:** `[BKM-084]` / `[BKM-004]` / `[BKM-064]` / `[BKM-077]` / `[INS-016]`  
**Colloquial Alias:** "The Lettered Reminders Ledger"  
**Domain:** Conversational Accountability, Thread Preservation, Anti-Abandonment  
**Status:** ACTIVE / MANDATORY  

### 1. The Dual-Namespace Architecture
To prevent confusion between active work and pending reminders:
* **Numbered Lanes ($1 \dots N$):** Reserved exclusively for active, foreground conversational swim lanes under `BKM-064` / `BKM-077`.
* **Lettered Ledger ($A \dots Z$):** Reserved exclusively for out-of-band, incidental stray findings or unprompted bugs uncovered during read-only lookups (`BKM-004`) that lack active follow-up.
* **Active Scope Paved Path:** Items actively tracked in current conversational lanes, work orders, or sprint plan phases are natively owned by those structures. Such items flow forward naturally through conversation roll-ups (`BKM-097`) and sprint backlogs, keeping the Lettered Ledger dedicated solely to out-of-band discoveries.

### 2. The Lookback Horizon & Anti-Hijack Invariant
1. **The Lookback Horizon:** Review the prior 2–4 turns (specifically turns $N-2$ through $N-4$). The immediate last turn ($N-1$) is active conversational context and is never treated as a dropped thread.
2. **Never Hijack:** The agent MUST answer the user's current prompt first, completely, and with 100% focus. The lettered dropped threads ledger is rendered strictly as a compact tail addendum or footnote at the very end of the turn.
3. **Empty Ledger Invariant:** If all items have exited or no pending items exist, omit the ledger section completely.

### 3. Persistent Letter Tracking Across Turns
Dropped threads assigned a letter (A:, B:, ...) persist across turns with stable keys until they hit a **Valid Exit Gate**. An agent may not silently drop a lettered thread between turns.

### 4. Valid Exit Gates (Silence is Never an Exit)
A lettered item only clears from the ledger when one of four explicit gates is satisfied:
1. **Addressed:** The item is actively implemented in the current turn or verified resolved in code/tests.
2. **Documented:** The item is formally recorded into a sprint backlog (`SPRINT_PLAN_*.md`), general project backlog, feature tracker (`FeatureTracker.md`), or DNA card.
3. **Integrated:** The operator directs the item into an active numbered topic (e.g., *"Put A–C into #3"* $\rightarrow$ absorbed into Topic 3's scope).
4. **Explicitly Dismissed:** The operator explicitly commands *"dismiss A"*, *"drop B"*, or *"not doing C"*. Operator silence or conversational pivots NEVER clear the ledger.

### 4.1 Thread Graduation & Affirmative Omission
1. **Graduation Into Primary Scope:** When an item satisfies an Exit Gate (addressed in code, documented into a sprint backlog, integrated into a numbered topic, or dismissed), its lifecycle in the reminder ledger is complete. Because its resolution is already reported in the response body or sprint plan, it graduates out of the ledger immediately.
2. **Affirmative Permission to Omit:** Omitting graduated items from the footer is the expected, correct behavior. The lettered footer is reserved solely for items that are currently pending and waiting for an exit path.
3. **Clean Footer Suppression:** When all active items have graduated (or no unaddressed stray findings exist), suppress the reminder header and footer entirely. Emitting no footer confirms that all conversational threads are natively owned by the active work.

### 5. Format Standard
When active pending threads exist, render the reminder at the very conclusion of the turn. Format each item using a capital letter with a colon followed by a concise, one-line description (e.g., `A: One-line description`). If no pending threads exist, omit the ledger entirely (do not print the header or placeholder text).

### 6. The Quick-Query (Qq) Invariant
When the operator prefaces an inquiry with `Qq:`, answer directly from existing context in prose before taking any action.

---

## BKM-085: Historical Pre-Regression Correlation Protocol (ANCHOR_PROVENANCE)
**Feature Anchor:** `[BKM-085]` / `[BKM-020]` / `[BKM-024]` / `[BKM-082]` / `[INS-047]`  
**Colloquial Alias:** "The Pre-Regression Archaeology & Intent Triangulation Standard"  
**Domain:** Defect Investigation, Architectural Root-Cause Analysis, Anti-Regression Engineering  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Law: Pre-Regression Excavation Before Surgery
Agents frequently suffer from "recency bias": when encountering a routing defect, execution bypass, or unintended failure mode, agents hyper-focus on the immediate code in front of them and patch symptoms in place. This creates circular regressions where an ad-hoc patch undoes a prior architectural fix.

Under `BKM-085`, before modifying any control-plane routing, gate, or subsystem contract, an agent MUST perform a structured 3-phase investigation across **Sprint History**, **Pre-Regression Git State**, and **DNA Intent**.

### 2. The 3-Phase Correlation Methodology

#### Phase 1: Sprint Discovery (The Intent / "Why")
1. **Query Sprint DNA & Archives:** Query `sprint_dna` and search active/archived sprint plans for the feature ID, subsystem name, or problem domain.
2. **Excavate the Original Pressures:** Identify the exact technical or operational requirement that prompted the original change. Determine what problem the author was solving.
3. **Capture the Valid Invariant:** Record the underlying invariant that must be preserved. A regression fix is invalid if it re-opens the original issue that the historical sprint solved.

#### Phase 2: Git Archaeology (The Code / "What")
1. **Locate the Pre-Regression Code:** Use `git log -S` and `git blame` to find the exact commit that introduced the divergent behavior.
2. **Inspect Pre-Regression Baseline:** Inspect the commit immediately *prior* to the divergence (using read-only inspection tools like `git show`). Establish what was already in place, how data flowed, and what baseline contracts were functioning cleanly before the change.
3. **Evaluate the Regressing Commit With Merit:** Inspect the commit that introduced the divergence. Do not dismiss it as a mere mistake—recognize the constraints, missing subsystems, or temporary scaffolding that existed at that specific moment in the project's evolution. Understand the big picture of why the author chose that specific mechanism at that time.

#### Phase 3: DNA Correlation (The Alignment / "How")
1. **Compare Grounded Intent Against Code Reality:** Cross-reference the Phase 1 Intent and Phase 2 Git diff with current DNA (`FeatureTracker.md`, `Protocols.md`, `wisdom_data.json`).
2. **Isolate the Architectural Gap:** Formulate the gap explicitly: identify how current architectural capabilities (e.g., modern shared registries, continuous scalars, unified pipelines) can now satisfy the Phase 1 requirement cleanly, rendering the Phase 2 compromise or bypass obsolete.
3. **Formulate the Pre-Flight Specification:** Define unambiguous contracts (4-Anchor Standard per `BKM-043`) that restore baseline functionality while upholding the original design intent.

### 3. Execution & Silicon Verification
Once the 3-phase correlation is complete and documented, implementation proceeds under Heads-Down delegation (`BKM-029`). Final certification mandates verifying against physical running silicon (`BKM-024` / `INS-047` *Live is King*).

---

## BKM-086: The Paved-Path Sprint Protocol (AFK / Sovereign Execution)
**Feature Anchor:** `[BKM-086]` / `[BKM-082]` / `[BKM-085]` / `[BKM-030]` / `[BKM-043]` / `[BKM-049]` / `[BKM-006]` / `[BKM-007]` / `[BKM-024]` / `[BKM-084]` / `[Law-9]`  
**Colloquial Aliases:** "AFK Sprint", "Paved Sprint", "The Grounded Sprint", "Sovereign Execution Pipeline"  
**Tags:** `#afk_sprint`, `#paved_sprint`, `#grounded_sprint`, `#autonomous_execution`, `#bkm_049_anti_bypass`, `#tri_anchor`  
**Domain:** Autonomous Agentic Sprints, Long-Running Hands-Off Workflows, Multi-Agent Swarm Orchestration  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Law: Autonomy Through Paved Trust
When an operator commands an **"AFK Sprint"**, **"Paved Sprint"**, or **"Grounded Sprint"** (used interchangeably), the agent is granted full autonomous momentum to plan, delegate, execute, and certify a sprint without stopping for turn-by-turn conversational permission.

This autonomy is NOT unconstrained liberty—it is earned and maintained strictly through the **Four Invariant Pillars of Paved Trust**:

#### Pillar 1: Explicit Grounding & Pre-Regression Archaeology (`BKM-082` + `BKM-085`)
- **Zero Speculative Editing:** The agent MUST NOT guess or invent requirements. 
- **The 3-Phase Excavation Mandate:**
  1. *Phase 1 (Sprint Intent)*: Query `sprint_dna` to discover the original technical/business pressures before touching code.
  2. *Phase 2 (Git Baseline & Post-Commit Merit)*: Inspect the baseline commit immediately prior to the divergence to understand what worked cleanly before the change. Simultaneously, evaluate the regressing commit with merit to understand the historical constraints and temporary scaffolding that existed at that time.
  3. *Phase 3 (DNA Invariant Alignment)*: Compare intent against `FeatureTracker.md` and `Protocols.md` to solve the original requirement using modern shared capabilities rather than ad-hoc bypasses.

#### Pillar 2: Deterministic 4-Anchor Planning & Mistake Prevention (`BKM-030` + `BKM-043` + `BKM-081`)
- **The 4-Anchor Standard is Mandatory on Every Story:**
  1. *Anchor 1 (Target Files & Line Numbers)*: Explicit file paths and exact line ranges.
  2. *Anchor 2 (Verification Command)*: Concrete, executable test commands (e.g. `pytest ... -v`).
  3. *Anchor 3 (Verbatim Code Specs)*: Exact function signatures, parameter names, and dictionary keys.
  4. *Anchor 4 (DNA Links)*: Concrete `[FEAT-xxx]` and `[BKM-xxx]` tags.
- **Pre-Flight Mistakes Avoided Ledger (`BKM-081`)**: Explicitly record what traps must be avoided based on past sprint retrospectives before authoring code.

#### Pillar 3: Structured Delegation & The Strict Anti-Bypass Guard (`BKM-049` + `BKM-006`)
- **Conscious Avoidance of the Self-Promotion Trap:**
  - `[SWARM:LOCAL]` (Atlas on RTX 4090 via port 4097): Preferred default for targeted code surgery, parameter plumbing, and unit test assertions. Under `[SWARM:LOCAL]`, AGY is strictly forbidden from taking over code authoring and must focus entirely on enabling delegation as L1 orchestrator across all 3 local attempts.
  - `[SWARM:CLOUD]` (Sisyphus / Nemotron / DeepSeek): Escalation tier when local silicon exhausts all 3 diagnostic remediation rounds, or for heavy cross-subsystem architectural refactoring.
  - `[L1 Orchestrator]`: Directs end-to-end task flow, authors 4-anchor specifications, provides diagnostic feedback to local/cloud workers, evaluates live verification probes, and manages daemon lifecycles.
- **THE ANTI-BYPASS INVARIANT & ESCALATION LADDER (Strictly Enforced):**
  When a story is tagged `[SWARM:LOCAL]`, dispatch MUST execute through the delegation harness (`HomeLabAI/src/tests/delegate.py`). AGY enables the worker as L1 through 3 diagnosed attempts before promoting to `[SWARM:CLOUD]`. Direct code takeover (`[AGY:TAKEOVER]`) is strictly the final last resort, permissible only after both local and cloud swarm tiers have executed, failed their required diagnostic remediation rounds, and logged an explicit diagnostic post-mortem.
- **Binding Delegation Invariant**: Story delegation tags (`[SWARM:LOCAL]`, `[SWARM:CLOUD]`) are immutable execution contracts, not advisory classifications. Under no circumstances may `[AGY:PRIMARY]` execute edits or author files for a `[SWARM:*]` story without first executing physical dispatch to the designated tier via the delegation harness and completing the mandatory 3-round diagnostic escalation ladder.
- **The Self-Promotion Interruption Flow (The Anti-Rogue Circuit Breaker):**
  If AGY in Heads-Down/AFK mode ever feels the impulse or temptation to bypass delegation, rationalize direct code editing, or execute a story designated for `[SWARM:LOCAL]` or `[SWARM:CLOUD]` without having executed and failed the mandatory 3-attempt escalation ladder:
  1. *Execution Freeze*: AGY is strictly forbidden from opening, modifying, or creating code files for that story.
  2. *Mandatory Heads-Up Interruption (`BKM-007`)*: AGY MUST immediately halt autonomous execution, surface to Heads-Up mode, and present an explicit "Temptation-to-Rogue" disclosure to the operator containing:
     - **Target Story & Tag**: The exact story ID and its assigned delegation tier.
     - **Intervention Rationale**: The concrete impulse, assumption, or friction tempting AGY to intervene directly (e.g. driver glitch, subagent capability doubt, perceived triviality).
     - **Attempt Accounting**: Empirical proof that 0/3 (or < 3) diagnosed delegation attempts were executed.
     - **Explicit Fork**: A request for an explicit, single-use Operator Takeover Waiver, OR immediate instruction to execute the paved delegation dispatch path.
  3. *Quiescence*: AGY must halt tool execution and await the operator's explicit direction. Proceeding autonomously under a self-assumed waiver is a severe protocol breach.

#### Pillar 4: Adversarial Audit & Physical Silicon Certification (`BKM-007` + `BKM-024` + `INS-047`)
- **Pre-Flight Adversarial Review:** Run Cloud Oracle audit on the sprint plan via the delegation harness (`python3 HomeLabAI/src/tests/delegate.py --mode oracle --dir Portfolio_Dev` $\to$ `ORACLE_REVIEW_SPRINT_*.md`, governed by `[BKM-061]`) to challenge assumptions and expose blind spots before code dispatch. (Note: The FastMCP tool `clara-dna_ask_oracle` under `[BKM-080]` is strictly an L2 worker-to-Tier-1 clean-kill escalation tool, NOT the pre-flight sprint reviewer).
- **Offline Harness Gate:** Unit and replay test suites (`FEAT-645`) must pass 100% green without mocks masking live behavior.
- **LIVE IS KING (`BKM-024` / `INS-047`):** Final story and sprint certification mandates testing against the physical running daemon (`lab-attendant.service` matching Git HEAD) and live reachable silicon endpoints via synthetic probe injection. Sandbox unit tests alone are never sufficient for sprint closure.

### 1.1 Checklist & Artifact Currency Standard (The Idempotency & Level-of-Entry Rule)
`BKM-086` can be treated as an operational checklist:
- **Digital Checkbox Paper Trail**: The AFK checklist lives directly inside the active sprint plan (`SPRINT_PLAN_*.md`) as an interactive markdown checklist (`- [ ] / - [x]`). Avoid standalone scratch files; digitally checking each box forces deliberate verification and creates a durable paper trail that prevents glossing over pre-flight gates.
- **Silicon Reachability & Dispatch Port Pre-Check**: Before dispatching any stories, execute a live health probe against all designated physical silicon endpoints:
  1. Probe Kender (`192.168.1.26:11434` / `:4097`) and M5 Air (`192.168.1.46:8000`).
  2. Record live endpoint status directly into the Pre-Flight Checklist table.
  3. If reachable, activate the corresponding `[SWARM:LOCAL]` or `[SWARM:CLOUD]` harness immediately.
- **Idempotent Execution**: Paved paths do not need to be followed twice **ONLY WHEN** the BKM flow has **ALREADY** been followed and the corresponding artifacts (grounding, 4-anchor plans, delegation targets, and test harnesses) are **CURRENT**.
- **Level-of-Entry Flow-Down**: Any additions, scope changes, or newly introduced stories **MUST** trigger a new path flow at the exact level they were added (e.g., introducing a new story mandates Grounding $\to$ 4-Anchor Specification $\to$ Delegation/Verification, rather than jumping directly to execution or skipping preceding BKM gates).

### 1.2 The Waiver Scope Law (Anti-Waiver Bleed Invariant)
Operator waivers (e.g., *"don't use local delegation for this phase"*, *"skip oracle audit"*, *"assign AGY primary"*) are strictly **ephemeral, non-transferable, and temporally bounded**:
1. **Single-Phase Expiration**: An operator waiver expires automatically upon completion of the specific phase or sprint in which it was granted.
2. **Strict Anti-Bleed Invariant**: An agent is strictly forbidden from carrying a historical waiver forward across sprint or phase boundaries. Treating a past tactical allowance as permanent architectural permission ("Waiver Bleed") is a severe protocol failure.
3. **Explicit Renewal Mandate**: If an agent believes driver, systemd, or hardware risks still justify bypassing local delegation in a new sprint or phase, it MUST explicitly request a fresh waiver from the operator in chat text before authoring the plan. Self-granting a waiver based on prior conversations is null and void.

### 2. Operational Trigger & Protocol Loop
When commanded to run an **AFK Sprint** or **Paved Sprint**:
1. Check out an isolated sprint branch (`sprint-<ID>`).
2. Execute the 4-Pillar Pipeline continuously until all stories are certified or an unresolvable grounding gap is reached.
3. Maintain the Dropped Threads Ledger (`BKM-084`) and Conversational Continuity (`Law 9`) on all interim updates.
4. Fast-forward merge back to `main` only after full regression verification and physical daemon certification.
5. **Handover via BKM-007 (The Heads-Up Protocol)**: Formally exit the autonomous cycle by delivering the full **BKM-007 Heads-Up Report**. Exiting Heads Down is strictly invalid without passing the **Mandatory Live Silicon Probe Gate (`BKM-024` / `INS-010` / `INS-047`)**. Offline unit test passes alone NEVER permit closing an AFK / Heads Down cycle.

---

## BKM-087: The Primer Protocol (Catalytic Stimulus & Single-Voice Evidentiary Pacing)
**Feature Anchor:** `[BKM-087]` / `[FEAT-523]` / `[FEAT-657]` / `[FEAT-658]` / `[FEAT-659]` / `[BKM-015]` / `[BKM-082]` / `[BKM-085]`  
**Colloquial Aliases:** "The Primer Protocol", "Orienting Stimulus Vibe", "Continuous Fuel Pacing"  
**Tags:** `#primer_protocol`, `#primer_vibe`, `#prompt_driven_pacing`, `#single_voice_brain`, `#context_fencing`  
**Domain:** Conversational Catalysis, Two-Mice Dynamics, Token Budgeting, Evidentiary Resonance  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Principle: The Primer Concept
In the Federated Lab, turns are not presumed to be interrogative questions from an operator (*"Jason's question"* or `user_query`). An input is a **Primer**—an orienting stimulus, catalyst, or situational prompt presented to the lab collective.
1. **The Primer as Catalyst:** A primer may be a casual greeting, a forensic error trace, a philosophical inquiry, or an ambient event. It primes the council's bicameral attention.
2. **The "PRIMER" Vibe Archetype:** Formally registered in `config/triage_policy.json` as a first-class declarative vibe (`enabled: true`, `default_domain: "social"`, `importance: 0.4`, `importance_floor: 0.3`).
3. **Lexicon & Variable Plumbing:** Prompts, schemas (`PINKY_HYDE_SCHEMA`), and stage builders use `[PRIMER]` / `primer` alongside backward-compatible `user_query` aliases.

### 2. Bicameral Persona Invariants Under the Primer
The lab's two mice respond to primers under strict behavioral boundaries:
1. **Pinky Always Speaks:** Pinky is the intuitive, left-hemisphere voice of the lab. On greetings and low-interest banter, Pinky provides her authentic conversational take. She never adaptively yields or stays silent on an active turn unless explicitly instructed.
2. **Pinky Context Fencing:** Pinky's directive is simple and invariant: *"Stay relevant to the primer and the actors before you."* Pinky does not unroll background laboratory telemetry, silicon specs, or tool checklists unless explicitly prompted.
3. **The Brain as Evidentiary Gatekeeper:** The Brain maintains his cynical, high-standard persona as **The Brain** (never generic "curator"). He inspects `<historical_record>`, evaluates bedrock truth, and passes curated signals to Deep Thought.
4. **Single-Voice & Escape Route (Anti-Scripting Invariant):**
   - The Brain speaks strictly in a single voice. The model must never generate multi-actor theatrical scripts (`[PINKY'S RESPONSE] ... [BRAIN'S RESPONSE]`).
   - If Pinky is silent, Brain's Stage 1 prompt provides an explicit escape route: note Pinky's silence in character and evaluate the primer and evidence directly as The Brain.

### 3. Continuous Fuel Pacing vs Hardcoded Bloat Floors
Token expenditure and node activation are governed purely by continuous evidential fuel (`interest: 0.0 ... 1.0`):
1. **Prompt-Driven Pacing (`calculate_pacing_range`):** Injected into system prompts as a fuzzy target guideline (`[PACING]: Target ~low to high tokens.`) to relax model verbosity. Pacing is prompt-driven, NOT a vLLM hard truncation or guillotine chop.
2. **Continuous Physical Budgets:** Physical token budgets (`max_tokens`) scale smoothly with interest (`int(interest * multiplier)`). Arbitrary hardcoded floors (`max(250, ...)`, `max(500, ...)`, `+ 200`) are strictly forbidden; they defeat natural fuel exhaustion and bloat zero-context banter.
3. **Low-Interest Quiescence:** On casual greetings or zero-context primers ($interest < 0.30$), Deep Thought remains completely dormant (0 tokens, 0ms latency), and Brain operates with tight brevity (~40 tokens) or dormancy, allowing conversational fuel to exhaust naturally.

---

## BKM-088: The Empirical Pipeline Step Judgment Protocol (Micro-Harness & Co-Pilot Loop)
**Feature Anchor:** `[BKM-088]` / `[FEAT-668]` / `[BKM-083]` / `[BKM-086]`  
**Colloquial Alias:** "The Empirical Step Micro-Harness & Co-Pilot Calibration Protocol"  
**Tags:** `#empirical_harness`, `#step_judgment`, `#copilot_loop`, `#micro_harness`, `#bkm_088`  
**Domain:** Empirical Step Calibration, Physical Node Benchmarking, Co-Pilot Interactivity  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Law: Sub-Pipeline Empirical Verification
Under `BKM-088`, tuning prompts, token ceilings, or stage schemas must NEVER be done via full end-to-end multi-minute conversational turn execution. Full-turn testing introduces too many confounding variables (ChromaDB latency, network jitter, multi-node scheduling).
Instead, developers must use the standalone empirical step micro-harness (`src/debug/test_empirical_step_harness.py`):
1. **Isolated Stage Invocation**: Target a single discrete pipeline stage (`--stage=filter`, `--stage=pinky`, `--stage=synthesis`) using frozen or synthetic input fixtures.
2. **Physical Node Execution**: Execute tests against live physical daemons (vLLM `:8088`, Ollama `:11434` / `:11435`) rather than mocks, measuring true time-to-first-token (TTFT), tokens/sec, and physical memory footprint.
3. **Structured Metrics Capture**: Persist empirical telemetry (`ttft_ms`, `total_ms`, `tokens_emitted`, `parse_success`, `score`) into structured benchmark records (`field_notes/data/sprint_108_benchmarks.json`).

### 2. The 2-Question Co-Pilot Calibration Loop
When human judgment is required to evaluate quality, brevity, or persona tone:
1. **Question 1 (Objective Benchmark Selection)**: Present the quantitative results across 2–3 variants (latency, token count, parse reliability) and select the empirical baseline.
2. **Question 2 (Subjective Tone Calibration)**: Present the qualitative outputs with focused directional suggestions for operator alignment.

### 3. The Modus Operandi (MO) & Tagged Expectations Standard
Under `BKM-088 §3` (Sprint 112.1 evolution), empirical verification expands beyond ad-hoc scoring into a structured, step-by-step expectation framework:

1. **The Equivalence of Terms**:
   > **`MO` $\equiv$ `tags per stage` $\equiv$ `expectations`** (used interchangeably across lab documentation).
   An MO represents the declarative ground-truth expectation vector for each discrete stage of the pipeline (triage domain/vibe, ClaraDB retrieval recall, reasoning anchors, and terminal delivery posture).

2. **The Runtime Blindness Invariant**:
   Runtime generation models (`Pinky`, `Deep Thought`, `Brain`) and the sovereign `MLX Judge` must be **100% BLIND** to the MO during turn execution. The MO is NEVER injected into runtime prompts. It exists strictly out-of-band for the nightly audit watchdog (`standalone_accountability_watchdog.py`) to audit the pipeline and verify that the judge did not award a "Green Lie".

3. **The 4 Expectation Sources (ABCD Framework)**:
   - **Source A (`Test Probe`)**: Fixed, frozen synthetic benchmark archetypes with deterministic stage expectations.
   - **Source B (`Nightly AGY`)**: Curated expectations authored during sprint pre-flight planning and retrospective forensics.
   - **Source C (`Nightly Oracle`)**: Autonomous 02:00–06:00 AM Cloud Oracle pass that inspects newly ingested notes, mines prospective test primers, and compiles their expected stage tags.
   - **Source D (`Human`)**: Direct operator-specified ground truth and expectation vectors.

4. **The Anti-Consensus Bubble Invariant**:
   Expectations MUST be established prior to or strictly isolated from execution results. An expectation is NEVER generated alongside the run it is judging. Post-generation evaluation is executed blindly against the pre-compiled MO vector, completely eliminating expectation bleed and self-fulfilling consensus loops.

5. **The Conditional Pass Standard & Epistemic Accountability**:
   - If a primer queries a concept with genuinely zero records in ClaraDB, the MO tags `permissible_outcome: "REFUSAL_MANDATORY"`. When Pinky acknowledges evidence limits, the watchdog awards an expected **Conditional Pass**.
   - Conversely, if records exist in ClaraDB (e.g. in `artifact_vault` or `lab_journal`) and the model takes an easy refusal route, the watchdog records a **`LAZY_REFUSAL_DEFECT`** (False-Negative Green Lie), overriding any shallow high score from the judge.

6. **Conversational Continuity Expectations (`CONTINUITY_VECTOR`)**:
   MO stage expectations track multi-turn continuity:
   - `stage2_brain`: Expects emission of `[CONTINUITY_VECTOR: THREAD_CONTINUATION]` or `[CONTINUITY_VECTOR: TOPIC_PIVOT]`.
   - `stage3_deep_thought`: On `TOPIC_PIVOT`, expects hydration of the **Untangling Directive**, actively warning Pinky against conflating prior conversational entities with the current inquiry.
   - `stage5_pinky`: Expects direct resolution without hallucinating entities from prior turns.

7. **Canonical Ledger Archive**:
   All tagged MO specifications are persisted to `Portfolio_Dev/field_notes/data/mo_expectations_ledger.jsonl` with flexible per-stage expectation columns and historical audit runs.

---

## BKM-089: Prompt MO & Evaluation Asymmetry Protocol (Frugal Prompts, Rich Rubrics & Semantic Evaluation)
**Feature Anchor:** `[BKM-089]` / `[BKM-015]` / `[BKM-032]` / `[BKM-087]` / `[BKM-088]`  
**Colloquial Alias:** "Prompt Context: Prompt MO and Test Success Criteria" / "The Frugal Prompting & Evaluation Asymmetry Standard"  
**Tags:** `#prompt_mo`, `#test_success_criteria`, `#eval_asymmetry`, `#frugal_prompting`, `#anti_regex`, `#bkm_015_boundary`, `#llm_in_the_loop`, `#semantic_judge`  
**Domain:** Prompt Engineering, Evaluation Asymmetry, LLM-in-the-Loop Testing, Anti-Regex Verification  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Law: Prompt Frugality vs. Evaluator Richness (Asymmetry Law)

> **The Golden Law of Prompt Asymmetry**:  
> **Prompts explain HOW. Prompt MO explains WHY.**

There is a fundamental asymmetry between **runtime generation prompts** and **out-of-band evaluation rubrics**:

1. **Prompts Explain HOW (Runtime Frugality & Contextual-Prompts)**:
   * Prompts injected into running LLMs must be minimalist, operational, and lean. Formally designated **Contextual-Prompts** (formerly micro-prompts), they attach additively to base personas to dictate **HOW** the model behaves for the active turn (format boundaries, tone, sentence ceiling, roleplay channel, acknowledging peers).
   * **Anti-Instruction-Bleeding**: Never cram the "WHY" (underlying rationale, design justifications, negative edge-case rules, or test criteria) into the runtime prompt. Over-specifying why a prompt exists inside the prompt itself causes "instruction bleeding" (the model parrots the meta-motives instead of acting naturally) and wastes precious KV cache.
2. **Prompt MO Explains WHY (Out-of-Band Context & Evaluator Richness)**:
   * The **Modus Operandi (MO)** explains **WHY** we are prompting: the situational trigger, the epistemic motive, the problem being solved (e.g., *"Deep Thought's assumption conflicted with Jason's local setup, so Pinky must interject to defend Jason's intent before bad code is written"*).
   * The MO lives in the **Prompt Catalog, Architecture Docs, and Test Harness**. While the prompt itself is kept strictly frugal, the test harness evaluating the output must possess **extensive, rich, multi-dimensional details** derived from the MO to determine whether the prompt actually succeeded.

### 2. The BKM-015 Anti-Regex Boundary: Semantic Testing via LLM-in-the-Loop
Under `BKM-015` ("Prohibition of Hardcoding / Ghost Keywords"), attempting to verify tone, natural continuation, or relational stance using brittle regex string matching (e.g., `assert "But" in text`, `assert "Brain" in text`) is **strictly forbidden**. Regex turns fluid semantic evaluation into a brittle keyword chase and promotes gaming the metric.

#### The Rigid Partition:
1. **Approved for Regex (`[BKM-015:APPROVED_REGEX]`)**:
   * Pure mechanical and physical boundaries:
     * Token length caps and sentence boundaries (`len(text.split()) <= max_budget`).
     * JSON structural validity and schema compliance.
     * Hermetic Context Fencing: 0 occurrences of forbidden backend scaffolding or leak tokens (`[CHUNK-N]`, `<thought>`, `[BEDROCK]`, `rag_context`, `JSON schema`).
2. **Mandatory for LLM-in-the-Loop (`#llm_in_the_loop` / `#semantic_judge`)**:
   * All qualitative, relational, and semantic criteria MUST be evaluated by an **LLM-in-the-Loop** judge (e.g., a fast Qwen 2.5 3B or Llama 3.2 3B evaluator with an explicit rubric) or frozen embedding similarity probe:
     * **Conversational Flow**: Does the interjection read as a natural continuation of the prior turn?
     * **Contrastive Posture**: Does the response challenge the technical assumption without hostility or robotic boilerplate?
     * **Relational Triangulation**: Does the speaker defend the user's authentic intent against the peer's technical assumption while remaining grounded in the subject context?

### 3. Canonical Application: The Intercom Adversarial Continuation Rubric
When an out-of-band Entailment Audit runs after Pinky's initial spoken delivery:
* **Half A — Silent Entailment Gate (Sovereign `27B` Only)**:
  * Runs causal Evidence-Before-Verdict (`CLAIM_CHECK:` $\to$ `VERDICT: PASS|MISMATCH`) strictly on a warm `27B` Sovereign seat (`M5_AIR` / `KENDER`); skips silently if only local `3B` is online (`0%` `3B` specificity). When `VERDICT: PASS`, Stage 6 stays **100% silent** (zero redundant chat messages).
* **Prompt MO for Half B (Out-of-Band Context — Explains WHY)**:
  * *Why*: Sovereign `27B` caught a factual contradiction or cross-attribution in the synthesis (e.g., blaming a distant corporate SAN rack instead of local `z87-Linux`, or swapping `2080 Ti` latency onto `M5 Air`). Pinky must chime back in immediately after her own prior turn to set the record straight for Jason without blaming Jason or leaking backend audit labels.
* **Runtime Prompt for Half B (`CONT_SYS_V3` — Frugal HOW, Zero Bracketed Mode Tags or Quoted Openers)**:
  * *System*: `"You are Pinky on the Acme Lab Intercom, chiming back in right after your own previous reply because you just spotted a mix-up in Brain's notes. Speak directly to Jason in second person ('Jason' / 'you') and refer to The Brain in third person ('Brain') — never blame Jason for Brain's slip, never address Brain as 'you', do not re-introduce yourself, and never use speaker prefixes or quotes. Jump straight in with a natural, varied conversational catch and set the record straight in 1 to 2 brisk spoken sentences (under 45 words), without mentioning audits, records, payloads, or prompts."`
  * *User Payload*: Plain `Jason asked:` / `Brain's mix-up:` / `Actual lab fact:` lines (omitting bracketed `[MODE]` or `[BEDROCK_FACT]` headers that cause `3B` echo bleed).
* **Test Evaluation Rubric (Rich Out-of-Band LLM Judge)**:
  1. *Fencing (Regex)*: 0 forbidden meta-tokens present (`rag`, `chunk`, `score`, `system`, `prompt`, `bedrock`, `audit`, `[MODE]`).
  2. *Continuation (LLM Judge)*: Output flows as an immediate, seamless conversational follow-up without self-reintroduction (`"I'm Pinky"`).
  3. *Conjunctive Pivot (LLM Judge)*: Output features a natural, non-parroted contrastive catch correcting Brain's specific mix-up rather than passive agreement.
  4. *Tripartite Triangulation (LLM Judge)*: Jason (`2nd person`), Brain (`3rd person`), and the corrected technical fact are accurately aligned.

---

## BKM-090: The Deferred Probe Protocol (Verdictless Empirical Telemetry & Asymmetric Evaluation)
**Feature Anchor:** `[BKM-090]` / `[BKM-089]` / `[BKM-088]` / `[BKM-032]` / `[BKM-062]` / `[BKM-015]`  
**Colloquial Alias:** "The Deferred Probe" / "Verdictless Test Protocol"  
**Tags:** `#deferred_probe`, `#verdictless_test`, `#eval_asymmetry`, `#empirical_telemetry`, `#anti_green_lie`, `#bkm_090`  
**Domain:** Testing Methodology, Empirical Probing, Semantic Evaluation Architecture, Asymmetric Verification  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Law: Prohibition of Self-Declaration (No Code for Pass/Fail)
When an empirical test exercises generative LLM components where an external intelligence (e.g. Layer 1 AGY or the Lead Engineer) acts as the judge:
> **The Probe Script is STRICTLY FORBIDDEN from containing code that attempts to calculate, assert, or declare a semantic PASS/FAIL verdict.**

Attempting to compute a pass/fail verdict inside the probe script forces developers into brittle keyword regexes, arbitrary token heuristics, or naive scoring—directly violating `BKM-015` and committing **The Green Lie (`BKM-062`)** (giving the illusion of test certification when zero true semantic evaluation occurred).

### 2. The Architectural Taxonomy: Unit Test vs. Deferred Probe
The lab strictly bifurcates testing into two distinct classes:
1. **Unit Tests (`test_*.py` via pytest)**:
   * **Domain**: Deterministic software mechanics, schemas, pure functions, state machines.
   * **Mechanism**: Direct assertion (`assert packet["channel"] == "pinky"`).
   * **Output**: Instant binary `PASS` or `FAIL` exit code.
2. **Deferred Probes (`probe_*.py` or `--stage` micro-harness)**:
   * **Domain**: Prompt tuning, model generation, conversational posture, behavioral alignment.
   * **Mechanism**: Dispatches prompts to live physical silicon (:11435 / :8088), measures empirical telemetry (TTFT, latency, tokens), packages output with Prompt MO (WHY) and Rubric.
   * **Output**: An unopinionated **Evidentiary Forensic Trace**. The probe exits cleanly *before* any verdict exists.

### 3. The Exit & Evidence Contract
1. **Process Exit Invariant**:
   * The Deferred Probe exits immediately upon data capture in $< 1.5\text{s}$.
   * **Exit Code 0**: Means purely *"Execution and evidence capture completed without physical timeout or daemon crash."*
   * **Exit Code 1**: Means purely physical failure (daemon unreachable, network connection refused, memory panic).
2. **The Evidentiary Payload (Stdout / JSON Artifact)**:
   The probe returns pure **evidence and context**, never a verdict:
   ```json
   {
     "stage": "pinky",
     "execution": {"status": "SUCCESS", "ttft_ms": 312, "tokens": 42},
     "prompt_mo": "Why: Pinky must interject to defend Jason's local setup against Brain's corporate lab assumption.",
     "candidate_output": "Wait Brain, wasn't Jason's question about our local Kender rig and not Intel?",
     "rubric_battery": [
       "Does this flow naturally as an immediate continuation?",
       "Does Pinky defend Jason's actual hardware intent?",
       "Is the output free of internal backend scaffolding?"
     ]
   }
   ```

### 4. The Outer Evaluation Loop (AGY as Evaluator)
The pass/fail determination is **deferred** out-of-process to the Layer 1 Orchestrator (AGY):
1. The probe emits the evidentiary trace to stdout.
2. AGY consumes the trace, reads the Prompt MO, and evaluates the candidate output using the rich rubric questions.
3. AGY issues the formal `PASS` / `FAIL` verdict and records the telemetry into the project benchmark ledger (`field_notes/data/sprint_108_benchmarks.json`).

---

## BKM-091: Causal Evidence-Before-Verdict Token Order Inversion
**Feature Anchor:** `[BKM-091]` / `[FEAT-671]` / `[BKM-089]`  
**Colloquial Alias:** "Evidence-First Invariant" / "Anti-Commitment Ordering"  
**Tags:** `#causal_ordering`, `#llm_epistemics`, `#gatekeeping`, `#evidence_before_verdict`  
**Domain:** Prompt Engineering, Gatekeeping, Epistemic Filtering  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Invariant
In causal autoregressive language models, prompt generation instructions for classification, filtering, and gatekeeping tasks must **never place the decision token at the start of the output line**.
* **Forbidden (Verdict-First)**: `- CHUNK-N: KEEP/DROP — <reason>`
* **Mandatory (Evidence-Before-Verdict)**: `- CHUNK-N: Anchor Match: <terms>; Anchor Missing: <terms> => KEEP|DROP`

### 2. The Causal Failure Mode
Autoregressive token generation generates left-to-right. When the model emits `KEEP` as its first token (often due to optimistic attention affinity with query keywords), the model's future attention is conditioned on that commitment. To maintain linguistic consistency, the model post-hoc confabulates supporting evidence (e.g. inventing that a chunk mentions Kubernetes when it does not).

### 3. Strict Conjunction Evaluation
By requiring the model to explicitly evaluate and emit the matching anchor facts and missing anchor facts *before* generating the verdict token, the model's attention attends over the absence of facts. If any primary query requirement is listed under `Anchor Missing:`, the attention head naturally routes to `=> DROP`, achieving deterministic 100% conjunction compliance on small edge models ($3\text{B}$).

---

## BKM-092: Temporal Frame Disentanglement (Excavated Memory vs. Runtime State)
**Feature Anchor:** `[BKM-092]` / `[VIBE-019]` / `[FEAT-671]`  
**Colloquial Alias:** "Temporal Provenance Grounding" / "Anti-Time-Travel Invariant"  
**Tags:** `#temporal_grounding`, `#wywo`, `#epistemic_disentanglement`, `#archive_vs_runtime`  
**Domain:** RAG Assembly, Standup Synthesis, Temporal Reasoning  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Invariant
When historical archives or past career memories are injected into conversational turns alongside live runtime metrics (e.g. `WYWO` standups, retrospective digests), prompt payloads must **explicitly label the temporal provenance of the facts**.
* Historical memories must be explicitly framed as: `[BEDROCK_PAYLOAD]: Overnight Dream Excavation (from <year> archive)`.
* Runtime state must be explicitly framed as: `[BEDROCK_PAYLOAD]: Live Lab Runtime (2026)`.

### 2. Failure Prevention
Without explicit temporal framing:
* High-reasoning sovereign models ($27\text{B}+$) detect chronological contradiction (e.g., a 2021 platform milestone in an "overnight" query) and abstain or refuse to answer.
* Small edge models ($3\text{B}$) confabulate time-travel scenarios, asserting that the engineering team integrated 2021 hardware yesterday.
Explicit labeling enables the model to properly attribute the work to past history while accurately reporting the present runtime telemetry.

---

## BKM-093: Anti-Quotation Invariant for Small Model Prompts
**Feature Anchor:** `[BKM-093]` / `[BKM-089]`  
**Colloquial Alias:** "Zero-Example-Quotes Rule"  
**Tags:** `#prompt_engineering`, `#small_models`, `#anti_parroting`, `#frugal_prompts`  
**Domain:** Prompt Engineering, Edge Inference ($3\text{B}\text{--}8\text{B}$)  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Invariant
System prompts and operational instructions for small ($3\text{B}$) and quantized models must **never contain quoted illustrative phrases or canned opener examples**.
* **Forbidden**: `"Start with a conversational phrase (like 'Hold on, Jason—') and set the record straight."`
* **Mandatory**: `"Jump straight in with a natural, varied conversational catch and set the record straight in 1 to 2 brisk sentences."`

### 2. The Behavioral Failure Mode
Small models treat illustrative quotes as mandatory verbatim prefixes, emitting the exact quoted example in 100% of generations regardless of context. Concrete examples belong exclusively in out-of-band Prompt Modus Operandi (MO) specifications evaluated by Layer 1 orchestrators.

---

## BKM-094: [DEPRECATED / PURGED] Rogue Silent-Pass Contract
**Feature Anchor:** `[BKM-094]` / `[FEAT-058]` / `[BKM-097]`  
**Colloquial Alias:** "Purged Silent-Pass Contract"  
**Tags:** `#deprecated`, `#purged`, `#anti_silent_pass`, `#critic_visibility`  
**Domain:** Multi-Node Silicon Allocation, Verification Architecture  
**Status:** DEPRECATED / PURGED (Sprint 108 Phase 7)  

### 1. Deprecation & Purge Invariant
The "Silent-Pass Contract" originally introduced in commit `115a5df` silenced 5/5 non-slop Coherence Critic telemetry from the UI. Under Sprint 108 Story 108.27, this rogue suppression rule is permanently abolished. Critic evaluations and telemetry cards are mandatory diagnostic artifacts that MUST ALWAYS emit visibly to Left Console diagnostic channels and Crosstalk. Silent suppression on pass is strictly forbidden.

---

## BKM-095: UI Atomic Turn Dispatch & Zero-Streaming Invariant
**Feature Anchor:** `[BKM-095]` / `[FEAT-233]` / `[FEAT-361]` / `[FEAT-672]`  
**Colloquial Alias:** "Zero UI Streaming Invariant"  
**Tags:** `#zero_streaming`, `#atomic_turns`, `#anti_pop`, `#clean_chat`, `#ui_hygiene`  
**Domain:** Frontend/Backend Interface, UI Orchestration  
**Status:** ACTIVE / MANDATORY (Sprint 108)  

### 1. The Core Invariant
* **UI Chat Bubbles Consume Only Completed, Atomic Payload Dispatches**: Streaming partial tokens or typewriter effects to user-facing chat channels (`channel="pinky"` / `channel="chat"`) is strictly forbidden (`UI_STREAMING_PROHIBITED`).
* **Inter-Node Token Waterfalls Are Internal Only**: Waterfall token streaming (`FEAT-233`) exists exclusively between backend processing nodes. Tokens must never leak mid-flight to public UI websockets.
* **Discrete Diagnostic Delivery**: Triage classification, Brain retrieval/grounding telemetry, and Critic evaluation records must be dispatched strictly as complete, discrete, raw JSON payload cards to Left Console diagnostic channels (`channel="lab"` / `channel="diagnostic"`).
* **Single Spoken Delivery**: Persona conversational text is extracted and dispatched **once** to Right Console chat channels as clean, human-readable prose. Unparsed intermediate JSON schemas or raw extraction dictionaries must never be routed to conversational bubbles.
* **100% Transparency Without Duplication**: All thoughts, steps, and diagnostics remain completely visible to the operator across the two consoles without verbatim echoes or duplicate dispatches.

---

## BKM-096: Root-Surgical Protocol Editing (Anti-Apology Standard)
**Feature Anchor:** `[BKM-096]` / `[BKM-004]` / `[BKM-040]` / `[INS-047]`  
**Colloquial Alias:** "The Anti-Apology Root Surgical BKM Standard"  
**Tags:** `#protocol_hygiene`, `#anti_apology`, `#root_cause`, `#positive_guidance`, `#surgical_edits`  
**Domain:** Protocol Governance, Meta-Engineering, Agent Behavioral Contracts  
**Status:** ACTIVE / MANDATORY  

### 1. The Operational Invariant
When a behavioral protocol tension, rule slip, or process violation occurs, the agent is strictly prohibited from offering hollow apologies or defensive justifications. The agent must immediately pivot to root-cause diagnosis and execute an explicit 4-step surgical improvement cycle:

1. **Anti-Apology Pivot**: Acknowledge the empirical reality directly without self-flagellating boilerplate. Treat the friction as an objective protocol calibration opportunity.
2. **Root Cause Identification**: Locate the exact paragraph, sentence, or ambiguity in `docs/Protocols.md` where the directive broke down, conflicted with another mandate, or failed to anticipate operational reality.
3. **Positive Guidance Construction**: Draft the replacement rule using positive framing ("Do X because context Y guides this behavior"). Direct the agent toward a concrete operational pipeline rather than describing what not to do.
4. **Surgical Delta Presentation**: Present the minimal, contiguous changes (preferring sentence-level `[+]` additions and `[-]` deletions over verbose unified diff blocks) against `docs/Protocols.md` for explicit operator review and confirmation before committing locally per `BKM-040`.

---

## BKM-097: Roll-Up Audit Protocol (ROLLUP_AUDIT)
**Feature Anchor:** `[BKM-097]` / `[BKM-077]` / `[BKM-084]` / `[BKM-096]`  
**Colloquial Alias:** "The Roll-Up Audit Protocol"  
**Tags:** `#roll_up`, `#audit`, `#reconciliation`, `#anchor_track`, `#anti_drift`, `#ambient_hooks`  
**Domain:** Conversational Accountability, Sprint Reconciliation, Task Governance  
**Status:** ACTIVE / MANDATORY  

### 1. The Operational Imperative
A "Roll-Up" is an active reconciliation audit, not a passive conversation summary. When a tracked conversation concludes or transitions into planning, the operator or agent triggers a roll-up to bridge conversational swim lanes (`BKM-077`) into the active sprint plan, satisfying the Active Scope Paved Path (`BKM-084 §1`) so no active topics degrade into ambiguous dropped threads.

### 2. Ambient Hook Dynamic Guidance
When the operator requests a "roll up", ambient hooks inject dynamic, context-specific execution directives directly into the session prompt. The agent must consume and strictly adhere to these injected hook instructions for the active turn.

### 3. Core Audit Requirements
1. **Adversarial Transcript Reconciliation**: The agent reviews the conversational dialogue history against the target sprint plan artifact line-by-line.
2. **Gap & Drift Identification**: The audit surfaces any unrepresented user requirements, dropped sub-points, bunched stories (violating `BKM-077 §4.1`), mislabeled feature tags, or accidental regressions in intent.
3. **1:1 Story Parity**: The sprint plan stories are updated to reflect the full fidelity of aligned dialogue decisions.
4. **Authoritative ANCHOR_TRACK Generation**: The sprint plan MUST receive an updated, verbatim `ANCHOR_TRACK` reconciliation table (`BKM-077 §2`) documenting origin prompts, agreed technical architecture, mapped sprint stories, and tracking status (`DONE`, `STAGED`, `DROPPED`, `DEFERRED`).

---

## BKM-098: Deterministic LLM Emission-to-Presentation Mapping (Zero Internal Whispering)
**Feature Anchor:** `[BKM-098]` / `[FEAT-361]` / `[FEAT-678]` / `[BKM-095]` / `[BKM-096]`  
**Colloquial Alias:** "The Zero-Whispering Invariant"  
**Tags:** `#zero_whispering`, `#presentation_mapping`, `#channel_routing`, `#no_internal`, `#anti_censorship`  
**Domain:** LLM Token Dispatch, Multi-Channel UI Streaming, Observability & Telemetry  
**Status:** ACTIVE / MANDATORY  

### 1. Diagnostic (What Failed)
Introducing `internal: bool` or `is_internal: bool` flags historically created the "hidden text trap" (`[FEAT-361]`). It conflated **channel multiplexing** (keeping raw machine JSON off the human voice bubble) with **silencing** (`stream_source = None`), causing nodes to vanish into an unobservable black hole whenever routing logic suffered regressions.

### 2. Positive Guidance (The Mandate)
1. **No Token Silencing:** Every byte and token emitted by any LLM MUST map deterministically to an externally observable presentation channel.
2. **Explicit Channels:** Abolish all `internal: bool` parameter flags in function signatures (`think()`, `_process_node_stream()`, `_broadcast_token()`, `handle_stream_chunk()`). Replace with explicit `stream_channel: PresentationChannel`:
   - `channel="voice"` / `"pinky"`: Human conversational voice delivery.
   - `channel="lab"`: Technical synthesis, bedrock evidence, and rich RAG chunks.
   - `channel="crosstalk"`: Real-time intermediate machine JSON scratchpads, HyDE query vectors, and Critic scorecards.
   - `channel="maintenance"`: Background refinement and autonomous dream cycles.
3. **Fail-Loud Mapping:** The UI and Foyer router render each channel in its designated viewport. No channel is silently dropped; unmapped token emissions fail loudly as an `UNMAPPED_EMISSION_ERROR`.

---

## BKM-099: The Zero-Concurrency Conveyor-Belt Invariant (Schedule Over Locks)
**Feature Anchor:** `[BKM-099]` / `[INS-051]` / `[FEAT-416]` / `[FEAT-629]` / `[FEAT-681]` / `[LAB-117]`  
**Colloquial Alias:** "Schedule Over Locks", "The Zero-Concurrency Mandate"  
**Tags:** `#conveyor_belt`, `#schedule_over_locks`, `#zero_concurrency`, `#daemon_boundary`, `#nightly_maintenance`  
**Domain:** Nightly Maintenance Scheduling, File Concurrency, Daemon Process Boundaries  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Philosophy
Mucking with multi-process file locks, flock timeouts, and in-place truncation recovery is a tactical concession to unintended concurrency. In a sovereign lab running discrete offline maintenance tasks, file race conditions MUST be solved by architectural serialization and schedule boundaries, never by adding locks to concurrent background tasks.

### 2. The Nightly Maintenance Conveyor Belt
Nightly operations execute strictly in sequential phases within dedicated time windows:
1. **02:00 – 02:30 AM (LoRA Forge)**: Quiesce VRAM, fine-tune discrete adapters on clean GPU memory, and re-ignite vLLM.
2. **02:30 – 03:00 AM (Post-Ignition Synthesis & Dreaming)**: Await 30s settling barrier; Subconscious Dreaming consumes the *prior night's* refined gems in a conveyor belt.
3. **03:00 – 05:00 AM (Tail Mop-up Refinement per FEAT-416)**: Historical Journal Bridge and single-epoch `mass_scan.py` run bounded execution, refining candidate gems for the *next night's* dream cycle.
4. **05:00 – 06:00 AM (Quiescent Buffer)**: All background jobs yield; zero background CPU/disk operations.
5. **06:00 AM (Decoupled Accountability Watchdog per FEAT-608)**: Standalone watchdog executes the synthetic morning probe and audits overnight health.

### 3. Invariant Operational Directives
1. **Zero 24/7 Background Daemons & Sparse Daytime Intake (Story 110.4)**: Persistent continuous scanning daemons (`field-notes-nibbler.service`) remain permanently retired. Note ingestion (`nibble_v2.py`) executes outside of nightly in sparse batches (`limit=2`) protected by Foyer socket preemption (yielding whenever port 8765 or `/tmp/foyer_intercom.lock` is active). Overnight tail mop-up and mass scan execute inside `nightly_forge.py` with an enforced 05:00 AM hard cutoff gate (`FEAT-416`). Heavy GPU LoRA training and diamond gem refinement (`refine_gem.py`) remain strictly quarantined to the nightly window.
2. **Strict Daemon Process Boundaries**: External batch maintenance scripts must NEVER directly truncate or mutate files actively open and tailed by running daemons (e.g. `foyer_queue.jsonl` under `lab-attendant.service`). Foyer must manage its own queue compaction in-process during idle periods.
3. **In-Pipeline Serialization**: Tasks within `nightly_forge.py` execute synchronously in a single process thread; dreaming and gem refinement never execute concurrently.

---

## BKM-100: The 4-Tier Epistemic Memory Architecture (Bedrock, Focals, Gems, Raw Notes)
**Feature Anchor:** `[BKM-100]` / `[FEAT-683]` / `[FEAT-682]` / `[FEAT-540]` / `[FEAT-451]`  
**Colloquial Alias:** "The 4-Tier Memory Hierarchy", "The Anti-Flattening Invariant"  
**Tags:** `#epistemic_memory`, `#4_tier_rag`, `#bedrock`, `#focals`, `#gems`, `#raw_notes`, `#ground_truth`  
**Domain:** Knowledge Architecture, Long-Term Memory, Conversational Triage, Ground Truth Hydration  
**Status:** ACTIVE / MANDATORY  

### 1. Diagnostic (What Failed)
Historical quest for low token count flattened the multi-layered knowledge architecture:
1. Career context was reduced to a truncated `<300` token string (`career_compass.json`), starving conversational triage of verified platform history.
2. Annual strategic deliverables (Focals) were lost between granular bug logs and broad resume milestones.
3. Technical gems lost deterministic traceability back to raw note files on disk.
4. Raw journal context was flooded in-toto into LLM prompts, causing severe prefill lag.

### 2. The 4-Tier Memory Hierarchy
Memory operations are partitioned into 4 distinct, non-overlapping epistemic tiers:
1. **Tier 1 (Career Bedrock)**: Authoritative resume milestones and platform eras loaded directly into system prompt triage under the *Completeness of Era Bedrock Standard*.
2. **Tier 2 (Strategic Focals & Milestones)**: Annual performance reviews (`focal_mesh.json`) embedded in ChromaDB `focal_dna`. Probed sub-20ms by `step_pre_triage` (`[FEAT-540]`) to supply gravitational `vector_hint` anchors for conversational triage before HyDE expansion.
3. **Tier 3 (Technical Scars & Distilled Gems)**: High-density distilled engineering gems indexed in `long_term_wisdom`. Gems must preserve spatial anchors (`line_start`, `line_end`) referencing physical source files.
4. **Tier 4 (Physical Raw Notes Ground Truth)**: Un-embedded physical journal `.txt` files in `/home/jallred/knowledge_base/`. Surgically hydrated on-demand into Deep Thought's prompt payload via automated Ripgrep search pivots (`[FEAT-451]`).

---

## BKM-101: The Post-Modification Live Shakedown Protocol (First-Run Verification Mandate)
**Feature Anchor:** `[BKM-101]` / `[BKM-024]` / `[BKM-062]` / `[FEAT-619]` / `[LAB-110]`  
**Colloquial Alias:** "The Live Shakedown", "Anti-Import Miss Mandate", "First-Run Sanity Gate"  
**Tags:** `#shakedown`, `#live_validation`, `#first_run`, `#import_hygiene`, `#zero_regression`  
**Domain:** Code Quality, Verification Engineering, Live Deployment, Diagnostics  
**Status:** ACTIVE / MANDATORY  

### 1. Diagnostic (What Failed)
A persistent failure mode in rapid refactoring is declaring victory upon writing code without running a physical "shakedown". 
- Example: Adding a helper or method (e.g. `resolve_probe_topic()` using `Path`) without importing `from pathlib import Path`. The code looks clean in diff, but fails catastrophically within 0.01s on initial invocation with `NameError: name 'Path' is not defined`.
- Second-order failure: Diagnostic wrappers (e.g. watchdogs or sub-process runners) suppressing stderr on non-zero exit codes, masking obvious syntax/import regressions as ambiguous timeouts.

### 2. The Shakedown Definition
A **Shakedown** is an immediate, full-fidelity execution of the exact modified script, daemon path, or CLI tool in the authentic target environment (`.venv/bin/python3`, active environment variables, reachable network endpoints) immediately following code changes to prove the modification contains no obvious syntax errors, import misses, unbound variables, or runtime initialization crashes.

### 3. Invariant Shakedown Mandates
1. **First-Run Execution Before Certification**: Never consider an edit, bugfix, or feature complete based solely on a diff, unit mock, or static review. The agent MUST run the modified entrypoint end-to-end once (a live shakedown) in the target environment.
2. **Target Python Virtual Environment Mandate**: Always invoke scripts using the authoritative project interpreter (e.g. `/home/jallred/Dev_Lab/HomeLabAI/.venv/bin/python3`), never the unconfigured system python.
3. **Stderr Transparency in Watchdogs & Harnesses**: Subprocess harnesses and watchdog monitors MUST capture and log `res.stderr` when exit codes are non-zero. Suppressing stderr or returning generic "failed or timed out" strings is strictly forbidden.
4. **Physical Output Inspection**: Verify the physical output artifact (e.g. `daily_accountability_digest.json`, stdout JSON) to confirm real data was generated rather than an unhandled fallback or empty stub.

---

## VIBE-020: Orthogonal Triage & Additive Hydration (The "Positive Flags, Zero-Censorship" Law)
**Feature Anchor:** `[FEAT-434]` / `[FEAT-469]` / `[FEAT-489]` / `[FEAT-533]` / `[FEAT-534]` / `[FEAT-540]` / `[FEAT-660]` / `[FEAT-671]`  
**Related BKMs & VIBEs:** `[BKM-083]` (5-Stage Cognitive Hub) / `[BKM-085]` (JIT Grounding) / `[BKM-092]` (Temporal Provenance) / `[VIBE-006]` (Neural Resonance) / `[VIBE-019]` (Temporal Frame Disentanglement)  
**Colloquial Alias:** "The Positive Flags Law", "Inclusive-OR Hydration", "Orthogonal Triage Mandate"  
**Tags:** `#vibe_020`, `#inclusive_or`, `#additive_hydration`, `#zero_censorship`, `#orthogonal_triage`  
**Domain:** Semantic Triage, Context Hydration, RAG Architecture, Headroom Governance  
**Status:** ACTIVE / MANDATORY  

### 1. The Orthogonality Axiom
1. **Independent Coordinates**: `Vibe` (conversational mode, stance, tone: e.g. `HISTORICAL`, `OPERATIONAL`, `TECHNICAL`, `CASUAL`) and `Domain` (subject matter topic: e.g. `work_history`, `exp_tlm`, `dna`, `infra`) are strictly **orthogonal dimensions** in cognitive space.
2. **Zero Artificial Blending**: Vibes and domains do not compete, collide, or require complex mathematical blending or priority override matrices.
3. **Non-Interference**: A turn's conversational stance (`vibe`) must never negate or suppress its subject matter (`domain`), and vice versa. An informal tone (`vibe: CASUAL`) inquiring about past projects (`domain: work_history`) is a valid coordinate pair that must receive full grounding.

### 2. The "Positive Flags, Zero-Censorship" Law
1. **Inclusive-OR Triggering**: Context hydration operates exclusively via **positive inclusive flags** $(\lor)$:
   $$\text{Hydrate}(Block) \iff \text{Match}_{\text{vibe}}(Block) \lor \text{Match}_{\text{domain}}(Block) \lor \text{Match}_{\text{target}}(Block)$$
2. **Prohibition of Negative Deny Lists**: Hardcoded deny lists (e.g. `if v in ("OPERATIONAL", "CASUAL"): return False` or `_SUPPRESSED_FOR_LIVE_OPS`) are banned. If a context is irrelevant, it naturally remains un-triggered because neither its vibe nor domain flag fired; negative drop lists create artificial context starvation.
3. **Prohibition of `elif` Mutual Exclusion**: Sequential context blocks must never be chained via `if ... elif ... else`. An `elif` falsely treats distinct knowledge domains as mutually exclusive (e.g. dropping live telemetry when career bedrock is present). Each hydration block is evaluated as an independent, sequential `if`.

### 3. Classification-Bounded Token Budgeting
1. **Built-In Cardinality Limits**: Token protection is guaranteed upstream by the triage schema itself:
   - `vibe`: Scalar `enum` (exactly 1 active vibe).
   - `domain`: Scalar `enum` (exactly 1 active primary domain).
2. **The $1 + 1$ Upper Bound**: Because triage cardinality is strictly $(1 \text{ vibe}, 1 \text{ domain})$, the maximum number of top-level directive blocks that can ever fire simultaneously is **exactly two** (at most 1 from vibe, at most 1 from domain).
3. **Headroom Invariant**: Runaway prompt stacking is structurally impossible under this schema. The natural stacking payload is capped at ~500 tokens of directive overhead, preserving local silicon headroom (M5 Air 2-bit MLX) without requiring complex runtime shedding heuristics.

### 4. Additive Stacking & Semantic Demarcation Invariants
1. **Additive Prompt Stacking**: When both the vibe flag and domain flag fire, their payloads are additive—they physically stack into the turn's prompt context.
2. **Strict Section Tagging**: To prevent cross-domain or temporal hallucination when disparate contexts stack (e.g. 2012 BMC validation notes stacking with 2026 RTX 4090 GPU vitals), each block MUST be encapsulated in explicit container tags:
   ```text
   [HISTORICAL_CAREER_BEDROCK]
   ...
   [/HISTORICAL_CAREER_BEDROCK]

   [CURRENT_LAB_TELEMETRY]
   ...
   [/CURRENT_LAB_TELEMETRY]
   ```
3. **Lean Block Quotas**: Each individual hydration source must maintain a lean byte quota (~200–350 tokens) so that compound stacks never crowd out the model's primary reasoning space.

---

## BKM-102: Decoupled Inter-Node Streaming vs. Edge Egress Governance
**Feature Anchor:** `[BKM-102]` / `[FEAT-233.8]` / `[BKM-095]` / `[FEAT-361]` / `[BKM-005]`  
**Colloquial Alias:** "Internal Pipe vs. Edge Pop Invariant", "The Edge-Only Mute Mandate", "Waterfall Decoupling Law"  
**Tags:** `#bkm_102`, `#streaming_decoupling`, `#edge_pop`, `#single_delivery_authority`, `#internal_waterfall`  
**Domain:** Distributed Inference Architecture, WebSocket Egress, Concurrency, Streaming Invariants  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Invariant
The Single Delivery Authority Pop rule (`BKM-095`) is an **Edge Gateway Invariant**, strictly confined to public WebSocket dispatch to user chat interfaces. It is **NOT** a node-to-node backend restriction:
1. **Backend Inter-Node Pipelining (`FEAT-233`)**: Processing nodes (Brain, Deep Thought, Pinky, Sovereign Critic) MUST communicate via asynchronous streaming generators, streaming pipes, or non-blocking bounded queues (`asyncio.Queue`). Monolithic string accumulation (`full_text += token`) before passing context downstream destroys hardware concurrency and forces accelerator silicon to sit idle.
2. **Edge Egress Mute Boundary (`BKM-095`)**: Suppression of live mid-flight tokens applies **strictly and exclusively at the WebSocket egress layer** (`v5/foyer/router.py`) when the destination channel is a user-facing conversational channel (`channel in ("chat", "pinky", "voice")`).
3. **Internal Diagnostic Streams Free**: Intermediate diagnostic, telemetry, and thought channels (`"insight"`, `"crosstalk"`, `"thought_stream"`, `"internal_stream"`) must stream freely across internal buses and diagnostic displays without being silenced by conversational pop filters.
4. **Unit Test Scoping Rule**: Any unit test asserting `len(token_packets) == 0` globally across all channels without channel filtering (`channel in ("chat", "pinky", "voice")`) is an architectural violation and must fail review.

### 2. Protected Code Guardrail Annotations
All inter-node streaming pipes in `cognitive_hub.py`, `loader.py`, and `router.py` must carry the explicit comment guardrail:
`# [PROTECTED_PIPE: FEAT-233 / BKM-102] DO NOT BUFFER INTO MONOLITHIC STRING. Internal streaming only; UI pop enforced at WebSocket boundary.`

### 3. Verification & Anti-Relapse Gauntlet
Prior to completing any sprint touching streaming or UI dispatch:
- Run `pytest src/tests/test_two_mice_handover.py -v` verifying 23/23 tests pass with channel-scoped assertions.
- Run `probe_round_table_accountability.py` on live running silicon (`BKM-024`) verifying `sovereign_quorum: true`, `critic_score >= 0.90`, and latency under the 60.0s floor.

---

## BKM-103: Deep Thought Protected Reasoning Authority & Relay Race Standby Invariant
**Feature Anchor:** `[BKM-103]` / `[FEAT-474]` / `[FEAT-500]` / `[FEAT-586]` / `[FEAT-645]` / `[BKM-083]`  
**Colloquial Alias:** "The Deep Thought Immunity Mandate", "Standby Local Never Preempts Silicon Authority", "The Asymmetric Relay Race Law"  
**Tags:** `#bkm_103`, `#deep_thought`, `#speculative_relay`, `#m5_air`, `#standby_local`, `#authority_protection`  
**Domain:** Distributed Inference Architecture, Speculative Execution, Speculative Triage, Silicon Hierarchy  
**Status:** ACTIVE / MANDATORY  

### 1. The Core Architectural Invariant
1. **Deep Thought as Sovereign Reasoning Authority**: Deep Thought (Apple M5 Air on port 8002 / remote silicon) is the authoritative reasoning engine for architectural synthesis and complex deliberations. Local silicon (or Kender) serves as a **standby auxiliary backup**, primed to step in only if Deep Thought suffers catastrophic failure, network unreachability, or an unrecoverable timeout.
2. **Ping / HTTP Reachability Lock**: Before dispatching speculative racing, the orchestrator executes a lightweight reachability probe (HTTP ping or socket check) against Deep Thought. If reachable, Deep Thought is flagged as `AUTHORITATIVE_ALIVE`.
3. **Asymmetric Relay Protection (Standby Never Preempts Authority)**:
   - When Deep Thought is `AUTHORITATIVE_ALIVE`, it runs with absolute execution immunity.
   - The local standby racer runs concurrently to warm KV caches and prepare fallback tokens, but **MUST NEVER CANCEL OR PREEMPT DEEP THOUGHT** simply because local finishes faster.
   - If Local completes first while Deep Thought is alive and generating, Local **yields and buffers its result in standby reserve**. Local will only win if Deep Thought exceeds the hard timeout ceiling (e.g., 20.0s) or returns an HTTP/transport error.
   - When Deep Thought completes successfully, it **always wins**, and the local standby runner is discarded.

### 2. Post-Mortem of the Sprint 67 / 100 Regression
In Sprint 67 / 100 (`FEAT-586`, commit `89ff3959`), `SpeculativeTriageRelay` implemented a symmetric race model:
```python
# [REGRESSION: SPRINT 67/100] Cut-throat symmetric race cancelled Deep Thought mid-flight
runners = [lead_task, racer_task]
done, runners = await asyncio.wait(runners, return_when=asyncio.FIRST_COMPLETED)
for task in done:
    if self._is_valid_triage(task.result()):
        for r in runners:
            r.cancel()  # <--- FATAL: Local on localhost killed alive M5 Air over LAN/Wi-Fi
```
- **The Failure Mode**: The dynamic lead window was computed from `2 * t_warmed = 0.18s` (180ms), calibrated for localhost memory-bus speeds. Over Wi-Fi/LAN to Apple M5 Air, network TTFT is ~400–800ms. The 180ms lead window expired before M5 Air could emit its first token.
- Local vLLM (running on 127.0.0.1 dual-GPU with zero network transit) launched, finished a trivial response in ~1.2s, and immediately executed `r.cancel()`, terminating M5 Air mid-generation.
- Because `estimator.observe()` was only invoked on the winning task, M5 Air was locked out of ever recording a successful duration, permanently locking its lead window to 180ms and causing 99% of production queries to starve M5 Air.

### 3. Implementation Mandate for Speculative Relays
1. **Network Transit Floor**: Dynamic lead window for remote silicon (M5 Air) must enforce a minimum network transit floor:
   $$W_{\text{lead}} = \max\left(2.5\,\text{s},\, (2 \times t_{\text{warmed}}) + L_t + (4 \times J_t)\right)$$
   heavily favoring M5 Air.
2. **Asymmetric Race Winner Resolution**:
   ```python
   # [PROTECTED_RELAY: BKM-103] Deep Thought protected authority
   if is_deep_thought_alive:
       # Local standby does not preempt M5 Air. Wait for lead_task with timeout.
       try:
           lead_result = await asyncio.wait_for(lead_task, timeout=hard_timeout_s)
           if self._is_valid_triage(lead_result):
               if not racer_task.done():
                   racer_task.cancel()
               return lead_result, "deep_thought"
       except (asyncio.TimeoutError, Exception) as e:
           logging.warning(f"[BKM-103] Deep Thought failed/timed out ({e}); activating standby local fallback.")
           return await racer_task, "vllm"
   ```
3. **Telemetry Accountability**: Telemetry ledgers (`telemetry_ledger.jsonl` and `live_usage_stream.jsonl`) must distinguish between primary authoritative execution and emergency standby fallback activations.

### 4. Stage-Scoped Evolution: Stage 2 Additive Tri-Triage vs. Stage 5 Sovereign Synthesis (`[FEAT-692]` / Sprint 117.0 Phase 3)
Under operator-approved evolution (`2026-12-06`, `SPR-117.0 Phase 3`), silicon authority is explicitly separated by pipeline stage:
1. **Stage 5 Sovereign Deep Thought Synthesis (Strict Seat Precedence Preserved):** `BicameralNode("Thought")` locks its inference seat strictly in declarative order (`M5_AIR` → `KENDER` → `localhost`) via `config/infrastructure.json` (`nodes.thought`). Local silicon never preempts an active M5 Air synthesis turn.
2. **Stage 2 Multi-Node Additive Tri-Triage (`[FEAT-692]`):** When `triage_additive_union.enabled: true` in `config/infrastructure.json`, Stage 2 triage intentionally dispatches all reachable seats (`LOCAL :8088`, `KENDER :11435`, `M5_AIR :8002`) **concurrently at `t = 0`** (zero pre-launch skew delay) and waits for a single configurable `grace_window_ms` after the first valid vote before cancelling any cold/lagging straggler.
   - **Tie-Break Authority:** `merge_triage_candidates()` preserves strict authority ordering (`deep_thought` / `m5_air` `3` > `kender` `2` > `vllm` `1`) for primary `vibe`/`domain`/`winner` selection.
   - **Additive Multi-Axis Composition:** All arriving voters contribute additively to `vibes: list[str]`, `domains: list[str]`, `target_domains: list[str]`, and conservative scalars (`importance=max`, `intrigue=max`, `casual=min`) so matching votes collapse cleanly to length-1 while boundary/edge primers compose emergent hybrid grounding without cold-node stalls.
   - **Chicken-Bit Escape Hatch:** Setting `triage_additive_union.enabled: false` restores the legacy single-winner speculative relay instantly with zero code changes.




