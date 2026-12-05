// 对话测算：产品的主入口。
//
// 没有表单。用户说一句、点一个、传一张照片，后端槽位机决定下一句问什么；
// 选项和追问一律贴在输入框正上方（豆包式的小方块），不往对话里塞输入控件。
// 结果先给大白话，古籍原文作为「依据」跟在后面，可以点开核对。
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import "../ask.css";
import {
  analyzeVision,
  ApiError,
  lookupChunks,
  stepReading,
  type Chunk,
  type ReadingHistoryTurn,
  type ReadingIntent,
  type ReadingOption,
  type ReadingPerson,
  type ReadingRelation,
  type ReadingSlots,
  type ReadingStepRequest,
  type ReadingStepResponse,
  type ReadingSystem,
} from "../api";
import { AnswerBody } from "../components/AnswerBody";
import { CameraIcon, MenuIcon } from "../components/icons";
import { Sources } from "../components/Sources";

interface Props {
  onOpenDrawer: () => void;
  /** 侧栏点「新对话」时加一，用来清空这一页。 */
  resetSignal: number;
}

type Ready = ReadingStepResponse & { status: "ready" };

interface VisionEcho {
  label: string;
  features: Record<string, string>;
  privacy: string;
}

interface Turn {
  id: number;
  role: "user" | "assistant";
  text?: string;
  /** 仅本次会话的 objectURL，不落盘。 */
  image?: string;
  error?: boolean;
  result?: Ready;
  vision?: VisionEcho;
}

interface Control {
  intent?: ReadingIntent;
  system?: ReadingSystem;
  relation?: ReadingRelation;
  slots?: ReadingSlots;
  person?: ReadingPerson;
}

type ChoiceKind = "option" | "quick" | "upload" | "retry";

interface Choice {
  key: string;
  kind: ChoiceKind;
  label: string;
  desc?: string;
  option?: ReadingOption;
  /** option 落在哪个槽上。 */
  target?: "intent" | "relation" | "system";
  text?: string;
  subject?: "face" | "palm";
}

interface Stored {
  turns: Turn[];
  control: Control;
  choices: Choice[];
}

const STORE_KEY = "mingli.ask.v1";
const MAX_IMAGE = 8 * 1024 * 1024;

const SYSTEM_LABEL: Record<string, string> = {
  bazi: "八字",
  astro: "星盘",
  name: "姓名",
};

const INTENT_LABEL: Record<string, string> = {
  daily: "每日运势",
  relation: "关系分析",
  wealth: "财运分析",
  chart: "命盘",
  face: "看面相",
  palm: "看手相",
};

const FEATURES: { label: string; intent: ReadingIntent; hint: string }[] = [
  { label: "每日运势", intent: "daily", hint: "今天的干支、宜忌与状态" },
  { label: "关系分析", intent: "relation", hint: "两个人的姻缘或友谊" },
  { label: "财运分析", intent: "wealth", hint: "钱从哪来、从哪漏" },
  { label: "看面相", intent: "face", hint: "上传正脸照，自动识别五官" },
  { label: "看手相", intent: "palm", hint: "上传手掌照，自动识别掌形掌纹" },
  { label: "起个盘", intent: "chart", hint: "八字、星盘、姓名，你来选" },
];

// 空对话时的开头示例：点一下就等于把这句话发出去，不另设输入框。
const STARTERS: string[] = [
  "今天整体状态怎么样？",
  "我和他合不合？",
  "钱总留不住，问题出在哪？",
  "「伤官见官」到底什么意思？",
];

// 三种排盘口径直接做成 chip；说明只放在悬浮提示里，不铺在页面上。
const SYSTEM_CHOICES: { value: ReadingSystem; label: string; hint: string }[] = [
  { value: "bazi", label: "八字", hint: "出生年月日时 + 城市，排四柱；时辰记不清可按中午算" },
  { value: "astro", label: "星盘", hint: "出生时间 + 城市，看太阳、月亮、上升与相位" },
  { value: "name", label: "姓名", hint: "只看姓名的五行与五格，不用出生时间" },
];

const CAPTURE_TIPS = {
  face:
    "正对光源，别逆光；露出额头和下巴，不戴帽子、口罩或墨镜；手机与眼睛齐平，别开美颜和滤镜。这样五官轮廓才测得准。",
  palm:
    "手心朝上、手指自然分开，从手腕到指尖完整入镜；光线均匀，不要开闪光灯；手掌摊平，别握拳。掌形和掌纹都要看得见。",
};

function loadStored(): Stored | null {
  try {
    const raw = sessionStorage.getItem(STORE_KEY);
    if (!raw) return null;
    const data = JSON.parse(raw) as Stored;
    if (!Array.isArray(data.turns)) return null;
    return {
      turns: data.turns.filter((t) => t && (t.text || t.result)),
      control: data.control || {},
      choices: Array.isArray(data.choices) ? data.choices : [],
    };
  } catch {
    return null;
  }
}

function mergeControl(prev: Control, res: ReadingStepResponse): Control {
  return {
    intent: res.intent ?? prev.intent,
    system: res.system ?? prev.system,
    relation: res.relation ?? prev.relation,
    slots: res.slots ?? prev.slots,
    person: res.person ?? prev.person,
  };
}

function recentHistory(turns: Turn[]): ReadingHistoryTurn[] {
  const out: ReadingHistoryTurn[] = [];
  for (const turn of turns.slice(-6)) {
    if (turn.role === "user" && turn.text) {
      out.push({ role: "user", content: turn.text });
    } else if (turn.role === "assistant") {
      const text = turn.text || turn.result?.answer || "";
      if (text) out.push({ role: "assistant", content: text.slice(0, 600) });
    }
  }
  return out;
}

function isOptionValue(value: string): value is ReadingIntent {
  return ["daily", "relation", "wealth", "chart", "face", "palm"].includes(value);
}

export function AskPage({ onOpenDrawer, resetSignal }: Props) {
  const [stored] = useState(loadStored);
  const [turns, setTurns] = useState<Turn[]>(stored?.turns ?? []);
  const [control, setControl] = useState<Control>(stored?.control ?? {});
  const [choices, setChoices] = useState<Choice[]>(stored?.choices ?? []);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [chunks, setChunks] = useState<Record<number, Chunk>>({});
  const [focus, setFocus] = useState<{ chunkId: number; nonce: number } | null>(null);
  const [copied, setCopied] = useState<number | null>(null);

  const nextId = useRef(
    Math.max(0, ...(stored?.turns ?? []).map((turn) => turn.id)) + 1,
  );
  const busyRef = useRef(false);
  const controlRef = useRef(control);
  const turnsRef = useRef(turns);
  const lastReq = useRef<ReadingStepRequest | null>(null);
  const lastQuestion = useRef("");
  const gen = useRef(0);
  const urls = useRef<string[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const subjectRef = useRef<"face" | "palm">("face");
  const endRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const copyTimer = useRef<number | null>(null);

  controlRef.current = control;
  turnsRef.current = turns;

  const pushTurn = useCallback((turn: Omit<Turn, "id">) => {
    setTurns((prev) => [...prev, { ...turn, id: nextId.current++ }]);
  }, []);

  const pushAssistant = useCallback(
    (text: string, error = false) => pushTurn({ role: "assistant", text, error }),
    [pushTurn],
  );

  const loadChunks = useCallback((ids: number[]) => {
    const wanted = ids.filter((id) => Number.isFinite(id));
    if (wanted.length === 0) return;
    lookupChunks(wanted)
      .then((list) => {
        if (list.length === 0) return;
        setChunks((prev) => {
          const next = { ...prev };
          for (const chunk of list) next[chunk.chunk_id] = chunk;
          return next;
        });
      })
      .catch(() => {
        /* 出处取不到就只显示编号，不影响正文 */
      });
  }, []);

  const applyResponse = useCallback(
    (res: ReadingStepResponse, token: number, vision?: VisionEcho) => {
      if (token !== gen.current) return;
      setControl((prev) => mergeControl(prev, res));

      if (res.status === "ready") {
        pushTurn({ role: "assistant", result: res as Ready, vision });
        if (res.question) lastQuestion.current = res.question;
        loadChunks(res.citations_chunk_ids ?? []);
      } else {
        pushAssistant(res.message, res.status === "error");
      }

      const next: Choice[] = [];
      if (res.upload) {
        next.push({
          key: "upload",
          kind: "upload",
          label: res.upload === "face" ? "上传一张正脸照" : "上传一张手掌照",
          subject: res.upload,
        });
      }
      const target =
        res.status === "need_intent"
          ? "intent"
          : res.status === "choose_relation"
            ? "relation"
            : res.status === "choose_system"
              ? "system"
              : undefined;
      for (const option of res.options ?? []) {
        next.push({
          key: `o-${option.value}`,
          kind: "option",
          label: option.label,
          desc: option.desc,
          option,
          target,
        });
      }
      for (const reply of res.quick_replies ?? []) {
        next.push({ key: `q-${reply}`, kind: "quick", label: reply, text: reply });
      }
      for (const follow of res.followups ?? []) {
        next.push({ key: `f-${follow}`, kind: "quick", label: follow, text: follow });
      }
      if (res.status === "error" && lastReq.current) {
        next.push({ key: "retry", kind: "retry", label: "重试" });
      }
      setChoices(next);
    },
    [loadChunks, pushAssistant, pushTurn],
  );

  const execute = useCallback(
    async (
      req: ReadingStepRequest,
      echo?: { text?: string; image?: string },
      label = "正在排盘、翻书…",
    ) => {
      if (busyRef.current) return;
      busyRef.current = true;
      const token = gen.current;
      setBusy(label);
      // 最近几轮随请求带上：服务端无状态，但「那明天呢 / 换个口径」需要上文。
      if (!req.history) req.history = recentHistory(turnsRef.current);
      lastReq.current = req;
      if (echo) {
        pushTurn({ role: "user", text: echo.text, image: echo.image });
      }
      try {
        const res = await stepReading(req);
        applyResponse(res, token);
      } catch (err) {
        if (token !== gen.current) return;
        pushAssistant(explainError(err), true);
        if (lastReq.current) {
          setChoices([{ key: "retry", kind: "retry", label: "重试" }]);
        }
      } finally {
        if (token === gen.current) {
          busyRef.current = false;
          setBusy(null);
        }
      }
    },
    [applyResponse, pushAssistant, pushTurn],
  );

  const baseReq = useCallback(
    (): ReadingStepRequest => ({
      intent: controlRef.current.intent,
      system: controlRef.current.system,
      relation: controlRef.current.relation,
      slots: controlRef.current.slots,
      person: controlRef.current.person,
    }),
    [],
  );

  const sendText = useCallback(
    (raw: string) => {
      const text = raw.trim();
      if (!text || busyRef.current) return;

      // 「怎么拍更准」是引导话术，不必再打一次后端；直接给拍摄要领并留着相机入口。
      if (text.includes("怎么拍更准")) {
        const subject = controlRef.current.intent === "palm" ? "palm" : "face";
        pushTurn({ role: "user", text });
        pushAssistant(CAPTURE_TIPS[subject]);
        setChoices([
          {
            key: "upload",
            kind: "upload",
            label: subject === "face" ? "上传一张正脸照" : "上传一张手掌照",
            subject,
          },
        ]);
        return;
      }

      // 「换星盘再看一次」这类追问要把 system 让给后端重新识别，否则会一直用旧体系。
      const switching = /换(?:成|个|一种)?(八字|星盘|姓名)/.test(text);
      const req = baseReq();
      req.message = text;
      if (switching) {
        req.system = undefined;
        // 本地也清掉，否则下一次合并又会把旧体系填回来。
        setControl((prev) => ({ ...prev, system: undefined }));
      }
      setDraft("");
      void execute(req, { text });
    },
    [baseReq, execute, pushAssistant, pushTurn],
  );

  const choose = useCallback(
    (choice: Choice) => {
      if (busyRef.current) return;
      if (choice.kind === "upload") {
        if (!choice.subject) return;
        subjectRef.current = choice.subject;
        fileRef.current?.click();
        return;
      }
      if (choice.kind === "retry") {
        if (lastReq.current) void execute(lastReq.current);
        return;
      }
      if (choice.kind === "option" && choice.option) {
        const req = baseReq();
        req.message = "";
        if (choice.target === "intent" && isOptionValue(choice.option.value)) {
          req.intent = choice.option.value;
        } else if (choice.target === "relation") {
          req.relation = choice.option.value as ReadingRelation;
        } else if (choice.target === "system") {
          req.system = choice.option.value as ReadingSystem;
        }
        void execute(req, { text: choice.option.label });
        return;
      }
      if (choice.text) sendText(choice.text);
    },
    [baseReq, execute, sendText],
  );

  const startFeature = useCallback(
    (item: (typeof FEATURES)[number]) => {
      if (busyRef.current) return;
      const req = baseReq();
      req.message = "";
      req.intent = item.intent;
      // 「起个盘」每次都要让用户自己挑体系；其他功能沿用本次对话已选的口径。
      if (item.intent === "chart") {
        req.system = undefined;
        setControl((prev) => ({ ...prev, system: undefined }));
      }
      void execute(req, { text: item.label });
    },
    [baseReq, execute],
  );

  // 空对话里的「八字 / 星盘 / 姓名」：直接带着口径起盘，后端接着一项一项问。
  const startSystem = useCallback(
    (system: ReadingSystem) => {
      if (busyRef.current) return;
      const req = baseReq();
      req.message = "";
      req.intent = "chart";
      req.system = system;
      void execute(req, { text: `用${SYSTEM_LABEL[system]}算` }, "正在准备…");
    },
    [baseReq, execute],
  );

  const switchSystem = useCallback(
    (system: ReadingSystem) => {
      if (busyRef.current) return;
      const req = baseReq();
      req.message = "";
      req.system = system;
      req.question = lastQuestion.current || undefined;
      void execute(req, { text: `换${SYSTEM_LABEL[system]}再看一次` }, "正在换一种体系重算…");
    },
    [baseReq, execute],
  );

  const runVision = useCallback(
    async (file: File, subject: "face" | "palm") => {
      if (busyRef.current) return;
      busyRef.current = true;
      const token = gen.current;
      const url = URL.createObjectURL(file);
      urls.current.push(url);
      pushTurn({
        role: "user",
        text: subject === "face" ? "传了一张正脸照" : "传了一张手掌照",
        image: url,
      });
      setBusy(subject === "face" ? "正在识别脸型、眉眼…" : "正在识别掌形、掌纹…");
      try {
        const analysis = await analyzeVision(file, subject);
        if (token !== gen.current) return;
        const req: ReadingStepRequest = {
          intent: subject === "face" ? "face" : "palm",
          vision: { features: analysis.features, notes: analysis.notes },
        };
        lastReq.current = req;
        setBusy("识别完了，正在结合古籍…");
        const res = await stepReading(req);
        applyResponse(res, token, {
          label: analysis.label,
          features: analysis.features,
          privacy: analysis.privacy,
        });
      } catch (err) {
        if (token !== gen.current) return;
        pushAssistant(visionError(err), true);
        setChoices([
          {
            key: "upload",
            kind: "upload",
            label: subject === "face" ? "换一张正脸照" : "换一张手掌照",
            subject,
          },
        ]);
      } finally {
        if (token === gen.current) {
          busyRef.current = false;
          setBusy(null);
        }
      }
    },
    [applyResponse, pushAssistant, pushTurn],
  );

  const onFile = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const subject = subjectRef.current;
    if (!file.type.startsWith("image/")) {
      pushAssistant("这个文件不是图片。传 JPG 或 PNG 都行。");
      return;
    }
    if (file.size > MAX_IMAGE) {
      pushAssistant("这张照片超过 8MB，压缩一下再传。");
      return;
    }
    void runVision(file, subject);
  };

  const reset = useCallback(() => {
    gen.current += 1;
    busyRef.current = false;
    for (const url of urls.current) URL.revokeObjectURL(url);
    urls.current = [];
    lastReq.current = null;
    lastQuestion.current = "";
    setTurns([]);
    setControl({});
    setChoices([]);
    setChunks({});
    setFocus(null);
    setBusy(null);
    setDraft("");
    try {
      sessionStorage.removeItem(STORE_KEY);
    } catch {
      /* 私密模式写不了，内存里也已经清了 */
    }
  }, []);

  const firstReset = useRef(true);
  useEffect(() => {
    if (firstReset.current) {
      firstReset.current = false;
      return;
    }
    reset();
  }, [resetSignal, reset]);

  useEffect(() => {
    // 照片的 objectURL 只在本次挂载有效，存的时候去掉。
    const payload: Stored = {
      turns: turns.map((turn) => ({ ...turn, image: undefined })),
      control,
      choices,
    };
    try {
      sessionStorage.setItem(STORE_KEY, JSON.stringify(payload));
    } catch {
      /* 存不下就只保留在内存 */
    }
  }, [turns, control, choices]);

  useEffect(() => {
    // 空对话不滚到底：否则手机上首屏会错过标题和说明，直接从「三种口径」开始。
    if (turns.length === 0) return;
    endRef.current?.scrollIntoView({ block: "end" });
  }, [turns.length, busy]);

  useEffect(
    () => () => {
      for (const url of urls.current) URL.revokeObjectURL(url);
      if (copyTimer.current != null) window.clearTimeout(copyTimer.current);
    },
    [],
  );

  const copy = async (turn: Turn) => {
    const text = turn.result?.answer || turn.text || "";
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(turn.id);
      if (copyTimer.current != null) window.clearTimeout(copyTimer.current);
      copyTimer.current = window.setTimeout(() => setCopied(null), 1600);
    } catch {
      /* 没有剪贴板权限就算了 */
    }
  };

  const autogrow = () => {
    const node = textRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 168)}px`;
  };

  const idle = !busy;
  const showFeatures = idle && choices.length === 0;

  return (
    <div className="ask-page">
      <header className="ask-bar">
        <div className="ask-bar__left">
          <h1 className="ask-bar__title">对话测算</h1>
          <span className="ask-bar__sub">
            {control.system && SYSTEM_LABEL[control.system]
              ? `当前口径 · ${SYSTEM_LABEL[control.system]}`
              : "八字 · 星盘 · 姓名"}
          </span>
        </div>
        <div className="ask-bar__actions">
          <button type="button" className="ask-bar__new" onClick={reset}>
            ＋ 新对话
          </button>
          <button
            type="button"
            className="icon-btn ask-bar__menu"
            onClick={onOpenDrawer}
            aria-label="导航"
          >
            <MenuIcon />
          </button>
        </div>
      </header>

      <div className="ask-scroll">
        <div className={turns.length === 0 ? "ask-thread ask-thread--empty" : "ask-thread"}>
          {turns.length === 0 && (
            <div className="ask-intro">
              <h2 className="ask-intro__line">想算什么？</h2>
              <p className="ask-intro__lede">说一句就行。排盘时我会一项一项问，不用填表。</p>

              <div className="ask-starters" role="group" aria-label="可以这样开头">
                {STARTERS.map((text) => (
                  <button
                    key={text}
                    type="button"
                    className="ask-starter"
                    onClick={() => sendText(text)}
                    disabled={!idle}
                  >
                    <span className="ask-starter__text">{text}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {turns.map((turn) =>
            turn.role === "user" ? (
              <div className="ask-row ask-row--user" key={turn.id}>
                <div className="ask-bubble ask-bubble--user">
                  {turn.image && (
                    <img className="ask-photo" src={turn.image} alt="刚上传的照片" />
                  )}
                  {turn.text && <p>{turn.text}</p>}
                </div>
              </div>
            ) : (
              <div className="ask-row" key={turn.id}>
                <div className="ask-bubble ask-bubble--bot">
                  {turn.result ? (
                    <ResultCard
                      result={turn.result}
                      vision={turn.vision}
                      chunks={chunks}
                      focus={focus}
                      onFocus={setFocus}
                      onSwitch={switchSystem}
                      busy={!idle}
                    />
                  ) : (
                    <p className={turn.error ? "ask-text ask-text--error" : "ask-text"}>
                      {turn.text}
                    </p>
                  )}
                  {turn.result && (
                    <button
                      type="button"
                      className="link-btn ask-copy"
                      onClick={() => void copy(turn)}
                    >
                      {copied === turn.id ? "已复制" : "复制回答"}
                    </button>
                  )}
                </div>
              </div>
            ),
          )}

          {busy && (
            <div className="ask-row" aria-live="polite">
              <div className="ask-bubble ask-bubble--bot ask-bubble--busy">
                <span className="ask-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                <span>{busy}</span>
              </div>
            </div>
          )}
          <div ref={endRef} />
        </div>
      </div>

      <div className="ask-composer">
        <div className="ask-composer__inner">
          {showFeatures ? (
            <div className="ask-chips" role="group" aria-label="可以算这些">
              {FEATURES.map((item) => (
                <button
                  key={item.intent}
                  type="button"
                  className="ask-chip"
                  data-tip={item.hint}
                  title={item.hint}
                  onClick={() => startFeature(item)}
                >
                  {item.label}
                </button>
              ))}
              <span className="ask-chips__div" aria-hidden="true" />
              {SYSTEM_CHOICES.map((item) => (
                <button
                  key={item.value}
                  type="button"
                  className={
                    control.system === item.value
                      ? "ask-chip ask-chip--on"
                      : "ask-chip"
                  }
                  data-tip={item.hint}
                  title={item.hint}
                  onClick={() => startSystem(item.value)}
                >
                  {item.label}
                </button>
              ))}
            </div>
          ) : (
            choices.length > 0 && (
              <div className="ask-chips" role="group" aria-label="可选回复">
                {choices.map((choice) =>
                  choice.kind === "upload" ? (
                    <button
                      key={choice.key}
                      type="button"
                      className="ask-chip ask-chip--camera"
                      onClick={() => choose(choice)}
                      disabled={!idle}
                    >
                      <CameraIcon />
                      {choice.label}
                    </button>
                  ) : choice.desc ? (
                    <button
                      key={choice.key}
                      type="button"
                      className="ask-chip"
                      data-tip={choice.desc}
                      title={choice.desc}
                      onClick={() => choose(choice)}
                      disabled={!idle}
                    >
                      {choice.label}
                    </button>
                  ) : (
                    <button
                      key={choice.key}
                      type="button"
                      className="ask-chip"
                      onClick={() => choose(choice)}
                      disabled={!idle}
                    >
                      {choice.label}
                    </button>
                  ),
                )}
                <button
                  type="button"
                  className="ask-chip ask-chip--plain"
                  onClick={() => setChoices([])}
                  disabled={!idle}
                  title="收起这些选项，换一种问法"
                >
                  换种问法
                </button>
              </div>
            )
          )}

          <div className="ask-box">
            <textarea
              ref={textRef}
              value={draft}
              rows={1}
              placeholder={
                control.system === "name"
                  ? "直接写名字，比如李明"
                  : control.intent === "relation"
                    ? "说一句就行，比如我们合不合"
                    : "说一句想算的，比如今天运势"
              }
              onChange={(event) => {
                setDraft(event.target.value);
                autogrow();
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  sendText(draft);
                }
              }}
              aria-label="输入想算的事"
            />
            <button
              type="button"
              className="ask-send"
              onClick={() => sendText(draft)}
              disabled={!idle || !draft.trim()}
            >
              发送
              <span aria-hidden="true">↑</span>
            </button>
          </div>
          <p className="ask-foot">
            照片只在本次识别中使用，不保存、不上传第三方 · 结果仅供传统文化研究与娱乐参考
          </p>
        </div>
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        className="ask-file"
        onChange={onFile}
        tabIndex={-1}
        aria-hidden="true"
      />
    </div>
  );
}

function ResultCard({
  result,
  vision,
  chunks,
  focus,
  onFocus,
  onSwitch,
  busy,
}: {
  result: Ready;
  vision?: VisionEcho;
  chunks: Record<number, Chunk>;
  focus: { chunkId: number; nonce: number } | null;
  onFocus: (focus: { chunkId: number; nonce: number }) => void;
  onSwitch: (system: ReadingSystem) => void;
  busy: boolean;
}) {
  const ids = result.citations_chunk_ids ?? [];
  const labels = useMemo(() => {
    const map: Record<number, number> = {};
    const seen = new Set<number>();
    ids.forEach((id, index) => {
      if (seen.has(id)) return;
      seen.add(id);
      const ref = (result.citation_map ?? []).find(
        (item) => item.chunk_id === id && item.marker != null,
      );
      map[id] = ref?.marker ?? index + 1;
    });
    return map;
  }, [ids, result.citation_map]);

  const cite = (marker: number) => {
    const mapped = (result.citation_map ?? []).find((ref) => ref.marker === marker);
    const chunkId = mapped?.chunk_id ?? ids[marker - 1];
    if (chunkId != null) onFocus({ chunkId, nonce: Date.now() });
  };

  const others = (["bazi", "astro", "name"] as ReadingSystem[]).filter(
    (system) => system !== result.system,
  );

  return (
    <div className="ask-result">
      <div className="ask-result__meta">
        <span>{INTENT_LABEL[result.intent ?? ""] ?? "测算"}</span>
        {/* 相术盘的 kind 也是小写英文，别把它原样印出来；体系只印三种口径 */}
        {/* 摘要本身以「八字 · 四柱…」开头，再挂一个口径胶囊就重复了 */}
        {result.system && SYSTEM_LABEL[result.system] && !result.chart_digest && (
          <span>{SYSTEM_LABEL[result.system]}</span>
        )}
        {result.chart_digest && <span className="ask-result__digest">{result.chart_digest}</span>}
      </div>

      {vision && (
        <div className="ask-vision">
          <b>{vision.label}识别到</b>
          <dl>
            {Object.entries(vision.features).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {vision.privacy && <p>{vision.privacy}</p>}
        </div>
      )}

      {result.warnings && result.warnings.length > 0 && (
        <ul className="ask-warns">
          {result.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}

      <AnswerBody text={result.answer ?? ""} onCite={cite} chunkLabels={labels} />

      <Sources ids={ids} chunks={chunks} focus={focus} labels={labels} />

      {others.length > 0 && result.intent !== "face" && result.intent !== "palm" && (
        <div className="ask-switch">
          <span>换个口径再看：</span>
          {others.map((system) => (
            <button
              key={system}
              type="button"
              className="link-btn"
              onClick={() => onSwitch(system)}
              disabled={busy}
            >
              {SYSTEM_LABEL[system]}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function explainError(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error && err.message) return err.message;
  return "这次没接上，稍后再试一次。";
}

function visionError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 400) return err.message;
    return `识别服务暂时不可用：${err.message}`;
  }
  return "照片没能识别。换一张光线均匀、五官清楚的照片再试。";
}
