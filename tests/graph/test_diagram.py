"""O diagrama em docs/graph.mmd é gerado do código e não pode se afastar dele."""

import os
from pathlib import Path

from self_service_agent.graph.builder import build_graph

SNAPSHOT = Path(__file__).resolve().parents[2] / "docs" / "graph.mmd"


def test_mermaid_diagram_matches_snapshot() -> None:
    diagram = build_graph().get_graph().draw_mermaid()
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.write_text(diagram, encoding="utf-8")
    assert SNAPSHOT.exists(), "Gere o snapshot com `make snapshot`."
    assert diagram == SNAPSHOT.read_text(encoding="utf-8"), (
        "O grafo mudou. Confira e atualize com `make snapshot`."
    )
