// 星盘：出生信息 + 出生地 → 本命盘轮盘 → 可选解读。
// 地点只影响上升/天顶和宫位；行星的黄经由时刻决定。
import { useState } from "react";

import {
  ApiError,
  intakeFortune,
  type AskFn,
  type AstroChart,
  type AstroInput,
  type IntakeNeedInput,
} from "../../api";
import { AstroWheel } from "./AstroWheel";
import { ChartRadar } from "./ChartRadar";
import { Questionnaire } from "./Questionnaire";
import { ReadingBox } from "./ReadingBox";
import { CITIES } from "./cities";
import { joinDate, joinTime, splitDate, splitTime } from "./datetime";
import { readPanel, savePanel } from "./session";

const ELEMENTS = ["火", "土", "风", "水"];
const MODALITIES = ["基本", "固定", "变动"];

export function AstroPanel({ onChart, onAsk }: { onChart: (chart: AstroChart) => void; onAsk?: AskFn }) {
  // 会话存档：切回来时盘、出生信息和经纬度都按上次的来。
  // 星盘 chart.input 只有 solar 串，日期/钟点回填要用存档里的 params。
  const [saved] = useState(() => readPanel<AstroChart>("astro"));
  const savedInput = saved?.input as Partial<AstroInput> | undefined;
  const [date, setDate] = useState(() => {
    if (!savedInput || savedInput.year == null || savedInput.month == null || savedInput.day == null) {
      return "";
    }
    return joinDate(savedInput.year, savedInput.month, savedInput.day);
  });
  const [time, setTime] = useState(() => {
    if (!savedInput || savedInput.hour == null || savedInput.minute == null) return "12:00";
    return joinTime(savedInput.hour, savedInput.minute);
  });
  const [city, setCity] = useState(() => saved?.chart.input.city ?? CITIES[0].name);
  const [lat, setLat] = useState(() => String(saved?.chart.input.lat ?? CITIES[0].lat));
  const [lon, setLon] = useState(() => String(saved?.chart.input.lon ?? CITIES[0].lon));
  const [chart, setChart] = useState<AstroChart | null>(() => saved?.chart ?? null);
  const [lastInput, setLastInput] = useState<AstroInput | null>(() =>
    saved ? (saved.input as unknown as AstroInput) : null,
  );
  const [needInput, setNeedInput] = useState<IntakeNeedInput | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);

  const pickCity = (name: string) => {
    setCity(name);
    const found = CITIES.find((item) => item.name === name);
    if (found) {
      setLat(String(found.lat));
      setLon(String(found.lon));
    }
  };

  // 缺出生日期/钟点时由后端决定问什么；城市和经纬度可选，
  // 用默认值时会带回警告，不悄悄当成北京。
  const runIntake = async (params: Record<string, unknown>) => {
    setBusy(true);
    setError(null);
    setWarning(null);
    try {
      const result = await intakeFortune("astro", params);
      if (result.status === "need_input") {
        setNeedInput(result);
        setChart(null);
        return;
      }
      const next = result.chart as AstroChart;
      setChart(next);
      onChart(next);
      setLastInput(result.params as unknown as AstroInput);
      setNeedInput(null);
      const p = result.params as {
        year: number; month: number; day: number; hour: number; minute: number;
      };
      setDate(
        `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`,
      );
      setTime(`${String(p.hour).padStart(2, "0")}:${String(p.minute).padStart(2, "0")}`);
      setCity(next.input.city);
      setLat(String(next.input.lat));
      setLon(String(next.input.lon));
      if (result.warnings.length > 0) setWarning(result.warnings.join(" "));
      // 存进会话：页签/页面切回来这张盘还在，出生信息与经纬度一并回填。
      savePanel("astro", next, result.params);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "排盘失败了，请检查出生信息");
    } finally {
      setBusy(false);
    }
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (busy) return;
    const ymd = splitDate(date);
    const { hour, minute } = splitTime(time);
    const input: Record<string, unknown> = { hour, minute, tz: 8 };
    if (ymd) Object.assign(input, ymd);
    if (city.trim()) input.city = city.trim();
    if (lat.trim() && Number.isFinite(Number(lat))) input.lat = Number(lat);
    if (lon.trim() && Number.isFinite(Number(lon))) input.lon = Number(lon);
    void runIntake(input);
  };

  const params: Record<string, unknown> | null = lastInput
    ? { ...lastInput }
    : null;

  return (
    <>
      <form className="f-form" onSubmit={submit}>
        <label className="f-field">
          <span className="f-label">出生日期</span>
          <input
            className="f-input"
            type="date"
            value={date}
            min="1900-01-01"
            max="2100-12-31"
            onChange={(event) => setDate(event.target.value)}
          />
        </label>
        <label className="f-field f-field--time">
          <span className="f-label">出生时间</span>
          <input
            className="f-input"
            type="time"
            value={time}
            onChange={(event) => setTime(event.target.value)}
          />
        </label>
        <label className="f-field f-field--city">
          <span className="f-label">出生地</span>
          <select
            className="f-input"
            value={city}
            onChange={(event) => pickCity(event.target.value)}
          >
            {CITIES.map((item) => (
              <option key={item.name} value={item.name}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="f-field f-field--coord">
          <span className="f-label">纬度</span>
          <input
            className="f-input"
            type="number"
            step="0.01"
            value={lat}
            onChange={(event) => setLat(event.target.value)}
          />
        </label>
        <label className="f-field f-field--coord">
          <span className="f-label">经度</span>
          <input
            className="f-input"
            type="number"
            step="0.01"
            value={lon}
            onChange={(event) => setLon(event.target.value)}
          />
        </label>
        <button className="btn btn--solid f-submit" type="submit" disabled={busy}>
          {busy ? "排盘中…" : "排盘"}
        </button>
      </form>
      <p className="f-hint">东经、北纬为正，按东八区换算；地点和分钟会影响上升与宫位。</p>

      {error && (
        <p className="note note--error" role="alert">
          {error}
        </p>
      )}

      {warning && <p className="note note--warn">{warning}</p>}

      {needInput && (
        <Questionnaire
          message={needInput.message}
          fields={needInput.fields}
          busy={busy}
          onSubmit={(values) => void runIntake({ ...needInput.known, ...values })}
        />
      )}

      {chart && (
        <>
          <div className="chart-card chart-card--astro">
            <header className="chart-head">
              <span className="chart-kicker">西方本命盘 · {chart.house_system}</span>
              <p className="chart-head__line">
                {chart.input.solar}
                <span className="chart-head__dot">·</span>
                {chart.input.city}（{chart.input.lat.toFixed(2)}N, {chart.input.lon.toFixed(2)}E）
                <span className="chart-head__dot">·</span>
                UTC {chart.input.utc}
              </p>
            </header>

            <div className="astro-layout">
              <div className="astro-wheel">
                <AstroWheel chart={chart} />
              </div>

              <aside className="astro-side">
                <div className="astro-angles">
                  <div>
                    <span className="astro-angles__label">上升</span>
                    <strong>
                      {chart.asc.sign} {Math.floor(chart.asc.degree)}°
                    </strong>
                  </div>
                  <div>
                    <span className="astro-angles__label">天顶</span>
                    <strong>
                      {chart.mc.sign} {Math.floor(chart.mc.degree)}°
                    </strong>
                  </div>
                </div>

                <ol className="planet-list">
                  {chart.planets.map((planet) => (
                    <li key={planet.name}>
                      <span className="planet-list__name">{planet.name}</span>
                      <span className="planet-list__pos">
                        {planet.sign} {Math.floor(planet.degree)}°
                        {planet.retrograde && <em className="planet-list__rx">逆</em>}
                      </span>
                      <span className="planet-list__house">{planet.house} 宫</span>
                    </li>
                  ))}
                </ol>

                <div className="balance">
                  <div className="balance__row">
                    <span className="balance__label">三分类</span>
                    {MODALITIES.map((name) => (
                      <span className="balance__cell" key={name}>
                        <span className="balance__bar">
                          <span
                            className="balance__fill"
                            style={{
                              width: `${((chart.modalities[name] ?? 0) / chart.planets.length) * 100}%`,
                            }}
                          />
                        </span>
                        {name} {chart.modalities[name] ?? 0}
                      </span>
                    ))}
                  </div>
                </div>

                {chart.aspects.length > 0 && (
                  <details className="fine fine--inline">
                    <summary>主要相位（{chart.aspects.length}）</summary>
                    <ul className="aspect-list">
                      {chart.aspects.map((aspect, index) => (
                        <li key={`${aspect.a}-${aspect.b}-${index}`}>
                          {aspect.a}
                          <em>{aspect.aspect}</em>
                          {aspect.b}
                          <span>{aspect.orb.toFixed(1)}°</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </aside>
            </div>

            {/* 四元素只画一次雷达；上面的 .balance 只留三分类，避免同一组数看两遍。 */}
            <ChartRadar
              title="元素能量"
              max={chart.planets.length}
              points={ELEMENTS.map((name) => ({
                name,
                value: chart.elements[name] ?? 0,
              }))}
            />
          </div>

          {params && (
            <ReadingBox kind="astro" onAsk={onAsk} />
          )}
        </>
      )}
    </>
  );
}
