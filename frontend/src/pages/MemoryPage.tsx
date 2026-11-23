// 记忆页：跨会话的偏好与事实，以及看过的盘。两类都可以逐条删除。
// 记忆是模型按「用户明确说过」抽出来的内容；测算记录只存认盘摘要，
// 页面上不回头陈列出生信息——要重看某张盘，回到那张盘的对话即可。
import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  confirmMemory,
  deleteChartRecord,
  deleteMemory,
  listChartRecords,
  listMemories,
  rejectMemory,
  type ChartRecord,
  type Memory,
} from "../api";
import { MenuIcon } from "../components/icons";
import { formatWhen } from "../format";

const KIND_NAME: Record<ChartRecord["kind"], string> = {
  bazi: "命盘",
  astro: "星盘",
  tarot: "塔罗",
  name: "姓名",
  physiognomy: "相术",
};

export function MemoryPage({
  onOpenDrawer,
  onOpenConversation,
}: {
  onOpenDrawer: () => void;
  onOpenConversation: (id: string) => void;
}) {
  const [memories, setMemories] = useState<Memory[]>([]);
  const [records, setRecords] = useState<ChartRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // 只有一条删除需要二次确认，用 "m3" / "c5" 区分记忆与测算记录
  const [armed, setArmed] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [mem, rec] = await Promise.all([listMemories(), listChartRecords()]);
      setMemories(mem);
      setRecords(rec);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "记忆加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    return () => {
      if (timer.current != null) window.clearTimeout(timer.current);
    };
  }, [load]);

  // 第一次点只上膛，2.6 秒内再点才真删。
  const remove = (key: string, action: () => Promise<void>) => {
    if (armed !== key) {
      setArmed(key);
      if (timer.current != null) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setArmed(null), 2600);
      return;
    }
    setArmed(null);
    void (async () => {
      try {
        await action();
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "删除失败，请再试一次");
      }
    })();
  };

  const removeMemory = (id: number) =>
    remove(`m${id}`, async () => {
      await deleteMemory(id);
      setMemories((prev) => prev.filter((item) => item.id !== id));
    });

  const removeRecord = (id: number) =>
    remove(`c${id}`, async () => {
      await deleteChartRecord(id);
      setRecords((prev) => prev.filter((item) => item.id !== id));
    });

  const resolvePending = async (memory: Memory, accept: boolean) => {
    try {
      const next = accept
        ? await confirmMemory(memory.id, memory.version)
        : await rejectMemory(memory.id, memory.version);
      setMemories((prev) => prev.map((item) => (item.id === next.id ? next : item)));
      setError(null);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "操作失败，请再试一次",
      );
      // 409：这条记忆已经在别的标签页变过了，重新读一次让用户看到最新状态
      if (err instanceof ApiError && err.status === 409) void load();
    }
  };

  const pendingCount = memories.filter((item) => item.status === "pending").length;
  const busy = loading && memories.length === 0 && records.length === 0;

  return (
    <div className="page">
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
            <h1 className="page__title">记忆</h1>
          </div>
          {(memories.length > 0 || records.length > 0) && (
            <div className="page__aside">
              <span className="page__count">{memories.length}</span>
              <span className="page__count-label">
                条记忆
                {pendingCount > 0 ? ` · ${pendingCount} 条待确认` : ""}
                {records.length > 0 ? ` · ${records.length} 张盘` : ""}
              </span>
            </div>
          )}
        </div>
      </header>

      <div className="page__scroll">
        <div className="page__inner">
          {error && (
            <p className="note note--error" role="alert">
              {error}
            </p>
          )}

          {busy && <p className="mem-tip">正在读取…</p>}

          <section aria-labelledby="mem-title">
            <div className="mem-section">
              <h2 className="mem-section__title" id="mem-title">
                长期记忆
              </h2>
              <span className="mem-section__count">{memories.length}</span>
            </div>

            {!loading && memories.length === 0 && (
              <p className="page-empty">
                还没有记忆。在对话里明确说一句偏好，下一轮起就会记下来。
              </p>
            )}

            {memories.length > 0 && (
              <ul className="mem-list">
                {memories.map((memory) => {
                  const confirming = armed === `m${memory.id}`;
                  return (
                    <li className="mem" key={memory.id}>
                      <div className="mem__head">
                        <span className={`mem__kind mem__kind--${memory.kind}`}>
                          {memory.kind === "preference" ? "偏好" : "事实"}
                        </span>
                        <code className="mem__key">{memory.key}</code>
                        <span className="mem__when">
                          {formatWhen(memory.updated_at)}
                        </span>
                      </div>
                      <p className="mem__value">{memory.value}</p>
                      {memory.status === "pending" && memory.pending_value && (
                        <div className="mem__pending">
                          <p className="mem__pending-label">待确认改为：</p>
                          <p className="mem__pending-value">{memory.pending_value}</p>
                          <div className="mem__pending-actions">
                            <button
                              type="button"
                              className="mem__btn mem__btn--accept"
                              onClick={() => void resolvePending(memory, true)}
                            >
                              确认改
                            </button>
                            <button
                              type="button"
                              className="mem__btn"
                              onClick={() => void resolvePending(memory, false)}
                            >
                              保持原样
                            </button>
                          </div>
                        </div>
                      )}
                      <button
                        type="button"
                        className={`mem__del${confirming ? " mem__del--armed" : ""}`}
                        onClick={() => void removeMemory(memory.id)}
                      >
                        {confirming ? "确认删除" : "删除"}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section aria-labelledby="rec-title">
            <div className="mem-section">
              <h2 className="mem-section__title" id="rec-title">
                测算记录
              </h2>
              <span className="mem-section__count">{records.length}</span>
              <span className="mem-section__note">只留认盘摘要</span>
            </div>

            {!loading && records.length === 0 && (
              <p className="page-empty">
                还没有看过盘。排好一张盘后，这里会留下一行摘要，
                下次对话我就认得出你在说哪张。
              </p>
            )}

            {records.length > 0 && (
              <ul className="mem-list">
                {records.map((record) => {
                  const confirming = armed === `c${record.id}`;
                  return (
                    <li className="mem" key={record.id}>
                      <div className="mem__head">
                        <span className="mem__kind">{KIND_NAME[record.kind]}</span>
                        <span className="mem__when">
                          {formatWhen(record.created_at)}
                        </span>
                      </div>
                      <p className="mem__value">{record.chart_digest}</p>
                      {record.conversation_id && (
                        <div className="mem__links">
                          <button
                            type="button"
                            className="mem__btn"
                            onClick={() => onOpenConversation(record.conversation_id!)}
                          >
                            回到这张盘的对话
                          </button>
                        </div>
                      )}
                      <button
                        type="button"
                        className={`mem__del${confirming ? " mem__del--armed" : ""}`}
                        onClick={() => void removeRecord(record.id)}
                      >
                        {confirming ? "确认删除" : "删除"}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}

            {records.length > 0 && (
              <p className="mem-foot">
                测算记录只存重算参数与摘要，不存整张盘；删除对话会一并删除。
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
