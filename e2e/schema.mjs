// Prints parts of the published contract: node e2e/schema.mjs <SchemaName|operation.id> [...]
import { readFileSync } from "node:fs";
const spec = JSON.parse(readFileSync(new URL("../docs/api/openapi-v1.json", import.meta.url)));
const name = (ref) => ref.split("/").pop();
function type(s) {
  if (!s) return "any";
  if (s.$ref) return name(s.$ref);
  if (s.const !== undefined) return JSON.stringify(s.const);
  if (s.enum) return s.enum.map((v) => JSON.stringify(v)).join("|");
  const many = s.anyOf ?? s.oneOf ?? s.allOf;
  if (many) return many.map(type).join("|");
  const bounds = ["minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems", "pattern", "format"]
    .filter((k) => s[k] !== undefined).map((k) => `${k}=${s[k]}`).join(" ");
  const base = s.type === "array" ? `[${type(s.items)}]`
    : s.type === "object" && s.additionalProperties ? `{string: ${type(s.additionalProperties)}}` : s.type ?? "any";
  return bounds ? `${base}(${bounds})` : base;
}
const shown = new Set();
function schema(id, depth) {
  const s = spec.components.schemas[id];
  if (!s || shown.has(id)) return;
  shown.add(id);
  console.log(`\n${id}${s.description ? `  // ${s.description.split("\n")[0]}` : ""}`);
  if (!s.properties) return console.log(`  = ${type(s)}`);
  for (const [field, value] of Object.entries(s.properties)) {
    const mark = s.required?.includes(field) ? "" : "?";
    const fallback = value.default === undefined ? "" : ` = ${JSON.stringify(value.default)}`;
    console.log(`  ${field}${mark}: ${type(value)}${fallback}`);
  }
  if (depth) for (const ref of JSON.stringify(s).matchAll(/schemas\/([A-Za-z0-9_]+)/g)) schema(ref[1], depth - 1);
}
for (const wanted of process.argv.slice(2)) {
  if (spec.components.schemas[wanted]) { schema(wanted, 3); continue; }
  for (const [path, methods] of Object.entries(spec.paths)) for (const [method, op] of Object.entries(methods)) {
    if (op.operationId !== wanted) continue;
    console.log(`\n${method.toUpperCase()} ${path}  ${op.summary ?? ""}`);
    for (const p of op.parameters ?? []) console.log(`  ${p.in} ${p.name}${p.required ? "" : "?"}: ${type(p.schema)}`);
    const body = op.requestBody?.content;
    for (const [media, value] of Object.entries(body ?? {})) console.log(`  body ${media}: ${type(value.schema)}`);
    for (const [status, reply] of Object.entries(op.responses)) {
      const content = Object.entries(reply.content ?? {}).map(([media, v]) => `${media} ${type(v.schema)}`).join(", ");
      if (status < 400) console.log(`  ${status}: ${content || reply.description}`);
    }
    for (const ref of JSON.stringify([op.requestBody, Object.entries(op.responses).filter(([s]) => s < 400)]).matchAll(/schemas\/([A-Za-z0-9_]+)/g)) schema(ref[1], 3);
  }
}
