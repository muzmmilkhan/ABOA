"""Publishes runtime progress to the tenant's realtime channel (UI live updates)."""

import logging
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from aboa_agents.runtime.store import WorkflowRecord
from aboa_common.bus import events

log = logging.getLogger(__name__)


class RedisEventSink:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def workflow_event(self, workflow: WorkflowRecord, data: dict[str, Any]) -> None:
        try:
            await events.publish(
                self.redis,
                events.UiEvent(
                    type="workflow.updated",
                    tenant_id=workflow.tenant_id,
                    data={"id": str(workflow.id), **data},
                ),
            )
        except RedisError:  # best effort: the UI also polls
            log.warning("event publish failed", extra={"workflow_id": str(workflow.id)})
