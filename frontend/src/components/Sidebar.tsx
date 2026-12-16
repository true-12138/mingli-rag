// 左侧：牌记 + 语言切换 + 新建 + 会话列表 + 点数卡片。删除要点两下，避免误触。
import { useEffect, useRef, useState } from "react";

import type { Conversation, PointPackage, PointsInfo } from "../api";
import { formatWhen } from "../format";
import { useI18n, type MessageKey } from "../i18n";
import { AdBanner } from "./AdBanner";

export type View =
  | "home"
  | "chart"
  | "physiognomy"
  | "memory"
  | "materials"
  | "about";

interface Props {
  conversations: Conversation[];
  activeId: string | null;
  loading: boolean;
  streaming: boolean;
  view: View;
  onView: (view: View) => void;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRemove: (id: string) => void;
  points: PointsInfo | null;
  pointsLoading: boolean;
  pointsClaiming: boolean;
  pointsPurchasing: string | null;
  pointsError: string | null;
  onClaimAd: () => void;
  onPurchase: (packageId: string) => void;
}

// 问答不再是单独板块：术数页面右侧都常驻对话栏，
// 侧栏的会话列表因此一直显示，切页签也能接着上一轮问。
// 星盘并进命盘页当页签，侧栏不再单列。
const NAV: { key: View; label: MessageKey }[] = [
  { key: "home", label: "nav.home" },
  { key: "chart", label: "nav.chart" },
  { key: "physiognomy", label: "nav.physiognomy" },
  { key: "memory", label: "nav.memory" },
  { key: "materials", label: "nav.materials" },
  { key: "about", label: "nav.about" },
];

function formatPrice(pkg: PointPackage): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: pkg.currency.toUpperCase(),
    }).format(pkg.amount_cents / 100);
  } catch {
    return `${(pkg.amount_cents / 100).toFixed(2)} ${pkg.currency.toUpperCase()}`;
  }
}

export function Sidebar({
  conversations,
  activeId,
  loading,
  streaming,
  view,
  onView,
  onSelect,
  onNew,
  onRemove,
  points,
  pointsLoading,
  pointsClaiming,
  pointsPurchasing,
  pointsError,
  onClaimAd,
  onPurchase,
}: Props) {
  const { t, toggleLang } = useI18n();
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [buyOpen, setBuyOpen] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current != null) window.clearTimeout(timer.current);
    },
    [],
  );

  const remove = (id: string) => {
    if (confirmId !== id) {
      setConfirmId(id);
      if (timer.current != null) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setConfirmId(null), 2600);
      return;
    }
    setConfirmId(null);
    onRemove(id);
  };

  const purchaseProvider = points?.purchase_provider ?? "none";
  const packages = points?.packages ?? [];
  const canBuy = purchaseProvider !== "none" && packages.length > 0;

  return (
    <aside className="sidebar">
      <div className="brand">
        <span className="brand__name">{t("brand.name")}</span>
        <span className="brand__tools">
          {points?.enabled && (
            <span
              className={`brand__points${
                points.balance < points.cost_per_turn ? " brand__points--low" : ""
              }`}
              title={t("brand.pointsTitle", { n: points.cost_per_turn })}
            >
              {t("brand.points", { n: points.balance })}
            </span>
          )}
          <button
            type="button"
            className="brand__lang"
            onClick={toggleLang}
            aria-label={t("brand.switchLangAria")}
            title={t("brand.switchLangAria")}
          >
            {t("brand.switchLang")}
          </button>
        </span>
      </div>

      <nav className="nav" aria-label={t("nav.aria")}>
        {NAV.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`nav__item${view === item.key ? " nav__item--on" : ""}`}
            onClick={() => onView(item.key)}
            aria-current={view === item.key ? "page" : undefined}
          >
            {t(item.label)}
          </button>
        ))}
      </nav>

      <button type="button" className="new-btn" onClick={onNew} disabled={streaming}>
        <span aria-hidden="true">＋</span> {t("side.new")}
      </button>

      <div className="conv-list" role="list">
        {loading && conversations.length === 0 && (
          <p className="conv-list__tip">{t("side.loading")}</p>
        )}
        {!loading && conversations.length === 0 && (
          <p className="conv-list__tip">{t("side.empty")}</p>
        )}
        {conversations.map((conv) => {
          const active = conv.id === activeId;
          const confirming = confirmId === conv.id;
          return (
            <div
              key={conv.id}
              role="listitem"
              className={`conv${active ? " conv--on" : ""}`}
            >
              <button type="button" className="conv__main" onClick={() => onSelect(conv.id)}>
                <span className="conv__title">{conv.title || t("side.untitled")}</span>
                <span className="conv__meta">
                  {formatWhen(conv.updated_at)} · {t("side.count", { n: conv.message_count })}
                </span>
              </button>
              <button
                type="button"
                className={`conv__del${confirming ? " conv__del--armed" : ""}`}
                onClick={(event) => {
                  event.stopPropagation();
                  remove(conv.id);
                }}
                aria-label={confirming ? t("side.deleteConfirmAria") : t("side.deleteAria")}
                title={confirming ? t("side.deleteConfirmTitle") : t("side.deleteTitle")}
              >
                {confirming ? t("side.deleteConfirm") : "×"}
              </button>
            </div>
          );
        })}
      </div>

      {points?.enabled && (
        <div className="sidebar__foot">
          {canBuy && (
            <div className="points-buy">
              <button
                type="button"
                className="points-buy__toggle"
                onClick={() => setBuyOpen((open) => !open)}
                aria-expanded={buyOpen}
              >
                {t("points.buy")}
                <span aria-hidden="true">{buyOpen ? "▾" : "▸"}</span>
              </button>
              {buyOpen && (
                <div className="points-buy__panel" role="group" aria-label={t("points.buyTitle")}>
                  {packages.map((pkg) => (
                    <button
                      key={pkg.id}
                      type="button"
                      className="points-buy__pack"
                      onClick={() => onPurchase(pkg.id)}
                      disabled={pointsPurchasing !== null}
                    >
                      <span className="points-buy__pts">
                        {t("points.balance", { n: pkg.points })}
                      </span>
                      <span className="points-buy__price">
                        {pointsPurchasing === pkg.id
                          ? t("points.buying")
                          : purchaseProvider === "mock"
                            ? `${t("points.payMock")} · ${formatPrice(pkg)}`
                            : formatPrice(pkg)}
                      </span>
                    </button>
                  ))}
                  <p className="points-buy__note">
                    {purchaseProvider === "mock"
                      ? t("points.stripeMockNote")
                      : t("points.stripeNote")}
                  </p>
                </div>
              )}
            </div>
          )}

          <section
            className="points-card"
            aria-label={t("points.aria")}
            aria-busy={pointsLoading || undefined}
          >
            <div className="points-card__head">
              <span className="points-card__label">{t("points.label")}</span>
              <span className="points-card__balance">
                {t("points.balance", { n: points.balance })}
              </span>
            </div>
            <p className="points-card__rule">
              {t("points.rule", {
                cost: points.cost_per_turn,
                bonus: points.signup_bonus,
              })}
            </p>

            {points.ad_mock_enabled ? (
              <>
                <button
                  type="button"
                  className="points-card__earn"
                  onClick={onClaimAd}
                  disabled={pointsClaiming || points.ad_remaining_today <= 0}
                >
                  {pointsClaiming
                    ? t("points.claiming")
                    : points.ad_remaining_today <= 0
                      ? t("points.adExhausted")
                      : t("points.mockAd", { n: points.ad_reward })}
                </button>
                <p className="points-card__note">{t("points.mockAdNote")}</p>
              </>
            ) : points.ad_pangle_configured ? (
              <>
                <button type="button" className="points-card__earn" disabled>
                  {t("points.pangleBlocked")}
                </button>
                <p className="points-card__note">{t("points.pangleNote")}</p>
              </>
            ) : (
              <>
                <button type="button" className="points-card__earn" disabled>
                  {t("points.adNone")}
                </button>
                <p className="points-card__note">{t("points.adNoneNote")}</p>
              </>
            )}

            {points.ad_provider !== "none" && (
              <p className="points-card__quota">
                {t("points.adQuota", {
                  today: points.ad_today,
                  limit: points.ad_daily_limit,
                })}
              </p>
            )}
            {points.purchase_provider === "none" && points.packages?.length ? (
              <p className="points-card__note">{t("points.payUnavailableNote")}</p>
            ) : null}
            {pointsError && <p className="points-card__error">{pointsError}</p>}
          </section>

          {points.adsense_client_id && points.adsense_slot_id && (
            <AdBanner
              clientId={points.adsense_client_id}
              slotId={points.adsense_slot_id}
            />
          )}
        </div>
      )}
    </aside>
  );
}
