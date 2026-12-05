// 塔罗：选牌阵 → 生成牌面 → 可选解读。
// 服务端会返回具体 seed，解读时原样带回，保证「看到的牌」和「解读的牌」是同一组。
import { useState } from "react";

import { ApiError, drawTarot, type AskFn, type TarotChart, type TarotInput } from "../../api";
import { ReadingBox } from "./ReadingBox";
import { readPanel, savePanel } from "./session";

const SPREADS: { key: TarotInput["spread"]; label: string; count: number }[] = [
  { key: "single", label: "单张", count: 1 },
  { key: "three", label: "三张", count: 3 },
  { key: "cross", label: "五张", count: 5 },
];

function isSpread(value: unknown): value is TarotInput["spread"] {
  return value === "single" || value === "three" || value === "cross";
}

export function TarotPanel({ onChart, onAsk }: { onChart: (chart: TarotChart) => void; onAsk?: AskFn }) {
  // 会话存档：切走再回来，牌面和牌阵都还在（seed 也在 chart 里）。
  const [saved] = useState(() => readPanel<TarotChart>("tarot"));
  const savedInput = saved?.input;
  const savedSpread = savedInput && isSpread(savedInput.spread) ? savedInput.spread : "three";
  const [spread, setSpread] = useState<TarotInput["spread"]>(savedSpread);
  const [chart, setChart] = useState<TarotChart | null>(() => saved?.chart ?? null);
  const [lastInput, setLastInput] = useState<TarotInput | null>(() =>
    saved ? { spread: savedSpread } : null,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const draw = async (nextSpread: TarotInput["spread"] = spread) => {
    if (busy) return;
    const input: TarotInput = { spread: nextSpread };
    setBusy(true);
    setError(null);
    try {
      const next = await drawTarot(input);
      setChart(next);
      onChart(next);
      setLastInput(input);
      // 存进会话：切走再回来这张牌面还在，解读时 seed 也对得上。
      savePanel("tarot", next, { ...input });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "生成牌面失败了，请再试一次");
    } finally {
      setBusy(false);
    }
  };

  // 解读要带上服务端给的 seed：塔罗参数里 seed 不传就会重抽。
  const params: Record<string, unknown> | null =
    chart && lastInput ? { ...lastInput, seed: chart.seed } : null;

  return (
    <>
      <form
        className="f-form f-form--tarot"
        onSubmit={(event) => {
          event.preventDefault();
          void draw();
        }}
      >
        <div className="f-field f-field--seg">
          <span className="f-label">牌阵</span>
          <div className="seg" role="group" aria-label="牌阵">
            {SPREADS.map((item) => (
              <button
                key={item.key}
                type="button"
                className={`seg__item${spread === item.key ? " seg__item--on" : ""}`}
                onClick={() => setSpread(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
        <button className="btn btn--solid f-submit" type="submit" disabled={busy}>
          {busy ? "生成中…" : chart ? "重新生成牌面" : "生成牌面"}
        </button>
      </form>

      {error && (
        <p className="note note--error" role="alert">
          {error}
        </p>
      )}

      {chart && (
        <>
          <div className="chart-card chart-card--tarot">
            <header className="chart-head">
              <span className="chart-kicker">塔罗 · {chart.spread}</span>
              <p className="chart-head__line">
                共 {chart.cards.length} 张
                <span className="chart-head__dot">·</span>
                seed {chart.seed}
              </p>
            </header>

            <div className="tarot-cards">
              {chart.cards.map((card, index) => (
                <figure
                  className={`tarot-tile${
                    card.orientation === "逆位" ? " tarot-tile--reversed" : ""
                  }`}
                  key={`${card.card_id}-${index}`}
                >
                  <figcaption className="tarot-tile__pos">{card.position}</figcaption>
                  <div className="tarot-tile__face">
                    <span className="tarot-tile__num">{String(index + 1).padStart(2, "0")}</span>
                    <span className="tarot-tile__name">{card.name}</span>
                    <span className="tarot-tile__orient">{card.orientation}</span>
                  </div>
                  <p className="tarot-tile__meaning">{card.meaning}</p>
                  <span className="tarot-tile__arcana">{card.arcana}</span>
                </figure>
              ))}
            </div>
          </div>

          {params && (
            <ReadingBox kind="tarot" onAsk={onAsk} />
          )}
        </>
      )}
    </>
  );
}
