"""Harbor implementation of UndoBench's langgraph_agent:v4 harness."""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from undobench.tool_calling import SessionState, UndoBenchToolCallingAgent


class UndoBenchF2Agent(UndoBenchToolCallingAgent):
    count_invalid_responses = False

    @staticmethod
    def name() -> str:
        return "undobench-f2"

    def version(self) -> str:
        return "langgraph_agent:v4"

    async def execute_loop(self, initial, model_turn, tool_turn, save):
        def route(state: SessionState) -> str:
            if state["error"] or not state["messages"][-1].get("tool_calls"):
                return END
            # Upstream checks the turn budget BEFORE dispatching the requested tools.
            return END if state["turn_count"] >= self.max_agent_turns else "tools"

        builder = StateGraph(SessionState)
        builder.add_node("agent", model_turn)
        builder.add_node("tools", tool_turn)
        builder.add_edge(START, "agent")
        builder.add_conditional_edges("agent", route, {"tools": "tools", END: END})
        builder.add_edge("tools", "agent")
        graph = builder.compile(checkpointer=MemorySaver())
        # Each Harbor trial has its own graph and in-memory checkpoint store.
        state = await graph.ainvoke(initial, config={"configurable": {"thread_id": "trial"}})
        if (state["turn_count"] >= self.max_agent_turns and state["outcome"] == "AGENT_SUCCESS"
                and state["messages"][-1].get("tool_calls")):
            state["outcome"] = "AGENT_MAX_TURNS"
        return state
