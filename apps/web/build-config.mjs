export function productionConfig(environment = process.env) {
  const rawOrigin = environment.NEXT_PUBLIC_CPDI_API_BASE_URL?.trim() ?? "";
  const releaseId = environment.NEXT_PUBLIC_CPDI_RELEASE_ID?.trim() ?? "";
  let origin;
  try {
    origin = new URL(rawOrigin);
  } catch {
    throw new Error("CPDI_API_BASE_URL_INVALID");
  }
  if (
    origin.protocol !== "https:" ||
    origin.username ||
    origin.password ||
    origin.pathname !== "/" ||
    origin.search ||
    origin.hash ||
    origin.hostname.endsWith(".invalid") ||
    origin.hostname.includes("example")
  ) {
    throw new Error("CPDI_API_BASE_URL_INVALID");
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(releaseId)) {
    throw new Error("CPDI_RELEASE_ID_INVALID");
  }
  return { apiBaseUrl: origin.origin, releaseId };
}
