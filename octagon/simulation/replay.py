from dataclasses import dataclass
from datetime import date, datetime, time

import pandas as pd

from octagon.dashboard.agent_state import AgentState
from octagon.simulation.clock import MARKET_TZ, Clock, RealClock, SimulatedClock
from octagon.tools.market_data.providers import ReplayMarketData
from octagon.tools.utilities.time_management import Memory

# Yahoo keeps 1-minute bars for about this long; older days use coarser bars.
MINUTE_DATA_DAYS = 29


# Tools that only return today's real-world data, which would leak the future during a replay.
REPLAY_UNAVAILABLE_TOOLS = {
    "summarize_headlines",
    "stocktwits_sentiments",
    "get_formatted_company_info",
    "get_options_chain",
    "get_options_activity_simple_threshold_clusters",
    "get_formatted_analyst_data",
}


@dataclass
class ReplayConfig:
    day: date
    start_time: time = time(9, 30)
    end_time: time = time(16, 0)
    # Market time consumed per model response. None uses the real time the model took.
    turn_seconds: float | None = None
    slippage_bps: float = 0.0
    memory_file: str = "memory_replay.json"
    portfolio_file: str = "portfolio_replay.json"


def session_bounds(config: ReplayConfig) -> tuple[datetime, datetime]:
    start = datetime.combine(config.day, config.start_time, tzinfo=MARKET_TZ)
    end = datetime.combine(config.day, config.end_time, tzinfo=MARKET_TZ)
    return start, end


@dataclass(frozen=True)
class TradingEnvironment:
    """
    Everything that differs between live trading and a simulation. The agent injects the clock and
    memory into its tools, and switches its MarketDataTools to match (see `switch_market_data`).
    """

    clock: Clock
    memory: Memory
    portfolio_file: str
    replay: ReplayConfig | None = None
    # Optional raw data source for the simulation's market data (defaults to Yahoo).
    data_source: object = None

    @property
    def is_simulation(self) -> bool:
        return self.replay is not None

    @property
    def mode(self) -> AgentState:
        """WORKING when trading live, SIMULATING when replaying a past day."""
        return AgentState.SIMULATING if self.is_simulation else AgentState.WORKING

    def switch_market_data(self, market_data):
        """Switch `market_data` (a MarketDataTools) to real trading or to this simulation."""
        if self.is_simulation:
            market_data.switch_to_simulation(
                self.clock, self.replay.slippage_bps, self.data_source
            )
        else:
            market_data.switch_to_live(self.clock)


def live_environment(
    memory_file: str = "memory.json", portfolio_file: str = "portfolio.json"
) -> TradingEnvironment:
    """Wall clock and live Yahoo data."""
    clock = RealClock()
    return TradingEnvironment(
        clock=clock,
        memory=Memory(memory_file, clock),
        portfolio_file=portfolio_file,
    )


def replay_environment(config: ReplayConfig, fetch=None) -> TradingEnvironment:
    """
    Simulated clock and point-in-time historical data for the day in `config`.

    Memory entries written on or after the simulated day are deleted from the memory file, since
    they would tell the agent the future.

    :param fetch: Optional raw data source for the replayed market data (defaults to Yahoo).
    """
    start, end = session_bounds(config)
    clock = SimulatedClock(start, end, config.turn_seconds)
    memory = Memory(config.memory_file, clock)
    memory.discard_from(
        int(datetime.combine(config.day, time(0, 0), tzinfo=MARKET_TZ).timestamp())
    )
    return TradingEnvironment(
        clock=clock,
        memory=memory,
        portfolio_file=config.portfolio_file,
        replay=config,
        data_source=fetch,
    )


def parse_replay_start(text: str) -> tuple[date, time]:
    """Parse 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM' (New York time). Raises ValueError."""
    parts = text.split()
    if len(parts) not in (1, 2):
        raise ValueError("Use YYYY-MM-DD or YYYY-MM-DD HH:MM")
    day = date.fromisoformat(parts[0])
    start = time.fromisoformat(parts[1]) if len(parts) == 2 else time(9, 30)
    if not time(9, 30) <= start < time(16, 0):
        raise ValueError("The start time must be between 09:30 and 16:00")
    return day, start


def check_replay_day(day: date, today: date) -> tuple[str | None, str | None]:
    """
    Check that `day` can be simulated. Returns (error, warning); error is None when it can.
    `today` is the real current date.
    """
    if day >= today:
        return "Pick a day in the past.", None
    if day.weekday() >= 5:
        return f"{day} is a weekend.", None
    probe = ReplayMarketData(SimulatedClock(datetime.combine(day, time(9, 30))))
    if not probe.has_session(day):
        return f"The market was closed on {day}, or there is no data for it.", None
    if (today - day).days > MINUTE_DATA_DAYS:
        return None, (
            "1-minute bars are only kept for about 30 days, so this day uses coarser bars "
            "for prices and fills."
        )
    return None, None


def trading_days(first: date, count: int) -> list[date]:
    """Weekdays starting at `first`. Exchange holidays are skipped later, when no data is found."""
    return [d.date() for d in pd.bdate_range(start=first, periods=count)]
