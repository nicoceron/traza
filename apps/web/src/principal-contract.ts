import { z } from "zod";

export const principalSchema = z.object({
  principal_id: z.string(), tenant_id: z.string().nullable(), roles: z.array(z.string()),
  permissions: z.array(z.string()), active: z.boolean(),
});
