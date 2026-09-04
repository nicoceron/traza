import { useEffect, useRef } from "react";
import type { EChartsOption } from "echarts";

export function EChart({ option, label, height = 320 }: { option: EChartsOption; label: string; height?: number }) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let disposed = false;
    let cleanup = () => undefined;
    void import("../echarts-runtime").then((echarts) => {
      if (!host.current || disposed) return;
      const chart = echarts.init(host.current, {
        color: ["#35d6c0", "#7faeff", "#c4a7e7", "#f0b95a", "#f27f8b"],
        textStyle: { fontFamily: "Inter, ui-sans-serif, system-ui, sans-serif" },
        tooltip: {
          backgroundColor: "#111d2e",
          borderColor: "#34445c",
          textStyle: { color: "#edf3ff", fontSize: 12 },
          padding: [10, 14],
          extraCssText: "box-shadow: 0 4px 16px rgba(0,0,0,.25); border-radius: 6px;",
        },
      }, { renderer: "svg" });
      chart.setOption(option, { notMerge: true });
      const observer = new ResizeObserver(() => chart.resize());
      observer.observe(host.current);
      cleanup = () => {
        observer.disconnect();
        chart.dispose();
      };
    });
    return () => {
      disposed = true;
      cleanup();
    };
  }, [option]);

  return <div className="chart" ref={host} style={{ height }} role="img" aria-label={label} />;
}
