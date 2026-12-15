"""Exports the compiled LangGraph workflow as a Mermaid diagram to docs/graph.mmd.

    python scripts/export_graph.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import RestaurantAgent  # noqa: E402
from app.tools.menu_tool import MenuTool  # noqa: E402


class _NoLLM:
    """The diagram only needs the graph structure, so no model is called."""


graph = RestaurantAgent(llm=_NoLLM(), menu=MenuTool()).graph.get_graph()
mermaid = graph.draw_mermaid()
path = ROOT / "docs" / "graph.mmd"
path.write_text(mermaid, encoding="utf-8")
nodes = [n for n in graph.nodes if not n.startswith("__")]
print(f"Saved {path.relative_to(ROOT)}: {len(nodes)} nodes, {len(graph.edges)} edges")
