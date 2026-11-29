import inspect
import json
from collections.abc import Callable

from octagon.dashboard.agent_state import AgentState
from octagon.dashboard.log_type import LogType
from octagon.simulation.replay import REPLAY_UNAVAILABLE_TOOLS
from octagon.tools.assets.available_assets import available_assets

# Registered tools that cannot be used in each operating mode.
UNAVAILABLE_TOOLS: dict[AgentState, set[str]] = {
    AgentState.WORKING: set(),
    AgentState.SIMULATING: REPLAY_UNAVAILABLE_TOOLS,
}


class ToolDispatch:
    def __init__(self, mode: AgentState = AgentState.WORKING):
        # Every registered tool, whatever the mode. Registering a name again replaces it.
        self.registered_tools: dict[str, Callable] = {}
        # The tools that can be called in the current mode.
        self.dispatch_dictionary: dict[str, Callable] = {}
        self.mode = mode

        self.log_callback: Callable[[LogType, str], None] | None = None
        self.tool_status_callback: Callable[[str], None] | None = None

    def register_dispatch(self, new_dispatch: dict):
        self.registered_tools = self.registered_tools | new_dispatch
        self.switch_mode(self.mode)

    def switch_mode(self, mode: AgentState):
        """
        Switch to `mode`, WORKING (live trading) or SIMULATING (replaying a past day): the dispatch
        dictionary then holds the registered tools available in that mode. Every tool stays in
        `registered_tools`, so switching back makes hidden tools available again.
        """
        if mode not in UNAVAILABLE_TOOLS:
            raise ValueError(f"Tools can't be dispatched in the {mode.name} state")
        self.mode = mode
        unavailable = UNAVAILABLE_TOOLS[mode]
        self.dispatch_dictionary = {
            name: function
            for name, function in self.registered_tools.items()
            if name not in unavailable
        }

    def set_log_callback(self, callback: Callable[[LogType, str], None]):
        self.log_callback = callback

    def set_tool_status_callback(self, callback: Callable[[str], None]):
        self.tool_status_callback = callback

    def dispatch_function(self, response_message, message_list) -> tuple[bool, bool]:
        if not response_message.tool_calls:
            return False, False

        message_list.append(response_message)
        has_stop = False
        for tool_call in response_message.tool_calls:
            if tool_call.function.name not in self.dispatch_dictionary:
                # Every tool call must get a response, otherwise the next request fails.
                if self.log_callback is not None:
                    self.log_callback(
                        LogType.ERROR, f"unknown tool: {tool_call.function.name}"
                    )
                message_list.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": f"Error: tool '{tool_call.function.name}' does not exist.",
                    }
                )
                continue

            if tool_call.function.name in self.dispatch_dictionary:
                sig = inspect.signature(
                    self.dispatch_dictionary[tool_call.function.name]
                )
                optional_parameters = sum(
                    1
                    for param in sig.parameters.values()
                    if param.default is not inspect.Parameter.empty
                )
                parameters = json.loads(tool_call.function.arguments)
                if len(parameters) < len(sig.parameters) - optional_parameters or len(
                    parameters
                ) > len(sig.parameters):
                    if self.log_callback is not None:
                        log_message = f"function not found: {tool_call.function.name}. Incorrect number of parameters."
                        self.log_callback(LogType.ERROR, log_message)
                        # print(f'ERROR: function not found: {tool_call.function.name}, LHS: {len(parameters)}, RHS: {len(sig.parameters)}')
                    message_list.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": "Function not found",
                        }
                    )
                    continue

                if (
                    "ticker" in parameters
                    and parameters["ticker"] not in available_assets
                ):
                    if self.log_callback is not None:
                        log_message = f"invalid ticker {parameters['ticker']}"
                        self.log_callback(LogType.ERROR, log_message)
                        # print(f'ERROR: invalid ticker {parameters['ticker']}')
                    message_list.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": f"Ticker {parameters['ticker']} not available.",
                        }
                    )
                    continue

                try:
                    call_response = self.dispatch_dictionary[tool_call.function.name](
                        **parameters
                    )
                # ruff: noqa: BLE001
                except Exception as e:
                    if self.log_callback is not None:
                        self.log_callback(
                            LogType.ERROR,
                            f"Tool {tool_call.function.name} failed: {e}",
                        )
                    message_list.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": f"Error while running {tool_call.function.name}: {e}",
                        }
                    )
                    continue

                if tool_call.function.name == "stop":
                    has_stop = True

                if self.tool_status_callback is not None:
                    tool_log = tool_call.function.name + "("
                    if tool_call.function.name not in ["write_memory", "stop"]:
                        for item in parameters.values():
                            tool_log += f"{item},"
                    tool_log += ")"
                    self.tool_status_callback(tool_log)

                message_list.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": call_response,
                    }
                )

        return True, has_stop
