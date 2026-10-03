import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { initialContent, mutateWork, type WorkActor } from "./workflows";

const text = z.string();
const digest = text.regex(/^[a-f0-9]{64}$/);
const number = z.number().finite();
const cohort = z.enum(["Total", "Hombre", "Mujer"]);
const measure = z.enum(["percent", "minutes_per_participant_day"]);
const cell = text.regex(/^[A-Z]{1,3}[1-9][0-9]{0,3}$/);

export const consumerAnnex = z.enum([
  "comparable_previous_waves_2024_2025",
  "eight_regions_2024_2025",
]);
export const consumerCareRequestSchema = z.strictObject({
  topic: z.literal("household-child-under-five-care"),
  annex: consumerAnnex,
  geography: z.literal("national"),
  period: z.literal("2024-2025"),
  cohorts: z.array(cohort).min(1).max(3),
  title: text.min(1).max(200),
  question: text.min(1).max(1000),
}).refine(value => new Set(value.cohorts).size === value.cohorts.length);

const careCellSchema = z.strictObject({
  indicator_id: text.regex(/^dane-[a-f0-9]{24}$/),
  study_id: z.literal("910"),
  family: z.literal("ENUT"),
  method: z.literal("official_published_estimate"),
  topic: text,
  label: text,
  question: text,
  period: z.literal("2024-2025"),
  reference_period: text,
  geography: z.strictObject({
    level: z.literal("national"), code: z.null(), label: z.literal("Total nacional"),
  }),
  geographic_scope: consumerAnnex,
  population: text,
  cohort: z.strictObject({
    age: z.null(), label: cohort, sex: z.enum(["Hombre", "Mujer"]).nullable(),
  }),
  unit: measure,
  value: number.nonnegative(),
  published_value: z.union([number, text.regex(/^[0-9]{1,2}:[0-5][0-9]$/)]),
  confidence_interval: z.strictObject({
    half_width: z.null(),
    level: z.literal(0.95),
    lower: number.nonnegative(),
    upper: number.nonnegative(),
    method: z.literal("published_bounds"),
    source_cells: z.array(cell).length(2),
    unit: measure,
  }),
  coefficient_of_variation_percent: number.nonnegative(),
  denominator: z.strictObject({
    kind: z.enum(["population", "participants"]),
    label: text,
    published_value: number.positive().nullable(),
    source_cell: cell.nullable(),
    unit: z.literal("thousand_persons"),
  }),
  source_url: text.regex(/^https:\/\/www\.dane\.gov\.co\/files\/operaciones\/ENUT\/[^\s?#]+\.xlsx$/),
  source_sha256: digest,
  source_locator: z.strictObject({
    sheet: z.literal("Cuadro_11"),
    cell,
    notes: z.array(cell).min(1).max(20),
    supporting_cells: z.array(cell).min(1).max(20),
  }),
  caveats: z.array(text.min(1).max(2000)).min(1).max(20),
  transformation: z.literal(
    "Published hh:mm converted exactly to minutes; not a population mean.",
  ).optional(),
});

export const consumerCareSchema = z.strictObject({
  schema_version: z.literal("consumer-care-brief/1"),
  tenant_id: text,
  principal_id: text,
  request: consumerCareRequestSchema,
  annex_label: text,
  limitations: z.array(text).max(10),
  snapshot: z.strictObject({
    registry_revision: digest,
    indicator_revision: digest,
    cells_json: z.array(text.max(16_384)).min(2).max(6),
    cells_sha256: digest,
  }),
  sha256: digest,
});
export type ConsumerCareRequest = z.infer<typeof consumerCareRequestSchema>;
export type ConsumerCareBrief = z.infer<typeof consumerCareSchema>;
export type ConsumerCareCell = z.infer<typeof careCellSchema>;

export function consumerCareRecords(brief: ConsumerCareBrief) {
  const rows = brief.snapshot.cells_json.map(raw => {
    if (new TextEncoder().encode(raw).length > 16_384) {
      throw new Error("CONSUMER_CELL_BYTES_EXCEEDED");
    }
    return careCellSchema.parse(JSON.parse(raw));
  });
  const expected = ["percent", "minutes_per_participant_day"].flatMap(unit =>
    brief.request.cohorts.map(label => [unit, label]),
  );
  if (
    rows.length !== expected.length ||
    new Set(rows.map(row => row.indicator_id)).size !== rows.length
  ) {
    throw new Error("CONSUMER_BRIEF_BINDING_INVALID");
  }
  rows.forEach((row, index) => {
    const interval = row.confidence_interval;
    const duration = row.unit === "minutes_per_participant_day";
    if (
      row.unit !== expected[index]![0] ||
      row.cohort.label !== expected[index]![1] ||
      row.geographic_scope !== brief.request.annex ||
      row.cohort.sex !== (row.cohort.label === "Total" ? null : row.cohort.label) ||
      row.source_url !== rows[0]!.source_url ||
      row.source_sha256 !== rows[0]!.source_sha256 ||
      interval.unit !== row.unit ||
      interval.lower > row.value ||
      interval.upper < row.value
    ) {
      throw new Error("CONSUMER_BRIEF_BINDING_INVALID");
    }
    if (duration) {
      if (
        typeof row.published_value !== "string" ||
        row.value !== row.published_value.split(":").reduce(
          (sum, part, i) => sum + Number(part) * (i ? 1 : 60), 0,
        ) ||
        row.denominator.kind !== "participants" ||
        row.denominator.published_value !== null ||
        row.denominator.source_cell !== null ||
        !row.transformation
      ) {
        throw new Error("CONSUMER_DENOMINATOR_INVALID");
      }
    } else if (
      row.published_value !== row.value ||
      row.value > 100 ||
      interval.upper > 100 ||
      row.denominator.kind !== "population" ||
      row.denominator.published_value === null ||
      row.denominator.source_cell === null ||
      !!row.transformation
    ) {
      throw new Error("CONSUMER_DENOMINATOR_INVALID");
    }
  });
  return rows;
}

function active(current: () => boolean) {
  if (!current()) throw new Error("WORK_SCOPE_CHANGED");
}

export async function validateConsumerCareBrief(
  value: unknown, scope: WorkActor, expected?: ConsumerCareRequest,
) {
  const brief = consumerCareSchema.parse(value);
  const { sha256, ...body } = brief;
  if (
    new TextEncoder().encode(JSON.stringify(brief)).length > 131_072 ||
    brief.tenant_id !== scope.tenant ||
    brief.principal_id !== scope.actor ||
    await canonicalHash(body) !== sha256 ||
    await canonicalHash(brief.snapshot.cells_json) !== brief.snapshot.cells_sha256 ||
    expected && await canonicalHash(brief.request) !== await canonicalHash(expected)
  ) {
    throw new Error("CONSUMER_BRIEF_INTEGRITY_INVALID");
  }
  consumerCareRecords(brief);
  return brief;
}

export async function previewConsumerCareBrief(
  token: string, scope: WorkActor, body: ConsumerCareRequest, current: () => boolean,
) {
  active(current);
  const response = await privateCaseRequest(
    token, "/v1/consumer-briefs/preview",
    consumerCareRequestSchema.parse(body), crypto.randomUUID(),
  );
  active(current);
  const brief = await validateConsumerCareBrief(response, scope, body);
  active(current);
  return brief;
}

export async function saveConsumerCareBrief(
  token: string, scope: WorkActor, value: ConsumerCareBrief, current: () => boolean,
) {
  active(current);
  const brief = await validateConsumerCareBrief(value, scope);
  active(current);
  const content = initialContent(scope.actor);
  content.scope.question = brief.request.question;
  content.scope.geography = brief.annex_label;
  // as_of is the user's case cutoff, not a fabricated survey acquisition date.
  return mutateWork(token, scope, "create", "/v1/consumer-briefs", {
    kind: "market",
    title: brief.request.title,
    content,
    consumer_brief: brief.request,
    preview_sha256: brief.sha256,
    opportunity_case_id: null,
    candidate_ids: [],
    market_query: "",
    market_family: "",
  }, current);
}
