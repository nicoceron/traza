import { useState } from "react";
import { extractionHistory, reviewLabels, type DocumentCurrent, type ExtractionView } from "../documents";

type Props = {
  item: ExtractionView; token: string; tenant: string; busy: boolean;
  run: (work: (current: DocumentCurrent) => Promise<void>) => Promise<void>;
};
/** A finite snapshot, descending by immutable revision; every page reauthorizes the case. */
export function ExtractionHistory({ item, token, tenant, busy, run }: Props) {
  const [items, setItems] = useState<ExtractionView[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  function load(more: boolean) {
    const prior = more ? items ?? [] : [];
    const before = more ? cursor : String(item.extraction.revision + 1);
    setItems(null); setCursor(null);
    void run(async current => {
      const page = await extractionHistory(token, tenant, item.extraction, before ?? undefined);
      if (!current()) return;
      if (prior.length && page.items.length && prior.at(-1)!.extraction.previous_sha256 !== page.items[0]!.extraction.sha256) throw new Error("DOCUMENT_INTEGRITY_INVALID");
      setItems([...prior, ...page.items]); setCursor(page.next_cursor);
    });
  }
  return <div className="stack">
    <button type="button" className="button button-secondary" disabled={busy} onClick={() => load(false)}>Ver historial del valor</button>
    {items !== null ? <section aria-label={`Historial de ${item.extraction.label}`}>
      <p>Revisiones hasta la {item.extraction.revision}. El historial conserva lo registrado; una revisión anterior no demuestra respaldo vigente.</p>
      {items.map(value => <details className="work-supplier" key={value.extraction.sha256}>
        <summary>Revisión {value.extraction.revision} · {reviewLabels[value.extraction.review]}</summary>
        <p>{value.extraction.label}: {value.value ?? "Contenido eliminado"}</p>
        <p>Página {value.extraction.locator.page_number} · <q>{value.quote ?? "Contenido eliminado"}</q></p>
        <p>{value.extraction.updated_by} · {new Date(value.extraction.updated_at).toLocaleString("es-CO")}</p>
        <p>{value.extraction.rationale || "Registro inicial sin revisión."}</p>
        <code className="hash-text">{value.extraction.sha256}</code>
      </details>)}
      {!items.length ? <p>No hay revisiones en esta página.</p> : null}
      {cursor ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => load(true)}>Ver revisiones anteriores</button> : null}
    </section> : null}
  </div>;
}
