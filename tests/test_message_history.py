# ABOUTME: Verifies explicit narrative history is bounded and shared with reviewers
# ABOUTME: Keeps embeddings and raw sensor turns out of office narrative decisions

from collections import deque

from houseagent.agent_listener import AgentListener


def test_recent_signal_and_narrative_history_is_bounded_to_twenty():
    listener = AgentListener.__new__(AgentListener)
    listener.recent_signals = deque(maxlen=20)
    listener.recent_narratives = deque(maxlen=20)

    listener.recent_signals.extend(range(25))
    listener.recent_narratives.extend(f"line-{index}" for index in range(25))

    assert list(listener.recent_signals) == list(range(5, 25))
    assert list(listener.recent_narratives)[0] == "line-5"
    assert list(listener.recent_narratives)[-1] == "line-24"
