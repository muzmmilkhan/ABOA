import fakeredis
import pytest

from aboa_agents.runtime.testing import LocalStack


@pytest.fixture
def stack() -> LocalStack:
    return LocalStack(redis=fakeredis.FakeAsyncRedis())
