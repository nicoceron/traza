import { useEffect, useRef } from "react";
import type { graphElements } from "../investigations";

type Elements = ReturnType<typeof graphElements>;

/** Cytoscape over reviewed typed edges only; the edge table is the equivalent view. */
export function InvestigationEvidenceGraph({ elements, selectedId, onSelect }: { elements: Elements; selectedId: string | null; onSelect: (observationId: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const graph = useRef<{ select: (id: string | null) => void } | null>(null);
  const latest = useRef(onSelect);
  latest.current = onSelect;
  useEffect(() => {
    let disposed = false, destroy = () => {};
    void import("cytoscape").then(({ default: cytoscape }) => {
      if (!host.current || disposed) return;
      const cy = cytoscape({
        container: host.current, minZoom: 0.3, maxZoom: 2.5,
        elements: [
          ...elements.nodes.map(node => ({ data: { id: `n:${node.id}`, label: node.label, kind: node.kind } })),
          ...elements.edges.map(edge => ({ data: { id: `e:${edge.id}`, source: `n:${edge.source}`, target: `n:${edge.target}`, observation: edge.observationId } })),
        ],
        style: [
          { selector: "node", style: { "background-color": "#24334f", color: "#dce8ff", label: "data(label)", "font-size": 10, "text-wrap": "ellipsis", "text-max-width": "120px", "text-valign": "bottom", "text-margin-y": 6, width: 22, height: 22 } },
          { selector: "node[kind = 'source']", style: { "background-color": "#35d6c0", width: 34, height: 34 } },
          { selector: "edge", style: { width: 2, "line-color": "#6a7c9d", "target-arrow-color": "#6a7c9d", "target-arrow-shape": "triangle", "curve-style": "bezier" } },
          { selector: "edge.selected-evidence", style: { width: 5, "line-color": "#f0b95a", "target-arrow-color": "#f0b95a" } },
        ],
        layout: { name: "cose", animate: false, randomize: false, nodeRepulsion: 9000, idealEdgeLength: 110 },
      });
      cy.on("tap", "edge", event => latest.current(String(event.target.data("observation"))));
      cy.on("tap", "node", event => {
        const edge = event.target.connectedEdges()[0];
        if (edge) latest.current(String(edge.data("observation")));
      });
      graph.current = { select: id => { cy.edges().removeClass("selected-evidence"); if (id) cy.getElementById(`e:${id}`).addClass("selected-evidence"); } };
      graph.current.select(selectedId);
      const observer = new ResizeObserver(() => { cy.resize(); cy.fit(undefined, 24); }); observer.observe(host.current);
      destroy = () => { observer.disconnect(); graph.current = null; cy.destroy(); };
    });
    return () => { disposed = true; destroy(); };
    // selectedId is applied by the effect below without rebuilding the graph.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [elements]);
  useEffect(() => { graph.current?.select(selectedId); }, [selectedId]);
  return <div ref={host} className="relationship-graph investigation-graph" role="img" aria-label={`Relaciones revisadas: ${elements.edges.length} aristas entre ${elements.nodes.length} nodos. La tabla siguiente contiene la misma información.`} />;
}
