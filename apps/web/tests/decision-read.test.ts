import { describe, expect, it } from "vitest";
import { decisionRows, type DecisionResult } from "../src/decision-read";

describe("decision result selection", () => {
  it("filters the full retrieved period before pagination without mutating evidence", () => {
    const result = { recipe: { dimensions: ["crop"] }, rows: [
      { year: 2023, crop: "CAFÉ", value: 1 }, { year: 2024, crop: "Café", value: null },
      { year: 2024, crop: "Arroz", value: 8 },
    ] } as unknown as DecisionResult;
    expect(decisionRows(result, 2024, "café")).toEqual([{ year: 2024, crop: "Café", value: null }]);
    expect(result.rows).toHaveLength(3);
  });
});
