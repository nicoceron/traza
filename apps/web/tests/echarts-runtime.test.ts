import { describe, expect, it } from "vitest";
import { init } from "../src/echarts-runtime";

describe("production chart runtime", () => {
  it("renders analytical bars with the same registered modules as the browser", () => {
    const chart = init(null, undefined, { renderer: "svg", ssr: true, width: 600, height: 320 });
    try {
      chart.setOption({
        animation: false,
        xAxis: { type: "value" },
        yAxis: { type: "category", data: ["Industria", "Servicios"] },
        series: [{ type: "bar", data: [20, 40], itemStyle: { color: "#35d6c0" } }],
      });
      const svg = chart.renderToSVGString();
      expect(svg).toContain("Industria");
      expect(svg.match(/fill="#35d6c0"/g)).toHaveLength(2);
    } finally {
      chart.dispose();
    }
  });
});
