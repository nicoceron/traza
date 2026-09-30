import { useEffect, useRef } from "react";
import type { ECharts, EChartsOption } from "echarts";

export function EChart({ option, label, height = 320 }: { option: EChartsOption; label: string; height?: number }) {
  const host = useRef<HTMLDivElement>(null);
  const instance = useRef<ECharts | null>(null);
  const latestOption = useRef(option);
  latestOption.current = option;

  useEffect(() => {
    let disposed = false;
    let cleanup = () => undefined;
    void import("../echarts-runtime").then((echarts) => {
      if (!host.current || disposed) return;
      const chart = echarts.init(host.current, {
        color: ["#007f73", "#3d67b1", "#8661b2", "#a47a1c", "#b53c4b"],
        textStyle: { fontFamily: "Inter, ui-sans-serif, system-ui, sans-serif" },
        tooltip: {
          backgroundColor: "#ffffff",
          borderColor: "#d5dde5",
          textStyle: { color: "#172635", fontSize: 12 },
          padding: [10, 14],
          extraCssText: "box-shadow: 0 4px 16px rgba(0,0,0,.25); border-radius: 6px;",
        },
      }, { renderer: "svg" });
      instance.current = chart;
      chart.setOption(latestOption.current, { notMerge: true });
      const observer = new ResizeObserver(() => chart.resize());
      observer.observe(host.current);
      cleanup = () => {
        observer.disconnect();
        chart.dispose();
        instance.current = null;
      };
    });
    return () => {
      disposed = true;
      cleanup();
    };
  }, []);

  useEffect(() => {
    instance.current?.setOption(option, { notMerge: true });
  }, [option]);

  return <div className="chart" ref={host} style={{ height }} role="img" aria-label={label} />;
}
