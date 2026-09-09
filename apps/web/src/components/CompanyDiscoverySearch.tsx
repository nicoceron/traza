/** Match the promoted index's NIT_CO namespace; never infer an identity join. */
export function promotedCompanySearchParameters(query: string) {
  const value = query.trim();
  // Keep all digits, including a supplied DV, as required by the existing
  // promoted identifier-token contract. The discovery API owns base/DV checks.
  const identifier = /^[0-9]+(?:[.-][0-9]+)*$/.test(value);
  return {
    query: identifier ? value.replace(/[.-]/g, "") : value,
    entity_types: ["legal_entity"],
    limit: 12,
    ...(identifier ? { identifier_scheme: "NIT_CO" } : {}),
  };
}
