declare const __CPDI_API_BASE_URL__: string;
declare const __CPDI_RELEASE_ID__: string;

export const runtimeConfig = {
  apiBaseUrl: __CPDI_API_BASE_URL__,
  releaseId: __CPDI_RELEASE_ID__,
} as const;
