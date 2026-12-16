// 中英双语：只覆盖界面外壳（侧栏、点数/购买、输入框、对话栏空态）。
// 内页（命盘/相术/记忆/素材/关于）与模型回答仍以中文为主。
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export type Lang = "zh" | "en";

const LANG_KEY = "mingli.lang";

const zh = {
  "brand.name": "问古",
  "brand.pointsTitle": "每次成功回答扣 {n} 点",
  "brand.points": "{n} 点",
  "brand.switchLang": "EN",
  "brand.switchLangAria": "切换到英文",
  "nav.aria": "主导航",
  "nav.home": "对话",
  "nav.chart": "命盘",
  "nav.physiognomy": "相术",
  "nav.memory": "记忆",
  "nav.materials": "素材",
  "nav.about": "关于",
  "side.new": "新对话",
  "side.loading": "正在取会话…",
  "side.empty": "还没有对话",
  "side.untitled": "未命名",
  "side.count": "{n} 则",
  "side.deleteAria": "删除这条会话",
  "side.deleteTitle": "删除",
  "side.deleteConfirmAria": "确认删除",
  "side.deleteConfirmTitle": "再点一次就删",
  "side.deleteConfirm": "删",
  "points.aria": "点数",
  "points.label": "点数余额",
  "points.balance": "{n} 点",
  "points.rule": "每次成功回答扣 {cost} 点，新用户送 {bonus} 点。",
  "points.claiming": "领取中…",
  "points.adExhausted": "今日领取次数已用完",
  "points.mockAd": "模拟看广告领 {n} 点",
  "points.mockAdNote": "本地演示：不播放真实广告，点一下模拟看完一次激励视频并到账。",
  "points.pangleBlocked": "网页端不能直接播穿山甲广告",
  "points.pangleNote":
    "服务端已配置穿山甲回调密钥。穿山甲激励视频只支持原生 App，需要在 App 或抖音小程序里播放广告，由平台回调服务端入账。",
  "points.adNone": "广告平台未接入",
  "points.adNoneNote": "未配置广告平台，暂时只能靠赠送点数；配置穿山甲密钥后服务端可接收回调。",
  "points.adQuota": "今日广告领点：{today} / {limit} 次",
  "points.buy": "购买点数",
  "points.buyTitle": "购买点数套餐",
  "points.buyClose": "关闭",
  "points.buying": "处理中…",
  "points.payMock": "模拟支付",
  "points.pay": "去支付",
  "points.payUnavailable": "支付未接入",
  "points.payUnavailableNote": "服务端尚未配置 Stripe 密钥，暂时不能购买点数。",
  "points.stripeNote": "由 Stripe 安全处理支付；支付成功后点数自动到账。",
  "points.stripeMockNote": "本地演示：不联网扣款，点一下直接模拟支付成功并到账。",
  "points.checkoutSuccess": "支付成功，点数已到账。",
  "points.checkoutCancel": "已取消支付。",
  "points.dismiss": "知道了",
  "composer.modesAria": "回答方式",
  "mode.rag": "原文直答",
  "mode.ragHint": "单轮检索，最快",
  "mode.agent": "查证后回答",
  "mode.agentHint": "多步翻书取证，更慢也更全",
  "mode.multi": "多书对照",
  "mode.multiHint": "比较多部古籍的说法",
  "composer.placeholder": "输入问题，或贴一段原文",
  "composer.inputAria": "输入问题",
  "composer.inputTitle": "Enter 发送，Shift + Enter 换行",
  "composer.stop": "停止",
  "composer.send": "发送",
  "composer.sendAria": "发送",
  "chat.aria": "问盘",
  "chat.title": "问盘",
  "chat.titleWithChart": "问这张盘",
  "chat.newTitle": "开一条新对话",
  "chat.new": "＋ 新对话",
  "chat.chartTag": "本盘",
  "chat.chartNoteTitle": "之后的追问都会带上这张盘",
  "chat.removeChart": "移除盘面",
  "chat.removeChartTitle": "移除盘面，之后的追问不再带这张盘",
  "chat.close": "关闭",
  "chat.loadingThread": "正在打开会话…",
  "chat.actionsAria": "待确认的工具调用",
  "empty.asksAria": "示例问题",
  "ads.label": "广告",
} as const;

export type MessageKey = keyof typeof zh;

const en: Record<MessageKey, string> = {
  "brand.name": "Wengu",
  "brand.pointsTitle": "{n} point(s) per successful answer",
  "brand.points": "{n} pts",
  "brand.switchLang": "中文",
  "brand.switchLangAria": "Switch to Chinese",
  "nav.aria": "Main navigation",
  "nav.home": "Chat",
  "nav.chart": "Chart",
  "nav.physiognomy": "Physiognomy",
  "nav.memory": "Memory",
  "nav.materials": "Sources",
  "nav.about": "About",
  "side.new": "New chat",
  "side.loading": "Loading conversations…",
  "side.empty": "No conversations yet",
  "side.untitled": "Untitled",
  "side.count": "{n} msg",
  "side.deleteAria": "Delete this conversation",
  "side.deleteTitle": "Delete",
  "side.deleteConfirmAria": "Confirm delete",
  "side.deleteConfirmTitle": "Click again to delete",
  "side.deleteConfirm": "Del",
  "points.aria": "Points",
  "points.label": "Points balance",
  "points.balance": "{n} pts",
  "points.rule": "Each successful answer costs {cost} point(s). New users get {bonus} points.",
  "points.claiming": "Claiming…",
  "points.adExhausted": "Daily limit reached",
  "points.mockAd": "Simulate ad · claim {n} pts",
  "points.mockAdNote":
    "Local demo: no real ad plays. Clicking simulates a completed rewarded video and credits points.",
  "points.pangleBlocked": "Pangle ads can't play on the web",
  "points.pangleNote":
    "Pangle callback key is configured on the server. Pangle rewarded videos only run in native apps; play the ad in an app or Douyin mini program and let the platform callback credit points.",
  "points.adNone": "No ad network connected",
  "points.adNoneNote":
    "No ad network is configured, so points currently come only from the signup bonus. The server can accept Pangle callbacks once a key is set.",
  "points.adQuota": "Ad claims today: {today} / {limit}",
  "points.buy": "Buy points",
  "points.buyTitle": "Points packages",
  "points.buyClose": "Close",
  "points.buying": "Processing…",
  "points.payMock": "Simulate payment",
  "points.pay": "Pay",
  "points.payUnavailable": "Payment not configured",
  "points.payUnavailableNote": "The server has no Stripe key configured yet, so purchases are unavailable.",
  "points.stripeNote": "Payment is securely handled by Stripe. Points are credited automatically after payment.",
  "points.stripeMockNote": "Local demo: no real charge. Clicking simulates a successful payment and credits points.",
  "points.checkoutSuccess": "Payment successful — points added.",
  "points.checkoutCancel": "Payment canceled.",
  "points.dismiss": "Dismiss",
  "composer.modesAria": "Answer mode",
  "mode.rag": "Direct",
  "mode.ragHint": "Single retrieval, fastest",
  "mode.agent": "Verify",
  "mode.agentHint": "Multi-step source checking; slower, more thorough",
  "mode.multi": "Compare",
  "mode.multiHint": "Compare what several classics say",
  "composer.placeholder": "Ask a question, or paste a passage",
  "composer.inputAria": "Ask a question",
  "composer.inputTitle": "Enter to send, Shift + Enter for a new line",
  "composer.stop": "Stop",
  "composer.send": "Send",
  "composer.sendAria": "Send",
  "chat.aria": "Ask about the chart",
  "chat.title": "Ask",
  "chat.titleWithChart": "Ask about this chart",
  "chat.newTitle": "Start a new conversation",
  "chat.new": "＋ New chat",
  "chat.chartTag": "Chart",
  "chat.chartNoteTitle": "Follow-up questions will include this chart",
  "chat.removeChart": "Remove chart",
  "chat.removeChartTitle": "Remove this chart; follow-ups will no longer include it",
  "chat.close": "Close",
  "chat.loadingThread": "Opening conversation…",
  "chat.actionsAria": "Pending tool calls",
  "empty.asksAria": "Example questions",
  "ads.label": "Advertisement",
};

const DICT: Record<Lang, Record<MessageKey, string>> = { zh, en };

const TITLES: Record<Lang, string> = {
  zh: "问古 · 古籍问答",
  en: "Wengu · Classical Texts Q&A",
};

export function formatMessage(
  key: MessageKey,
  vars?: Record<string, string | number>,
): string {
  let text: string = DICT.zh[key];
  return fill(text, vars);
}

function fill(text: string, vars?: Record<string, string | number>): string {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (_, name: string) =>
    vars[name] != null ? String(vars[name]) : `{${name}}`,
  );
}

interface I18nValue {
  lang: Lang;
  setLang: (lang: Lang) => void;
  toggleLang: () => void;
  t: (key: MessageKey, vars?: Record<string, string | number>) => string;
}

const I18nContext = createContext<I18nValue | null>(null);

function initialLang(): Lang {
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (saved === "zh" || saved === "en") return saved;
  } catch {
    /* 隐私模式等读不到 localStorage，按浏览器语言兜底 */
  }
  const nav = typeof navigator !== "undefined" ? navigator.language.toLowerCase() : "zh";
  return nav.startsWith("zh") ? "zh" : "en";
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(initialLang);

  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    try {
      localStorage.setItem(LANG_KEY, next);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    document.title = TITLES[lang];
  }, [lang]);

  const value = useMemo<I18nValue>(() => {
    const t = (key: MessageKey, vars?: Record<string, string | number>) =>
      fill(DICT[lang][key], vars);
    return {
      lang,
      setLang,
      toggleLang: () => setLang(lang === "zh" ? "en" : "zh"),
      t,
    };
  }, [lang, setLang]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n must be used inside I18nProvider");
  return ctx;
}
