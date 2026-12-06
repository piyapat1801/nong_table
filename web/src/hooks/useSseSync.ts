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
  initialSyncOkRef: React.MutableRefObject<boolean>;
  showToast: (msg: string, kind?: 'info' | 'error' | 'success') => void;
  setShops: React.Dispatch<React.SetStateAction<ShopInfo[]>>;
  setJobs: React.Dispatch<React.SetStateAction<BookingJob[]>>;
  setHistory: React.Dispatch<React.SetStateAction<HistoryItem[]>>;
  setPresets: React.Dispatch<React.SetStateAction<BookingPreset[]>>;
  setKeepAwakeActive: React.Dispatch<React.SetStateAction<boolean>>;
}

function safeParseJson<T>(raw: string): T | null {
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

export function useSseSync({
  syncFromServer,
  initialSyncOkRef,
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
  const loginActiveMapRef = useRef<Map<string, boolean>>(new Map());

  useEffect(() => {
    let cancelled = false;
    let retryTimer: number | null = null;
    let resyncInFlight = false;

    setSseState('connecting');
    const es = new EventSource('/api/events');

    const scheduleResync = (wasReconnect: boolean) => {
      if (cancelled || resyncInFlight) return;
      resyncInFlight = true;
      syncFromServer(true).then(ok => {
        resyncInFlight = false;
        if (cancelled) return;
        if (ok) {
          sseWasDisconnectedRef.current = false;
          if (wasReconnect) {
            showToast('เชื่อมต่อเซิร์ฟเวอร์กลับคืนแล้ว — ซิงค์ข้อมูลล่าสุดเรียบร้อย', 'success');
          }
        } else {
          if (retryTimer) window.clearTimeout(retryTimer);
          retryTimer = window.setTimeout(() => scheduleResync(wasReconnect), 3000);
        }
      });
    };

    const handleConnected = () => {
      setSseState('connected');
      const wasReconnect = sseWasDisconnectedRef.current;
      if (wasReconnect || !initialSyncOkRef.current) {
        scheduleResync(wasReconnect);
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
      const data = safeParseJson<{
        slug: string;
        account_id?: string;
        account_label?: string;
        reason?: string;
        session: ShopInfo['session'];
        account_session?: ShopInfo['session'];
        accounts?: ShopAccount[];
        has_any_session?: boolean;
      }>((ev as MessageEvent).data);
      if (!data) return;

      const accKey = `${data.slug}:${data.account_id || 'default'}`;
      const updatedSess = data.account_session || data.session;
      const wasLoginActive = loginActiveMapRef.current.get(accKey) === true;
      loginActiveMapRef.current.set(accKey, Boolean(updatedSess.login_active));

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

      const isLoginSaveEvent =
        data.reason === 'login_saved' || (wasLoginActive && !updatedSess.login_active && updatedSess.valid === true);
      if (isLoginSaveEvent && updatedSess.valid === true) {
        const displayAcct =
          data.account_label ||
          data.accounts?.find(a => a.id === data.account_id)?.label ||
          data.account_id;
        const acctSuffix =
          data.account_id && data.account_id !== 'default' && displayAcct ? ` (${displayAcct})` : '';
        showToast(`บันทึก Session ร้าน ${data.slug}${acctSuffix} เรียบร้อย`, 'success');
      }
    });

    es.addEventListener('presets_update', ev => {
      const data = safeParseJson<{ presets: BookingPreset[] }>((ev as MessageEvent).data);
      if (!data) return;
      setPresets(data.presets || []);
    });

    es.addEventListener('power_update', ev => {
      const data = safeParseJson<{ keep_awake_active?: boolean }>((ev as MessageEvent).data);
      if (!data) return;
      setKeepAwakeActive(Boolean(data.keep_awake_active));
    });

    es.addEventListener('shop_update', ev => {
      const updated = safeParseJson<ShopInfo>((ev as MessageEvent).data);
      if (!updated) return;
      setShops(prev => prev.map(s => (s.slug === updated.slug ? updated : s)));
    });

    es.addEventListener('job_update', ev => {
      const updated = safeParseJson<JobUpdateEvent>((ev as MessageEvent).data);
      if (!updated) return;

      let missingLogs = false;
      setJobs(prev => {
        const exists = prev.some(j => j.id === updated.id);
        if (exists) {
          return prev.map(j => {
            if (j.id !== updated.id) return j;
            if (
              typeof updated.log_count === 'number' &&
              updated.log_count > j.logs.length + 2 &&
              j.logs.length < 250 &&
              !Array.isArray(updated.logs)
            ) {
              missingLogs = true;
            }
            return {
              ...j,
              ...updated,
              logs:
                Array.isArray(updated.logs) && updated.logs.length >= j.logs.length
                  ? updated.logs
                  : j.logs,
            };
          });
        }
        return [{ ...updated, logs: updated.logs ?? [] }, ...prev];
      });

      if (missingLogs) {
        scheduleResync(false);
      }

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
      const parsed = safeParseJson<{ job_id: string; line: JobLogLine }>((ev as MessageEvent).data);
      if (!parsed) return;
      const { job_id, line } = parsed;
      setJobs(prev =>
        prev.map(j =>
          j.id === job_id ? { ...j, logs: [...j.logs.slice(-249), line] } : j
        )
      );
    });

    es.addEventListener('job_deleted', ev => {
      const parsed = safeParseJson<{ job_id: string }>((ev as MessageEvent).data);
      if (!parsed) return;
      setJobs(prev => prev.filter(j => j.id !== parsed.job_id));
    });

    es.addEventListener('history_update', ev => {
      const parsed = safeParseJson<{ items: HistoryItem[] }>((ev as MessageEvent).data);
      if (!parsed) return;
      setHistory(parsed.items);
    });

    return () => {
      cancelled = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      es.close();
    };
  }, [showToast, syncFromServer, initialSyncOkRef, setShops, setJobs, setHistory, setPresets, setKeepAwakeActive]);

  return sseState;
}
