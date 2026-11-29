from enum import Enum


class AgentState(Enum):
    TALKING = 1
    # Trading live, with the wall clock and live market data.
    LIVE = 2
    # Trading a past day on historical data, with a simulated clock.
    SIMULATING = 3
