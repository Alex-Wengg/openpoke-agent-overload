"""Execution Agent implementation."""

from pathlib import Path
from typing import List, Optional, Dict, Any

from ...services.execution import get_agent_roster, get_execution_agent_logs
from ...services.execution.facts import describe, describe_reminder
from ...services.execution.roster import agent_key
from ...services.triggers import get_trigger_service
from ...logging_config import logger


# Load system prompt template from file
_prompt_path = Path(__file__).parent / "system_prompt.md"
if _prompt_path.exists():
    SYSTEM_PROMPT_TEMPLATE = _prompt_path.read_text(encoding="utf-8").strip()
else:
    # Placeholder template - you'll replace this with actual instructions
    SYSTEM_PROMPT_TEMPLATE = """You are an execution agent responsible for completing specific tasks using available tools.

Agent Name: {agent_name}
Purpose: {agent_purpose}

Instructions:
[TO BE FILLED IN BY USER]

You have access to Gmail tools to help complete your tasks. When given instructions:
1. Analyze what needs to be done
2. Use the appropriate tools to complete the task
3. Provide clear status updates on your actions

Be thorough, accurate, and efficient in your execution."""


class ExecutionAgent:
    """Manages state and history for an execution agent."""

    # Initialize execution agent with name, conversation limits, and log store access
    def __init__(
        self,
        name: str,
        conversation_limit: Optional[int] = None
    ):
        """
        Initialize an execution agent.

        Args:
            name: Human-readable agent name (e.g., 'conversation with keith')
            conversation_limit: Optional limit on past conversations to include (None = all)
        """
        self.name = name
        self.conversation_limit = conversation_limit
        self._log_store = get_execution_agent_logs()

    # Generate system prompt template with agent name and purpose derived from name
    def build_system_prompt(self) -> str:
        """Build the system prompt for this agent."""
        agent_purpose = f"Handle tasks related to: {self.name}"

        return SYSTEM_PROMPT_TEMPLATE.format(
            agent_name=self.name,
            agent_purpose=agent_purpose
        )

    # What this agent still owns, listed apart from the history so a capped history keeps the IDs
    def open_items(self) -> List[str]:
        try:
            facts = get_agent_roster().facts_for(self.name)
            key = agent_key(self.name)  # by identity: reminders may be stored under another spelling
            reminders = [t for t in get_trigger_service().list_active() if agent_key(t.agent_name) == key]
        except Exception as exc:  # the prompt must build even if a store is unavailable
            logger.warning(f"[{self.name}] open items unavailable: {exc}")
            return []
        items = [describe(f) for f in facts if f.kind == "draft" and f.status == "open"]
        items += [describe_reminder(t) for t in reminders]
        items += [describe(f) for f in facts if f.kind == "thread"][:5]
        items += [describe(f) for f in facts if f.kind == "contact"][:5]
        return items

    # Combine base system prompt with open items and the most recent history
    def build_system_prompt_with_history(self) -> str:
        """
        Build system prompt including agent history.

        Returns:
            System prompt with open items and the last ``conversation_limit`` requests
        """
        sections = [self.build_system_prompt()]
        items = self.open_items()
        if items:
            sections.append("# Open items\n\nKept here even when older history is trimmed.\n"
                            + "\n".join(f"- {item}" for item in items))

        # Load history transcript
        transcript = self._log_store.load_transcript(self.name)

        if transcript:
            trimmed = 0
            # Apply conversation limit if needed
            if self.conversation_limit and self.conversation_limit > 0:
                # Parse entries and limit them
                lines = transcript.split('\n')
                request_count = sum(1 for line in lines if '<agent_request' in line)

                if request_count > self.conversation_limit:
                    # Find where to cut
                    kept_requests = 0
                    cutoff_index = len(lines)
                    for i in range(len(lines) - 1, -1, -1):
                        if '<agent_request' in lines[i]:
                            kept_requests += 1
                            if kept_requests == self.conversation_limit:
                                cutoff_index = i
                                break
                    transcript = '\n'.join(lines[cutoff_index:])
                    trimmed = request_count - self.conversation_limit

            note = f"({trimmed} earlier requests not shown.)\n\n" if trimmed else ""
            sections.append(f"# Execution History\n\n{note}{transcript}")

        return "\n\n".join(sections)

    # Format current instruction as user message for LLM consumption
    def build_messages_for_llm(self, current_instruction: str) -> List[Dict[str, str]]:
        """
        Build message array for LLM call.

        Args:
            current_instruction: Current instruction from interaction agent

        Returns:
            List of messages in OpenRouter format
        """
        return [
            {"role": "user", "content": current_instruction}
        ]

    # Log the instruction this run is executing
    def record_request(self, instructions: str) -> None:
        self._log_store.record_request(self.name, instructions)

    # Log the agent's final response to the execution log store
    def record_response(self, response: str) -> None:
        """Record agent's response to the log."""
        self._log_store.record_agent_response(self.name, response)
        try:
            get_agent_roster().record_answer(self.name, response)
        except Exception as exc:  # ownership capture must never fail a run
            logger.warning(f"[{self.name}] failed to record answer facts: {exc}")

    # Log tool invocation and results with truncated content for readability
    def record_tool_execution(self, tool_name: str, arguments: str, result: str) -> None:
        """Record tool execution details."""
        self._log_store.record_action(self.name, f"Calling {tool_name} with: {arguments[:200]}")
        # Record the tool response
        self._log_store.record_tool_response(self.name, tool_name, result[:500])
        try:  # ownership is read from the full arguments and result, before truncation
            get_agent_roster().record_tool_facts(self.name, tool_name, arguments, result)
        except Exception as exc:  # ownership capture must never fail a run
            logger.warning(f"[{self.name}] failed to record tool facts: {exc}")
