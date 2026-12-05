// 首页：一句话说清产品是什么，主路径只有一条——开始排盘。
// 宽屏按网页排版：左栏叙事与入口，右栏给示例盘面、语料量和最近对话；
// 窄屏收成单列，导航交给顶部「问古 + ☰」。
import type { Conversation } from "../api";
import { formatWhen } from "../format";

interface Props {
  onStart: () => void;
  onName: () => void;
  onDaily: () => void;
  conversations: Conversation[];
  onSelectConversation: (id: string) => void;
}

function todayLabel() {
  const now = new Date();
  const week = ["日", "一", "二", "三", "四", "五", "六"][now.getDay()];
  return `${now.getFullYear()} 年 ${now.getMonth() + 1} 月 ${now.getDate()} 日 · 星期${week}`;
}

// 真实接口跑出来的一盘，只当示例摆着，不当任何人的盘。
const SAMPLE = {
  head: ["年", "月", "日", "时"],
  stem: ["庚", "辛", "庚", "壬"],
  branch: ["午", "巳", "辰", "午"],
};

export function HomePage({
  onStart,
  onName,
  onDaily,
  conversations,
  onSelectConversation,
}: Props) {
  return (
    <div className="home">
      <div className="home__inner">
        <div className="home__top">
          <span className="home__date">{todayLabel()}</span>
        </div>

        <div className="home__grid">
          <div className="home__col">
            <section className="home__hero">
              <p className="home__eyebrow">八字排盘 · 古籍问答</p>
              <h1 className="home__title">
                排盘有据，
                <br />
                言必有出。
              </h1>
              <p className="home__lede">
                把每一个判断，挂回一句原文。你可以点开核对，也可以继续追问。
              </p>

              <div className="home__actions">
                <button type="button" className="home__cta" onClick={onStart}>
                  开始排盘
                  <svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true">
                    <path
                      d="M2.5 8h10M8.5 4l4 4-4 4"
                      stroke="currentColor"
                      strokeWidth="1.4"
                      fill="none"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
                <button type="button" className="home__alt" onClick={onDaily}>
                  今日运势
                  <span>今天的干支 · 宜忌 · 冲煞</span>
                </button>
                <button type="button" className="home__alt" onClick={onName}>
                  姓名测算
                  <span>康熙笔画 · 五格三才</span>
                </button>
              </div>
            </section>

            <div className="home__rows">
              <div className="home__row">
                <b>排盘口径可见</b>
                <span>四柱、藏干、十神、大运逐项列出；公历与农历同时给出，天干地支分开看。</span>
              </div>
              <div className="home__row">
                <b>解读标注出处</b>
                <span>正文里的 [n] 对应检索到的古籍原文，点开可见书名、篇目与原文。</span>
              </div>
              <div className="home__row">
                <b>追问有记忆</b>
                <span>围绕这一盘继续问，不必重复背景；记忆可随时在「记忆」里清空。</span>
              </div>
            </div>
          </div>

          <aside className="home__rail" aria-label="概况">
            <section className="rail">
              <h2 className="rail__title">示例盘面</h2>
              <div
                className="rail-chart"
                role="img"
                aria-label="示例四柱：庚午 辛巳 庚辰 壬午"
              >
                <div className="rail-chart__row rail-chart__row--head">
                  {SAMPLE.head.map((label) => (
                    <span key={label}>{label}</span>
                  ))}
                </div>
                <div className="rail-chart__row rail-chart__row--gz">
                  {SAMPLE.stem.map((char, index) => (
                    <span key={`stem-${index}`} className={index === 2 ? "rail-chart__day" : undefined}>
                      {char}
                    </span>
                  ))}
                </div>
                <div className="rail-chart__row rail-chart__row--gz">
                  {SAMPLE.branch.map((char, index) => (
                    <span key={`branch-${index}`} className={index === 2 ? "rail-chart__day" : undefined}>
                      {char}
                    </span>
                  ))}
                </div>
              </div>
              <p className="rail__cap">示例 · 公历 1990-05-15 午时 · 乾造 · 日主庚金</p>
            </section>

            <section className="rail">
              <h2 className="rail__title">语料</h2>
              <dl className="rail-stats">
                <div>
                  <dt>古籍</dt>
                  <dd>
                    55<i>部</i>
                  </dd>
                </div>
                <div>
                  <dt>切分</dt>
                  <dd>
                    9,638<i>节</i>
                  </dd>
                </div>
                <div>
                  <dt>规模</dt>
                  <dd>
                    375<i>万字</i>
                  </dd>
                </div>
              </dl>
              <p className="rail__cap">每条解读都带书名 / 卷 / 章 / 行号，可点开核对原文。</p>
            </section>

            <section className="rail">
              <h2 className="rail__title">最近对话</h2>
              {conversations.length > 0 ? (
                <ul className="rail-convs">
                  {conversations.slice(0, 3).map((conv) => (
                    <li key={conv.id}>
                      <button
                        type="button"
                        onClick={() => onSelectConversation(conv.id)}
                      >
                        <span className="rail-convs__title">
                          {conv.title || "未命名"}
                        </span>
                        <span className="rail-convs__meta">
                          {formatWhen(conv.updated_at)} · {conv.message_count} 则
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="rail__cap">还没有对话。排完盘问一句，这里会留下最近的题目。</p>
              )}
            </section>
          </aside>
        </div>

        <p className="home__note">
          内容为传统文化研究与娱乐参考，不构成医疗、法律或投资建议。
        </p>
      </div>
    </div>
  );
}
