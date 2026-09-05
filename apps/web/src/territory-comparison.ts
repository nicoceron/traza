import type { GeographyProfile, MetricResult } from "./models";

// Curated fields from the promoted DANE contracts, never inferred from a label.
export const comparisonMetrics = [
  { id: "gdp-growth", version: "profile-dane-department-gdp-v2", field: "annual_real_growth_percent", label: "Crecimiento real del PIB", unit: "%", differenceUnit: "puntos porcentuales" },
  { id: "gdp", version: "profile-dane-department-gdp-v2", field: "current_price_cop_billions", label: "PIB a precios corrientes", unit: "miles de millones COP", differenceUnit: "miles de millones COP" },
  { id: "gdp-per-capita", version: "profile-dane-department-gdp-v2", field: "current_price_per_capita_cop", label: "PIB por habitante", unit: "COP corrientes", differenceUnit: "COP corrientes" },
  { id: "population", version: "profile-dane-department-population-v2", field: "total_population", label: "Población total", unit: "personas", differenceUnit: "personas" },
  { id: "poverty", version: "profile-dane-department-poverty-v1", field: "monetary_poverty_percent", label: "Pobreza monetaria", unit: "%", differenceUnit: "puntos porcentuales" },
  { id: "business", version: "profile-dane-department-cenu-v2", field: "business_unit_count", label: "Unidades económicas CENU", unit: "unidades", differenceUnit: "unidades" },
] as const;
export type ComparisonMetric = typeof comparisonMetrics[number];

export function finiteObservation(value: unknown): number | null {
  if ((typeof value !== "number" && typeof value !== "string") || (typeof value === "string" && !value.trim())) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function observations(metric: MetricResult | undefined, field: string) {
  const values = new Map<string, number>();
  const seen = new Set<string>();
  for (const row of metric?.rows ?? []) {
    const period = row.period;
    if (typeof period !== "string" || !/^\d{4}(?:-\d{2})?$/.test(period)) continue;
    // Multiple rows in the same period imply an unselected dimension. Fail closed.
    if (seen.has(period)) { values.delete(period); continue; }
    seen.add(period);
    const value = finiteObservation(row[field]);
    if (value !== null) values.set(period, value);
  }
  return values;
}

export function compareTerritories(left: GeographyProfile, right: GeographyProfile, spec: ComparisonMetric) {
  const leftMetric = left.metrics.find(item => item.metric_version_id === spec.version);
  const rightMetric = right.metrics.find(item => item.metric_version_id === spec.version);
  let reason: string | null = null;
  if (left.geography.geography_id === right.geography.geography_id) reason = "Selecciona dos departamentos diferentes.";
  else if ([left, right].some(profile => profile.geography.scheme !== "DIVIPOLA" || profile.geography.level !== "department")) reason = "Solo se comparan departamentos DIVIPOLA; no se mezclan niveles geográficos.";
  else if (left.geography.geography_version_id !== right.geography.geography_version_id) reason = "Las versiones de geografía no coinciden.";
  else if (!leftMetric || !rightMetric) reason = "El indicador no está disponible en ambos departamentos bajo la misma versión.";
  const a = observations(leftMetric, spec.field);
  const b = observations(rightMetric, spec.field);
  const rows = reason ? [] : [...a.keys()].filter(period => b.has(period)).sort().map(period => ({ period, left: a.get(period)!, right: b.get(period)!, difference: a.get(period)! - b.get(period)! }));
  if (!rows.length && !reason) reason = "No existen periodos comunes con valores numéricos inequívocos. Los vacíos no se sustituyen por cero.";
  return { spec, rows, reason, evidence: [...(leftMetric?.evidence ?? []), ...(rightMetric?.evidence ?? [])], warnings: [...new Set([...left.caveats, ...right.caveats, ...(leftMetric?.warnings ?? []), ...(rightMetric?.warnings ?? [])])] };
}
