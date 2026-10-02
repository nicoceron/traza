import { useEffect, useRef, useState } from "react";
import { batchIntakeErrors, previewBatchFile, readBatchFile, type BatchFile, type BatchFilePreview, type BatchFileSelection } from "../batch-intake";

export function BatchFileIntake({ token, disabled, onChange }: { token: string; disabled: boolean; onChange: (selection: BatchFileSelection | null) => void }) {
  const [file, setFile] = useState<BatchFile | null>(null), [name, setName] = useState("");
  const [preview, setPreview] = useState<BatchFilePreview | null>(null), [column, setColumn] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const epoch = useRef(0), controller = useRef<AbortController | null>(null), input = useRef<HTMLInputElement | null>(null);
  useEffect(() => () => { epoch.current++; controller.current?.abort(); }, []);
  function invalidate() { const current = ++epoch.current; controller.current?.abort(); setPreview(null); setError(""); onChange(null); return current; }
  function failure(value: unknown) { const code = value instanceof Error ? value.message : ""; setError(batchIntakeErrors[code] ?? "No se pudo verificar el archivo. No se preparó ningún lote."); }
  async function inspect(body: BatchFile, current = invalidate()) {
    setBusy(true); controller.current = new AbortController();
    try {
      const result = await previewBatchFile(token, body, controller.current.signal);
      if (current !== epoch.current) return;
      setPreview(result); setColumn(result.case_id_column === null ? "" : String(result.case_id_column));
      if (!result.blockers.length && result.mapping_confirmed) onChange({ import_file: body, rows: result.rows.map(({ row_id, case_id }) => ({ row_id, case_id })) });
    } catch (value) { if (current === epoch.current) failure(value); }
    finally { if (current === epoch.current) setBusy(false); }
  }
  return <section className="stack" aria-label="Archivo de casos para lote">
    <label className="work-field">Archivo CSV UTF-8 · hasta 128 KiB, 100 filas y 20 columnas<input ref={input} type="file" accept=".csv,text/csv,text/tab-separated-values" disabled={disabled || busy} onChange={event => {
      const selected = event.target.files?.[0], current = invalidate(); setFile(null); setName(""); setColumn("");
      if (!selected) return;
      setBusy(true);
      void readBatchFile(selected).then(async value => { if (current !== epoch.current) return; const body = { csv_text: value.text, delimiter: value.delimiter, has_header: true, case_id_column: null }; setFile(body); setName(selected.name); await inspect(body, current); }).catch(value => { if (current === epoch.current) failure(value); }).finally(() => { if (current === epoch.current) setBusy(false); });
    }} /></label>
    <p>El archivo selecciona casos privados ya existentes. No crea empresas ni resuelve nombres o NIT. Las columnas ignoradas se validan y el archivo solo se mantiene durante esta preparación.</p>
    {file ? <>
      <p>{name}</p>
      <label className="work-field">Separador<select disabled={disabled || busy} value={file.delimiter} onChange={event => { invalidate(); setColumn(""); setFile({ ...file, delimiter: event.target.value as BatchFile["delimiter"], case_id_column: null }); }}><option value=",">Coma</option><option value=";">Punto y coma</option><option value={"\t"}>Tabulación</option></select></label>
      <label className="work-check"><input type="checkbox" disabled={disabled || busy} checked={file.has_header} onChange={event => { invalidate(); setColumn(""); setFile({ ...file, has_header: event.target.checked, case_id_column: null }); }} />La primera fila contiene nombres de columnas</label>
      <div className="action-row"><button type="button" className="button button-secondary" disabled={disabled || busy} onClick={() => void inspect({ ...file, case_id_column: null })}>Ver columnas y validar archivo</button><button type="button" className="button button-secondary" disabled={disabled || busy} onClick={() => { invalidate(); setFile(null); setName(""); setColumn(""); if (input.current) input.current.value = ""; }}>Descartar archivo</button></div>
    </> : null}
    {busy ? <p role="status">Verificando archivo y columnas…</p> : null}{error ? <p role="alert">{error}</p> : null}
    {preview && file ? <>
      <label className="work-field">Columna que contiene el ID completo del caso<select disabled={disabled || busy} value={column} onChange={event => { setColumn(event.target.value); onChange(null); setPreview({ ...preview, mapping_confirmed: false }); }}><option value="">Selecciona una columna</option>{preview.columns.map(value => <option key={value.index} value={value.index}>{value.index + 1} · {value.header}</option>)}</select></label>
      <button type="button" className="button button-secondary" disabled={disabled || busy || column === ""} onClick={() => void inspect({ ...file, case_id_column: Number(column) })}>Confirmar columna y validar filas</button>
      <p>{preview.rows.length} filas · {preview.rows.filter(row => row.duplicate_of).length} repetidas. Cada caso repetido comparte el resultado de su primera fila; no se consulta ni cobra dos veces.</p>
      {preview.blockers.map(code => <p role="status" key={code}>{batchIntakeErrors[code] ?? code}</p>)}
      <div className="table-scroll"><table className="data-table"><caption>Correspondencia original del archivo; no se ha ejecutado ninguna fila</caption><thead><tr><th>Fila del CSV</th><th>ID de caso</th><th>Validación</th></tr></thead><tbody>{preview.rows.map(row => <tr key={row.row_id}><td>{row.row_id}</td><td>{row.case_id || "Sin ID seleccionado"}</td><td>{row.error ? batchIntakeErrors[row.error] ?? row.error : row.duplicate_of ? `Repetida de la fila ${row.duplicate_of}` : "Formato válido; falta verificar acceso y política"}</td></tr>)}</tbody></table></div>
      {preview.mapping_confirmed && !preview.blockers.length ? <p role="status">Archivo y columna confirmados. Valida el alcance y las cuotas antes de crear el lote.</p> : null}
    </> : null}
  </section>;
}
