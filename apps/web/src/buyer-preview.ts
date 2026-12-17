import { z } from "zod";
import { publicJsonRead } from "./public-json";
import { buyerScopeSchema, stageSchema, type BuyerScope } from "./opportunities";

const source = { processes: "p6dx-8zbt", contracts: "jbjy-vk9h", plans: "9sue-ezhx" };
const preview = z.strictObject({
  version: z.literal("buyer-preview/1"),
  stage: stageSchema,
  year: z.number().int(),
  dataset: z.string(),
  term: z.string(),
  indexed_at: z.iso.datetime({ offset: true }),
  revision: z.string().regex(/^\d{1,20}$/),
  rows: z
    .array(
      z.strictObject({
        source_row: z.string().regex(/^row-[a-z0-9._~-]{1,60}$/),
        buyer: z.string().min(1).max(1000),
        record: z.string().min(1).max(600),
        description: z.string().max(24000),
        published: z.string().max(1000),
      }),
    )
    .max(10),
});

export type BuyerPreview = z.infer<typeof preview>;
export async function previewBuyers(scope: BuyerScope, signal: AbortSignal) {
  const { stage, term, year, department, order, page } = buyerScopeSchema.parse(scope);
  if (department || page || order === "upcoming") throw new Error("BUYER_PREVIEW_SCOPE");
  const result = preview.parse(
    await publicJsonRead(
      "/v1/buyer-preview",
      {
        stage,
        term,
        year: String(year),
      },
      signal,
    ),
  );
  if (
    result.stage !== stage ||
    result.term !== term ||
    result.year !== year ||
    result.dataset !== source[stage] ||
    new Set(result.rows.map((r) => r.source_row)).size !== result.rows.length ||
    result.rows.some((r) => !r.description.toUpperCase().includes(term.toUpperCase()))
  ) {
    throw new Error("BUYER_PREVIEW_MISMATCH");
  }
  return result;
}
