// 能量雷达：ECharts 6 按需引入（radar + tooltip + aria + canvas）。
//
// 数据只有一组（八字五行 / 星盘元素），所以图上不画图例；右侧列表就是数值表，
// 色觉障碍或读屏时不必依赖图形。颜色一律从 theme.css 的变量读，换主题不用改这里。
// 五行/元素本身没有「更吉」的方向，所以按固定顺序画轴，不按数值排序。
import { useEffect, useRef, useState } from "react";
import type { EChartsCoreOption, EChartsType } from "echarts/core";

// 雷达图只在排盘出结果后才出现，所以 ECharts 单独拆包、用到再加载，
// 首页和问答页不必先下载这 200 多 KB。
let engine: Promise<typeof import("./radarEngine")> | null = null;

function loadEngine() {
  if (!engine) engine = import("./radarEngine");
  return engine;
}

export interface RadarPoint {
  name: string;
  value: number;
}

interface Props {
  title?: string;
  points?: RadarPoint[];
  /** 每根轴的统一上限；不传时按数据最大值向上取整。 */
  max?: number;
  /** 图下方一行小字，例如「八个字里缺：金」。 */
  note?: string;
}

interface Tokens {
  ink: string;
  faint: string;
  rule: string;
  cinnabar: string;
  surface: string;
  serif: string;
}

// 主题变量在运行时读，回退值和 theme.css 保持一致。
function readTokens(): Tokens {
  const style = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string) =>
    style.getPropertyValue(name).trim() || fallback;
  return {
    ink: read("--ink-soft", "#4b463d"),
    faint: read("--faint", "#9b9284"),
    rule: read("--rule", "#e0d8c8"),
    cinnabar: read("--cinnabar", "#96322a"),
    surface: read("--panel", "#fdfbf6"),
    serif: read("--serif", '"Noto Serif SC", "Songti SC", serif'),
  };
}

function buildOption(
  title: string,
  axes: RadarPoint[],
  bound: number,
  tok: Tokens,
): EChartsCoreOption {
  return {
    animationDuration: 380,
    animationEasing: "cubicOut",
    tooltip: {
      trigger: "item",
      confine: true,
      backgroundColor: tok.surface,
      borderColor: tok.rule,
      borderWidth: 1,
      padding: [7, 10],
      textStyle: { color: tok.ink, fontSize: 12 },
      extraCssText: "border-radius:2px;box-shadow:0 1px 4px rgba(29,26,23,0.08);",
      formatter: () =>
        axes
          .map((point) => `${point.name}　${point.value}`)
          .join("<br/>"),
    },
    aria: {
      enabled: true,
      label: {
        description: `${title}：${axes
          .map((point) => `${point.name} ${point.value}`)
          .join("，")}`,
      },
    },
    radar: {
      indicator: axes.map((point) => ({ name: point.name, max: bound })),
      shape: "polygon",
      radius: "64%",
      center: ["50%", "52%"],
      splitNumber: 4,
      axisName: {
        color: tok.faint,
        fontSize: 12,
        fontFamily: tok.serif,
      },
      axisLine: { lineStyle: { color: tok.rule, width: 1 } },
      splitLine: { lineStyle: { color: tok.rule, width: 1 } },
      splitArea: { show: false },
    },
    series: [
      {
        type: "radar",
        name: title,
        symbol: "circle",
        symbolSize: 8,
        lineStyle: { color: tok.cinnabar, width: 2 },
        itemStyle: {
          color: tok.cinnabar,
          borderColor: tok.surface,
          borderWidth: 2,
        },
        // 面积只做淡淡的衬底，不喧宾夺主。
        areaStyle: { color: "rgba(150, 50, 42, 0.10)" },
        emphasis: {
          lineStyle: { width: 2 },
          areaStyle: { color: "rgba(150, 50, 42, 0.16)" },
        },
        data: [{ value: axes.map((point) => point.value), name: title }],
      },
    ],
  };
}

export function ChartRadar({ title = "能量雷达", points = [], max, note }: Props) {
  const axes = points.length >= 3 ? points : [];
  const peak = Math.max(1, ...axes.map((point) => point.value));
  const bound = max && max > 0 ? Math.max(max, peak) : Math.ceil(peak * 1.2);

  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<EChartsType | null>(null);
  // 引擎是分包，网慢时要等几百毫秒到几秒；先显示「绘制中」，别留一块空白。
  const [ready, setReady] = useState(false);

  // 数据签名：父组件每次渲染都会给新的 points 数组，用签名判断是否真的变了。
  const signature = axes
    .map((point) => `${point.name}:${point.value}`)
    .join("|");

  useEffect(() => {
    const host = hostRef.current;
    if (!host || axes.length === 0) return;
    let cancelled = false;
    void loadEngine().then(({ echarts }) => {
      if (cancelled || !hostRef.current) return;
      let chart = chartRef.current;
      if (!chart) {
        chart = echarts.init(host, undefined, { renderer: "canvas" });
        chartRef.current = chart;
      }
      chart.setOption(buildOption(title, axes, bound, readTokens()), true);
      setReady(true);
    });
    return () => {
      cancelled = true;
    };
    // axes/bound 已由 signature 与 bound 覆盖，这里按签名触发即可。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, bound, title]);

  // 侧栏折叠、窗口缩放时跟着容器走。
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const observer = new ResizeObserver(() => chartRef.current?.resize());
    observer.observe(host);
    return () => observer.disconnect();
  }, []);

  useEffect(
    () => () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    },
    [],
  );

  const ariaLabel = `${title}：${axes
    .map((point) => `${point.name} ${point.value}`)
    .join("，")}`;

  return (
    <section className="radar" aria-label={title}>
      <header className="radar__head">
        <span className="radar__title">{title}</span>
      </header>

      {axes.length > 0 ? (
        <div className="radar__body">
          <div
            className={`radar__canvas${ready ? "" : " radar__canvas--loading"}`}
            ref={hostRef}
            role="img"
            aria-label={ariaLabel}
          />
          <ul className="radar__legend">
            {axes.map((point) => (
              <li key={point.name}>
                <span>{point.name}</span>
                <em>{point.value}</em>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="radar__wait">数据不足，暂不绘制。</p>
      )}

      {note && <p className="radar__note">{note}</p>}
    </section>
  );
}
