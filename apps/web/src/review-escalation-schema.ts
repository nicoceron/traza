import { z } from "zod";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const revision = z.number().int().positive();

export const escalationSchema = z.strictObject({
  schema_version: z.literal("review-escalation/1"),
  requested_by: id,
  requested_at: z.string(),
  reason: z.string().min(10).max(4000),
  basis: z.strictObject({
    case_id: id,
    revision,
    work_sha256: digest,
    check_id: id,
    check_sha256: digest,
    material_sha256: digest,
    policy_id: id,
    policy_revision: revision,
    policy_sha256: digest,
    evidence: z.array(z.strictObject({
      evidence_id: id,
      sha256: digest,
      source_identity: z.string(),
      source_revision: z.string(),
    })).min(2).max(40),
  }),
  assignment_sha256: digest,
  routing_reason: z.string(),
  material_changed: z.boolean(),
  superseded_by: id.nullable(),
  resolution: z.strictObject({
    reviewed_revision: revision,
    reviewed_sha256: digest,
    actor: id,
    recorded_at: z.string(),
    review: z.enum(["accepted", "rejected_match", "needs_information"]),
    rationale: z.string(),
    receipt: z.string().min(1),
  }).nullable(),
});
export type Escalation = z.infer<typeof escalationSchema>;
