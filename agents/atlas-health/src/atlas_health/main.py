"""atlas-health: read-only Atlas cluster state, reachable only from incident-desk over A2A."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Annotated, Literal, TypedDict

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from agent_engine_sdk_langgraph import App

from atlas_health.caller_guard import REFUSAL, caller_allowed
from atlas_health.llm import build_llm
from atlas_health.system_message import SYSTEM_PROMPT
from atlas_health.tools import register

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")
logger = logging.getLogger(__name__)
load_dotenv()

app = App(app_name="atlas-health")
register(app)


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


@app.entrypoint
def build_agent() -> CompiledStateGraph:
    llm = app.llm(build_llm()).bind_tools(app.get_tool_schemas())

    def guard(state: AgentState) -> Literal["agent", "refuse"]:
        if caller_allowed(app):
            return "agent"
        logger.warning("Refused a request that did not come from an allowed A2A caller")
        return "refuse"

    def refuse(state: AgentState) -> dict:
        return {"messages": [AIMessage(content=REFUSAL)]}

    def agent(state: AgentState) -> dict:
        history = [m for m in state["messages"] if not isinstance(m, SystemMessage)]
        # The model has no clock; give it the time so the "Source" line is real.
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        system = SystemMessage(content=f"{SYSTEM_PROMPT}\nCurrent UTC time: {now}")
        return {"messages": [llm.invoke([system] + history)]}

    def should_continue(state: AgentState) -> Literal["tools", "end"]:
        return "tools" if getattr(state["messages"][-1], "tool_calls", None) else "end"

    builder = StateGraph(AgentState)
    builder.add_node("refuse", refuse)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(app.get_tools()))
    builder.add_conditional_edges(START, guard, {"agent": "agent", "refuse": "refuse"})
    builder.add_edge("refuse", END)
    builder.add_conditional_edges("agent", should_continue, {"tools": "tools", "end": END})
    builder.add_edge("tools", "agent")
    return builder.compile(checkpointer=app.checkpointer())


def main() -> None:
    app.run()


if __name__ == "__main__":
    main()
