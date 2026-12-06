import { useEffect, useRef, useState } from 'react';
import { playSuccessChime, sendDesktopNotification } from '@/lib/notify';
import type {
  BookingJob,
  BookingPreset,
  HistoryItem,
  JobLogLine,
  JobUpdateEvent,
  ShopAccount,
  ShopInfo,
  SseConnectionState,
} from '@/types';

export interface UseSseSyncParams {
  syncFromServer: (silent?: boolean) => Promise<boolean>;
  showToast: (msg: string, kind?: 'info' | 'error' | 'success') => void;
  setShops: React.Dispatch<React.SetStateAction<ShopInfo[]>>;
  setJobs: React.Dispatch<React.SetStateAction<BookingJob[]>>;
  setHistory: React.Dispatch<React.SetStateAction<HistoryItem[]>>;
  setPresets: React.Dispatch<React.SetStateAction<BookingPreset[]>>;
  setKeepAwakeActive: React.Dispatch<React.SetStateAction<boolean>>;
}

export function useSseSync({
  syncFromServer,
  showToast,
  setShops,
  setJobs,
  setHistory,
  setPresets,
  setKeepAwakeActive,
}: UseSseSyncParams): SseConnectionState {
  const [sseState, setSseState] = useState<SseConnectionState>('connecting');
  const notifiedJobsRef = useRef<Set<string>>(new Set());
  const hasSseConnectedRef = useRef(false);
  const sseWasDisconnectedRef = useRef(false);

  useEffect(() => {
    setSseState('connecting');
    const es = new EventSource('/api/events');

    const handleConnected = () => {
      setSseState('connected');
      if (sseWasDisconnectedRef.current) {
        sseWasDisconnectedRef.current = false;
        syncFromServer(true).then(ok => {
          if (ok) {
            showToast('เชื่อมต่อเซิร์ฟเวอร์กลับคืนแล้ว — ซิงค์ข้อมูลล่าสุดเรียบร้อย', 'success');
          }
        });
      }
      hasSseConnectedRef.current = true;
    };

    es.onopen = handleConnected;
    es.addEventListener('hello', handleConnected);

    es.onerror = () => {
      setSseState('reconnecting');
      if (hasSseConnectedRef.current) {
        sseWasDisconnectedRef.current = true;
      }
    };

    es.addEventListener('session_update', ev => {
      const data = JSON.parse((ev as MessageEvent).data) as {
        slug: string;
        account_id?: string;
        session: ShopInfo['session'];
        account_session?: ShopInfo['session'];
        accounts?: ShopAccount[];
        has_any_session?: boolean;
      };
      setShops(prev =>
        prev.map(s =>
          s.slug === data.slug
            ? {
                ...s,
                session: data.session,
                accounts: data.accounts ?? s.accounts,
                has_any_session: data.has_any_session ?? s.has_any_session,
              }
            : s
        )
      );
      const updatedSess = data.account_session || data.session;
      if (updatedSess.valid === true && !updatedSess.login_active) {
        const acctSuffix =
          data.account_id && data.account_id !== 'default' ? ` (${data.account_id})` : '';
        showToast(`บันทึก Session ร้าน ${data.slug}${acctSuffix} เรียบร้อย`, 'success');
      }
    });

    es.addEventListener('presets_update', ev => {
      const data = JSON.parse((ev as MessageEvent).data) as { presets: BookingPreset[] };
      setPresets(data.presets || []);
    });

    es.addEventListener('power_update', ev => {
      const data = JSON.parse((ev as MessageEvent).data) as { keep_awake_active?: boolean };
      setKeepAwakeActive(Boolean(data.keep_awake_active));
    });

    es.addEventListener('shop_update', ev => {
      const updated = JSON.parse((ev as MessageEvent).data) as ShopInfo;
      setShops(prev => prev.map(s => (s.slug === updated.slug ? updated : s)));
    });

    es.addEventListener('job_update', ev => {
      const updated = JSON.parse((ev as MessageEvent).data) as JobUpdateEvent;
      setJobs(prev => {
        const exists = prev.some(j => j.id === updated.id);
        if (exists) {
          return prev.map(j =>
            j.id === updated.id
              ? {
                  ...j,
                  ...updated,
                  logs:
                    Array.isArray(updated.logs) && updated.logs.length >= j.logs.length
                      ? updated.logs
                      : j.logs,
                }
              : j
          );
        }
        return [{ ...updated, logs: updated.logs ?? [] }, ...prev];
      });
      if (
        updated.status === 'success' &&
        !updated.dry_run &&
        !notifiedJobsRef.current.has(updated.id)
      ) {
        notifiedJobsRef.current.add(updated.id);
        playSuccessChime();
        const seatStr = updated.result?.seats?.length
          ? ` · โต๊ะ ${updated.result.seats.join(', ')}`
          : '';
        sendDesktopNotification(
          `จอง ${updated.shop_name} สำเร็จ!`,
          `${updated.target_date_label}${seatStr} (Order ${updated.result?.order_id || ''})`,
          updated.result?.url
        );
        showToast(`จอง ${updated.shop_name} สำเร็จ!`, 'success');
      }
    });

    es.addEventListener('job_log', ev => {
      const { job_id, line } = JSON.parse((ev as MessageEvent).data) as {
        job_id: string;
        line: JobLogLine;
      };
      setJobs(prev =>
        prev.map(j =>
          j.id === job_id ? { ...j, logs: [...j.logs.slice(-249), line] } : j
        )
      );
    });

    es.addEventListener('job_deleted', ev => {
      const { job_id } = JSON.parse((ev as MessageEvent).data) as { job_id: string };
      setJobs(prev => prev.filter(j => j.id !== job_id));
    });

    es.addEventListener('history_update', ev => {
      const { items } = JSON.parse((ev as MessageEvent).data) as { items: HistoryItem[] };
      setHistory(items);
    });

    return () => {
      es.close();
    };
  }, [showToast, syncFromServer, setShops, setJobs, setHistory, setPresets, setKeepAwakeActive]);

  return sseState;
}
