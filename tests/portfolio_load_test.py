import json
import os
import tempfile
import unittest
from datetime import date

from textual.widgets import Input, RichLog

from octagon.agent.trader_agent import TraderAgent
from octagon.dashboard.dashboard import Dashboard
from octagon.simulation.replay import (
    LIVE_PORTFOLIO_FILE,
    SIMULATED_PORTFOLIO_FILE,
    ReplayConfig,
    replay_environment,
)

DAY = date(2026, 11, 3)


def write_portfolio(path, balance, tickers=()):
    assets = {
        ticker: {
            "quantity": 2,
            "purchase_price": 200.0,
            "purchase_history": [{"price": 100.0, "amount": 2}],
        }
        for ticker in tickers
    }
    with open(path, "w") as f:
        json.dump({"Uninvested balance": balance, "Assets": assets}, f)


class PortfolioLoadTest(unittest.TestCase):
    def setUp(self):
        # Work in a scratch directory so the real portfolio files are never touched.
        self.previous_dir = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        self.agent = TraderAgent(1, "prompt", "http://localhost:1", "model", True)

    def tearDown(self):
        os.chdir(self.previous_dir)
        self.tmp.cleanup()

    def simulate(self, day):
        # No prices are fetched in these tests, so the default (Yahoo) data source is never used.
        return self.agent.set_environment(replay_environment(ReplayConfig(day=day)))

    def test_load_simulated_while_live_is_used_by_next_simulation(self):
        write_portfolio(SIMULATED_PORTFOLIO_FILE, 5000.0, ["AAPL"])
        self.agent.portfolio.balance = 1234.0

        path = self.agent.load_portfolio(simulated=True)
        self.assertEqual(path, SIMULATED_PORTFOLIO_FILE)
        # The live portfolio is untouched.
        self.assertEqual(self.agent.portfolio.balance, 1234.0)

        message = self.simulate(DAY)
        self.assertIn("loaded simulated portfolio", message)
        self.assertEqual(self.agent.portfolio.balance, 5000.0)
        self.assertIn("AAPL", self.agent.portfolio.portfolio_map)

        # Only the next simulation: going back in time starts over again.
        message = self.simulate(date(2026, 11, 2))
        self.assertIn("new simulated portfolio", message)
        self.assertEqual(self.agent.portfolio.balance, 10000)

    def test_load_real_while_simulating_is_used_back_in_live(self):
        write_portfolio(LIVE_PORTFOLIO_FILE, 777.0, ["MSFT"])
        self.simulate(DAY)
        self.agent.portfolio.balance = 9000.0

        path = self.agent.load_portfolio(simulated=False)
        self.assertEqual(path, LIVE_PORTFOLIO_FILE)
        self.assertEqual(self.agent.portfolio.balance, 9000.0)

        self.agent.set_replay(None)
        self.assertEqual(self.agent.portfolio.balance, 777.0)
        self.assertIn("MSFT", self.agent.portfolio.portfolio_map)

    def test_loading_the_active_portfolio_replaces_it(self):
        write_portfolio(LIVE_PORTFOLIO_FILE, 500.0, ["MSFT"])
        self.agent.portfolio.portfolio_map["AAPL"] = None  # held before loading

        self.agent.load_portfolio(simulated=False)
        self.assertEqual(self.agent.portfolio.balance, 500.0)
        self.assertEqual(list(self.agent.portfolio.portfolio_map), ["MSFT"])

        write_portfolio(SIMULATED_PORTFOLIO_FILE, 600.0)
        self.simulate(DAY)
        self.agent.load_portfolio(simulated=True)
        self.assertEqual(self.agent.portfolio.balance, 600.0)
        self.assertEqual(self.agent.portfolio.portfolio_map, {})

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            self.agent.load_portfolio(simulated=True)


class DashboardLoadTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.previous_dir = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        self.agent = TraderAgent(1, "prompt", "http://localhost:1", "model", True)

    def tearDown(self):
        os.chdir(self.previous_dir)
        self.tmp.cleanup()

    async def type_line(self, app, pilot, text):
        box = app.query_one("#command", Input)
        box.value = text
        box.focus()
        await pilot.press("enter")
        await pilot.pause()

    def log_text(self, app):
        # The log wraps long lines at the panel's width, which varies between terminals, so
        # join the wrapped pieces and collapse whitespace before searching.
        lines = app.query_one("#bottom_left", RichLog).lines
        return " ".join(" ".join(line.text for line in lines).split())

    async def test_load_commands(self):
        write_portfolio(LIVE_PORTFOLIO_FILE, 4321.0)
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            await self.type_line(app, pilot, "load-real")
            self.assertEqual(self.agent.portfolio.balance, 4321.0)
            self.assertIn(
                "loaded the real portfolio from portfolio.json", self.log_text(app)
            )

            await self.type_line(app, pilot, "load-simulated")
            self.assertIn("No saved simulated portfolio found", self.log_text(app))

            write_portfolio(SIMULATED_PORTFOLIO_FILE, 1.0)
            await self.type_line(app, pilot, "load-simulated")
            self.assertIn("used by the next simulation", self.log_text(app))
            self.assertEqual(self.agent.portfolio.balance, 4321.0)

            await self.type_line(app, pilot, "load")
            self.assertIn("Unknown command: load", self.log_text(app))

    async def test_load_refused_while_agent_runs(self):
        app = Dashboard(self.agent)
        async with app.run_test(size=(160, 50)) as pilot:
            app.active_worker = object()
            await self.type_line(app, pilot, "load-real")
            self.assertIn("Cannot load the real portfolio", self.log_text(app))
            app.active_worker = None


if __name__ == "__main__":
    unittest.main()
