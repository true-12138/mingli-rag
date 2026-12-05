import { useCallback, useEffect, useState } from "react";

import { Sidebar, type View } from "./components/Sidebar";
import { AboutPage } from "./pages/AboutPage";
import { AskPage } from "./pages/AskPage";
import { ChartPage } from "./pages/ChartPage";
import { MaterialsPage } from "./pages/MaterialsPage";
import { MemoryPage } from "./pages/MemoryPage";
import { PhysiognomyPage } from "./pages/PhysiognomyPage";
import type { Mode } from "./api";
import { useChat } from "./useChat";

// 轻量 hash 路由：#/home、#/chart、#/physiognomy、#/memory、#/materials、#/about。
// 根地址落到首页；问答已并入术数页面；旧的 #/chat、#/fortune、#/astro 都落到排盘页
// （#/astro、#/name 由 ChartPage 自己认出来，直接打开对应页签），旧链接不作废。
function readView(): View {
  const hash = window.location.hash.replace(/^#\/?/, "");
  if (hash === "" || hash === "home") return "home";
  if (hash === "physiognomy") return "physiognomy";
  if (hash === "memory") return "memory";
  if (hash === "materials") return "materials";
  if (hash === "about") return "about";
  return "chart";
}

export default function App() {
  // useChat 放在 App：切页签时正在生成的回答不会丢，盘面也只挂一份
  const chat = useChat();
  // 默认用固定 RAG：实测 2.9–3.3s/题，查证后回答（agent）196.8s/题。
  // 公网工具态先保证「问一句等几秒」；需要多步查证时用户可手动切到「查证后回答」。
  const [mode, setMode] = useState<Mode>("rag");
  const [view, setView] = useState<View>(readView);
  const [drawer, setDrawer] = useState(false);
  // 对话页自己管会话：侧栏点「新对话」时加一，AskPage 清空并丢掉存档。
  const [askNonce, setAskNonce] = useState(0);

  useEffect(() => {
    const onHash = () => {
      setView(readView());
      setDrawer(false);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // 不挂盘面的页面才摘盘：八字的日主不能跟着进首页/记忆/资料提问。
  // 命盘和相术各自由自己的面板挂「当前可见的那一张」，切回来时从会话存档恢复。
  const clearChart = chat.clearChart;
  useEffect(() => {
    if (view === "home" || view === "memory" || view === "materials" || view === "about") {
      clearChart();
    }
  }, [view, clearChart]);

  const go = useCallback((next: View) => {
    window.location.hash = `/${next}`;
    setView(next);
    setDrawer(false);
  }, []);

  const openDrawer = () => setDrawer((open) => !open);

  return (
    <div className={`app${drawer ? " app--drawer" : ""}`}>
      <Sidebar
        conversations={chat.conversations}
        activeId={chat.activeId}
        loading={chat.loadingList}
        streaming={chat.streaming}
        view={view}
        onView={go}
        onSelect={(id) => {
          chat.select(id);
          setDrawer(false);
        }}
        onNew={() => {
          chat.startNew();
          if (view === "home") setAskNonce((nonce) => nonce + 1);
          setDrawer(false);
        }}
        onRemove={chat.remove}
      />

      <div className="scrim" onClick={() => setDrawer(false)} aria-hidden="true" />

      <main className="main">
        {view === "home" && (
          <AskPage onOpenDrawer={openDrawer} resetSignal={askNonce} />
        )}
        {view === "chart" && (
          <ChartPage
            chat={chat}
            mode={mode}
            onModeChange={setMode}
            onOpenDrawer={openDrawer}
          />
        )}
        {view === "physiognomy" && (
          <PhysiognomyPage
            chat={chat}
            mode={mode}
            onModeChange={setMode}
            onOpenDrawer={openDrawer}
          />
        )}
        {view === "memory" && (
          <MemoryPage
            onOpenDrawer={openDrawer}
            onOpenConversation={(id) => {
              chat.select(id);
              go("chart");
            }}
          />
        )}
        {view === "materials" && <MaterialsPage onOpenDrawer={openDrawer} />}
        {view === "about" && <AboutPage onOpenDrawer={openDrawer} />}
      </main>
    </div>
  );
}
