export type ResultRow = Record<string, unknown>;

export function formatNumber(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) return new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(value);
  if (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) {
    return new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(Number(value));
  }
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

export function metricDomain(value: string): "GDP / activity" | "Labor" | "SIPSA" | "CENU" | "SECOP" | "BanRep macro" | "DIAN trade" | "Population" | "Regional demand" | "Other" {
  const text = value.toLowerCase();
  if (/gdp|pib|activity|economic/.test(text)) return "GDP / activity";
  if (/labor|labour|empleo|geih|unemployment|desempleo/.test(text)) return "Labor";
  if (/sipsa|agricultural|wholesale|food price|abastecimiento/.test(text)) return "SIPSA";
  if (/cenu|census|censo/.test(text)) return "CENU";
  if (/secop|procurement|contract|contrat/.test(text)) return "SECOP";
  if (/banrep|macro|interest|inflation|monetary|ipc/.test(text)) return "BanRep macro";
  if (/dian|trade|export|import|aduan/.test(text)) return "DIAN trade";
  if (/population|población|poblacion|demograph/.test(text)) return "Population";
  if (/demand|consumption|regional/.test(text)) return "Regional demand";
  return "Other";
}

export function statusFromRows(rows: ResultRow[]): "provisional" | "suppressed" | "available" | "empty" {
  if (rows.length === 0) return "empty";
  const values = rows.flatMap((row) => Object.values(row).map((value) => String(value ?? "").toLowerCase()));
  if (values.some((value) => /suppress|confidential|redacted|masked/.test(value))) return "suppressed";
  if (values.some((value) => /provisional|preliminary|estimate|estimado/.test(value))) return "provisional";
  return "available";
}

export function errorKind(status: number): "auth" | "forbidden" | "degraded" | "failure" {
  if (status === 401) return "auth";
  if (status === 403) return "forbidden";
  if (status === 503 || status === 429 || status >= 500) return "degraded";
  return "failure";
}

export function humanizeStatus(value: unknown): string {
  return String(value ?? "unknown").replace(/[_-]+/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}
