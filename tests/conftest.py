import pytest

from codesage import server


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test starts with an empty rate-limit window, so tests do not use up each other's allowance."""
    for limiter in server.limiters.values():
        limiter.reset()
    yield
