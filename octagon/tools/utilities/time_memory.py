import json
import os.path
from collections.abc import Callable

from octagon.simulation.clock import Clock
from octagon.tools.tool_definition import ToolDefinition

MAX_MEMORY_ENTRIES = 7


class MemoryTimeTools(ToolDefinition):
    """
    Tools to manage time and the agent's memory between sessions, stored as JSON in `path`.
    Entries are timestamped with `clock`, so simulated sessions record simulated times.
    """

    def __init__(self, path: str, clock: Clock):
        """
        :param path: JSON file holding the memory entries.
        :param clock: Clock to wait on and to timestamp entries with (the wall clock, or a
            simulated one that just moves forward).
        """
        self.path = path
        self.clock = clock

    def wait(self, seconds: int):
        """
        Function simply waits a number of seconds to accompany market movements later
        :param seconds: time to wait in seconds
        :return:
        """
        self.clock.sleep(seconds)

        if self.clock.session_over():
            return f"Waited {seconds}. The market is now closed."
        return f"Waited {seconds}"

    def write(self, content: str):
        """
        Write to memory so that agent can remember what it did the last time.
        Memory is restricted to seven entries.
        """
        raw_memory = self.read_raw()

        while len(raw_memory) >= MAX_MEMORY_ENTRIES:
            raw_memory.pop(0)

        raw_memory.append(
            {
                "datetime": int(self.clock.now().timestamp()),
                "entry": content,
            }
        )

        self._save(raw_memory)
        return "Wrote successfully to memory."

    def stop(self, memory: str):
        """
        Stop running the agent at the end of trading day
        """
        if memory is not None and len(memory) > 0:
            self.write(memory)

        return "Stopped!"

    def read(self) -> str:
        """
        Read and format the memory for the agent
        :return: Formatted memory for the agent
        """
        return format_memory(self.read_raw())

    def read_raw(self) -> list:
        """
        Read memory from the JSON file and return it as a raw list unsuitable for a string output.
        """
        if not os.path.exists(self.path):
            return []

        with open(self.path, "r") as f:
            memory = json.load(f)

        return sorted(memory, key=lambda x: x["datetime"])

    def discard_from(self, timestamp: int):
        """Remove memory entries written at or after `timestamp` (Unix seconds)."""
        raw_memory = self.read_raw()
        kept = [item for item in raw_memory if item["datetime"] < timestamp]
        if len(kept) != len(raw_memory):
            self._save(kept)

    def _save(self, raw_memory: list):
        with open(self.path, "w") as f:
            json.dump(raw_memory, f)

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
            "wait": self.wait,
            "write_memory": self.write,
            "read_memory": self.read,
            "stop": self.stop,
        }


def format_memory(raw_memory: list) -> str:
    """
    Format the memory for the agent
    :return: Formatted memory for the agent
    """
    if len(raw_memory) == 0:
        return "No previous memory."

    formatted_memory = ""
    for num, item in enumerate(raw_memory):
        formatted_memory += f"===== Entry {num + 1} =====\n\n{item['entry']}\n\n"

    return formatted_memory
