// 解读入口：整体解读和具体问题，统一进右侧对话。
//
// 以前这里自己打 /v1/fortune/read 并在本页渲染结果。那条链路没有用户身份：
// 读不到长期记忆、回答不落库、翻过去就没了，也不带历史和引用展开。
// 现在只留一个入口，两种走法：
//   - 不填问题 → 「整体解读」，以 task=read 走会话（盘面是主证据，引用可选）；
//   - 填了问题 → 普通问答走会话（检索 + 原文引用 + 多轮 + 记忆）。
// 结果统一由右侧的 TurnView 渲染，这里不再产出第二套解读界面。
import { useEffect, useState } from "react";

import type { FortuneKind } from "../../api";

interface Props {
  kind: FortuneKind;
  /** 换了盘就清掉上次没发出去的问题，避免解读和盘面对不上。 */
  resetKey: string;
  /** 交给右侧对话发送；第二个参数 read 表示整盘解读。 */
  onAsk?: (question: string, task?: "ask" | "read") => void;
}

export function ReadingBox({ kind, resetKey, onAsk }: Props) {
  const [question, setQuestion] = useState("");

  useEffect(() => {
    setQuestion("");
  }, [resetKey]);

  const typed = question.trim();

  const run = () => {
    if (!onAsk) return;
    if (typed) {
      onAsk(typed);
      setQuestion("");
      return;
    }
    onAsk("整体解读", "read");
  };

  return (
    <section className="reading">
      <div className="reading__bar">
        <input
          className="reading__q"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="想问什么？留空就是整体解读"
          maxLength={500}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing) run();
          }}
        />
        <button type="button" className="btn btn--solid" onClick={run} disabled={!onAsk}>
          {typed ? "去右侧提问" : "整体解读"}
        </button>
      </div>
      <p className="reading__hint">
        {typed
          ? "具体问题在右侧对话里回答：带上这张盘检索古籍原文，可多轮追问，也会记住你的偏好。"
          : kind === "name"
            ? "姓名解读按康熙笔画与五格剖象表解释；这套体系来自 1928 年，仅供文化参考，不涉及改名与命运断言。"
            : "整体解读在右侧对话里生成；[n] 可点开核对原文；仅供文化研究与娱乐参考。"}
      </p>
    </section>
  );
}
