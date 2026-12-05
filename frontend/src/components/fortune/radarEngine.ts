// ECharts 的唯一入口：静态引入才能被 tree-shake，只留雷达图和画布渲染器。
// ChartRadar 用 import() 动态加载本模块，Vite 会把整包切成独立的 chunk。
import * as echarts from "echarts/core";
import { RadarChart } from "echarts/charts";
import { AriaComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([RadarChart, TooltipComponent, AriaComponent, CanvasRenderer]);

export { echarts };
