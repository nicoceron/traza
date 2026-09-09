import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { beforeAll, describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { SurveyIndicatorEvidence } from "../src/components/SurveyExplorerIndicators";
import { submitSurveyIndicatorSearch, surveyIndicatorParameters, surveyDetailSchema, surveyIndicatorSchema, surveyIndicatorsSchema, surveyListSchema, surveyRecordIdSchema, surveyRecordLabel, surveyStudySchema, surveyUnitLabel } from "../src/survey";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const available = existsSync(`${root}/.venv/bin/python`) && existsSync(`${root}/releases/native_stack_r1/data/survey-discovery/manifest.json`);

// Direct product reader over immutable retained files. No fetch stubs, synthetic
// estimates, raw respondent records, source downloads or deployment acceptance.
describe.skipIf(!available)("retained survey producer/consumer integration", () => {
  const read = () => JSON.parse(execFileSync(`${root}/.venv/bin/python`, ["-c", `
import json
from pathlib import Path
from ops.runtime.survey_reads import SurveyReads
r = SurveyReads(Path("releases/native_stack_r1/data"))
pages = [r.search(offset=n, limit=100) for n in range(0, len(r.studies), 100)]
details = [r.get(k, limit=100) for k in ("691", "910", "566", "914")]
details += [r.get(k,limit=100) for k in r.studies if k.startswith("publication-")]
indicators = [r.indicators(k, offset=n, limit=100) for k, rows in list(r.indicator_rows.items()) if rows for n in range(0, len(rows), 100)]
print(json.dumps({"pages": pages, "details": details, "indicators": indicators,
  "variable_search": r.search(query="P5421"), "empty_estimates": r.indicators("691"),
  "filtered": [{"query": q, "page": r.indicators(k,query=q), "next": r.indicators(k,query=q,offset=100), "studies": r.search(query=q)} for k,q in (("910","deporte"),("910","hobbies"),("691","juegos"))],
  "no_match": r.indicators("910",query="zzzzzzzzzzzzzzzzzzzz")}))
`], { cwd: root, encoding: "utf8", maxBuffer: 32 * 1024 * 1024, timeout: 60_000 }));
  let retained: ReturnType<typeof read>;
  beforeAll(() => { retained = read(); }, 60_000);

  it("validates all study summaries and bounded actual variable detail pages", () => {
    const pages = retained.pages.map((page: unknown) => surveyListSchema.parse(page));
    expect(pages.reduce((n: number, page: { items: unknown[] }) => n + page.items.length, 0)).toBe(pages[0].total);
    expect(pages[0].total).toBeGreaterThan(0);
    for (const detail of retained.details) {
      const parsed = surveyDetailSchema.parse(detail);
      expect(parsed.study.semantic_approved).toBe(false);
    }
    expect(surveyListSchema.parse(retained.variable_search).items.some(study => study.study_id === "691")).toBe(true);
  }, 60_000);

  it("validates every currently retained serving indicator and explicit empty status", () => {
    for (const page of retained.indicators) {
      const parsed = surveyIndicatorsSchema.parse(page);
      expect(parsed.status).toBe("published_estimates");
      expect(parsed.items.every(row => row.source_sha256.length === 64)).toBe(true);
    }
    const cultural = surveyIndicatorsSchema.parse(retained.empty_estimates);
    if (cultural.total === 0) expect(cultural.status).toBe("not_materialized");
    else expect(cultural.status).toBe("published_estimates");
  });

  it("validates server-filtered actual measures, paging and study discovery", () => {
    let found = 0;
    for (const entry of retained.filtered) {
      const page = surveyIndicatorsSchema.parse(entry.page);
      const next = surveyIndicatorsSchema.parse(entry.next);
      const studies = surveyListSchema.parse(entry.studies);
      expect(next.total).toBe(page.total);
      expect(next.offset).toBe(100);
      expect(page.items.some(row => next.items.some(other => other.indicator_id === row.indicator_id))).toBe(false);
      if (page.total > 0) {
        found += 1;
        expect(studies.items.some(study => study.study_id === page.study_id)).toBe(true);
      }
    }
    expect(found).toBeGreaterThan(0);
    expect(surveyIndicatorsSchema.parse(retained.no_match).total).toBe(0);
    expect(surveyIndicatorsSchema.parse(retained.no_match).status).toBe("no_matching_estimates");
  });

  it("rejects malformed availability and missing source evidence (negative controls)", () => {
    expect(surveyIndicatorsSchema.safeParse({ ...retained.empty_estimates, status: "not_materialized", total: 1 }).success).toBe(false);
    expect(surveyIndicatorsSchema.safeParse({ ...retained.empty_estimates, status: "no_matching_estimates", total: 1 }).success).toBe(false);
    const row = retained.indicators.flatMap((page: { items: unknown[] }) => page.items)[0];
    if (row) {
      expect(surveyIndicatorSchema.safeParse({ ...row, source_sha256: "" }).success).toBe(false);
      expect(surveyIndicatorSchema.safeParse({ ...row, value: null }).success).toBe(false);
      expect(surveyIndicatorSchema.safeParse({ ...row, unit: "percent", value: 101 }).success).toBe(false);
      expect(surveyIndicatorSchema.safeParse({ ...row, source_url: "javascript:alert(1)" }).success).toBe(false);
    }
  });

  it("renders real units, source locators and unknown uncertainty without invented bounds", () => {
    const rows = retained.indicators.flatMap((page: { items: unknown[] }) => page.items).map((row: unknown) => surveyIndicatorSchema.parse(row));
    const representatives = [...new Map(rows.map((row: { unit: string }) => [row.unit, row])).values()];
    for (const row of representatives) {
      const html = renderToStaticMarkup(createElement(SurveyIndicatorEvidence, { row }));
      expect(html).toContain(row.source_sha256);
      expect(html).toContain(row.period);
      expect(html).toContain(row.unit);
      if (row.confidence_interval === null) expect(html).toContain("No se calculó ni se imputó");
      if (row.confidence_interval?.level === null) expect(html).toContain("no se supone 95 %");
    }
  });

  it("preserves real ENUT scope and original hh:mm before the declared minute conversion", () => {
    const rows = retained.indicators.flatMap((page: { items: unknown[] }) => page.items).map((row: unknown) => surveyIndicatorSchema.parse(row));
    const durations = rows.filter(row => row.unit === "minutes_per_participant_day" && "method" in row);
    expect(durations.length).toBeGreaterThan(0);
    const scopes = new Set(durations.map(row => row.geographic_scope));
    expect(scopes.size).toBeGreaterThan(1);
    for (const scope of scopes) {
      const row = durations.find(row => row.geographic_scope === scope)!;
      expect(row.published_value).toMatch(/^\d{1,2}:\d{2}$/);
      const [hours, minutes] = String(row.published_value).split(":").map(Number);
      expect(row.value).toBe(hours! * 60 + minutes!);
      const html = renderToStaticMarkup(createElement(SurveyIndicatorEvidence, { row }));
      expect(html).toContain(row.geographic_scope);
      expect(html).toContain(String(row.published_value));
      expect(html).toContain(String(row.value));
      expect(html).toContain("Transformación declarada");
      expect(html).not.toContain("sin conversión");
    }
  });

  it("keeps real standalone publications separate from ANDA identities", () => {
    for (const value of retained.details) {
      const detail = surveyDetailSchema.parse(value);
      if (detail.study.record_type === "official_publication") {
        expect(detail.study.study_id).toMatch(/^publication-[a-f0-9]{24}$/);
        expect(detail.variables).toEqual([]);
        expect(surveyRecordLabel(detail.study)).toContain("sin ID ANDA verificado");
      }
    }
    const existing = surveyStudySchema.parse(retained.pages[0].items.find(item => item.record_type !== "official_publication"));
    expect(surveyRecordLabel(existing)).toContain("Estudio ANDA");
    expect(surveyStudySchema.safeParse({ ...existing, study_url: "https://www.dane.gov.co.attacker.test/" }).success).toBe(false);
    expect(surveyStudySchema.safeParse({ ...existing, record_type: "official_publication" }).success).toBe(false);
  });
});

describe("survey display units", () => {
  it("does not turn missing or unfamiliar units into a percentage", () => {
    expect(surveyUnitLabel("percent")).toBe("%");
    expect(surveyUnitLabel("minutes_per_participant_day")).toContain("participante");
    expect(surveyUnitLabel("unit_pending_review")).toBe("unit_pending_review");
  });

  it("resets submitted search pagination and preserves the default empty query", () => {
    expect(submitSurveyIndicatorSearch("  deporte  ")).toEqual({ query: "deporte", offset: 0 });
    expect(surveyIndicatorParameters(100, "juegos")).toEqual({ query: "juegos", limit: "100", offset: "100" });
    expect(surveyIndicatorParameters(0)).toEqual({ query: "", limit: "100", offset: "0" });
    expect(() => surveyIndicatorParameters(0, "x".repeat(121))).toThrow("SURVEY_QUERY_INVALID");
    expect(() => surveyIndicatorParameters(-1)).toThrow("SURVEY_OFFSET_INVALID");
    expect(surveyRecordIdSchema.safeParse("../691").success).toBe(false);
    expect(surveyRecordIdSchema.safeParse("123456789").success).toBe(false);
  });
});
