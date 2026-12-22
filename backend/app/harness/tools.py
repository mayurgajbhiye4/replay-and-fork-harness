from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ToolSpec:
    """Declarative tool contract consumed by the core harness engine.

    Domain agents (in ``app/examples/``) construct ToolSpec instances and
    register them via ``AgentRegistry``. The core harness itself contains
    zero domain-specific business logic.
    """

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., dict[str, Any]]
    mutating: bool = False
    policy_rules: str = ""

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(slots=True)
class DemoPreset:
    id: str
    title: str
    subtitle: str
    badge: str
    agent_id: str
    model: str
    task_prompt: str
    system_prompt: str
    demo_hint: str


@dataclass(slots=True)
class AgentDefinition:
    """Self-contained domain agent registered into the Replay & Fork Harness."""

    id: str
    name: str
    description: str
    default_system_prompt: str
    tools: list[ToolSpec]
    presets: list[DemoPreset] = field(default_factory=list)

    def get_tool(self, name: str) -> ToolSpec | None:
        for tool in self.tools:
            if tool.name == name:
                return tool
        return None

    def tool_map(self) -> dict[str, ToolSpec]:
        return {t.name: t for t in self.tools}


class AgentRegistry:
    """Global registry decoupling the core runtime from example domain agents."""

    def __init__(self) -> None:
        self._agents: dict[str, AgentDefinition] = {}

    def register(self, agent: AgentDefinition) -> AgentDefinition:
        self._agents[agent.id] = agent
        return agent

    def get(self, agent_id: str) -> AgentDefinition:
        if agent_id not in self._agents:
            available = ", ".join(sorted(self._agents.keys())) or "<none>"
            raise KeyError(f"Unknown agent_id '{agent_id}'. Registered agents: {available}")
        return self._agents[agent_id]

    def list_agents(self) -> list[AgentDefinition]:
        return list(self._agents.values())


registry = AgentRegistry()
