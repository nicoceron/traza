/**
 * Compares an answer of the API with the published contract, docs/api/openapi-v1.json.
 * By hand: node e2e/support/contract.ts <base> <operation.id> <path> [<operation.id> <path> ...]
 */
import { readFileSync } from "node:fs";

type Schema = {
  $ref?: string; type?: string; const?: unknown; enum?: unknown[]; pattern?: string;
  anyOf?: Schema[]; oneOf?: Schema[]; allOf?: Schema[]; items?: Schema; prefixItems?: Schema[];
  properties?: Record<string, Schema>; required?: string[]; additionalProperties?: boolean | Schema;
  minimum?: number; maximum?: number; exclusiveMinimum?: number; exclusiveMaximum?: number;
  minLength?: number; maxLength?: number; minItems?: number; maxItems?: number;
};
type Operation = { operationId: string; responses: Record<string, { content?: Record<string, { schema?: Schema }> }> };
type Contract = { paths: Record<string, Record<string, Operation>>; components: { schemas: Record<string, Schema> } };

const contract = JSON.parse(readFileSync(new URL("../../docs/api/openapi-v1.json", import.meta.url), "utf8")) as Contract;
/** Every published operation with its method and path. */
export const operations = Object.entries(contract.paths).flatMap(([path, methods]) =>
  Object.entries(methods).map(([method, operation]) => ({ ...operation, method: method.toUpperCase(), path })));

const kind = (value: unknown) =>
  value === null ? "null" : Array.isArray(value) ? "array" : typeof value === "number" && Number.isInteger(value) ? "integer" : typeof value;

/** Everything in which a value differs from its schema, each with where it is. */
function differences(value: unknown, schema: Schema, at: string): string[] {
  if (schema.$ref) return differences(value, contract.components.schemas[schema.$ref.split("/").pop() ?? ""], at);
  const some = schema.anyOf ?? schema.oneOf;
  if (some) {
    const tried = some.map((option) => differences(value, option, at));
    if (tried.some((found) => found.length === 0)) return [];
    return tried.reduce((a, b) => (b.length < a.length ? b : a));
  }
  const found = (schema.allOf ?? []).flatMap((part) => differences(value, part, at));
  const wrong = (why: string) => found.push(`${at} ${why}`);
  const own = kind(value);
  if (schema.type && own !== schema.type && !(schema.type === "number" && own === "integer")) {
    return [...found, `${at} is ${own}, not ${schema.type}`];
  }
  if (schema.const !== undefined && value !== schema.const) wrong(`is ${JSON.stringify(value)}, not ${JSON.stringify(schema.const)}`);
  if (schema.enum && !schema.enum.includes(value)) wrong(`is ${JSON.stringify(value)}, not one of ${schema.enum.join(", ")}`);
  if (typeof value === "string") {
    if (value.length < (schema.minLength ?? 0) || value.length > (schema.maxLength ?? Infinity)) wrong(`has ${value.length} characters`);
    if (schema.pattern && !new RegExp(schema.pattern, "u").test(value)) wrong(`"${value}" does not look like ${schema.pattern}`);
  }
  if (typeof value === "number") {
    const { minimum = -Infinity, maximum = Infinity, exclusiveMinimum = -Infinity, exclusiveMaximum = Infinity } = schema;
    if (value < minimum || value > maximum || value <= exclusiveMinimum || value >= exclusiveMaximum) wrong(`is ${value}, out of range`);
  }
  if (Array.isArray(value)) {
    if (value.length < (schema.minItems ?? 0) || value.length > (schema.maxItems ?? Infinity)) wrong(`has ${value.length} items`);
    value.forEach((item, index) => {
      const of = schema.prefixItems?.[index] ?? schema.items;
      if (of) found.push(...differences(item, of, `${at}[${index}]`));
    });
  } else if (own === "object") {
    const fields = value as Record<string, unknown>;
    for (const name of schema.required ?? []) if (!(name in fields)) wrong(`misses ${name}`);
    for (const [name, field] of Object.entries(fields)) {
      const of = schema.properties?.[name] ?? schema.additionalProperties;
      if (of === false) wrong(`has ${name}, which nobody announced`);
      else if (typeof of === "object") found.push(...differences(field, of, `${at}.${name}`));
    }
  }
  return found;
}

/** How an answer departs from what the contract says for that operation and status. */
export function departs(id: string, status: number, body: unknown): string[] {
  const operation = operations.find((operation) => operation.operationId === id);
  if (!operation) return [`${id} is not in the contract`];
  const reply = operation.responses[status] ?? operation.responses.default;
  if (!reply) return [`${id} answered ${status}, and the contract has ${Object.keys(operation.responses).join(", ")}`];
  const schema = reply.content?.["application/json"]?.schema;
  return schema ? differences(body, schema, id) : [];
}

if (process.argv[1] === new URL(import.meta.url).pathname) {
  const [base, ...asked] = process.argv.slice(2);
  for (let index = 0; index < asked.length; index += 2) {
    const reply = await fetch(base + asked[index + 1]);
    const found = departs(asked[index], reply.status, await reply.json());
    console.log(reply.status, asked[index], asked[index + 1], found.length ? "" : "as published");
    for (const difference of found.slice(0, 12)) console.log("   ", difference);
  }
}
