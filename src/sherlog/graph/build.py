"""Assemble the run graph (ADR-0001).

Signals → hypotheses → falsification loop → cited report → closed-catalog plan.
Approval and execution live outside the graph (ADR-0004's two-phase gate), so
investigation has no mutation client to call. Replay is injected once here, so no
node can decide to go to the network on its own.
"""

from __future__ import annotations

from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from sherlog.graph.nodes import build_nodes, next_after_evaluate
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
    # The falsification loop: evaluate sends the run back to plan_tests while any hypothesis
    # is still open and has an untried test; otherwise it falls through to the report.
    graph.add_conditional_edges(
        "evaluate",
        next_after_evaluate,
        {"plan_tests": "plan_tests", "synthesise_rca": "synthesise_rca"},
    )
    graph.add_edge("synthesise_rca", "draft_remediation")
    graph.add_edge("draft_remediation", END)
    return graph.compile()
