import os
import time
from collections.abc import Callable

from openai import OpenAI

from octagon.agent.tool_dispatch import ToolDispatch
from octagon.dashboard.agent_state import AgentState
from octagon.dashboard.log_type import LogType
from octagon.simulation.replay import (
    LIVE_PORTFOLIO_FILE,
    SIMULATED_PORTFOLIO_FILE,
    ReplayConfig,
    TradingEnvironment,
    live_environment,
    replay_environment,
)
from octagon.tools.analysis.metadata import AnalysisTools
from octagon.tools.analysis.news_analysis import NewsHeadlines
from octagon.tools.assets.available_assets import AssetsTool
from octagon.tools.assets.portfolio import Portfolio
from octagon.tools.market_data.metadata import MarketDataTools
from octagon.tools.market_data.yahoo import today_date_time
from octagon.tools.tool_definition import ToolDefinition
from octagon.tools.utilities.user_interaction import UserInteractionTools

# How many replies in a row without a tool call are tolerated before stopping.
MAX_TEXT_ONLY_REPLIES = 2

INITIAL_BALANCE = 10000


class TraderAgent:
    def __init__(
        self,
        rounds: int,
        initial_prompt: str,
        llm_url: str,
        model_name: str,
        default_tools,
        environment: TradingEnvironment | None = None,
    ):
        """
        :param environment: Clock, market data and memory the tools use. Defaults to live trading.
        """
        self.initial_rounds = rounds
        self.rounds = rounds
        self.initial_prompt = initial_prompt
        api_key = os.environ.get("OPENAI_API_KEY") or "not-needed"
        self.client = OpenAI(base_url=llm_url, api_key=api_key)
        self.model_name = model_name

        self.environment = environment or live_environment()
        # The single source of market data, shared by the market data and analysis tools and the
        # portfolio. Switching it between real trading and simulation switches all of them.
        self.market_data = MarketDataTools()
        self.environment.switch_market_data(self.market_data)
        self.portfolio = self._new_portfolio()

        self.all_tools = []
        # Descriptions of the tools offered to the model, as of the last `set_mode`.
        self.available_tools: list[dict] = []
        self.dispatcher = ToolDispatch()
        # Tools registered on top of the default ones; kept to rebuild the tool set.
        self.extra_tools: list[ToolDefinition] = []

        self.log_callback: Callable[[LogType, str], None] | None = None
        self.iterations_callback: Callable[[int, int], None] | None = None
        self.assets_callback: Callable[[str, float], None] | None = None

        self.history = []
        self.use_default_tools = default_tools
        self.news_tool = None

        # Live and simulated portfolios are kept apart when switching environments.
        self.live_portfolio_state = None
        self.simulated_portfolio_state = None
        self.last_simulated_day = (
            self.environment.replay.day if self.environment.is_simulation else None
        )
        # Set by `load_portfolio`: the next simulation uses the loaded simulated portfolio.
        self.use_loaded_simulated_portfolio = False

        self._rebuild_tools()
        self.set_mode(self.environment.mode)

    @property
    def clock(self):
        return self.environment.clock

    @property
    def replay(self) -> ReplayConfig | None:
        return self.environment.replay

    def set_mode(self, mode: AgentState):
        """
        Set the operating mode, LIVE or SIMULATING, and update which tools can be called and are
        offered to the model. Any other mode is ignored. Tools registered afterwards are only
        available once `set_mode` runs again.
        """
        # The dispatcher decides which tools each mode allows; the model is offered those.
        self.dispatcher.set_mode(mode)
        self.available_tools = [
            item
            for item in self.all_tools
            if item["function"]["name"] in self.dispatcher.dispatch_dictionary
        ]

    def register_tool(self, tool: ToolDefinition):
        self.extra_tools.append(tool)
        self._add_tool(tool)

    def _add_tool(self, tool: ToolDefinition):
        self.all_tools += tool.description()
        self.dispatcher.register_dispatch(tool.dispatch_dictionary())

    def register_default_tools(self):
        """
        Register the default tools, bound to the current environment. Called again on every
        environment switch, replacing the previous ones of the same name.
        """
        # Created once, so the log callback registered on it survives environment switches.
        if self.news_tool is None:
            self.news_tool = NewsHeadlines(self.client, self.model_name)
        self._add_tool(AnalysisTools(self.market_data))
        self._add_tool(AssetsTool())
        self._add_tool(self.portfolio)
        self._add_tool(self.market_data)
        self._add_tool(self.environment.memory)
        self._add_tool(self.news_tool)

    def _rebuild_tools(self):
        """
        Register the tools again, bound to the current environment (replacing the previous ones
        of the same name). The mode is set separately, with `set_mode`.
        """
        self.all_tools = []
        if self.use_default_tools:
            self.register_default_tools()
        for tool in self.extra_tools:
            self._add_tool(tool)

    def _new_portfolio(self, state: dict | None = None) -> Portfolio:
        portfolio = Portfolio(
            INITIAL_BALANCE,
            {},
            self.market_data,
            self.environment.portfolio_file,
        )
        if state is not None:
            portfolio.restore(state)
        return portfolio

    def load_portfolio(self, simulated: bool) -> str:
        """
        Load the simulated or the live portfolio from its file, replacing that portfolio. When it
        isn't the active one, it is kept for the next switch to its mode. A loaded simulated
        portfolio is used by the next simulation, whatever day it simulates.
        Must not be called while the agent loop runs. Returns the file loaded; raises
        FileNotFoundError when there is none.
        """
        active = simulated == self.environment.is_simulation
        if active:
            path = self.portfolio.file_path
        else:
            path = SIMULATED_PORTFOLIO_FILE if simulated else LIVE_PORTFOLIO_FILE

        loaded = Portfolio(INITIAL_BALANCE, {}, self.market_data, path)
        loaded.load()
        if active:
            self.portfolio.restore(loaded.snapshot())
        elif simulated:
            self.simulated_portfolio_state = loaded.snapshot()
        else:
            self.live_portfolio_state = loaded.snapshot()

        if simulated:
            self.use_loaded_simulated_portfolio = True
        return path

    def set_replay(self, config: ReplayConfig | None) -> str:
        """Switch to live trading (None) or to simulating the day in `config`."""
        if config is None:
            if not self.environment.is_simulation:
                return "Already in live mode."
            return self.set_environment(live_environment())
        return self.set_environment(replay_environment(config))

    def set_environment(self, environment: TradingEnvironment) -> str:
        """
        Switch the clock, market data and memory the agent and its tools use. Must not be called
        while the agent loop runs. Returns a message describing the switch.
        """
        state = self.portfolio.snapshot()
        if self.environment.is_simulation:
            self.simulated_portfolio_state = state
        else:
            self.live_portfolio_state = state

        fresh = Portfolio(INITIAL_BALANCE, {}).snapshot()
        if environment.is_simulation:
            day = environment.replay.day
            # Holdings from a later day would leak the future, so only carry them forward in time,
            # unless the user explicitly loaded a simulated portfolio.
            carried = (
                self.simulated_portfolio_state is not None
                and self.last_simulated_day is not None
                and day > self.last_simulated_day
            )
            if self.use_loaded_simulated_portfolio:
                new_state = self.simulated_portfolio_state
                message = "Using the loaded simulated portfolio."
                self.use_loaded_simulated_portfolio = False
            elif carried:
                new_state = self.simulated_portfolio_state
                message = (
                    f"Kept the simulated portfolio from {self.last_simulated_day}."
                )
            else:
                new_state = fresh
                message = (
                    f"Started a new simulated portfolio with ${INITIAL_BALANCE:,}."
                )
            message = (
                f"Simulating {day} from {environment.replay.start_time:%H:%M} "
                f"New York time. {message}"
            )
            self.last_simulated_day = day
        else:
            new_state = self.live_portfolio_state or fresh
            message = "Switched to live trading with the live portfolio."

        self.environment = environment
        environment.switch_market_data(self.market_data)
        self.portfolio = self._new_portfolio()
        if self.assets_callback is not None:
            self.portfolio.set_interface_callback(self.assets_callback)
        self.portfolio.restore(new_state)
        self._rebuild_tools()
        return message

    def set_tool_status_callback(self, callback: Callable[[str], None]):
        # message
        self.dispatcher.set_tool_status_callback(callback)

    def set_log_callback(self, callback: Callable[[LogType, str], None]):
        # Log type, message
        self.log_callback = callback
        self.dispatcher.set_log_callback(callback)
        if self.use_default_tools:
            user_interaction = UserInteractionTools(callback)
            self.register_tool(user_interaction)
        if self.news_tool is not None:
            self.news_tool.register_log_callback(callback)

    def set_assets_callback(self, callback: Callable[[str, float], None]):
        # Assets, balance
        self.assets_callback = callback
        self.portfolio.set_interface_callback(callback)

    def set_iterations_callback(self, callback: Callable[[int, int], None]):
        # Current iteration, maximum iterations
        self.iterations_callback = callback

    def talk_to_agent(self, message: str):
        content = [
            {
                "type": "text",
                "text": f"{message}\n Respond to this using the 'reply_to_user' function if available.",
            }
        ]
        self.history.append(
            {
                "role": "user",
                "content": content,
            }
        )

    def clear_history(self):
        self.rounds = self.initial_rounds
        self.history = []

    def log_model_returns(self, response_message):
        if self.log_callback is not None:
            if (
                hasattr(response_message, "reasoning_content")
                and len(response_message.reasoning_content) > 0
            ):
                self.log_callback(
                    LogType.AGENT_REASONING, response_message.reasoning_content
                )

            if (
                hasattr(response_message, "reasoning")
                and len(response_message.reasoning) > 0
            ):
                self.log_callback(LogType.AGENT_REASONING, response_message.reasoning)

            if (
                response_message.content is not None
                and len(response_message.content) > 0
            ):
                self.log_callback(LogType.AGENT_MESSAGE, response_message.content)

            if (
                response_message.refusal is not None
                and len(response_message.refusal) > 0
            ):
                self.log_callback(LogType.AGENT_MESSAGE, response_message.refusal)

    def agent_loop(self, should_stop):
        start_prompt = self.initial_prompt
        start_prompt += f"\n\n Today's date is {today_date_time(self.clock)}"

        content = [{"type": "text", "text": start_prompt}]

        self.history.append(
            {
                "role": "user",
                "content": content,
            }
        )

        consecutive_text_replies = 0
        clock = self.clock
        for i in range(self.rounds + 1):
            if self.iterations_callback is not None and i < self.rounds:
                self.iterations_callback(i + 1, self.rounds)

            if i == self.rounds - 1:
                new_content = [
                    {
                        "type": "text",
                        "text": "This is your last iteration in this trading round. I suggest you write a summary"
                        " of your actions with the write_memory function so that you maintain a good knowledge "
                        "for the next round.",
                    }
                ]
                self.history.append(
                    {
                        "role": "user",
                        "content": new_content,
                    }
                )

            if should_stop():
                self.rounds = self.initial_rounds - i - 1
                break

            try:
                request_start = time.monotonic()
                chat_response = self.client.chat.completions.create(
                    model=self.model_name,
                    messages=self.history,
                    tools=self.available_tools,
                    max_tokens=8196,
                    temperature=0.5,
                    top_p=0.95,
                    extra_body={
                        "top_k": 20,
                    },
                )
            # ruff: noqa: BLE001
            except Exception as e:
                if self.log_callback is not None:
                    self.log_callback(LogType.ERROR, str(e))
                break
            response_message = chat_response.choices[0].message
            # In a replay, thinking costs market time just like it would live.
            clock.on_agent_turn(time.monotonic() - request_start)

            if should_stop():
                self.rounds = self.initial_rounds - i - 1
                break

            self.log_model_returns(response_message)

            executed_action, has_stop = self.dispatcher.dispatch_function(
                response_message, self.history
            )
            if not executed_action:
                consecutive_text_replies += 1
                if consecutive_text_replies > MAX_TEXT_ONLY_REPLIES:
                    if self.log_callback is not None:
                        self.log_callback(
                            LogType.ERROR,
                            "Agent repeatedly replied without a tool call. Stopping",
                        )
                    break

                if self.log_callback is not None:
                    self.log_callback(
                        LogType.INFO,
                        "Returned response without tool call. Nudging agent.",
                    )
                self.history.append(
                    {
                        "role": "assistant",
                        "content": response_message.content or "",
                    }
                )
                self.history.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": "You replied without calling a tool. Continue trading by calling "
                                "one of the available tools (for example, 'wait' to monitor the market "
                                "later, or 'stop' to end the session).",
                            }
                        ],
                    }
                )
                continue

            consecutive_text_replies = 0

            if has_stop:
                if self.log_callback is not None:
                    self.log_callback(LogType.INFO, "Stop requested by agent.")
                break
