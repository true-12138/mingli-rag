// 八字：表单 → 四柱盘 → 可选的模型解读。
// 排盘本身不调模型，点「排盘」会立刻出结果；解读才需要等模型。
// 出盘后表单收起，盘面按「天干 / 地支 / 十神 / 藏干」逐行排，和原型一致。
import { useState } from "react";

import {
  ApiError,
  intakeFortune,
  type AskFn,
  type BaziChart,
  type IntakeNeedInput,
} from "../../api";
import { Questionnaire } from "./Questionnaire";
import { ChartRadar } from "./ChartRadar";
import { ReadingBox } from "./ReadingBox";
import { CITIES } from "./cities";
import { joinDate, joinTime, splitDate, splitTime } from "./datetime";
import { readPanel, savePanel } from "./session";

const PILLARS = ["年柱", "月柱", "日柱", "时柱"];
const WUXING = ["木", "火", "土", "金", "水"];

export function BaziPanel({ onChart, onAsk }: { onChart: (chart: BaziChart) => void; onAsk?: AskFn }) {
  // 进页面先看会话存档：切到别的页签/页面再回来，盘和填过的出生信息都还在；
  // 关掉浏览器标签页才清空。存档里的 input 是排盘时后端补全过的那一份。
  const [saved] = useState(() => readPanel<BaziChart>("bazi"));
  const savedInput = saved?.chart.input;
  const [date, setDate] = useState(() =>
    savedInput ? joinDate(savedInput.year, savedInput.month, savedInput.day) : "",
  );
  const [time, setTime] = useState(() =>
    savedInput ? joinTime(savedInput.hour, savedInput.minute) : "12:00",
  );
  // 默认不详：宁可按钟表时排并说明，也不把「不知道」悄悄当成北京去校正。
  const [city, setCity] = useState(() => savedInput?.city ?? "");
  const [gender, setGender] = useState<"male" | "female">(() => savedInput?.gender ?? "male");
  const [chart, setChart] = useState<BaziChart | null>(() => saved?.chart ?? null);
  const [needInput, setNeedInput] = useState<IntakeNeedInput | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 出盘后收起表单；点「改出生信息」再展开。盘还留在下面，改完直接换。
  const [editing, setEditing] = useState(() => !saved);

  // 把已知信息交给后端检查：齐了直接出盘，不齐就渲染它要补的字段。
  const runIntake = async (params: Record<string, unknown>) => {
    setBusy(true);
    setError(null);
    try {
      const result = await intakeFortune("bazi", params);
      if (result.status === "need_input") {
        setNeedInput(result);
        setChart(null);
        setEditing(true);
        return;
      }
      const next = result.chart as BaziChart;
      setChart(next);
      // 盘一出来就挂到右侧对话上：追问不必再点「继续问」
      onChart(next);
      setNeedInput(null);
      setEditing(false);
      // 补全的字段回填到表单，避免下面显示的信息和盘对不上
      const { year, month, day, hour, minute, gender: sex } = next.input;
      setDate(
        `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`,
      );
      setTime(`${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`);
      setGender(sex);
      setCity(next.input.city ?? "");
      // 存进会话：页签/页面切回来这张盘还在，输入也一并回填。
      savePanel("bazi", next, {
        year: next.input.year,
        month: next.input.month,
        day: next.input.day,
        hour: next.input.hour,
        minute: next.input.minute,
        gender: next.input.gender,
        city: next.input.city,
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "排盘失败了，请检查出生时间");
    } finally {
      setBusy(false);
    }
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (busy) return;
    const ymd = splitDate(date);
    const { hour, minute } = splitTime(time);
    const input: Record<string, unknown> = { hour, minute, gender };
    if (ymd) Object.assign(input, ymd);
    // 只传城市名：经度由前后端各自的同一张表查，表单里不让用户填坐标。
    if (city) input.city = city;
    void runIntake(input);
  };

  // 小屏上盘面和问答是上下两段：点底部的按钮把问答滚进来并聚焦输入框。
  const askThisChart = () => {
    document.querySelector(".chat-pane")?.scrollIntoView({ behavior: "smooth", block: "start" });
    window.setTimeout(() => {
      document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus();
    }, 320);
  };

  const params: Record<string, unknown> | null = chart
    ? {
        year: chart.input.year,
        month: chart.input.month,
        day: chart.input.day,
        hour: chart.input.hour,
        minute: chart.input.minute,
        gender: chart.input.gender,
        // 带上出生地，后续按同一组参数重排时盘面才和眼前这张一致。
        city: chart.input.city,
        lon: chart.input.lon,
        tz: chart.input.tz,
      }
    : null;

  return (
    <>
      {(!chart || editing) && (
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
                onChange={(event) => setCity(event.target.value)}
              >
                <option value="">不详</option>
                {CITIES.map((item) => (
                  <option key={item.name} value={item.name}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="f-field f-field--seg">
              <span className="f-label">性别</span>
              <div className="seg" role="group" aria-label="性别">
                {(["male", "female"] as const).map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={`seg__item${gender === value ? " seg__item--on" : ""}`}
                    onClick={() => setGender(value)}
                  >
                    {value === "male" ? "男" : "女"}
                  </button>
                ))}
              </div>
            </div>
            <button className="btn btn--solid f-submit" type="submit" disabled={busy}>
              {busy ? "排盘中…" : "排盘"}
            </button>
          </form>
          <p className="f-hint">
            公历，按出生地钟表时填；选了出生地会先换成真太阳时再定时辰。时辰不确定填 12:00。
          </p>
        </>
      )}

      {error && (
        <p className="note note--error" role="alert">
          {error}
        </p>
      )}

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
          <section className="pan" aria-label="八字盘面">
            <header className="pan-person">
              <div>
                <b>
                  {chart.input.gender === "male" ? "乾造" : "坤造"} · 属{chart.shengxiao}
                </b>
                <p>
                  公历 {chart.input.solar}
                  <span className="pan-person__dot">·</span>
                  {chart.input.lunar}
                </p>
                {chart.solar_time?.applied && (
                  <p className="pan-person__solar">
                    真太阳时 {chart.solar_time.true_solar?.slice(11)}（
                    {chart.solar_time.city ?? "出生地"} 东经{" "}
                    {chart.solar_time.lon?.toFixed(2)}°，合计{" "}
                    {chart.solar_time.offset_minutes >= 0 ? "+" : "−"}
                    {Math.abs(chart.solar_time.offset_minutes).toFixed(0)} 分）
                  </p>
                )}
              </div>
              <button type="button" className="pan-edit" onClick={() => setEditing(true)}>
                改出生信息
              </button>
            </header>

            <div className="pan-grid" role="table" aria-label="四柱排盘">
              <div className="pan-grid__lab" />
              {PILLARS.map((name) => (
                <div className="pan-grid__th" key={name}>
                  {name}
                </div>
              ))}

              <div className="pan-grid__lab">天干</div>
              {PILLARS.map((name) => (
                <div
                  className={`pan-grid__gz${name === "日柱" ? " pan-grid__gz--day" : ""}`}
                  key={`g-${name}`}
                >
                  {chart.sizhu[name]?.[0] ?? "—"}
                </div>
              ))}

              <div className="pan-grid__lab">地支</div>
              {PILLARS.map((name) => (
                <div
                  className={`pan-grid__gz${name === "日柱" ? " pan-grid__gz--day" : ""}`}
                  key={`z-${name}`}
                >
                  {chart.sizhu[name]?.[1] ?? "—"}
                </div>
              ))}

              <div className="pan-grid__lab">十神</div>
              {PILLARS.map((name) => (
                <div className="pan-grid__ss" key={`s-${name}`}>
                  {chart.shishen_gan[name] || (name === "日柱" ? "日主" : "—")}
                </div>
              ))}

              <div className="pan-grid__lab">藏干</div>
              {PILLARS.map((name) => (
                <div className="pan-grid__cg" key={`c-${name}`}>
                  {(chart.canggan[name] ?? []).join(" · ") || "—"}
                </div>
              ))}
            </div>

            {/* 五行只画一次雷达：右侧列表给出具体数字，不再另排一组柱子。 */}
            <ChartRadar
              title="五行能量"
              max={8}
              points={WUXING.map((name) => ({
                name,
                value: chart.wuxing[name] ?? 0,
              }))}
              note={
                chart.wuxing_missing.length > 0
                  ? `八个字里缺：${chart.wuxing_missing.join("、")}（只数天干地支，不数藏干）`
                  : "八个字五行俱全（只数天干地支，不数藏干）"
              }
            />

            <div className="dayun">
              <span className="dayun__label">
                大运
                <em>
                  起运 {chart.qiyun.years} 岁 {chart.qiyun.months} 个月，
                  {chart.qiyun.forward ? "顺排" : "逆排"}
                </em>
              </span>
              <div className="dayun__rail">
                {chart.dayun.map((item) => {
                  const current = chart.current_dayun?.start_year === item.start_year;
                  return (
                    <div className={`dayun__item${current ? " dayun__item--on" : ""}`} key={item.start_year}>
                      <span className="dayun__gz">{item.ganzhi}</span>
                      <span className="dayun__age">{item.start_age} 岁</span>
                    </div>
                  );
                })}
              </div>
            </div>

            <details className="fine">
              <summary>盘面细目</summary>
              <dl className="fine__list">
                <div>
                  <dt>日主</dt>
                  <dd>{chart.day_master}</dd>
                </div>
                <div>
                  <dt>空亡</dt>
                  <dd>
                    {PILLARS.map((name) => `${chart.xunkong[name]}（${name[0]}）`).join("　")}
                  </dd>
                </div>
                <div>
                  <dt>纳音</dt>
                  <dd>
                    {PILLARS.map((name) => `${name[0]} ${chart.nayin[name]}`).join("　")}
                  </dd>
                </div>
                <div>
                  <dt>地支十神</dt>
                  <dd>
                    {PILLARS.map(
                      (name) => `${name[0]} ${(chart.shishen_zhi[name] ?? []).join("、")}`,
                    ).join("　")}
                  </dd>
                </div>
                <div>
                  <dt>胎元 / 命宫 / 身宫</dt>
                  <dd>
                    {chart.taiyuan} / {chart.minggong} / {chart.shengong}
                  </dd>
                </div>
              </dl>
            </details>
          </section>

          <button type="button" className="pan-ask" onClick={askThisChart}>
            就这一盘提问
          </button>

          {params && <ReadingBox kind="bazi" onAsk={onAsk} />}
        </>
      )}
    </>
  );
}
