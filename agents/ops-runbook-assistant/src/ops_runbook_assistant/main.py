"""Operations Runbook Assistant: RAG over Markdown runbooks on Atlas Agent Engine."""

from __future__ import annotations

import logging
from typing import Literal

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from agent_engine_sdk_langgraph import App

from ops_runbook_assistant.caller_guard import REFUSAL, caller_allowed
from ops_runbook_assistant.llm import build_llm
from ops_runbook_assistant.state import AgentState
from ops_runbook_assistant.system_message import SYSTEM_PROMPT
from ops_runbook_assistant.tools import register

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")
logger = logging.getLogger(__name__)
load_dotenv()

app = App(app_name="ops-runbook-assistant")

register(app)


@app.entrypoint
def build_agent() -> CompiledStateGraph:
    """Build the LangGraph agent."""
    logger.info("Building ops-runbook-assistant graph")
    runtime_llm = app.llm(build_llm(temperature=0))
    tools = app.get_tools()
    llm_with_tools = runtime_llm.bind_tools(app.get_tool_schemas())

    def agent_node(state: AgentState) -> dict:
        messages = state["messages"]

        if not messages or not isinstance(messages[0], SystemMessage):
            prompt_messages = [SystemMessage(content=SYSTEM_PROMPT)] + list(messages)
        else:
            prompt_messages = [SystemMessage(content=SYSTEM_PROMPT)] + list(messages[1:])

        response = llm_with_tools.invoke(prompt_messages)
        return {"messages": [response]}

    def should_continue(state: AgentState) -> Literal["tools", "end"]:
        last = state["messages"][-1]
        return "tools" if hasattr(last, "tool_calls") and last.tool_calls else "end"  # type: ignore[union-attr]

    def guard(state: AgentState) -> Literal["agent", "refuse"]:
        if caller_allowed(app):
            return "agent"
        logger.warning("Refused a request that did not come from an allowed A2A caller")
        return "refuse"

    def refuse_node(state: AgentState) -> dict:
        return {"messages": [AIMessage(content=REFUSAL)]}

    builder = StateGraph(AgentState)
    builder.add_node("refuse", refuse_node)
    builder.add_node("agent", agent_node)
    builder.add_node("tools", ToolNode(tools))
    builder.add_conditional_edges(START, guard, {"agent": "agent", "refuse": "refuse"})
    builder.add_edge("refuse", END)
    builder.add_conditional_edges("agent", should_continue, {"tools": "tools", "end": END})
    builder.add_edge("tools", "agent")
    return builder.compile(checkpointer=app.checkpointer())


def main() -> None:
    """Run the ops runbook assistant."""
    app.run()


if __name__ == "__main__":
    main()
