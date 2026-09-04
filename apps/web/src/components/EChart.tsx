import { useEffect, useRef } from "react";
import type { EChartsOption } from "echarts";

export function EChart({ option, label, height = 320 }: { option: EChartsOption; label: string; height?: number }) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let disposed = false;
    let cleanup = () => undefined;
    void import("../echarts-runtime").then((echarts) => {
      if (!host.current || disposed) return;
      const chart = echarts.init(host.current, undefined, { renderer: "svg" });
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
