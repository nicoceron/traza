import { expect, it } from "vitest";
import { init } from "../src/echarts-runtime";

it("renders the demographic and height donut series using the actual registered runtime", () => {
  const chart = init(null, undefined, { renderer: "svg", ssr: true, width: 400, height: 225 });
  try {
    chart.setOption({ animation: false, color: ["#58aaa5", "#247f85"], legend: {}, series: [{ type: "pie", radius: ["42%", "66%"], data: [{ name: "Hombres", value: 3517 }, { name: "Mujeres", value: 3530 }] }] });
    const svg = chart.renderToSVGString();
    expect(svg).toContain("Hombres");
    expect(svg).toContain("Mujeres");
    expect(svg).toMatch(/<path[^>]*d="[^"]*A/);
    expect(svg).toContain("#58aaa5");
    expect(svg).toContain("#247f85");
  } finally { chart.dispose(); }
});
