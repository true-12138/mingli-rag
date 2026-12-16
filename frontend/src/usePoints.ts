// 点数钱包状态：挂在 App 顶层，侧栏卡片和各页面共用。
// 余额以服务端为准；任何扣点/领奖动作后广播 POINTS_CHANGED_EVENT 触发刷新。
import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiError,
  claimAdReward,
  createCheckout,
  getPoints,
  POINTS_CHANGED_EVENT,
  type PointsInfo,
} from "./api";

export function usePoints() {
  const [info, setInfo] = useState<PointsInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [claiming, setClaiming] = useState(false);
  const [purchasing, setPurchasing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const busyRef = useRef(false);
  const purchaseRef = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const next = await getPoints();
      setInfo(next);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "点数余额没取到");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const onChange = () => {
      void refresh();
    };
    const onFocus = () => {
      void refresh();
    };
    window.addEventListener(POINTS_CHANGED_EVENT, onChange);
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener(POINTS_CHANGED_EVENT, onChange);
      window.removeEventListener("focus", onFocus);
    };
  }, [refresh]);

  const claim = useCallback(async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setClaiming(true);
    setError(null);
    try {
      const res = await claimAdReward();
      setInfo(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "领取失败，稍后再试");
      // 失败后（例如达到今日上限）以服务端状态为准再拉一次
      void refresh();
    } finally {
      busyRef.current = false;
      setClaiming(false);
    }
  }, [refresh]);

  // 购买点数套餐：mock 立即到账；真实 Stripe 跳转到 Checkout 页面。
  const purchase = useCallback(async (packageId: string) => {
    if (purchaseRef.current) return;
    purchaseRef.current = true;
    setPurchasing(packageId);
    setError(null);
    try {
      const res = await createCheckout(packageId);
      if (res.checkout_url) {
        window.location.assign(res.checkout_url);
        return;
      }
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "下单失败，稍后再试");
    } finally {
      purchaseRef.current = false;
      setPurchasing(null);
    }
  }, [refresh]);

  return { info, loading, claiming, purchasing, error, refresh, claim, purchase };
}
