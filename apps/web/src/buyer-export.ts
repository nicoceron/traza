import { dateLabels, endDateLabels, stageLabels, verifySnapshotHashes, type BuyerSnapshot } from "./opportunities";

// Source descriptions can contain newlines, quotes or spreadsheet formulas.
function cell(value: string | number | null | undefined) {
  const text = String(value ?? "").replaceAll("\u0000", "");
  const literal = /^[\s\p{Cf}]*[=+@\-＝＋－＠]/u.test(text) || /^[\r\n\t]/.test(text) ? "'" + text : text;
  return '"' + literal.replaceAll('"', '""') + '"';
}

export async function downloadBuyerPage(snapshot: BuyerSnapshot, selection: string[]) {
  await verifySnapshotHashes(snapshot);
  const { scope } = snapshot;
  const rows = selection.length ? snapshot.rows.filter(row => selection.includes(row.observation_id)) : snapshot.rows;
  if (!rows.length || (selection.length && rows.length !== selection.length)) throw new Error("BUYER_SELECTION_INVALID");
  const values = [
    ["Comprador", "Identificador publicado", "Departamento", "Ciudad", "Registro", "Descripción",
      "Clasificación", "Estado publicado", dateLabels[snapshot.date_basis], endDateLabels[scope.stage],
      "Enlace oficial", "Etapa", "Año", "Frase pública", "Departamento consultado", "Inicio ventana de 90 días",
      "Página", "Hay más filas", "Fila fuente", "Fuente", "Revisión", "Consulta UTC", "Captura", "Créditos", "Licencia", "Alcance"],
    ...rows.map(row => [row.buyer_name, row.buyer_identifier, row.buyer_department, row.buyer_city,
      row.record_id, row.description, row.classification, row.source_status, row.reference_date, row.end_date,
      row.source_url, stageLabels[scope.stage], scope.year, scope.term, scope.department ?? "Nacional", scope.window_start,
      scope.page ?? 1, snapshot.truncated ? "Sí" : "No", row.source_row_id, snapshot.source_url, snapshot.source_revision,
      snapshot.observed_at, snapshot.snapshot_id, "SECOP II · Colombia Compra Eficiente · Selección y normalización por Traza",
      "https://creativecommons.org/licenses/by-sa/4.0/", "Consulta parcial. Verifica vigencia, plazos y modificaciones en SECOP II."]),
  ];
  const csv = values.map(row => row.map(cell).join(";")).join("\r\n");
  const url = URL.createObjectURL(new Blob(["\uFEFF", csv, "\r\n"], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `traza-${scope.stage}-${scope.year}-p${scope.page ?? 1}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
