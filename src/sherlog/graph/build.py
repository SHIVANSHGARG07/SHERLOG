"""Assemble the W3 v0 graph (ADR-0001).

Five nodes, one path, no loop yet: the falsification loop and remediation arrive in W4/W5.
Replay is injected once here, so no node can decide to go to the network on its own.
"""

from __future__ import annotations

from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from sherlog.graph.nodes import build_nodes
from sherlog.graph.state import GraphState
from sherlog.llm.base import ModelBackend
from sherlog.mcp.journal import Replay


def build_graph(backend: ModelBackend, replay: Replay) -> CompiledStateGraph[GraphState]:
    nodes = build_nodes(backend, replay)
    graph = StateGraph(GraphState)
    for name, node in nodes.items():
        # LangGraph's StateNode Protocol does not line up with a plain Callable alias under
        # --strict; the runtime contract (state in, partial update out) is exercised by
        # tests/test_graph.py, which runs every node through the compiled graph.
        graph.add_node(name, cast(Any, node))
    graph.add_edge(START, "collect_signals")
    graph.add_edge("collect_signals", "generate_hypotheses")
    graph.add_edge("generate_hypotheses", "plan_tests")
    graph.add_edge("plan_tests", "evaluate")
    graph.add_edge("evaluate", "synthesise_rca")
    graph.add_edge("synthesise_rca", END)
    return graph.compile()
