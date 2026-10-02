import { z } from "zod";
import { privateCaseRequest } from "./private-cases";
import { listUseSchema } from "./private-lists";
import type { Work } from "./workflows";

const readinessSchema = z.strictObject({
  revision: z.number().int().positive(),
  approval_gaps: z.array(z.string()),
  quotes: z.strictObject({
    comparable: z.boolean(),
    reasons: z.array(z.string()),
    ranking: z.array(z.strictObject({ evidence_id: z.string(), total: z.string(), unit_price: z.string() })),
  }).nullable(),
  private_lists: z.array(listUseSchema),
});
export type WorkReadiness = z.infer<typeof readinessSchema>;

/** Readiness evaluates the current head; it must never describe another displayed revision. */
export async function readWorkReadiness(token: string, work: Pick<Work, "case_id" | "revision">): Promise<WorkReadiness> {
  const result = readinessSchema.parse(await privateCaseRequest(token, `/v1/workflows/${encodeURIComponent(work.case_id)}/readiness`));
  if (result.revision !== work.revision) throw new Error("WORK_READINESS_REVISION_MISMATCH");
  return result;
}
