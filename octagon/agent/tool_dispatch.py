import inspect
import json
from collections.abc import Callable

from octagon.dashboard.agent_state import AgentState
from octagon.dashboard.log_type import LogType
from octagon.simulation.replay import REPLAY_UNAVAILABLE_TOOLS
from octagon.tools.assets.available_assets import available_assets


class ToolDispatch:
    def __init__(self):
        # Every registered tool, whatever the mode. Registering a name again replaces it.
        self.registered_tools: dict[str, Callable] = {}
        # The registered tools that can be called in the current mode, as of the last `set_mode`.
        self.dispatch_dictionary: dict[str, Callable] = {}
        self.mode = AgentState.LIVE

        self.log_callback: Callable[[LogType, str], None] | None = None
        self.tool_status_callback: Callable[[str], None] | None = None

    def register_dispatch(self, new_dispatch: dict):
        self.registered_tools = self.registered_tools | new_dispatch

    def set_mode(self, mode: AgentState):
        """
        Set the operating mode, LIVE or SIMULATING, and recalculate the dispatch dictionary from
        the registered tools. Any other mode is ignored.

        Tools registered afterwards can only be called once `set_mode` runs again.
        """
        unavailable_tools = {
            AgentState.LIVE: set(),
            # Tools that only return today's real-world data would leak the future.
            AgentState.SIMULATING: REPLAY_UNAVAILABLE_TOOLS,
        }
        if mode not in unavailable_tools:
            return

        self.mode = mode
        self.dispatch_dictionary = {
            name: function
            for name, function in self.registered_tools.items()
            if name not in unavailable_tools[mode]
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
