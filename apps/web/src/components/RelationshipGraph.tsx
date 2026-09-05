import { useEffect, useMemo, useRef } from "react";
import type { Relationship } from "../models";
import { relationshipClusters } from "../product-model";

export function RelationshipGraph({ relationships, subjectEntityId, subjectName, onSelectCounterparty }: { relationships: Relationship[]; subjectEntityId: string; subjectName: string; onSelectCounterparty?: (id: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const clusters = useMemo(
    () => relationshipClusters(relationships, subjectEntityId).slice(0, 80),
    [relationships, subjectEntityId],
  );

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
          { selector: ":selected", style: { "background-color": "#f0b95a", "line-color": "#f0b95a" } },
        ],
        layout: {
          name: "cose",
          animate: false,
          nodeRepulsion: 8500,
          idealEdgeLength: 110,
          randomize: true,
        },
      });
      graph.on("tap", "node[kind = 'counterparty']", event => onSelectCounterparty?.(event.target.id()));
      const observer = new ResizeObserver(() => { graph.resize(); graph.fit(undefined, 30); });
      observer.observe(host.current);
      destroy = () => { observer.disconnect(); graph.destroy(); };
    });
    return () => {
      disposed = true;
      destroy();
    };
  }, [clusters, relationships.length, subjectEntityId, subjectName, onSelectCounterparty]);

  return (
    <div>
      <div ref={host} className="relationship-graph" role="img" aria-label={`Red de ${subjectName} con ${clusters.length} contrapartes priorizadas`} />
      <p className="chart-caption">Se muestran las {clusters.length} contrapartes con más relaciones. El conteo completo permanece en la tabla y el dossier.</p>
    </div>
  );
}
