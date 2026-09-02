import test from "node:test";
import assert from "node:assert/strict";
import { staticFileForRequest } from "../server.mjs";

test("local web server resolves only files below the built distribution", () => {
  assert.match(staticFileForRequest("/") ?? "", /apps\/web\/dist\/index\.html$/);
  assert.match(
    staticFileForRequest("/web/src/main.js?release=1") ?? "",
    /apps\/web\/dist\/web\/src\/main\.js$/,
  );
  assert.equal(staticFileForRequest("/../../../../etc/passwd"), null);
  assert.equal(staticFileForRequest("/%2e%2e/%2e%2e/etc/passwd"), null);
  assert.equal(staticFileForRequest("/folder%5cfile"), null);
});
