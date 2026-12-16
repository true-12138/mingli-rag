// Google AdSense 展示广告位。只有服务端同时配了合法的发布商 ID 和广告位 ID 才渲染；
// 未配置、未过审或用户网络访问不到 Google 时都不占位，也不报错。
import { useEffect, useRef } from "react";

import { useI18n } from "../i18n";

declare global {
  interface Window {
    adsbygoogle?: unknown[];
  }
}

const CLIENT_RE = /^ca-pub-\d{10,20}$/;
const SLOT_RE = /^\d{6,20}$/;

interface Props {
  clientId: string;
  slotId: string;
}

export function AdBanner({ clientId, slotId }: Props) {
  const { t } = useI18n();
  const pushed = useRef(false);
  const valid = CLIENT_RE.test(clientId) && SLOT_RE.test(slotId);

  useEffect(() => {
    if (!valid) return;
    let script = document.querySelector<HTMLScriptElement>("script[data-mingli-adsense]");
    if (!script) {
      script = document.createElement("script");
      script.async = true;
      script.crossOrigin = "anonymous";
      script.dataset.mingliAdsense = "1";
      script.src = `https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=${encodeURIComponent(clientId)}`;
      document.head.appendChild(script);
    }
    if (pushed.current) return;
    pushed.current = true;
    try {
      (window.adsbygoogle = window.adsbygoogle || []).push({});
    } catch {
      pushed.current = false;
    }
  }, [valid, clientId]);

  if (!valid) return null;

  return (
    <div className="ad-slot" aria-label={t("ads.label")}>
      <span className="ad-slot__label">{t("ads.label")}</span>
      <ins
        className="adsbygoogle"
        style={{ display: "block" }}
        data-ad-client={clientId}
        data-ad-slot={slotId}
        data-ad-format="auto"
        data-full-width-responsive="true"
      />
    </div>
  );
}
