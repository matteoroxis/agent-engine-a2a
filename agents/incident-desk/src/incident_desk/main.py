"""incident-desk: LLM-driven coordinator that reaches specialist agents over A2A."""

from __future__ import annotations

import logging
import os
from typing import Annotated, Literal, TypedDict

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AnyMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from pydantic import SecretStr
from agent_engine_sdk_langgraph import App

from incident_desk.system_message import SYSTEM_PROMPT

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")
logger = logging.getLogger(__name__)
load_dotenv()

MODEL = "claude-sonnet-5"

app = App(app_name="incident-desk")


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


@app.entrypoint
def build_agent() -> CompiledStateGraph:
    # The platform A2A tools: discover_available_agents and invoke_a2a_agent.
    # They run in the agent sandbox, where the OE injects the A2A token.
    a2a_tools = app.a2a_tools()
    if not a2a_tools:
        raise RuntimeError("A2A tools unavailable: check a2a.enabled in agent.yaml")

    # app.llm() runs the call in the tool sandbox; the key may be absent here.
    llm = app.llm(
        ChatAnthropic(
            model_name=MODEL,
            api_key=SecretStr(os.environ.get("LLM_API_KEY", "unset")),
        )
    ).bind_tools(a2a_tools)

    def agent(state: AgentState) -> dict:
        history = [m for m in state["messages"] if not isinstance(m, SystemMessage)]
        return {"messages": [llm.invoke([SystemMessage(content=SYSTEM_PROMPT)] + history)]}

    def should_continue(state: AgentState) -> Literal["tools", "end"]:
        return "tools" if getattr(state["messages"][-1], "tool_calls", None) else "end"

    builder = StateGraph(AgentState)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(a2a_tools))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", should_continue, {"tools": "tools", "end": END})
    builder.add_edge("tools", "agent")
    return builder.compile(checkpointer=app.checkpointer())


def main() -> None:
    app.run()


if __name__ == "__main__":
    main()
