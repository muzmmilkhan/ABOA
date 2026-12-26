"""Workflow type -> graph. Unknown types park the workflow in NEEDS_ATTENTION."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from aboa_agents.graphs import demo_inquiry
from aboa_agents.runtime.node import NodeEnv
from aboa_agents.runtime.store import WorkflowRecord

CompiledGraph = CompiledStateGraph[Any, NodeEnv, Any, Any]


@dataclass(frozen=True)
class GraphSpec:
    type: str
    build: Callable[[BaseCheckpointSaver[Any]], CompiledGraph]
    initial_state: Callable[[WorkflowRecord], dict[str, Any]]
    summarize: Callable[[dict[str, Any]], dict[str, Any]]


DEFAULT_GRAPHS: dict[str, GraphSpec] = {
    demo_inquiry.GRAPH_TYPE: GraphSpec(
        demo_inquiry.GRAPH_TYPE,
        demo_inquiry.build,
        demo_inquiry.initial_state,
        demo_inquiry.summarize,
    ),
}
