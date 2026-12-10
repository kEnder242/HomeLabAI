# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import datetime
import logging
import os

from infra.atomic_io import atomic_write_json


# [FEAT-071] Internal Debate (Offline Collaboration)
class InternalDebate:
    def __init__(self, archive_node, pinky_node, brain_node):
        self.archive = archive_node
        self.pinky = pinky_node
        self.brain = brain_node
        self.history = []

    async def run_session(self, topic, turns=3):
        logging.info(f"[DEBATE] Starting debate on: {topic}")

        # 1. Archive Context Retrieval
        context = ""
        if self.archive:
            try:
                res = await self.archive.call_tool(
                    "peek_related_notes", arguments={"query": topic}
                )
                context = res.content[0].text
            except Exception as e:
                logging.error(f"[DEBATE] Context retrieval failed: {e}")

        # 2. The Interaction Loop
        current_input = topic
        if context:
            current_input = f"Topic: {topic}\nHistorical Context: {context}"

        for i in range(turns):
            # Deep Thought's Strategic Insight
            logging.info(f"[DEBATE] Turn {i + 1}: Deep Thought's turn.")
            if not self.brain:
                logging.error("[DEBATE] Strategic node unavailable for turn.")
                break

            brain_prompt = (
                f"Analyze this topic: {current_input}. "
                "Provide a strategic, architecture-oriented perspective. "
                "Be precise and technical. STRICT: NO ROLEPLAY."
            )
            try:
                res = await self.brain.call_tool(
                    # [FEAT-091] Tiered Thinking (Shallow Mode)
                    "deep_think",
                    arguments={
                        "task": brain_prompt,
                        "context": "\n".join(self.history[-2:]),
                    },
                )
                brain_out = res.content[0].text
                self.history.append(f"Deep Thought: {brain_out}")
            except Exception as e:
                logging.error(f"[DEBATE] Deep Thought failed: {e}")
                break

            # The Brain's Grounding (Local Intuition)
            logging.info(f"[DEBATE] Turn {i + 1}: The Brain's turn.")
            if not self.pinky:
                logging.error("[DEBATE] Intuition node unavailable for turn.")
                break

            pinky_prompt = (
                f"Deep Thought said: '{brain_out}'. "
                "Ground this in physical lab constraints and implementation reality. "
                "STRICT: No roleplay, no character fillers. Be precise."
            )
            try:
                res = await self.pinky.call_tool(
                    "think",
                    arguments={"query": pinky_prompt, "context": brain_out},
                )
                pinky_out = res.content[0].text
                self.history.append(f"The Brain: {pinky_out}")
                current_input = pinky_out
            except Exception as e:
                logging.error(f"[DEBATE] The Brain failed: {e}")
                break

        # 3. Final Synthesis
        summary = "\n---\n".join(self.history)
        return summary

    async def save_to_ledger(self, summary):
        """Saves the debate to the interaction logs for Morning Briefing."""
        log_dir = os.path.expanduser("~/Dev_Lab/Portfolio_Dev/field_notes/data")
        log_path = os.path.join(log_dir, "nightly_dialogue.json")

        event = {
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "topic": "Internal Debate",
            "type": "WYWO_MORNING_BRIEFING",
            "content": summary,
        }

        try:
            atomic_write_json(log_path, event, indent=4)
            logging.info(f"[DEBATE] Dialogue saved to {log_path}")
        except Exception as e:
            logging.error(f"[DEBATE] Failed to save dialogue: {e}")


async def run_nightly_talk(
    archive, pinky, brain, topic="The future of laboratory automation"
):
    debate = InternalDebate(archive, pinky, brain)
    summary = await debate.run_session(topic)
    await debate.save_to_ledger(summary)
    return summary
