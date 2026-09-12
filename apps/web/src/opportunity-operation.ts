import { z } from "zod";
import { canonicalHash, readOpportunity, saveOpportunitySchema, validateOpportunityEvidence, type SaveOpportunity } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

export const operationStorageKey = "cpdi.opportunity.pending.v1";
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: z.string().regex(/^[a-f0-9]{64}$/), caseId: z.string().min(1).max(300).optional() });
type StoragePort = Pick<Storage, "getItem" | "setItem" | "removeItem">;
export type OperationMarker = z.infer<typeof markerSchema>;

/** No credential is retained. Only a pending request survives route navigation in memory. */
export class OpportunityOperation {
  private memory: { request: SaveOpportunity; tenant: string } | null = null;
  private busy = false;
  constructor(private storage: StoragePort) {}
  marker(): OperationMarker | null {
    const raw = this.storage.getItem(operationStorageKey);
    if (raw === null) return null;
    try { return markerSchema.parse(JSON.parse(raw)); } catch { throw new Error("BUYER_PENDING_MARKER_INVALID"); }
  }
  private retain(marker: OperationMarker) { this.storage.setItem(operationStorageKey, JSON.stringify(markerSchema.parse(marker))); }
  forgetPrivateText() { this.memory = null; }
  hasRequest(tenant: string) { return this.memory?.tenant === tenant; }
  async prepare(input: SaveOpportunity, tenant: string): Promise<OperationMarker> {
    const request = saveOpportunitySchema.parse(input);
    const digest = await canonicalHash(request);
    if (this.memory && this.memory.tenant !== tenant) throw new Error("BUYER_PENDING_TENANT_MISMATCH");
    const previous = this.marker();
    if (previous && previous.digest !== digest) throw new Error("BUYER_PENDING_REQUEST_MISMATCH");
    const marker = previous ?? { key: crypto.randomUUID(), digest };
    // Storage failure occurs before any mutation; never degrade to an untracked POST.
    this.retain(marker);
    this.memory = { request, tenant };
    return marker;
  }
  private async exclusive<T>(work: () => Promise<T>): Promise<T> {
    if (this.busy) throw new Error("BUYER_OPERATION_RUNNING");
    this.busy = true;
    try { return await work(); } finally { this.busy = false; }
  }
  async save(token: string, tenant: string, input?: SaveOpportunity) {
    return this.exclusive(async () => {
      if (input) await this.prepare(input, tenant);
      let marker = this.marker();
      if (!marker) throw new Error("BUYER_PENDING_OPERATION_REQUIRED");
      if (!this.memory || this.memory.tenant !== tenant) throw new Error("BUYER_RECONCILE_OR_REENTER_EXACT_REQUEST");
      if (await canonicalHash(this.memory.request) !== marker.digest) throw new Error("BUYER_PENDING_REQUEST_MISMATCH");
      if (!marker.caseId) {
        const saved = await validateOpportunityEvidence(await privateCaseRequest(token, "/v1/cases/from-opportunity", this.memory.request, marker.key), tenant, marker.digest);
        marker = { ...marker, caseId: saved.case_id };
        this.retain(marker);
      }
      const reopened = await readOpportunity(token, tenant, marker.caseId!, marker.digest);
      this.storage.removeItem(operationStorageKey);
      this.memory = null;
      return reopened;
    });
  }
  async reconcile(token: string, tenant: string) {
    return this.exclusive(async () => {
      const marker = this.marker();
      if (!marker) throw new Error("BUYER_PENDING_OPERATION_REQUIRED");
      if (this.memory && this.memory.tenant !== tenant) throw new Error("BUYER_PENDING_TENANT_MISMATCH");
      const found = await validateOpportunityEvidence(await privateCaseRequest(token, `/v1/case-operations/${marker.key}?request_sha256=${marker.digest}`), tenant, marker.digest);
      if (marker.caseId && found.case_id !== marker.caseId) throw new Error("BUYER_CASE_ID_MISMATCH");
      this.retain({ ...marker, caseId: found.case_id });
      const reopened = await readOpportunity(token, tenant, found.case_id, marker.digest);
      this.storage.removeItem(operationStorageKey);
      this.memory = null;
      return reopened;
    });
  }
}
let operation: OpportunityOperation | undefined;
export function pendingOpportunity() {
  // Access may throw (browser privacy/storage policy). The caller must visibly block save.
  return operation ??= new OpportunityOperation(window.sessionStorage);
}
