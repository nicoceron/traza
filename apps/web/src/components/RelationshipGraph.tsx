import { useEffect, useMemo, useRef } from "react";
import type { Core } from "cytoscape";
import { graphCounterparties } from "../company-relationships";
import type { Relationship } from "../models";
import { relationshipClusters, type RelationshipCluster } from "../product-model";

export function RelationshipGraph({ relationships, subjectEntityId, subjectName, onSelectCounterparty, selectedCounterparty = null, counterparties }: { relationships: Relationship[]; subjectEntityId: string; subjectName: string; onSelectCounterparty?: (id: string) => void; selectedCounterparty?: string | null; counterparties?: RelationshipCluster[] }) {
  const host = useRef<HTMLDivElement>(null);
  const graphRef = useRef<Core | null>(null);
  const callback = useRef(onSelectCounterparty);
  const chosen = useRef(selectedCounterparty);
  const clusters = useMemo(
    () => counterparties ?? graphCounterparties(relationshipClusters(relationships, subjectEntityId), selectedCounterparty),
    [relationships, subjectEntityId, selectedCounterparty, counterparties],
  );
  const membership = JSON.stringify(clusters);
  useEffect(() => { callback.current = onSelectCounterparty; }, [onSelectCounterparty]);
  useEffect(() => {
    chosen.current = selectedCounterparty;
    const graph = graphRef.current;
    if (graph) { graph.elements().removeClass("cpdi-selected"); if (selectedCounterparty) graph.getElementById(selectedCounterparty).addClass("cpdi-selected"); }
  }, [selectedCounterparty]);

  useEffect(() => {
    let disposed = false;
    let destroy: () => void = () => {};
    void import("cytoscape").then(({ default: cytoscape }) => {
      if (!host.current || disposed) return;
      const elements = [
        { data: { id: subjectEntityId, label: subjectName, kind: "subject", weight: relationships.length } },
        ...clusters.flatMap((cluster) => [
          { data: { id: cluster.counterpartyId, label: cluster.counterpartyName, kind: "counterparty", weight: cluster.relationshipCount } },
          { data: { id: `edge-${cluster.counterpartyId}`, source: subjectEntityId, target: cluster.counterpartyId, weight: cluster.relationshipCount } },
        ]),
      ];
      const graph = cytoscape({
        container: host.current,
        elements,
        minZoom: 0.35,
        maxZoom: 2.2,
        autounselectify: true,
        style: [
          {
            selector: "node",
            style: {
              "background-color": "#24334f",
              color: "#dce8ff",
              label: "data(label)",
              "font-family": "Inter, ui-sans-serif, system-ui",
              "font-size": 10,
              "text-wrap": "ellipsis",
              "text-max-width": "110px",
              "text-valign": "bottom",
              "text-margin-y": 7,
              width: "mapData(weight, 1, 20, 18, 42)",
              height: "mapData(weight, 1, 20, 18, 42)",
            },
          },
          {
            selector: "node[kind = 'subject']",
            style: {
              "background-color": "#35d6c0",
              color: "#dce8ff",
              width: 58,
              height: 58,
              "font-size": 12,
              "font-weight": "bold",
            },
          },
          {
            selector: "edge",
            style: {
              width: "mapData(weight, 1, 20, 1, 6)",
              "line-color": "#6a7c9d",
              opacity: 0.58,
              "curve-style": "bezier",
            },
          },
          { selector: ".cpdi-selected", style: { "background-color": "#f0b95a", "line-color": "#f0b95a" } },
        ],
        layout: {
          name: "cose",
          animate: false,
          nodeRepulsion: 8500,
          idealEdgeLength: 110,
          randomize: true,
        },
      });
      graphRef.current = graph;
      if (chosen.current) graph.getElementById(chosen.current).addClass("cpdi-selected");
      graph.on("tap", "node[kind = 'counterparty']", event => callback.current?.(event.target.id()));
      const observer = new ResizeObserver(() => { graph.resize(); graph.fit(undefined, 30); });
      observer.observe(host.current);
      destroy = () => { observer.disconnect(); graph.destroy(); if (graphRef.current === graph) graphRef.current = null; };
    });
    return () => {
      disposed = true;
      destroy();
    };
  }, [membership, relationships.length, subjectEntityId, subjectName]);

  return (
    <div>
      <div ref={host} className="relationship-graph" role="img" aria-label={`Red de ${subjectName} con ${clusters.length} contrapartes priorizadas`} />
      <p className="chart-caption">Se muestran las {clusters.length} contrapartes priorizadas del filtro, incluyendo la seleccionada. El conjunto filtrado completo permanece en la tabla.</p>
    </div>
  );
}
