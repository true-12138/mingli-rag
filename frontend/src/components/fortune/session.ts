// 会话内记住排盘结果：在命盘页签之间、命盘与相术页面之间切换，盘面不丢；
// 关掉这个浏览器标签页才清空，符合「没退出网站就在」。
//
// 用 sessionStorage 而不是 localStorage：出生信息只该活在这一个会话里，
// 不该留在这台电脑上等下一次打开。读写都包 try/catch——隐私模式或配额满时
// 页面照常能用，只是切回来要重排一次。
import type { FortuneChart } from "../../api";

export interface StoredPanel<T extends FortuneChart> {
  chart: T;
  /** 出盘时提交/补全的参数，切回来时据此回填表单。 */
  input: Record<string, unknown>;
}

const PREFIX = "mingli.panel.";

export function readPanel<T extends FortuneChart>(key: string): StoredPanel<T> | null {
  try {
    const raw = window.sessionStorage.getItem(PREFIX + key);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredPanel<T> | null;
    // 只认带 chart 的完整记录：手改过或旧版本留下的值宁可丢掉，也不摆半张盘。
    return parsed && parsed.chart ? parsed : null;
  } catch {
    return null;
  }
}

export function savePanel<T extends FortuneChart>(
  key: string,
  chart: T,
  input: Record<string, unknown>,
): void {
  try {
    window.sessionStorage.setItem(PREFIX + key, JSON.stringify({ chart, input }));
  } catch {
    /* 存不下就算：本次照常显示，只是切回来会重排 */
  }
}

export function clearPanel(key: string): void {
  try {
    window.sessionStorage.removeItem(PREFIX + key);
  } catch {
    /* 同上 */
  }
}

const TAB_PREFIX = "mingli.tab.";

// 页签也记进会话：看着星盘去相术页转一圈再回来，落回的还是星盘页签，
// 否则会回到默认的第一屏，用户会以为刚才那张盘没了。
export function readStoredTab<T extends string>(key: string, allowed: readonly T[]): T | null {
  try {
    const raw = window.sessionStorage.getItem(TAB_PREFIX + key);
    return raw && (allowed as readonly string[]).includes(raw) ? (raw as T) : null;
  } catch {
    return null;
  }
}

export function saveStoredTab(key: string, value: string): void {
  try {
    window.sessionStorage.setItem(TAB_PREFIX + key, value);
  } catch {
    /* 存不下就按默认页签打开 */
  }
}
