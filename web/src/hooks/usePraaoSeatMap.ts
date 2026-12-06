import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/api';
import type { SeatMapResponse, ShopInfo } from '@/types';

export function usePraaoSeatMap(
  activeShop: ShopInfo | null,
  selectedDate: string,
  person: number,
  preferredAccountId?: string
) {
  const [seatMap, setSeatMap] = useState<SeatMapResponse | null>(null);
  const [seatMapLoading, setSeatMapLoading] = useState(false);
  const [seatMapError, setSeatMapError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const lastDateKeyRef = useRef<string>('');

  const hasSession = Boolean(activeShop?.has_any_session || activeShop?.session.exists);

  const fetchSeatMap = useCallback(
    async (refresh = false) => {
      if (!activeShop?.has_seatmap || !selectedDate) return;
      if (!hasSession) {
        seqRef.current += 1;
        abortRef.current?.abort();
        setSeatMapLoading(false);
        setSeatMap(null);
        setSeatMapError('ยังไม่ได้ Login ร้าน PRAAO — กดปุ่ม Login LINE ที่แถบด้านซ้ายก่อน');
        return;
      }
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const seq = ++seqRef.current;

      setSeatMapLoading(true);
      setSeatMapError(null);
      try {
        const res = await api.getPraaoSeatMap(
          selectedDate,
          person,
          refresh,
          controller.signal,
          preferredAccountId
        );
        if (seq !== seqRef.current) return;
        setSeatMap(res);
      } catch (e) {
        if ((e as Error).name === 'AbortError' || controller.signal.aborted) return;
        if (seq !== seqRef.current) return;
        setSeatMapError((e as Error).message);
      } finally {
        if (seq === seqRef.current) {
          setSeatMapLoading(false);
        }
      }
    },
    [activeShop?.has_seatmap, hasSession, selectedDate, person, preferredAccountId]
  );

  useEffect(() => {
    if (!activeShop?.has_seatmap || !selectedDate) {
      seqRef.current += 1;
      abortRef.current?.abort();
      setSeatMapLoading(false);
      setSeatMap(null);
      setSeatMapError(null);
      lastDateKeyRef.current = '';
      return;
    }
    const dateKey = `${activeShop.slug}:${selectedDate}:${hasSession}:${preferredAccountId || ''}`;
    const isSameDateKey = lastDateKeyRef.current === dateKey;
    lastDateKeyRef.current = dateKey;

    if (!isSameDateKey) {
      fetchSeatMap(false);
      return;
    }
    const timer = window.setTimeout(() => {
      fetchSeatMap(false);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [activeShop?.slug, activeShop?.has_seatmap, hasSession, selectedDate, person, preferredAccountId, fetchSeatMap]);

  useEffect(() => {
    return () => {
      seqRef.current += 1;
      abortRef.current?.abort();
    };
  }, []);

  return { seatMap, seatMapLoading, seatMapError, fetchSeatMap };
}
