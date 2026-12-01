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


def offered_names(agent) -> set[str]:
    return {tool["function"]["name"] for tool in agent.available_tools}


def log_text(app) -> str:
    # The log wraps long lines at the panel's width, which varies between terminals, so
    # join the wrapped pieces and collapse whitespace before searching.
    lines = app.query_one("#bottom_left", RichLog).lines
    return " ".join(" ".join(line.text for line in lines).split())


@patch("octagon.dashboard.dashboard.check_replay_day", return_value=(None, None))
class DashboardModeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.agent = TraderAgent(1, "prompt", "http://localhost:1", "model", True)
        self.loop_started = threading.Event()
        # Stand-in for the model loop: runs until the dashboard cancels it.
        self.agent.agent_loop = self.fake_agent_loop

    def fake_agent_loop(self, should_stop):
        # Report the first iteration like the real loop does; the dashboard redraws its Agent
        # panel then.
        if self.agent.iterations_callback is not None:
            self.agent.iterations_callback(1, 1)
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
            self.assertEqual(self.agent.dispatcher.mode, AgentState.SIMULATING)
            self.assertNotIn(
                "get_options_chain", self.agent.dispatcher.dispatch_dictionary
            )
            self.assertNotIn("get_options_chain", offered_names(self.agent))
            self.assertIn("buy_item", offered_names(self.agent))
            self.assertTrue(self.loop_started.wait(2))
            await pilot.pause()
            panel = str(app.query_one("#top_row_right", Static).content.renderable)
            self.assertIn("Iterations: 1/1", panel)
            self.assertIn("Mode: simulation", panel)
            self.assertIn("2026-11-20 10:15", panel)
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

    async def test_start_live_at_startup(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "start-live")
            self.assertTrue(self.loop_started.wait(2))
            self.assertIsNone(self.agent.replay)
            self.assertEqual(app.state, AgentState.LIVE)
            self.assertIn("Starting live trading", log_text(app))

            await self.type_line(app, pilot, "stop")
            self.assertIn("Ending live trading", log_text(app))
            await self.wait_until(pilot, lambda: not app.agent_lock.locked())

    async def test_stop_ends_the_simulation_then_start_live(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "simulate")
            await self.type_line(app, pilot, "2026-11-20")
            self.assertTrue(self.loop_started.wait(2))

            # Without a stop, neither command starts anything.
            await self.type_line(app, pilot, "start-live")
            self.assertIn("Run `stop` before starting live trading", log_text(app))
            await self.type_line(app, pilot, "simulate")
            self.assertIn("Run `stop` before starting a simulation", log_text(app))
            self.assertFalse(app.awaiting_simulation_day)
            self.assertIsNotNone(self.agent.replay)

            await self.type_line(app, pilot, "stop")
            self.assertIn("Ending the simulation of 2026-11-20", log_text(app))
            await self.wait_until(pilot, lambda: not app.agent_lock.locked())
            self.assertIn("Agent stopped", log_text(app))
            # Stopping ends the session; switching happens when the next one starts.
            self.assertIsNotNone(self.agent.replay)

            self.loop_started.clear()
            await self.type_line(app, pilot, "start-live")
            self.assertTrue(self.loop_started.wait(2))
            self.assertIsNone(self.agent.replay)
            self.assertIsInstance(self.agent.clock, RealClock)
            self.assertEqual(app.state, AgentState.LIVE)
            self.assertEqual(self.agent.dispatcher.mode, AgentState.LIVE)
            self.assertIn(
                "get_options_chain", self.agent.dispatcher.dispatch_dictionary
            )
            self.assertIn("get_options_chain", offered_names(self.agent))
            app.stop_work()
            await self.wait_until(pilot, lambda: not app.agent_lock.locked())

    async def test_simulate_refused_while_live_trading_runs(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "start-live")
            self.assertTrue(self.loop_started.wait(2))
            await self.type_line(app, pilot, "simulate")
            self.assertFalse(app.awaiting_simulation_day)
            self.assertIsNone(self.agent.replay)
            self.assertIn("Run `stop` before starting a simulation", log_text(app))
            app.stop_work()
            await self.wait_until(pilot, lambda: not app.agent_lock.locked())

    async def test_commands_refused_while_agent_is_still_stopping(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            app.agent_lock.acquire()
            await self.type_line(app, pilot, "start-live")
            self.assertIn("still stopping", log_text(app))
            self.assertFalse(self.loop_started.is_set())
            app.agent_lock.release()

    async def test_stop_when_not_running(self, _check):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "stop")
            self.assertIn("The agent is not running", log_text(app))


if __name__ == "__main__":
    unittest.main()
