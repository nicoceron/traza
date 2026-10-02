import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import {
  consumerCareRecords, consumerCareRequestSchema,
  previewConsumerCareBrief, saveConsumerCareBrief, validateConsumerCareBrief,
  type ConsumerCareBrief, type ConsumerCareRequest,
} from "../consumer-briefs";
import { reconcileWork, workPending } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { Panel } from "./ui";

const number = (value: number) => new Intl.NumberFormat("es-CO", {
  maximumFractionDigits: 3,
}).format(value);

export function ConsumerCareDetails({ brief }: { brief: ConsumerCareBrief }) {
  const rows = consumerCareRecords(brief);
  return (
    <section className="stack" aria-label="Estimaciones ENUT retenidas">
      <h3>{brief.request.title}</h3>
      <p>{brief.request.question}</p>
      <p><strong>{brief.annex_label}</strong> · septiembre de 2024–agosto de 2025 · personas de 10 años y más.</p>
      <p>Las selecciones territoriales de la página no modifican este dominio nacional. Participación y tiempo tienen denominadores diferentes.</p>
      {(["percent", "minutes_per_participant_day"] as const).map(unit => (
        <section key={unit}>
          <h4>{unit === "percent" ? "Participación en la actividad publicada" : "Tiempo diario entre quienes participaron"}</h4>
          <div
            className="table-scroll" role="region" tabIndex={0}
            aria-label={unit === "percent" ? "Participación publicada" : "Tiempo por participante"}
          >
            <table className="data-table">
              <caption>{unit === "percent" ? "Porcentaje de la población de 10 años y más de cada cohorte" : "Promedio por participante; no es el promedio de toda la población"}</caption>
              <thead>
                <tr>
                  <th>Cohorte publicada</th><th>Estimación</th>
                  <th>Intervalo publicado del 95%</th><th>Denominador publicado</th>
                </tr>
              </thead>
              <tbody>
                {rows.filter(row => row.unit === unit).map(row => (
                  <tr key={row.indicator_id}>
                    <th>{row.cohort.label}</th>
                    <td>
                      <strong>{unit === "percent" ? `${number(row.value)} %` : `${row.published_value} hh:mm`}</strong>
                      {unit !== "percent" ? <p>{number(row.value)} minutos por participante y día</p> : null}
                    </td>
                    <td>
                      {number(row.confidence_interval.lower)}–{number(row.confidence_interval.upper)} {unit === "percent" ? "%" : "minutos por participante y día"}
                    </td>
                    <td>
                      {row.denominator.published_value === null
                        ? "Número de participantes no publicado; no calculado"
                        : `${number(row.denominator.published_value)} miles de personas de 10 años y más`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}
      <ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul>
      <details>
        <summary>Fuentes, celdas y método</summary>
        {rows.map(row => (
          <section key={row.indicator_id}>
            <h4>{row.cohort.label} · {row.label}</h4>
            <p>{row.population} · {row.reference_period}</p>
            <p>
              <a href={row.source_url} target="_blank" rel="noreferrer">Anexo oficial DANE</a>
              {" "}· hoja {row.source_locator.sheet} · celda {row.source_locator.cell}
              {" "}· CVE {number(row.coefficient_of_variation_percent)} %
            </p>
            <p className="hash-text">SHA-256 del anexo: {row.source_sha256}</p>
            <ul>{row.caveats.map((note, index) => <li key={index}>{note}</li>)}</ul>
          </section>
        ))}
        <p className="hash-text">Registro: {brief.snapshot.registry_revision}</p>
        <p className="hash-text">Publicación retenida: {brief.snapshot.indicator_revision}</p>
        <p className="hash-text">Vista revisada: {brief.sha256}</p>
      </details>
    </section>
  );
}

export function SavedConsumerCareBrief({ payload, tenant }: {
  payload: Record<string, unknown>; tenant: string;
}) {
  const key = JSON.stringify(payload);
  const [verified, setVerified] = useState<{
    key: string; brief: ConsumerCareBrief | null;
  } | null>(null);
  useLayoutEffect(() => {
    let current = true;
    setVerified(null);
    void validateConsumerCareBrief(payload, {
      tenant, actor: String(payload.principal_id ?? ""),
    }).then(brief => {
      if (current) setVerified({ key, brief });
    }).catch(() => {
      if (current) setVerified({ key, brief: null });
    });
    return () => { current = false; };
  }, [key, tenant]);

  if (verified?.key !== key) return <p role="status">Verificando las celdas retenidas…</p>;
  return verified.brief
    ? <ConsumerCareDetails brief={verified.brief} />
    : <p role="alert">El informe retenido no supera la verificación; no se muestran cifras sustitutas.</p>;
}

export function ConsumerCarePanel() {
  const { session } = usePrivateWorkspace();
  return (
    <Panel
      title="Evidencia de consumidores · cuidado y uso del tiempo"
      subtitle="Una pregunta publicada de ENUT: participación y tiempo en actividades con menores de cinco años del hogar."
    >
      <p>Elige un anexo y las cohortes publicadas para revisar entre dos y seis celdas nacionales. Este informe no estima demanda de cuidado ni clientes potenciales.</p>
      <PrivateWorkspaceAccess />
      {session ? (
        <Actions
          key={JSON.stringify([session.token, session.expiresAt, session.principal])}
          token={session.token} tenant={session.principal.tenant_id!}
          actor={session.principal.principal_id}
          canCreate={
            session.principal.permissions.some(p => p === "case:create" || p === "*") &&
            session.principal.permissions.some(p => p === "entity:read" || p === "*")
          }
        />
      ) : null}
    </Panel>
  );
}

function Actions({ token, tenant, actor, canCreate }: {
  token: string; tenant: string; actor: string; canCreate: boolean;
}) {
  const [title, setTitle] = useState("");
  const [question, setQuestion] = useState("");
  const [annex, setAnnex] = useState("");
  const [cohorts, setCohorts] = useState<ConsumerCareRequest["cohorts"]>([]);
  const [preview, setPreview] = useState<{ key: string; brief: ConsumerCareBrief } | null>(null);
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [, refresh] = useState(0);
  const epoch = useRef(0);
  const locked = useRef(false);
  const requestRef = useRef("");
  const scope = { tenant, actor };
  const parsed = consumerCareRequestSchema.safeParse({
    topic: "household-child-under-five-care", annex, geography: "national",
    period: "2024-2025", cohorts, title: title.trim(), question: question.trim(),
  });
  const request = parsed.success ? parsed.data : null;
  const key = JSON.stringify(request);
  requestRef.current = key;
  useLayoutEffect(() => {
    locked.current = false;
    return () => { epoch.current += 1; };
  }, []);

  const run = async (
    action: (current: () => boolean) => Promise<void>, bindRequest = true,
  ) => {
    if (locked.current) return;
    locked.current = true;
    setPreview(null);
    setSaved("");
    setError("");
    setBusy(true);
    const generation = epoch.current;
    const current = () => generation === epoch.current && (!bindRequest || requestRef.current === key);
    try {
      await action(current);
    } catch {
      if (current()) setError("No se pudo verificar la operación con el acceso y las fuentes actuales. Conserva y reconcilia cualquier guardado pendiente antes de iniciar otro.");
    } finally {
      if (generation === epoch.current) {
        locked.current = false;
        setBusy(false);
        refresh(v => v + 1);
      }
    }
  };
  const reviewed = preview?.key === key ? preview.brief : null;

  return (
    <>
      <label>
        Título del caso
        <input maxLength={200} value={title} disabled={busy} onChange={event => setTitle(event.target.value)} />
      </label>
      <label>
        Pregunta de tu análisis
        <textarea maxLength={1000} value={question} disabled={busy} onChange={event => setQuestion(event.target.value)} />
      </label>
      <label>
        Anexo y dominio nacional
        <select value={annex} disabled={busy} onChange={event => setAnnex(event.target.value)}>
          <option value="">Selecciona un anexo</option>
          <option value="comparable_previous_waves_2024_2025">Anexo comparable con ondas anteriores · total nacional publicado</option>
          <option value="eight_regions_2024_2025">Anexo de ocho regiones · total nacional publicado</option>
        </select>
      </label>
      <fieldset disabled={busy}>
        <legend>Cohortes publicadas · personas de 10 años y más</legend>
        {(["Total", "Hombre", "Mujer"] as const).map(label => (
          <label key={label}>
            <input
              type="checkbox" checked={cohorts.includes(label)}
              onChange={event => setCohorts(values => event.target.checked
                ? [...values, label] : values.filter(value => value !== label))}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <p>Periodo fijo: septiembre de 2024–agosto de 2025. Ámbito fijo: el total nacional del anexo elegido. No hay desglose municipal en este informe.</p>
      <button
        className="button button-primary" disabled={!request || !canCreate || busy}
        onClick={() => {
          if (request) void run(async current => {
            const brief = await previewConsumerCareBrief(token, scope, request, current);
            if (current()) setPreview({ key, brief });
          });
        }}
      >Revisar celdas publicadas</button>
      {reviewed ? (
        <>
          <ConsumerCareDetails brief={reviewed} />
          <button
            className="button button-primary" disabled={busy || !canCreate}
            onClick={() => void run(async current => {
              const work = await saveConsumerCareBrief(token, scope, reviewed, current);
              if (current()) setSaved(work.case_id);
            })}
          >Guardar revisión exacta en un caso</button>
        </>
      ) : null}
      {workPending(scope) ? (
        <p>
          Hay un guardado sin confirmar.{" "}
          <button
            disabled={busy}
            onClick={() => void run(async current => {
              const work = await reconcileWork(token, scope, current);
              if (current()) setSaved(work.case_id);
            }, false)}
          >Reconciliar guardado pendiente</button>
        </p>
      ) : null}
      {saved ? (
        <p role="status">
          Caso guardado y lectura verificada.{" "}
          <Link to="/cases/$caseId" params={{ caseId: saved }}>Abrir caso y preparar informe</Link>
        </p>
      ) : null}
      {error ? <p role="alert">{error}</p> : null}
    </>
  );
}
