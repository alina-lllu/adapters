"""Harbor implementation of UndoBench's direct_tool_calling:v4 harness."""

from undobench.tool_calling import UndoBenchToolCallingAgent


class UndoBenchF1Agent(UndoBenchToolCallingAgent):
    count_invalid_responses = True

    @staticmethod
    def name() -> str:
        return "undobench-f1"

    def version(self) -> str:
        return "direct_tool_calling:v4"

    async def execute_loop(self, initial, model_turn, tool_turn, save):
        state = initial
        while state["turn_count"] < self.max_agent_turns:
            state.update(await model_turn(state))
            if state["error"] or not state["messages"][-1].get("tool_calls"):
                break
            state.update(await tool_turn(state))
            save(state)

        if state["turn_count"] >= self.max_agent_turns and state["outcome"] == "AGENT_SUCCESS":
            if state["turns"] and state["turns"][-1]["role"] != "assistant":
                state["outcome"] = "AGENT_MAX_TURNS"
        return state
