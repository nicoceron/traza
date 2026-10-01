import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { surveyBriefSchema } from "../src/survey-brief";
import { SurveyBriefContent } from "../src/components/SurveyMarketBrief";

// Real retained official aggregates, no fabricated product values.
// The retained survey aggregates are not in Git; like the sibling retained-survey
// suite, this runs wherever they are installed and is skipped elsewhere.
const root = fileURLToPath(new URL("../../../", import.meta.url));
const available = existsSync(`${root}/.venv/bin/python`) && existsSync(`${root}/releases/native_stack_r1/data/survey-discovery/manifest.json`);
const actual = available ? JSON.parse(execFileSync(`${root}/.venv/bin/python`, ["-c", `
import json
from pathlib import Path
from ops.runtime.survey_reads import SurveyReads
from ops.runtime.survey_briefs import SurveyBriefReads
print(json.dumps(SurveyBriefReads(SurveyReads(Path("releases/native_stack_r1/data"))).build()))
`], { cwd: root, encoding: "utf8", timeout: 30_000, maxBuffer: 2 * 1024 * 1024 })) : null;

describe.skipIf(!available)("published market brief", () => {
  it("validates and renders real figures with separate populations and evidence", () => {
    const brief = surveyBriefSchema.parse(actual);
    expect(brief).toEqual(actual);
    expect(brief.items).toHaveLength(12);
    const html = renderToStaticMarkup(createElement(SurveyBriefContent, { brief }));
    expect(html).toContain("73,92 %");
    expect(html).toContain("90,4 %");
    expect(html).toContain("No estima clientes potenciales");
    expect(html).toContain("Anexo oficial DANE");
    expect(html).toContain("BV16");
  });
  it("rejects count, section, population and fabricated-comparison drift", () => {
    expect(surveyBriefSchema.safeParse({ ...actual, total: 13 }).success).toBe(false);
    expect(surveyBriefSchema.safeParse({ ...actual, comparisons: ["Internet growth inferred"] }).success).toBe(false);
    expect(surveyBriefSchema.safeParse({ ...actual, truncated: true }).success).toBe(false);
    expect(surveyBriefSchema.safeParse({ ...actual, source_revisions: {} }).success).toBe(false);
    expect(surveyBriefSchema.safeParse({ ...actual, status: "not_materialized" }).success).toBe(false);
    expect(surveyBriefSchema.safeParse({ ...actual, items: [], sections: [], total: 0 }).success).toBe(false);
    const wrong = structuredClone(actual);
    wrong.items[0].population = "Everyone";
    expect(surveyBriefSchema.safeParse(wrong).success).toBe(false);
    wrong.items[0] = actual.items[0];
    wrong.sections[0].indicator_ids.push(actual.items[3].indicator_id);
    expect(surveyBriefSchema.safeParse(wrong).success).toBe(false);
  });
});
