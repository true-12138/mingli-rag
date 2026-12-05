// 相术页：面相和手相共用一页，同一套「传照片自动识别特征 → 追问」流程。
import { useEffect, useState } from "react";

import { ChatColumn } from "../components/ChatColumn";
import { SUGGESTIONS } from "../components/EmptyState";
import { PhysiognomyPanel } from "../components/fortune/PhysiognomyPanel";
import { readStoredTab, saveStoredTab } from "../components/fortune/session";
import { MenuIcon } from "../components/icons";
import type { Mode } from "../api";
import type { useChat } from "../useChat";

const TABS = [
  { key: "face", label: "面相" },
  { key: "palm", label: "手相" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

interface Props {
  chat: ReturnType<typeof useChat>;
  mode: Mode;
  onModeChange: (mode: Mode) => void;
  onOpenDrawer: () => void;
}

export function PhysiognomyPage({ chat, mode, onModeChange, onOpenDrawer }: Props) {
  // 和命盘一样记住页签：从手相切走再回来，落在手相而不是跳回面相。
  const [tab, setTab] = useState<TabKey>(
    () => readStoredTab("physiognomy", TABS.map((item) => item.key)) ?? "face",
  );

  useEffect(() => {
    saveStoredTab("physiognomy", tab);
  }, [tab]);

  return (
    <div className="page page--split">
      <header className="page__head">
        <div className="page__head-inner">
          <div className="page__head-text">
            <button
              className="icon-btn page__drawer"
              onClick={onOpenDrawer}
              aria-label="导航"
            >
              <MenuIcon />
            </button>
            <h1 className="page__title">相术</h1>
          </div>
          <nav className="tabs" aria-label="相术类型">
            {TABS.map((item) => (
              <button
                key={item.key}
                type="button"
                className={`tabs__item${tab === item.key ? " tabs__item--on" : ""}`}
                onClick={() => setTab(item.key)}
                aria-current={tab === item.key ? "page" : undefined}
              >
                <span className="tabs__label">{item.label}</span>
              </button>
            ))}
          </nav>
        </div>
      </header>

      <div className="workspace">
        <div className="workspace__panel">
          <div className="page__inner">
            <section className="ph-intro" aria-label="这一页怎么用">
              <h2 className="ph-intro__title">
                {tab === "face" ? "脸型眉眼，从照片里读" : "掌形掌纹，从照片里读"}
              </h2>
              <p className="ph-intro__lede">
                {tab === "face"
                  ? "传一张正脸照，自动列出脸型、眉形、眼形、鼻形、口形；耳、发际、痣这些照片里看不准的，不硬猜，你在下面补一句。"
                  : "传一张手掌照，自动列出掌型、指形与掌纹走向；照片糊或角度偏的，会直接告诉你哪几项没读出来。"}
              </p>
              <ul className="ph-intro__steps">
                <li>上传照片，只在内存里识别</li>
                <li>核对自动列出的特征</li>
                <li>在问答栏追问，答案附古籍原文</li>
              </ul>
            </section>
            <PhysiognomyPanel
              // 按页签重建：面相/手相各自从自己的会话存档恢复特征，不互相串
              key={tab}
              subject={tab}
              onChart={chat.attachChart}
              onClear={chat.clearChart}
            />
          </div>
        </div>
        <ChatColumn
          chat={chat}
          mode={mode}
          onModeChange={onModeChange}
          onNew={chat.startNew}
          suggestions={tab === "face" ? SUGGESTIONS.face : SUGGESTIONS.palm}
        />
      </div>
    </div>
  );
}
