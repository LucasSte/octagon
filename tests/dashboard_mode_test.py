import os
import threading
import unittest
from datetime import date
from unittest.mock import patch

from textual.widgets import Input, RichLog, Static

from octagon.agent.trader_agent import TraderAgent
from octagon.dashboard.agent_state import AgentState
from octagon.dashboard.dashboard import Dashboard
from octagon.simulation.clock import RealClock


def log_text(app) -> str:
    return "\n".join(line.text for line in app.query_one("#bottom_left", RichLog).lines)


@patch("octagon.dashboard.dashboard.check_replay_day", return_value=(None, None))
class DashboardModeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.agent = TraderAgent(1, "prompt", "http://localhost:1", "model", True)
        self.loop_started = threading.Event()
        # Stand-in for the model loop: runs until the dashboard cancels it.
        self.agent.agent_loop = self.fake_agent_loop

    def fake_agent_loop(self, should_stop):
        self.loop_started.set()
        for _ in range(500):
            if should_stop():
                return
            threading.Event().wait(0.01)

    def tearDown(self):
        if os.path.exists("memory_replay.json"):
            os.remove("memory_replay.json")

    async def type_line(self, app, pilot, text):
        box = app.query_one("#command", Input)
        box.value = text
        box.focus()
        await pilot.press("enter")
        await pilot.pause()

    async def wait_until(self, pilot, condition):
        for _ in range(200):
            if condition():
                return
            await pilot.pause(0.02)
        self.fail("condition not reached")

    async def test_simulate_asks_for_a_day_then_runs(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "simulate")
            self.assertTrue(app.awaiting_simulation_day)
            self.assertIn(
                "Day to simulate", app.query_one("#command", Input).border_title
            )
            self.assertIsNone(self.agent.replay)

            await self.type_line(app, pilot, "2026-11-20 10:15")
            self.assertFalse(app.awaiting_simulation_day)
            self.assertEqual(self.agent.replay.day, date(2026, 11, 20))
            self.assertEqual(
                f"{self.agent.clock.now():%Y-%m-%d %H:%M}", "2026-11-20 10:15"
            )
            self.assertEqual(app.state, AgentState.SIMULATING)
            panel = app.query_one("#top_row_right", Static).content
            self.assertIn("2026-11-20 10:15", str(panel.renderable))
            self.assertTrue(self.loop_started.wait(2))
            app.stop_work()
            await self.wait_until(pilot, lambda: not app.agent_lock.locked())

    async def test_invalid_day_asks_again_and_empty_line_cancels(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "simulate")
            await self.type_line(app, pilot, "20/11/2026")
            self.assertIn("Invalid day to simulate", log_text(app))
            self.assertTrue(app.awaiting_simulation_day)

            await self.type_line(app, pilot, "")
            self.assertFalse(app.awaiting_simulation_day)
            self.assertIsNone(self.agent.replay)
            self.assertIn("Simulation cancelled", log_text(app))
            self.assertEqual(
                app.query_one("#command", Input).border_title, "Agent command input"
            )
            self.assertFalse(self.loop_started.is_set())

    async def test_live_ends_a_running_simulation(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "simulate")
            await self.type_line(app, pilot, "2026-11-20")
            self.assertTrue(self.loop_started.wait(2))

            await self.type_line(app, pilot, "live")
            await self.wait_until(pilot, lambda: self.agent.replay is None)
            self.assertIsInstance(self.agent.clock, RealClock)
            self.assertEqual(app.state, AgentState.WORKING)
            self.assertIsNone(app.active_worker)
            self.assertIn("Switched to live trading", log_text(app))

    async def test_live_after_simulation_stopped(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "simulate")
            await self.type_line(app, pilot, "2026-11-20")
            await self.type_line(app, pilot, "stop")
            await self.wait_until(pilot, lambda: not app.agent_lock.locked())

            await self.type_line(app, pilot, "live")
            self.assertIsNone(self.agent.replay)
            self.assertEqual(app.state, AgentState.WORKING)

    async def test_live_when_already_live(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "live")
            self.assertIn("Already trading live", log_text(app))

    async def test_simulate_refused_while_agent_runs(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            app.active_worker = object()
            await self.type_line(app, pilot, "simulate")
            self.assertFalse(app.awaiting_simulation_day)
            self.assertIn("Stop the agent", log_text(app))
            app.active_worker = None


if __name__ == "__main__":
    unittest.main()
