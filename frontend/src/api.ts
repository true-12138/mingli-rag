// 后端接口封装。所有路径都相对 BASE，开发时由 Vite 代理到 FastAPI。
//
// 身份是 `X-Anonymous-Id`：一个浏览器一个 id，存在 localStorage。
// 这不是登录，换浏览器就是另一个人——演示够用，也别假装更安全。

export type Mode = "rag" | "agent" | "multi";

// 回答通道：古籍检索 / 日常对话 / 今日运势 / 医疗投资法律的边界回答。
// 老版本后端不返回这一项，前端按「古籍问答」处理。
export type LaneKind = "template" | "chat" | "daily" | "rag" | "boundary";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "/api";
const ANON_KEY = "mingli.anon-id";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function anonymousId(): string {
  let value = localStorage.getItem(ANON_KEY);
  if (!value) {
    value =
      typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `anon-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem(ANON_KEY, value);
  }
  return value;
}

// 点数余额变化时广播，侧栏余额卡片据此刷新（扣点发生在流式回答/相术提问/抽签解读里）。
export const POINTS_CHANGED_EVENT = "mingli:points-changed";

function notifyPointsChanged(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(POINTS_CHANGED_EVENT));
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    "X-Anonymous-Id": anonymousId(),
    ...(init.headers as Record<string, string> | undefined),
  };
  // FormData 的 boundary 由浏览器自己写，手填 JSON 头反而会让后端解析失败。
  if (init.body && !(init.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }

  const resp = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!resp.ok) {
    let detail = `请求失败（${resp.status}）`;
    try {
      const body = await resp.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (typeof body?.detail?.message === "string") detail = body.detail.message;
      else if (Array.isArray(body?.detail)) detail = "参数不合法";
    } catch {
      /* 非 JSON 错误体，用默认文案 */
    }
    throw new ApiError(detail, resp.status);
  }
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

// ---------- 数据结构 ----------

export interface Conversation {
  id: string;
  title: string;
  summary: string | null;
  status: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface CitationRef {
  marker: number | null;
  chunk_id: number;
}

// 回答之后的追问建议。后端用模板从盘面与已确认记忆里拼出来，零模型调用，
// 所以结果一出来就能点；why 是依据标签（chart:* / memory:*），只用于 title。
export interface Followup {
  text: string;
  why?: string;
}

/** 排盘面板里的提问入口：task=read 表示整盘解读，缺省是普通问答。 */
export type AskFn = (question: string, task?: "ask" | "read") => void;

export interface RouteInfo {
  tier: "small" | "large";
  model: string;
  reason: string;
  score?: number;
  signals?: string[];
  forced?: boolean;
  enabled?: boolean;
  initial_tier?: "small" | "large";
  small_model?: string;
  large_model?: string;
  escalated?: boolean;
  escalation_reason?: string;
}

export interface RunSummary {
  id: string;
  conversation_id: string;
  trace_id: string;
  mode: Mode;
  question: string;
  status: "running" | "succeeded" | "refused" | "failed";
  can_answer: boolean | null;
  answer: string | null;
  refusal_reason: string | null;
  invalid_output: boolean;
  citations_chunk_ids: number[];
  citation_map: CitationRef[];
  elapsed_ms: number | null;
  llm_calls: number;
  total_tokens: number;
  // 历史回放用：runs 表里落的路由结果，没有 route 明细，只有这几个字段
  tier: "small" | "large" | null;
  model: string | null;
  escalated: boolean;
  route_reason: string | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface ConversationDetail extends Conversation {
  messages: { id: number; role: string; content: string; created_at: string }[];
  runs: RunSummary[];
}

export interface Chunk {
  chunk_id: number;
  book: string;
  volume: string;
  chapter: string;
  title: string;
  text: string;
}

export interface Memory {
  id: number;
  kind: "preference" | "fact";
  key: string;
  value: string;
  confidence: number;
  // pending：value 之外还有一个新值在等确认；value 始终是生效值
  status: "active" | "pending";
  pending_value: string | null;
  pending_confidence: number | null;
  version: number;
  updated_at: string;
}

// 看过的盘：后端只存「重算参数 + 一行摘要」，接口也只回摘要与归属会话。
// 页面上不展示出生信息——参数留在库里供重算，不回头再陈列一遍。
export interface ChartRecord {
  id: number;
  kind: "bazi" | "astro" | "tarot" | "name" | "physiognomy";
  chart_digest: string;
  conversation_id: string | null;
  created_at: string;
}

// 模型提议、但被权限层拦下的有副作用工具调用。args 已是对象，不用再解析字符串。
export interface PendingAction {
  id: number;
  // 旧动作可能没有会话归属；刷新后按它决定是否挂在当前会话下。
  conversation_id?: string | null;
  tool: string;
  args: unknown;
  reason: string | null;
  status: string;
  created_at: string;
}

export interface ActionApprove {
  // 一次性令牌只返回这一次，默认 10 分钟后过期；前端不要持久化。
  token: string;
  expires_at: string;
}

export interface ActionState {
  id: number;
  status: string;
}

// ---------- 排盘 ----------

export type FortuneKind = "bazi" | "astro" | "tarot" | "name";

export interface BirthInput {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

export interface BaziInput extends BirthInput {
  gender: "male" | "female";
}

export interface AstroInput extends BirthInput {
  tz: number;
  lat: number;
  lon: number;
  city: string;
}

export interface TarotInput {
  spread: "single" | "three" | "cross";
  seed?: number | null;
}

// 姓名测算：笔画查康熙字典，五格/三才/三运查表，纯确定性。
export interface NameInput {
  surname: string;
  given: string;
}

export interface NameChar {
  char: string;
  role: "姓" | "名";
  kangxi: number;
  wuxing: string;
  radical: string;
  pinyin: string;
  structure: string;
}

export interface NameGrid {
  num: number;
  wuxing: string;
  role: string;
  level: string;
  poem: string;
  text: string;
  keywords: string;
  level_note?: string;
}

export interface NameChart {
  kind: "name";
  surname: string;
  given: string;
  full: string;
  chars: NameChar[];
  wuge: Record<"tian" | "ren" | "di" | "wai" | "zong", NameGrid>;
  sancai: {
    combo: string;
    tian_ren: string;
    ren_di: string;
    level: string;
    text: string;
  };
  yunshi: {
    name: string;
    basis: string;
    combo: string;
    relation: string;
    level: string;
    text: string;
  }[];
}

export interface BaziChart {
  kind: "bazi";
  input: {
    solar: string;
    lunar: string;
    gender: "male" | "female";
    year: number;
    month: number;
    day: number;
    hour: number;
    minute: number;
    city: string | null;
    lon: number | null;
    tz: number | null;
  };
  // 出生地→真太阳时的换算明细；没给出生地时 applied=false，其余字段为 0/null。
  solar_time?: {
    applied: boolean;
    city: string | null;
    lon: number | null;
    tz: number | null;
    clock: string;
    true_solar: string | null;
    offset_minutes: number;
    longitude_minutes: number;
    equation_of_time: number;
  };
  sizhu: Record<string, string>;
  rizhu: string;
  day_master: string;
  shengxiao: string;
  canggan: Record<string, string[]>;
  shishen_gan: Record<string, string>;
  shishen_zhi: Record<string, string[]>;
  nayin: Record<string, string>;
  wuxing: Record<string, number>;
  wuxing_missing: string[];
  xunkong: Record<string, string>;
  taiyuan: string;
  minggong: string;
  shengong: string;
  qiyun: { years: number; months: number; days: number; forward: boolean };
  dayun: { start_year: number; start_age: number; ganzhi: string }[];
  current_dayun: { start_year: number; start_age: number; ganzhi: string } | null;
  text: string;
}

export interface AstroChart {
  kind: "astro";
  input: { solar: string; utc: string; city: string; lat: number; lon: number; tz: number };
  planets: {
    name: string;
    lon: number;
    sign: string;
    degree: number;
    retrograde: boolean;
    house: number;
  }[];
  asc: { sign: string; degree: number; lon: number };
  mc: { sign: string; degree: number; lon: number };
  houses: { house: number; sign: string }[];
  aspects: { a: string; b: string; aspect: string; angle: number; orb: number }[];
  elements: Record<string, number>;
  modalities: Record<string, number>;
  house_system: string;
  text: string;
}

export interface TarotChart {
  kind: "tarot";
  spread: string;
  seed: number | null;
  cards: {
    position: string;
    name: string;
    arcana: string;
    orientation: string;
    meaning: string;
    card_id: number;
  }[];
  text: string;
}

// 相术：没有历法可算，进对话的是用户自己对照照片选出来的特征卡。
// subject 只区分面相/手相，features 的键值都是中文，直接进 prompt。
export interface PhysiognomyChart {
  kind: "physiognomy";
  subject: "面相" | "手相";
  features: Record<string, string>;
  note?: string;
}

export type FortuneChart = BaziChart | AstroChart | TarotChart | PhysiognomyChart | NameChart;

// 排盘信息不够时，后端返回「还缺什么」，由这里渲染成追问表单。
export interface IntakeField {
  name: string;
  label: string;
  ask: string;
  type: "int" | "float" | "str" | "enum";
  required: boolean;
  min?: number;
  max?: number;
  max_length?: number;
  options?: string[];
  option_labels?: Record<string, string>;
  example?: number | string;
  error?: string;
  value?: unknown;
}

export interface IntakeNeedInput {
  status: "need_input";
  kind: FortuneKind;
  reason: "missing" | "invalid" | "calendar";
  known: Record<string, unknown>;
  fields: IntakeField[];
  message: string;
}

export interface IntakeReady {
  status: "ready";
  kind: FortuneKind;
  params: Record<string, unknown>;
  defaults: Record<string, unknown>;
  ignored: string[];
  warnings: string[];
  chart: FortuneChart;
}

export type IntakeResult = IntakeNeedInput | IntakeReady;

export interface FortuneReading {
  kind: FortuneKind;
  summary: string;
  sections: { title: string; content: string }[];
  disclaimer: string;
  parse_error?: boolean;
  // 解读里 [n] 指向的古籍片段；盘面本身是主证据，没有引用也正常。
  citations_chunk_ids?: number[];
  citation_map?: CitationRef[];
  invalid_citations?: number[];
  retrieved_chunk_ids?: number[];
  retrieval_query?: string;
}

// ---------- 对话式测算 ----------
//
// 表单不再出现：一轮对话由后端槽位机驱动，前端只负责把用户的话、
// 点选和照片识别结果送进去，再把追问、出处和结果摆回对话里。

export type ReadingIntent = "daily" | "relation" | "wealth" | "chart" | "face" | "palm";
export type ReadingSystem = "bazi" | "astro" | "name";
export type ReadingRelation = "love" | "friendship";
export type ReadingPerson = "a" | "b";
export type ReadingStatus =
  | "need_intent"
  | "need_image"
  | "choose_relation"
  | "choose_system"
  | "need_input"
  | "ready"
  // 记忆类问题（「你忘了我吗」）按日常对话直答，不再重复问口径。
  | "chat"
  | "error";

export interface ReadingOption {
  value: string;
  label: string;
  desc?: string;
}

// 槽位只带用户亲口给过的信息；不知道就留空，前端不替用户补。
export interface ReadingSlot {
  year?: number;
  month?: number;
  day?: number;
  hour?: number;
  minute?: number;
  hour_known?: boolean;
  gender?: "male" | "female";
  city?: string;
  city_known?: boolean;
  surname?: string;
  given?: string;
  full?: string;
}

export type ReadingSlots = Record<string, ReadingSlot>;

/** 只把识别出的特征词送回测算，照片本身不进这个接口。 */
export interface VisionPayload {
  features: Record<string, string>;
  notes?: string[];
}

/** `/v1/vision/analyze` 的结果：本地小模型提取的几何特征，不含吉凶判断。 */
export interface VisionAnalysis {
  ok: boolean;
  subject: "face" | "palm";
  label: string;
  features: Record<string, string>;
  confidence: Record<string, number>;
  notes: string[];
  quality: Record<string, unknown>;
  privacy: string;
}

export interface ReadingHistoryTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ReadingStepRequest {
  message?: string;
  intent?: ReadingIntent;
  system?: ReadingSystem;
  relation?: ReadingRelation;
  slots?: ReadingSlots;
  person?: ReadingPerson;
  vision?: VisionPayload;
  question?: string;
  /** 最近几轮对话；只用于理解追问，不是古籍证据。 */
  history?: ReadingHistoryTurn[];
}

export interface ReadingSection {
  title: string;
  content: string;
}

export interface ReadingStepResponse {
  status: ReadingStatus;
  intent?: ReadingIntent;
  system?: ReadingSystem;
  relation?: ReadingRelation;
  person?: ReadingPerson;
  slots?: ReadingSlots;
  field?: string;
  message: string;
  options?: ReadingOption[];
  quick_replies?: string[];
  upload?: "face" | "palm";
  warnings?: string[];
  question?: string;
  answer?: string;
  reading?: {
    summary: string;
    sections: ReadingSection[];
    basis: string;
    disclaimer: string;
  };
  citations_chunk_ids?: number[];
  citation_map?: CitationRef[];
  invalid_citations?: number[];
  retrieved_chunk_ids?: number[];
  chart_digest?: string;
  followups?: string[];
}

export async function stepReading(req: ReadingStepRequest): Promise<ReadingStepResponse> {
  const res = await request<ReadingStepResponse>("/v1/reading/step", {
    method: "POST",
    body: JSON.stringify(req),
  });
  // 只有 status=ready 才扣点（need_intent / need_input 等不扣），此时刷新余额。
  if (res.status === "ready") notifyPointsChanged();
  return res;
}

/**
 * 上传一张脸/手照片做特征识别。
 *
 * 照片只发给本项目的后端，在内存里解码，识别完即丢；这里不做任何
 * 本地留存，也不把图片转成 base64 塞进测算请求。
 */
export async function analyzeVision(
  file: File,
  subject: "face" | "palm",
): Promise<VisionAnalysis> {
  const form = new FormData();
  form.append("file", file);
  form.append("subject", subject);
  return request<VisionAnalysis>("/v1/vision/analyze", {
    method: "POST",
    body: form,
  });
}

export function listMemories(): Promise<Memory[]> {
  return request<Memory[]>("/v1/memories");
}

export function deleteMemory(id: number): Promise<void> {
  return request<void>(`/v1/memories/${id}`, { method: "DELETE" });
}

export function listChartRecords(limit = 20): Promise<ChartRecord[]> {
  return request<ChartRecord[]>(`/v1/chart-records?limit=${limit}`);
}

export function deleteChartRecord(id: number): Promise<void> {
  return request<void>(`/v1/chart-records/${id}`, { method: "DELETE" });
}

// 带上页面读到的 version：记忆已经在别的标签页被改过时后端返回 409，
// 前端刷新而不是假装确认成功。
export function confirmMemory(id: number, version?: number): Promise<Memory> {
  return request<Memory>(`/v1/memories/${id}/confirm`, {
    method: "POST",
    body: JSON.stringify({ version: version ?? null }),
  });
}

export function rejectMemory(id: number, version?: number): Promise<Memory> {
  return request<Memory>(`/v1/memories/${id}/reject`, {
    method: "POST",
    body: JSON.stringify({ version: version ?? null }),
  });
}

// 先把已知信息交给后端检查：齐了直接带盘回来，不齐就返回要补的字段。
// 默认值只用于可选字段，并在 warnings 里说明。
export function intakeFortune(
  kind: FortuneKind,
  params: Record<string, unknown>,
): Promise<IntakeResult> {
  return request<IntakeResult>("/v1/fortune/intake", {
    method: "POST",
    body: JSON.stringify({ kind, params }),
  });
}

export function drawBazi(input: BaziInput): Promise<BaziChart> {
  return request<BaziChart>("/v1/fortune/bazi", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function drawAstro(input: AstroInput): Promise<AstroChart> {
  return request<AstroChart>("/v1/fortune/astro", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function drawTarot(input: TarotInput): Promise<TarotChart> {
  return request<TarotChart>("/v1/fortune/tarot", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function drawName(input: NameInput): Promise<NameChart> {
  return request<NameChart>("/v1/fortune/name", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function readFortune(
  kind: FortuneKind,
  params: Record<string, unknown>,
  question?: string,
  note?: string,
): Promise<FortuneReading> {
  // 解读可能调用模型，等得比普通请求久；
  // key 不从前端传，走服务端环境变量。
  const res = await request<FortuneReading>("/v1/fortune/read", {
    method: "POST",
    body: JSON.stringify({ kind, params, question: question || null, note: note || null }),
  });
  notifyPointsChanged();
  return res;
}

// ---------- 点数与广告奖励 ----------

export type PointsAdProvider = "pangle" | "mock" | "none";
export type PurchaseProvider = "stripe" | "mock" | "none";

export interface PointPackage {
  id: string;
  points: number;
  amount_cents: number;
  currency: string;
}

export interface PointsInfo {
  enabled: boolean;
  balance: number;
  cost_per_turn: number;
  signup_bonus: number;
  ad_reward: number;
  ad_daily_limit: number;
  ad_today: number;
  ad_remaining_today: number;
  ad_provider: PointsAdProvider;
  ad_mock_enabled: boolean;
  ad_pangle_configured: boolean;
  packages?: PointPackage[];
  purchase_provider?: PurchaseProvider;
  stripe_mock_enabled?: boolean;
  stripe_webhook_configured?: boolean;
  adsense_client_id?: string;
  adsense_slot_id?: string;
}

export interface AdRewardResponse extends PointsInfo {
  ok: boolean;
  credited: boolean;
  reward: number;
}

export interface CheckoutResponse {
  ok: boolean;
  provider: "stripe" | "mock";
  /** 仅 mock 模式：直接入账，带上入账结果 */
  mock?: boolean;
  credited?: boolean;
  reward?: number;
  balance?: number;
  order_id?: number;
  package_id?: string;
  /** 仅真实 Stripe 模式：跳转到这个地址完成刷卡 */
  checkout_url?: string;
}

export function getPoints(): Promise<PointsInfo> {
  return request<PointsInfo>("/v1/points/me");
}

/** 创建点数套餐订单：mock 直接到账，真实模式返回 Stripe Checkout 地址。 */
export async function createCheckout(packageId: string): Promise<CheckoutResponse> {
  const res = await request<CheckoutResponse>("/v1/points/checkout", {
    method: "POST",
    body: JSON.stringify({ package_id: packageId }),
  });
  if (res.mock) notifyPointsChanged();
  return res;
}

/** 仅本地演示：服务端开了 MINGLI_AD_MOCK=1 才能调用，线上走穿山甲回调。 */
export async function claimAdReward(transId?: string): Promise<AdRewardResponse> {
  const res = await request<AdRewardResponse>("/v1/points/ad/reward", {
    method: "POST",
    body: JSON.stringify(transId ? { trans_id: transId } : {}),
  });
  notifyPointsChanged();
  return res;
}

// ---------- 会话接口 ----------

export function listConversations(): Promise<Conversation[]> {
  return request<Conversation[]>("/v1/conversations");
}

export function createConversation(title?: string): Promise<Conversation> {
  return request<Conversation>("/v1/conversations", {
    method: "POST",
    body: JSON.stringify(title ? { title } : {}),
  });
}

export function getConversation(id: string): Promise<ConversationDetail> {
  return request<ConversationDetail>(`/v1/conversations/${id}`);
}

export function deleteConversation(id: string): Promise<void> {
  return request<void>(`/v1/conversations/${id}`, { method: "DELETE" });
}

// ---------- 待确认动作 ----------

export function listPendingActions(
  limit = 20,
  conversationId?: string,
): Promise<PendingAction[]> {
  // 传 conversationId 时只取该会话的待确认项；不传仍是当前用户的全部动作。
  const query = new URLSearchParams({ limit: String(limit) });
  if (conversationId) query.set("conversation_id", conversationId);
  return request<PendingAction[]>(`/v1/actions?${query.toString()}`);
}

// 确认后拿到一次性令牌；只有模型下次真的调用同一个工具时才会消费。
export function approveAction(id: number): Promise<ActionApprove> {
  return request<ActionApprove>(`/v1/actions/${id}/approve`, { method: "POST" });
}

export function rejectAction(id: number): Promise<ActionState> {
  return request<ActionState>(`/v1/actions/${id}/reject`, { method: "POST" });
}

export function lookupChunks(ids: number[]): Promise<Chunk[]> {
  const unique = Array.from(new Set(ids.filter((id) => Number.isFinite(id))));
  if (unique.length === 0) return Promise.resolve([]);
  return request<Chunk[]>("/chunks", {
    method: "POST",
    body: JSON.stringify({ ids: unique.slice(0, 20) }),
  });
}

// ---------- 素材收藏 ----------

export interface Favorite {
  id: number;
  chunk_id: number;
  book: string;
  volume: string;
  chapter: string;
  title: string;
  text: string;
  line_start: number | null;
  line_end: number | null;
  sourcefile: string | null;
  note: string | null;
  created_at: string;
}

export function listFavorites(chunkId?: number): Promise<Favorite[]> {
  const query = chunkId != null ? `?chunk_id=${chunkId}` : "";
  return request<Favorite[]>(`/v1/favorites${query}`);
}

// 同一段重复收藏只会更新笔记：后端按 (用户, chunk_id) 幂等。
export function saveFavorite(chunkId: number, note?: string | null): Promise<Favorite> {
  return request<Favorite>("/v1/favorites", {
    method: "POST",
    body: JSON.stringify({ chunk_id: chunkId, note: note ?? null }),
  });
}

export function deleteFavorite(id: number): Promise<void> {
  return request<void>(`/v1/favorites/${id}`, { method: "DELETE" });
}

// 导出是附件下载，不走 request 的 JSON 解析：直接取 blob，文件名读响应头。
export async function exportFavorites(): Promise<{ blob: Blob; filename: string }> {
  const resp = await fetch(`${BASE}/v1/favorites/export.md`, {
    headers: { "X-Anonymous-Id": anonymousId() },
  });
  if (!resp.ok) {
    throw new ApiError(`导出失败（${resp.status}）`, resp.status);
  }
  let filename = "问古素材.md";
  const disposition = resp.headers.get("Content-Disposition") || "";
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (match) {
    try {
      filename = decodeURIComponent(match[1]);
    } catch {
      /* 留着默认文件名 */
    }
  }
  return { blob: await resp.blob(), filename };
}

// ---------- 解读层 ----------

export interface ChunkInterpretation {
  chunk_id: number;
  /** 白话译文；为 null 时看 error。 */
  translation: string | null;
  cached: boolean;
  /** 原文超过后端上限，译文只覆盖前一段。 */
  truncated: boolean;
  error: string | null;
  /** 自检提示：译文可能补出了原文没有的因果、人称或讲解语。 */
  warnings?: string[];
}

/**
 * 给引用原文配白话释义。
 *
 * 译文是辅助阅读，不是引用依据：调用方必须在界面上标明这一点，
 * 也不要把它拼回回答正文。
 */
export function interpretChunks(ids: number[]): Promise<ChunkInterpretation[]> {
  const unique = Array.from(new Set(ids.filter((id) => Number.isFinite(id))));
  if (unique.length === 0) return Promise.resolve([]);
  return request<{ items: ChunkInterpretation[] }>("/v1/chunks/interpret", {
    method: "POST",
    body: JSON.stringify({ ids: unique.slice(0, 4) }),
  }).then((res) => res.items);
}

// ---------- 自动断句（无标点组） ----------

export interface ChunkSegmentation {
  chunk_id: number;
  /** 补好标点的同一段原文；为 null 时看 error。 */
  text: string | null;
  cached: boolean;
  error: string | null;
}

/**
 * 给无标点原文补句读。后端保证只插标点、不改字（改字的结果会被拒绝），
 * 但界面仍要写明「引用以原样为准」。
 */
export function segmentChunks(ids: number[]): Promise<ChunkSegmentation[]> {
  const unique = Array.from(new Set(ids.filter((id) => Number.isFinite(id))));
  if (unique.length === 0) return Promise.resolve([]);
  return request<{ items: ChunkSegmentation[] }>("/v1/chunks/segment", {
    method: "POST",
    body: JSON.stringify({ ids: unique.slice(0, 4) }),
  }).then((res) => res.items);
}

// ---------- 术语卡 ----------
export interface TermSnippet {
  chunk_id: number;
  book: string;
  chapter: string;
  text: string;
}

export interface TermHit {
  term: string;
  /** 在正文里的位置；搜索接口返回的词条没有这一项。 */
  start?: number;
  end?: number;
  category: string;
  /** 词典释义，源数据缺失时为空串。 */
  definition: string;
  source: string;
  snippets: TermSnippet[];
}

/** 让后端找出正文里的术语。不用前端那份词典：25k 行的词条全量下发太重。 */
export function annotateTerms(text: string, limit = 40): Promise<TermHit[]> {
  if (!text.trim()) return Promise.resolve([]);
  return request<{ terms: TermHit[]; n: number }>("/v1/terms/annotate", {
    method: "POST",
    body: JSON.stringify({ text: text.slice(0, 8000), limit }),
  }).then((res) => res.terms);
}

// ---------- 流式问答 ----------

export interface StepEvent {
  agent: string;
  tool: string;
  args: Record<string, unknown> | null;
  ok: boolean | null;
  chunk_ids: number[];
  error: string | null;
}

export interface StageEvent {
  agent: string;
  detail: Record<string, unknown>;
}

/** 意图识别结果；目前只用于排障与后续分流，不直接渲染。 */
export interface IntentInfo {
  name: string;
  confidence: number;
  signals: string[];
  by_model: boolean;
}

/** 盘面能量雷达数据。八字是五行，星盘是四元素；其他盘种没有。 */
export interface RadarInfo {
  title: string;
  max: number;
  points: { name: string; value: number }[];
}

/** shadow 阶段：计划路径/档位与实际路径/档位的对比。 */
export interface RouterPlanInfo {
  path: string;
  tier: string;
  reason: string;
  signals: string[];
  intent: IntentInfo;
  requested_mode: Mode;
  requested_tier: "auto" | "small" | "large";
  stage: "off" | "shadow" | "on";
  compare?: {
    actual_path: string;
    actual_tier: string | null;
    path_match: boolean | null;
    tier_match: boolean | null;
    mode_forced: boolean;
    tier_forced: boolean;
  };
}

export interface DonePayload extends Record<string, unknown> {
  answer: string;
  can_answer: boolean | null;
  citations_chunk_ids: number[];
  citation_map?: CitationRef[];
  refusal_reason: string | null;
  invalid_output: boolean;
  elapsed_ms: number;
  llm_calls: number;
  mode: Mode;
  pending_actions?: PendingAction[];
  /** 这一轮走的是小模型还是大模型，以及为什么。老版本后端没有这一项。 */
  route?: RouteInfo | null;
  /** 这一轮是普通问答（ask）还是整盘解读（read）。老版本后端没有这一项。 */
  task?: "ask" | "read";
  /** 模板追问，最多几条；老版本后端没有这一项。 */
  followups?: Followup[];
  /** 整盘解读时带回的一行摘要（不含出生信息），后续落库只存它。 */
  chart_digest?: string | null;
  /** 意图识别结果；老版本后端没有这一项。 */
  intent?: IntentInfo | null;
  /** Router 计划与实际路由的对比；shadow 阶段只用于对账。 */
  router_plan?: RouterPlanInfo | null;
  /** 盘面能量雷达数据；没有盘或盘种不适用时没有这一项。 */
  radar?: RadarInfo | null;
  /** 这一轮由哪条通道作答；老版本后端没有这一项。 */
  lane?: LaneKind | null;
  /** 通道判断的理由，只做 title，不占版面。 */
  lane_reason?: string | null;
  /** 古籍是否覆盖了这个问题；未覆盖时正文已带明确提示。 */
  covered?: boolean | null;
}

export interface StreamHandlers {
  onDelta?: (text: string) => void;
  onStep?: (step: StepEvent) => void;
  onStage?: (stage: StageEvent) => void;
  onDone?: (result: DonePayload) => void;
  onError?: (message: string) => void;
}

function parseFrame(raw: string): { event: string; data: unknown } | null {
  let event = "";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith(":")) continue; // 心跳注释
    if (line.startsWith("event: ")) event = line.slice(7).trim();
    else if (line.startsWith("data: ")) dataLines.push(line.slice(6));
  }
  if (!event || dataLines.length === 0) return null;
  try {
    return { event, data: JSON.parse(dataLines.join("\n")) };
  } catch {
    return null;
  }
}

export async function streamChat(
  conversationId: string,
  body: {
    question: string;
    mode: Mode;
    top_k?: number;
    max_steps?: number;
    // 用户确认动作后拿到的一次性令牌；后端只在模型再次调用该工具时消费。
    approvals?: string[];
    // 排盘页算好的盘面，作为上下文带进这一问。后端只把它当既定事实，
    // 不作引用依据；盘面不落库，所以每一问都要重新带上。
    chart?: FortuneChart;
    // read：整盘解读（盘面是主证据，引用可选）。缺省是 ask，走检索问答。
    task?: "read";
  },
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const resp = await fetch(`${BASE}/v1/conversations/${conversationId}/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Anonymous-Id": anonymousId(),
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!resp.ok) {
    let detail = `请求失败（${resp.status}）`;
    try {
      const payload = await resp.json();
      if (typeof payload?.detail === "string") detail = payload.detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(detail, resp.status);
  }
  // 后端点数在开流前就扣了，这里只要拿到 200 就刷新侧栏余额。
  notifyPointsChanged();
  if (!resp.body) throw new ApiError("这条连接没有返回流", 0);

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let cut = buffer.indexOf("\n\n");
    while (cut >= 0) {
      const frame = parseFrame(buffer.slice(0, cut));
      buffer = buffer.slice(cut + 2);
      if (frame) dispatch(frame.event, frame.data, handlers);
      cut = buffer.indexOf("\n\n");
    }
  }
}

function dispatch(event: string, data: unknown, handlers: StreamHandlers): void {
  switch (event) {
    case "delta":
      handlers.onDelta?.((data as { text?: string }).text ?? "");
      break;
    case "step":
      handlers.onStep?.(data as StepEvent);
      break;
    case "stage":
      handlers.onStage?.(data as StageEvent);
      break;
    case "done":
      handlers.onDone?.(data as DonePayload);
      break;
    case "error":
      handlers.onError?.((data as { message?: string }).message ?? "生成失败");
      break;
    default:
      break;
  }
}
