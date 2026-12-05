// 盘面下方只留一个「整体解读」按钮；具体问题统一在右侧问答栏里输入。
//
// 这里以前还有一个输入框，和右侧 Composer 功能完全重叠：两边都能发问、
// 都带同一张盘，用户得先判断「该在哪边打字」，而左边的输入发出去之后
// 结果又出现在右边，看起来像自己把自己绕了一圈。现在全页只保留一个
// 输入框（右侧问答栏），这里只留一键动作：不写问题，直接整盘解读。
import type { FortuneKind } from "../../api";
import { ComplianceNote } from "../ComplianceNote";

interface Props {
  kind: FortuneKind;
  /** 交给右侧对话发送；第二个参数 read 表示整盘解读。 */
  onAsk?: (question: string, task?: "ask" | "read") => void;
}

export function ReadingBox({ kind, onAsk }: Props) {
  const readChart = () => {
    if (!onAsk) return;
    onAsk("整体解读", "read");
  };

  return (
    <section className="reading">
      <div className="reading__bar">
        <button
          type="button"
          className="btn btn--solid"
          onClick={readChart}
          disabled={!onAsk}
          title="不看具体问题，直接解读这张盘"
        >
          整体解读
        </button>
      </div>
      <p className="reading__hint">
        {kind === "name"
          ? "姓名解读按康熙笔画与五格剖象表解释；这套体系来自 1928 年，仅供文化参考，不涉及改名与命运断言。具体问题在右侧问答栏里问。"
          : "具体问题在右侧问答栏里问：带上这张盘检索古籍原文，可多轮追问，也会记住你的偏好；[n] 可点开核对原文。"}
      </p>
      <ComplianceNote />
    </section>
  );
}
