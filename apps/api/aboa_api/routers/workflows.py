from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from aboa_api.auth.rbac import Principal, Role
from aboa_api.deps import DbSession, RedisDep, require
from aboa_api.schemas.workflows import (
    RetryStepRequest,
    StartWorkflowRequest,
    Timeline,
    WorkflowDetail,
    WorkflowPage,
    WorkflowSummary,
)
from aboa_api.services import workflow_service as svc
from aboa_common.workflow_states import WorkflowStatus

router = APIRouter(prefix="/workflows", tags=["workflows"])

Viewer = Annotated[Principal, Depends(require(Role.VIEWER))]
Rep = Annotated[Principal, Depends(require(Role.REP))]
Admin = Annotated[Principal, Depends(require(Role.ADMIN))]


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_workflow(
    body: StartWorkflowRequest, principal: Rep, session: DbSession, redis: RedisDep
) -> WorkflowSummary:
    return WorkflowSummary.model_validate(await svc.start(session, redis, principal, body))


@router.get("")
async def list_workflows(
    _: Viewer,
    session: DbSession,
    status_: Annotated[list[WorkflowStatus] | None, Query(alias="status")] = None,
    type_: Annotated[str | None, Query(alias="type")] = None,
    owner: UUID | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> WorkflowPage:
    return await svc.list_page(
        session,
        status=status_,
        type_=type_,
        owner=owner,
        created_from=from_,
        created_to=to,
        limit=limit,
        cursor=cursor,
    )


@router.get("/{workflow_id}")
async def get_workflow(workflow_id: UUID, _: Viewer, session: DbSession) -> WorkflowDetail:
    return await svc.detail(session, workflow_id)


@router.get("/{workflow_id}/timeline")
async def get_timeline(workflow_id: UUID, _: Viewer, session: DbSession) -> Timeline:
    return await svc.timeline(session, workflow_id)


# Custom-method style lifecycle endpoints, e.g. POST /workflows/{id}:pause (LLD section 3.1).
@router.post("/{workflow_id}:pause")
async def pause(
    workflow_id: UUID, principal: Rep, session: DbSession, redis: RedisDep
) -> WorkflowSummary:
    wf = await svc.transition(session, redis, principal, workflow_id, "pause")
    return WorkflowSummary.model_validate(wf)


@router.post("/{workflow_id}:resume")
async def resume(
    workflow_id: UUID, principal: Rep, session: DbSession, redis: RedisDep
) -> WorkflowSummary:
    wf = await svc.transition(session, redis, principal, workflow_id, "resume")
    return WorkflowSummary.model_validate(wf)


@router.post("/{workflow_id}:cancel")
async def cancel(
    workflow_id: UUID, principal: Rep, session: DbSession, redis: RedisDep
) -> WorkflowSummary:
    wf = await svc.transition(session, redis, principal, workflow_id, "cancel")
    return WorkflowSummary.model_validate(wf)


@router.post("/{workflow_id}:retry-step")
async def retry_step(
    workflow_id: UUID, body: RetryStepRequest, principal: Admin, session: DbSession, redis: RedisDep
) -> WorkflowSummary:
    wf = await svc.transition(
        session, redis, principal, workflow_id, "retry_step", {"step_key": body.step_key}
    )
    return WorkflowSummary.model_validate(wf)
