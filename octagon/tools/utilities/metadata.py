from collections.abc import Callable
from functools import partial

from octagon.simulation.clock import Clock
from octagon.tools.tool_definition import ToolDefinition
from octagon.tools.utilities.time_management import Memory, wait


class UtilityTools(ToolDefinition):
    """
    Utility tools to manage memory and time.
    """

    def __init__(self, clock: Clock, memory: Memory):
        self.clock = clock
        self.memory = memory

    def description(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "wait",
                    "description": "Wait a number of second to monitor the market later.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "seconds": {
                                "type": "number",
                                "description": "The number of seconds to wait.",
                            }
                        },
                        "required": ["seconds"],
                    },
                    "returns": {
                        "type": "string",
                        "description": "A message confirming the waited time.",
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_memory",
                    "description": "Write something to permanent memory so that your future self remember "
                    "what you did in the previous run.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {
                                "type": "string",
                                "description": "Summary of what you did in this run (e.g. profit targets). Do not summarize "
                                "your portfolio, as it is already stored automatically in a separate file.",
                            }
                        },
                        "required": ["content"],
                    },
                    "returns": {
                        "type": "string",
                        "description": "A message confirming the action.",
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_memory",
                    "description": "Read what you have previously written to memory in previous trading sessions.",
                    "returns": {
                        "type": "string",
                        "description": "The saved memory entries.",
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "stop",
                    "description": "Stop current trading session and only continue tomorrow",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "memory": {
                                "type": "string",
                                "description": "A summary of what you did in this run. Include profit targets if you have any.",
                            }
                        },
                        "required": ["memory"],
                    },
                    "returns": {
                        "type": "string",
                        "description": "A message confirming the stop.",
                    },
                },
            },
        ]

    def dispatch_dictionary(self) -> dict[str, Callable]:
        return {
            "wait": partial(wait, self.clock),
            "write_memory": self.memory.write,
            "read_memory": self.memory.read,
            "stop": self.memory.stop,
        }
