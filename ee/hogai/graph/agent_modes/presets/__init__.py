from posthog.schema import AgentMode

from ee.hogai.graph.agent_modes.presets.session_replay import session_replay_agent

from .product_analytics import product_analytics_agent
from .sql import sql_agent

MODE_REGISTRY = {
    AgentMode.PRODUCT_ANALYTICS: product_analytics_agent,
    AgentMode.SQL: sql_agent,
    AgentMode.SESSION_REPLAY: session_replay_agent,
}
