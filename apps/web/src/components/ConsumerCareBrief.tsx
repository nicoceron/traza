import { useLayoutEffect, useState } from "react";
import { consumerCareRecords, validateConsumerCareBrief, type ConsumerCareBrief } from "../consumer-briefs";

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
  const key = JSON.stringify([tenant, payload]);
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
