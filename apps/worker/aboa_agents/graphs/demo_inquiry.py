"""Demo workflow (Phase 2 exit gate): three tool calls by three agents, the last one a side effect.

    fetch_email (agent:email, email.get) -> search_kb (agent:knowledge, kb.search)
      -> update_crm (agent:crm, crm.upsert)

It exercises the full runtime path (worker, lock, checkpoints, node contract, gateway,
policy, agent tokens, MCP servers) without any LLM; Phase 3 adds the real sales graph.
"""

import operator
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from aboa_agents.runtime.node import RETRY, NodeContext, NodeEnv, agent_node
from aboa_agents.runtime.store import WorkflowRecord

GRAPH_TYPE = "demo_inquiry"


class DemoState(TypedDict, total=False):
    workflow_id: str
    message_id: str
    email: dict[str, Any]
    knowledge: list[dict[str, Any]]
    crm_record: dict[str, Any]
    completed_steps: Annotated[list[str], operator.add]


@agent_node("agent:email", "fetch_email")
async def fetch_email(state: dict[str, Any], ctx: NodeContext) -> dict[str, Any]:
    result = await ctx.call_tool("email.get", {"message_id": state["message_id"]})
    return {"email": result["message"]}


@agent_node("agent:knowledge", "search_kb")
async def search_kb(state: dict[str, Any], ctx: NodeContext) -> dict[str, Any]:
    result = await ctx.call_tool("kb.search", {"query": state["email"]["subject"], "k": 3})
    return {"knowledge": result["chunks"]}


@agent_node("agent:crm", "update_crm")
async def update_crm(state: dict[str, Any], ctx: NodeContext) -> dict[str, Any]:
    sender = state["email"]["from"]
    result = await ctx.call_tool(
        "crm.upsert",
        {
            "entity": "contact",
            "match_on": {"email": sender["email"]},
            "fields": {
                "name": sender.get("name", ""),
                "last_inquiry_subject": state["email"]["subject"],
                "kb_matches": len(state.get("knowledge", [])),
            },
        },
    )
    return {"crm_record": result["record"]}


def build(checkpointer: BaseCheckpointSaver[Any]) -> CompiledStateGraph[Any, NodeEnv, Any, Any]:
    g = StateGraph(DemoState, context_schema=NodeEnv)
    g.add_node("fetch_email", fetch_email, retry_policy=RETRY)
    g.add_node("search_kb", search_kb, retry_policy=RETRY)
    g.add_node("update_crm", update_crm, retry_policy=RETRY)
    g.add_edge(START, "fetch_email")
    g.add_edge("fetch_email", "search_kb")
    g.add_edge("search_kb", "update_crm")
    g.add_edge("update_crm", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(wf: WorkflowRecord) -> dict[str, Any]:
    return {
        "workflow_id": str(wf.id),
        "message_id": str(wf.trigger.get("message_id", "msg-demo-1")),
        "completed_steps": [],
    }


def summarize(values: dict[str, Any]) -> dict[str, Any]:
    record = values.get("crm_record") or {}
    return {
        "crm_record_id": record.get("id"),
        "kb_matches": len(values.get("knowledge") or []),
        "completed_steps": values.get("completed_steps", []),
    }
