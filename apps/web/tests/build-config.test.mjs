import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { productionConfig } from "../build-config.mjs";

test("requires a real HTTPS API origin and release ID", () => {
  assert.throws(() => productionConfig({}), /CPDI_API_BASE_URL_INVALID/);
  assert.throws(
    () =>
      productionConfig({
        NEXT_PUBLIC_CPDI_API_BASE_URL: "http://api.cpdi.test",
        NEXT_PUBLIC_CPDI_RELEASE_ID: "r1",
      }),
    /CPDI_API_BASE_URL_INVALID/,
  );
  assert.throws(
    () =>
      productionConfig({
        NEXT_PUBLIC_CPDI_API_BASE_URL: "https://api.example.invalid",
        NEXT_PUBLIC_CPDI_RELEASE_ID: "r1",
      }),
    /CPDI_API_BASE_URL_INVALID/,
  );
  assert.throws(
    () =>
      productionConfig({
        NEXT_PUBLIC_CPDI_API_BASE_URL: "https://api.cpdi.test",
        NEXT_PUBLIC_CPDI_RELEASE_ID: "bad release",
      }),
    /CPDI_RELEASE_ID_INVALID/,
  );
});

test("normalizes the connected production configuration", () => {
  assert.deepEqual(
    productionConfig({
      NEXT_PUBLIC_CPDI_API_BASE_URL: " https://api.cpdi.test/ ",
      NEXT_PUBLIC_CPDI_RELEASE_ID: "native-stack-r1-test",
    }),
    {
      apiBaseUrl: "https://api.cpdi.test",
      releaseId: "native-stack-r1-test",
    },
  );
});

test("emits a bundled application without browser credentials", async () => {
  const index = await readFile(new URL("../dist/index.html", import.meta.url), "utf8");
  assert.match(index, /\/assets\/index-[A-Za-z0-9_-]+\.js/);
  assert.doesNotMatch(index, /Bearer\s+/i);
  assert.doesNotMatch(index, /__CPDI_(?:API_ORIGIN|API_BASE_URL|RELEASE_ID)__/);
});
