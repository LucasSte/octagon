import json
import os.path

from octagon.simulation.clock import Clock

MAX_MEMORY_ENTRIES = 7


def wait(clock: Clock, seconds: int):
    """
    Function simply waits a number of seconds to accompany market movements later
    :param clock: Clock to wait on (the wall clock, or a simulated one that just moves forward)
    :param seconds: time to wait in seconds
    :return:
    """
    clock.sleep(seconds)

    if clock.session_over():
        return f"Waited {seconds}. The market is now closed."
    return f"Waited {seconds}"


class Memory:
    """
    The agent's memory between sessions, stored as JSON in `path`.
    Entries are timestamped with `clock`, so simulated sessions record simulated times.
    """

    def __init__(self, path: str, clock: Clock):
        self.path = path
        self.clock = clock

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
