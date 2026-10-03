import { z } from "zod";

export const buyerChannelSchema = z.enum(["public_institutions", "private_businesses", "households"]);
export const buyerChannelLabels = { public_institutions: "Instituciones públicas", private_businesses: "Empresas privadas", households: "Hogares" } as const;
export type BuyerChannel = z.infer<typeof buyerChannelSchema>;
export const buyerIndustrySchema = z.discriminatedUnion("status", [
  z.strictObject({ status: z.literal("unknown") }),
  z.strictObject({ status: z.literal("declared"), scheme: z.enum(["CIIU", "ISIC"]), version: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$/), code: z.string().regex(/^[0-9]{4}$/) }),
]);
export const buyerCommercialContextSchema = z.strictObject({ schema_version: z.literal("buyer-intent/1"), buyer_channel: buyerChannelSchema, buyer_industry: buyerIndustrySchema });
export type BuyerCommercialContext = z.infer<typeof buyerCommercialContextSchema>;
/** Execution guard only: other channels get their answer from market-answerability.ts, never a SECOP read. */
export function requirePublicBuyerChannel(channel: BuyerChannel) {
  if (buyerChannelSchema.parse(channel) !== "public_institutions") throw new Error("BUYER_CHANNEL_UNSUPPORTED");
}
export function buyerIndustryLabel(industry: BuyerCommercialContext["buyer_industry"]) {
  return industry.status === "unknown" ? "Desconocida explícitamente" : `${industry.scheme} · ${industry.version} · ${industry.code} · declaración del cliente sin verificar`;
}
