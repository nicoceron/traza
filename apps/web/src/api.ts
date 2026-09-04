import { PublicApiClient } from "../../web-contract/client/index.js";
import type { RequestOptions } from "../../web-contract/client/types.js";
import { runtimeConfig } from "./config";
import { createPilotFetch } from "./public-proxy";

export const api = new PublicApiClient({
  baseUrl: runtimeConfig.apiBaseUrl,
  releaseId: runtimeConfig.releaseId,
  tokenProvider: () => null,
  fetch: createPilotFetch(runtimeConfig.apiBaseUrl, window.location.origin),
});

export function publicReadOptions(purposeCode: string): RequestOptions {
  return { purposeCode };
}

export { runtimeConfig };
