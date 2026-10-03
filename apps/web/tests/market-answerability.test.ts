// The fixture is the served Python catalog minus the retained crosswalk (asserted equal by
// apps/api/tests/test_opportunity_routes.py); the crosswalk is the real retained artifact.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createHash, webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import fixture from "./market-answerability.fixture.json";
import { catalogSchema, readMarketAnswerability, resolveDeclaredIndustry, type MarketAnswerability } from "../src/market-answerability";
import { ChannelAnswerability, IndustryResolutionView } from "../src/components/MarketAnswerability";
import { PlanReview } from "../src/components/InvestigationPlanner";
import { previewPlan, previewSchema, type PlanPreview } from "../src/investigations";
import investigations from "./investigations.fixture.json";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PrivateWorkspaceProvider } from "../src/components/PrivateWorkspace";
import { PublishedConsumerPanel } from "../src/components/PublishedConsumerBrief";

vi.mock("@tanstack/react-router", () => ({
  Link: ({ children, to, search, hash }: { children: unknown; to: string; search?: Record<string, string | undefined>; hash?: string }) => createElement("a", { href: `${to}?${new URLSearchParams(Object.entries(search ?? {}).filter((entry): entry is [string, string] => typeof entry[1] === "string"))}${hash ? `#${hash}` : ""}` }, children as string),
}));

const crosswalk = JSON.parse(readFileSync(new URL("../../../packages/cpdi-contracts/src/cpdi_contracts/reviewed/industry-crosswalk-v1.json", import.meta.url), "utf8"));
function sorted(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sorted);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0).map(([key, item]) => [key, sorted(item)]));
  return value;
}
const hash = (value: unknown) => createHash("sha256").update(JSON.stringify(sorted(value)), "utf8").digest("hex");
function served() {
  const { classes, ...rest } = structuredClone(fixture);
  const body = { ...rest, industry: { crosswalk: structuredClone(crosswalk), classes } };
  return { ...body, sha256: hash(body) };
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const declared = (code: string, version = "Rev. 4 A.C. 2022", scheme: "CIIU" | "ISIC" = "CIIU") => ({ status: "declared" as const, scheme, version, code });
beforeEach(() => { vi.stubGlobal("crypto", webcrypto); vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function catalog(): Promise<MarketAnswerability> {
  vi.stubGlobal("fetch", vi.fn(async () => json(served())));
  return readMarketAnswerability();
}

describe("sealed answerability catalog", () => {
  it("reads only the closed public route and re-verifies both seals", async () => {
    const fetcher = vi.fn(async (url: string) => {
      expect([...new URL(url, "http://localhost").searchParams.keys()]).toEqual(["path"]);
      return json(served());
    });
    vi.stubGlobal("fetch", fetcher);
    const value = await readMarketAnswerability();
    expect(value.channels.map(item => item.verdict)).toEqual(["answerable", "routed_to_published_consumer", "not_answerable_with_current_sources"]);
    expect(fetcher).toHaveBeenCalledOnce();
  });
  it("rejects a tampered matrix, a resealed crosswalk edit and a reordered row", async () => {
    const tampered = served(); tampered.channels[1]!.summary = "Demanda de hogares en SECOP";
    vi.stubGlobal("fetch", vi.fn(async () => json(tampered)));
    await expect(readMarketAnswerability()).rejects.toThrow("ANSWERABILITY_INTEGRITY_INVALID");
    const edited = served(); edited.industry.crosswalk.nodes[30].label = "Etiqueta editada";
    const { sha256: _outer, ...outer } = edited;
    vi.stubGlobal("fetch", vi.fn(async () => json({ ...outer, sha256: hash(outer) })));
    await expect(readMarketAnswerability()).rejects.toThrow("ANSWERABILITY_INTEGRITY_INVALID");
    const reordered = served(); reordered.channels[0]!.cells.reverse();
    expect(catalogSchema.safeParse(reordered).success).toBe(false);
    vi.stubGlobal("fetch", vi.fn(async () => json({ ...served(), extra: true })));
    await expect(readMarketAnswerability()).rejects.toThrow("ANSWERABILITY_RESPONSE_INVALID");
  });
});

describe("local private industry resolution", () => {
  it.each([
    [{ status: "unknown" as const }, "unknown"],
    [declared("5511", "Rev. 4 A.C. 2022", "ISIC"), "scheme_not_covered"],
    [declared("5511", "Rev. 4 A.C. 2020"), "version_not_covered"],
    [declared("0000"), "code_not_in_classification"],
    [declared("5599"), "code_not_in_classification"],
  ])("selects nothing for %j", async (industry, status) => {
    const resolution = resolveDeclaredIndustry(await catalog(), industry);
    expect(resolution.status).toBe(status);
    expect(resolution.matches).toEqual([]); expect(resolution.selected_packs).toEqual([]);
  });
  it("resolves a published class by exact lookup to reviewed packs and unapplied suggestions", async () => {
    const value = await catalog();
    const hotels = resolveDeclaredIndustry(value, declared("5511"));
    expect(hotels.path.map(item => item.code)).toEqual(["I", "55", "551", "5511"]);
    expect(hotels.selected_packs).toEqual(["tourism-register"]);
    const building = resolveDeclaredIndustry(value, declared("4111"));
    expect(building.selected_packs).toEqual([]);
    expect(building.matches.filter(item => item.target_scheme === "UNSPSC").map(item => [item.target_code, item.status])).toEqual([["72", "pending_review"]]);
    expect(value.industry.classes.flatMap(item => item.matches).some(item => item.authorizes_join)).toBe(false);
    const html = renderToStaticMarkup(createElement(IndustryResolutionView, { resolution: building, packs: value.industry.crosswalk.packs, packsApply: true }));
    expect(html).toContain("Segmentos UNSPSC sugeridos · no aplicados"); expect(html).toContain("No filtran la consulta pública");
    expect(html).toContain("Construcción (hoja de ruta)"); expect(html).toContain("pendiente de revisión");
    const publicView = renderToStaticMarkup(createElement(IndustryResolutionView, { resolution: hotels, packs: value.industry.crosswalk.packs, packsApply: false }));
    expect(publicView).toContain("No aplica a este canal");
  });
});

describe("per-channel answerability on /customers (SSR fixtures, not browser acceptance)", () => {
  it("routes households to exact consumer families and refuses procurement", async () => {
    const html = renderToStaticMarkup(createElement(ChannelAnswerability, { catalog: await catalog(), channel: "households" }));
    expect(html).toContain("Se responde con estimaciones publicadas de consumo");
    expect(html).toContain("Rechazado para este canal");
    for (const family of ["ENPH", "EGIT", "ECC", "ENTIC%20Hogares"]) expect(html).toContain(`/markets?consumer_family=${family.replace("%20", "+")}#consumo-publicado`);
    expect(html).not.toContain("En esta pantalla: una etapa SECOP");
  });
  it("states private businesses are not answerable and names the context sources", async () => {
    const html = renderToStaticMarkup(createElement(ChannelAnswerability, { catalog: await catalog(), channel: "private_businesses" }));
    expect(html).toContain("No se puede responder con las fuentes actuales");
    expect(html).toContain("Ninguna fuente conectada observa compras");
    expect(html).toContain("/screening?q=&amp;tab=overview"); expect(html).toContain("/investigations?q=&amp;tab=analysis");
    const publicHtml = renderToStaticMarkup(createElement(ChannelAnswerability, { catalog: await catalog(), channel: "public_institutions" }));
    expect(publicHtml).toContain("En esta pantalla: una etapa SECOP por consulta.");
  });
});

it("a household route preselects one closed survey family without reading or saving", () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(PrivateWorkspaceProvider, { children: createElement(PublishedConsumerPanel, { initialFamily: "ENPH" }) })));
  expect(html).toContain("Familia preseleccionada desde el resumen de respuestas: ENPH");
  expect(fetcher).not.toHaveBeenCalled();
});

describe("planner answerability", () => {
  async function sealedPreview() {
    const value = await catalog();
    const legacy = structuredClone(investigations.investigation.plan.plan) as Record<string, unknown>;
    delete legacy.preview_sha256;
    const body = {
      ...legacy,
      input: { ...(legacy.input as object), buyer_channel: "households" },
      answerability: { version: "market-answerability/1", population: null, buyer_channel: "households", verdict: "routed_to_published_consumer", summary: value.channels[1]!.summary, cells: value.channels[1]!.cells, industry: resolveDeclaredIndustry(value, declared("5511")) },
    };
    return { ...body, preview_sha256: hash(body) };
  }
  it("verifies a preview carrying answerability and keeps legacy previews unchanged", async () => {
    const preview = await sealedPreview();
    vi.stubGlobal("sessionStorage", { getItem: () => null, setItem: () => undefined, removeItem: () => undefined });
    vi.stubGlobal("fetch", vi.fn(async () => json(preview)));
    const verified = await previewPlan("test-token", previewSchema.parse(preview).input);
    expect(verified.answerability?.verdict).toBe("routed_to_published_consumer");
    vi.stubGlobal("fetch", vi.fn(async () => json({ ...preview, preview_sha256: "0".repeat(64) })));
    await expect(previewPlan("test-token", verified.input)).rejects.toThrow("INTEGRITY");
    expect(previewSchema.parse(investigations.investigation.plan.plan)).not.toHaveProperty("answerability");
  });
  it("renders the channel cells, refusal and industry effects in the reviewed plan", async () => {
    const preview = previewSchema.parse(await sealedPreview()) as PlanPreview;
    const html = renderToStaticMarkup(createElement(PlanReview, { preview, canRun: true, busy: false }));
    expect(html).toContain("Qué se puede responder con este alcance");
    expect(html).toContain("Canal: Hogares");
    expect(html).toContain("Rechazado para este canal");
    expect(html).toContain("No aplica a este canal: la actividad sectorial no describe compras");
  });
});
