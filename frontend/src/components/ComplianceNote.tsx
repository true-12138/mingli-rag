// 全局合规提示：所有测算结果下方固定渲染一行浅灰小字。
// 文案与后端 src/compliance.py 的 DISCLAIMER 保持一致；两边都改才不算漂移。
export const COMPLIANCE_TEXT =
  "本测算结果基于古籍文化研究，仅供娱乐参考，请勿作为医疗、投资等专业决策依据。";

export function ComplianceNote() {
  return (
    <p className="compliance-note" role="note">
      {COMPLIANCE_TEXT}
    </p>
  );
}
