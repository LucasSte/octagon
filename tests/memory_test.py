import os
import unittest

from octagon.simulation.clock import RealClock
from octagon.tools.utilities.time_memory import MemoryTimeTools


class TestMemory(unittest.TestCase):
    def setUp(self):
        self.memory = MemoryTimeTools("memory.json", RealClock())

    def tearDown(self):
        os.remove("memory.json")

    def test_read_and_write(self):
        self.memory.write("first entry")
        self.memory.write("second entry")

        raw_memory = self.memory.read_raw()
        self.assertEqual(raw_memory[0]["entry"], "first entry")
        self.assertEqual(raw_memory[1]["entry"], "second entry")

    def test_seven_entries_limit(self):
        for i in range(10):
            self.memory.write(f"entry no: {i}")

        raw_memory = self.memory.read_raw()
        self.assertEqual(len(raw_memory), 7)
        for num, item in enumerate(raw_memory):
            self.assertEqual(item["entry"], f"entry no: {num + 3}")

    def test_formatting(self):
        self.memory.write("first item")
        self.memory.write("second item")

        print(self.memory.read())


if __name__ == "__main__":
    unittest.main()
