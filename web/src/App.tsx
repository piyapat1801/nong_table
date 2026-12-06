import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  FlaskConical,
  ListChecks,
  LogIn,
  Play,
  Save,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { api } from './api';
import { AccountManagerDialog } from './components/AccountManagerDialog';
import { BookingComposer } from './components/BookingComposer';
import { HistoryView } from './components/HistoryView';
import { JobEditDialog } from './components/JobEditDialog';
import { JobQueuePanel } from './components/JobQueuePanel';
import { PraaoSeatMap } from './components/PraaoSeatMap';
import { PresetBar } from './components/PresetBar';
import { SettingsDialog } from './components/SettingsDialog';
import { SidebarNav } from './components/SidebarNav';
import { TelegramDialog } from './components/TelegramDialog';
import { TopHeader } from './components/TopHeader';
import { Badge, Button, Dialog } from './components/ui';
import { LiveCountdown, useNow } from './hooks/useNow';
import { usePraaoSeatMap } from './hooks/usePraaoSeatMap';
import { useSseSync } from './hooks/useSseSync';
import { requestBrowserNotificationPermission } from './lib/notify';
import {
  cn,
  computeShopDateOption,
  getBangkokDateStr,
} from './lib/utils';
import type {
  BookingJob,
  BookingPreset,
  HistoryItem,
  ShopInfo,
  TelegramStatus,
} from './types';

const ACTIVE_JOB_STATUSES = new Set(['queued', 'countdown', 'prewarming', 'waiting_fire', 'shooting']);
const TERMINAL_JOB_STATUSES = new Set(['success', 'failed', 'cancelled']);

function mergeSyncedJobs(prev: BookingJob[], incoming: BookingJob[]): BookingJob[] {
  const prevById = new Map(prev.map(j => [j.id, j]));
  return incoming.map(srvJob => {
    const local = prevById.get(srvJob.id);
    if (!local) return srvJob;
    // Preserve newer live SSE logs or terminal status if HTTP sync raced an in-flight SSE event
    const keepLocalLogs = local.logs.length > srvJob.logs.length;
    const localIsTerminalAndServerStale =
      TERMINAL_JOB_STATUSES.has(local.status) && ACTIVE_JOB_STATUSES.has(srvJob.status);
    if (localIsTerminalAndServerStale) {
      return {
        ...srvJob,
        status: local.status,
        result: local.result ?? srvJob.result,
        error: local.error ?? srvJob.error,
        finished_at: local.finished_at ?? srvJob.finished_at,
        logs: keepLocalLogs ? local.logs : srvJob.logs,
      };
    }
    return keepLocalLogs ? { ...srvJob, logs: local.logs } : srvJob;
  });
}

export default function App() {
  const [shops, setShops] = useState<ShopInfo[]>([]);
  const [randomNames, setRandomNames] = useState<string[]>([]);
  const [activeShopSlug, setActiveShopSlug] = useState<string>('praao');
  const [activeView, setActiveView] = useState<'book' | 'history'>('book');
  const [mobileBookTab, setMobileBookTab] = useState<'compose' | 'queue'>('compose');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [accountsOpen, setAccountsOpen] = useState(false);
  const [busyKeys, setBusyKeys] = useState<Set<string>>(() => new Set());
  const [savingConfig, setSavingConfig] = useState(false);
  const [telegramOpen, setTelegramOpen] = useState(false);
  const [telegramStatus, setTelegramStatus] = useState<TelegramStatus | null>(null);
  const [telegramBusy, setTelegramBusy] = useState(false);
  const [checkingSlug, setCheckingSlug] = useState<string | null>(null);
  const [keepAwakeActive, setKeepAwakeActive] = useState(false);
  const [duplicateConfirmJobs, setDuplicateConfirmJobs] = useState<BookingJob[] | null>(null);
  const [editingJobId, setEditingJobId] = useState<string | null>(null);
  const [savingJobEdit, setSavingJobEdit] = useState(false);

  // Booking composer state
  const [selectedAccountIds, setSelectedAccountIds] = useState<string[]>(['default']);
  const [stopSiblingsOnWin, setStopSiblingsOnWin] = useState(true);
  const [presets, setPresets] = useState<BookingPreset[]>([]);
  const [guestName, setGuestName] = useState('');
  const [person, setPerson] = useState(10);
  const [phone, setPhone] = useState('');
  const [selectedDate, setSelectedDate] = useState('');
  const [arrivalTime, setArrivalTime] = useState('20:30');
  const [seatMode, setSeatMode] = useState<'auto' | 'manual'>('auto');
  const [manualSeats, setManualSeats] = useState<string[]>([]);
  const [strictSeats, setStrictSeats] = useState(false);
  const [autoOpenPayment, setAutoOpenPayment] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('tabledeck.autoOpenPayment');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [openingPaymentUrl, setOpeningPaymentUrl] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Jobs + History + Toast
  const [jobs, setJobs] = useState<BookingJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [toast, setToast] = useState<{ kind: 'info' | 'error' | 'success'; msg: string } | null>(null);

  // Coarse 15s clock for date-strip open boundaries & Bangkok midnight rollover (live 1s clocks live in leaf components)
  const coarseNowMs = useNow(15000);

  const toastTimerRef = useRef<number | null>(null);
  const submittingRef = useRef(false);
  const busyRef = useRef<Set<string>>(new Set());
  const initialSyncOkRef = useRef(false);
  const initializedDefaultsRef = useRef(false);
  const lastBkkDayRef = useRef<string>(getBangkokDateStr(Date.now(), 0));

  const acquireBusy = useCallback((key: string): boolean => {
    if (busyRef.current.has(key)) return false;
    busyRef.current.add(key);
    setBusyKeys(new Set(busyRef.current));
    return true;
  }, []);

  const releaseBusy = useCallback((key: string) => {
    if (!busyRef.current.has(key)) return;
    busyRef.current.delete(key);
    setBusyKeys(new Set(busyRef.current));
  }, []);

  const showToast = useCallback((msg: string, kind: 'info' | 'error' | 'success' = 'info') => {
    setToast({ kind, msg });
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 4200);
  }, []);

  const activeShop = useMemo(
    () => shops.find(s => s.slug === activeShopSlug) || shops[0] || null,
    [shops, activeShopSlug]
  );

  const applyShopDefaults = useCallback((shop: ShopInfo) => {
    const accounts = shop.accounts || [];
    const loggedIn = accounts.filter(a => a.session.exists);
    const defaultAccId = loggedIn.length > 0 ? loggedIn[0].id : 'default';
    const defaultAcc = accounts.find(a => a.id === defaultAccId);
    setSelectedAccountIds([defaultAccId]);
    setPhone(defaultAcc?.default_phone || shop.defaults.phone || '');
    if (shop.arrival_plans.length > 0) {
      setArrivalTime(shop.defaults.arrival_time || shop.arrival_plans[0].time);
    }
    setManualSeats([]);
    setStrictSeats(false);
    setSeatMode('auto');
    if (shop.dates.length > 0) {
      const nowSnap = Date.now();
      const nextSnipe = shop.dates.find(d => nowSnap < new Date(d.fire_at).getTime());
      setSelectedDate(nextSnipe ? nextSnipe.date : shop.dates[0].date);
    }
  }, []);

  const syncFromServer = useCallback(
    async (silent = false) => {
      try {
        const [shopsRes, jobsRes, histRes, tgRes, presetsRes, healthRes] = await Promise.all([
          api.getShops(),
          api.getJobs(),
          api.getHistory(),
          api.getTelegram().catch(() => null),
          api.getPresets().catch(() => ({ presets: [] as BookingPreset[] })),
          api.getHealth().catch(() => null),
        ]);
        initialSyncOkRef.current = true;
        setShops(shopsRes.shops);
        setRandomNames(shopsRes.random_names);
        setJobs(prev => mergeSyncedJobs(prev, jobsRes.jobs));
        setHistory(histRes.items);
        setPresets(presetsRes.presets);
        if (tgRes) setTelegramStatus(tgRes);
        if (healthRes) setKeepAwakeActive(Boolean(healthRes.keep_awake_active));
        if (shopsRes.shops.length > 0) {
          const preferred = shopsRes.shops.find(s => s.slug === 'praao') || shopsRes.shops[0];
          setActiveShopSlug(prev => {
            const nextSlug = shopsRes.shops.some(s => s.slug === prev) ? prev : preferred.slug;
            if (!initializedDefaultsRef.current) {
              initializedDefaultsRef.current = true;
              const targetShop = shopsRes.shops.find(s => s.slug === nextSlug) || preferred;
              applyShopDefaults(targetShop);
            }
            return nextSlug;
          });
        }
        return true;
      } catch (e) {
        if (!silent) {
          showToast(`เชื่อมต่อ server ไม่ได้: ${(e as Error).message}`, 'error');
        }
        return false;
      }
    },
    [showToast, applyShopDefaults]
  );

  useEffect(() => {
    syncFromServer(false);
  }, [syncFromServer]);

  // Auto-refresh shop date strips across Bangkok midnight
  const bkkTodayStr = getBangkokDateStr(coarseNowMs, 0);
  useEffect(() => {
    if (bkkTodayStr !== lastBkkDayRef.current) {
      lastBkkDayRef.current = bkkTodayStr;
      api
        .getShops()
        .then(res => {
          setShops(res.shops);
          setRandomNames(res.random_names);
        })
        .catch(() => {});
    }
  }, [bkkTodayStr]);

  // Reconcile selectedAccountIds whenever activeShop's account list changes (e.g. deleted in another tab)
  useEffect(() => {
    if (!activeShop) return;
    const validIds = new Set((activeShop.accounts || []).map(a => a.id));
    if (validIds.size === 0) return;
    setSelectedAccountIds(prev => {
      const pruned = prev.filter(id => validIds.has(id));
      if (pruned.length === prev.length && pruned.length > 0) return prev;
      if (pruned.length > 0) return pruned;
      const loggedIn = (activeShop.accounts || []).find(a => a.session.exists);
      return [loggedIn ? loggedIn.id : (activeShop.accounts[0]?.id || 'default')];
    });
  }, [activeShop]);

  useEffect(() => {
    try {
      window.localStorage.setItem('tabledeck.autoOpenPayment', String(autoOpenPayment));
    } catch {
      // ignore storage errors
    }
  }, [autoOpenPayment]);

  const sseState = useSseSync({
    syncFromServer,
    initialSyncOkRef,
    showToast,
    setShops,
    setJobs,
    setHistory,
    setPresets,
    setKeepAwakeActive,
  });

  // Pick best selected account for PRAAO seatmap fetch (prefer valid === true, fallback exists === true)
  const preferredSeatMapAccountId = useMemo(() => {
    if (!activeShop?.has_seatmap) return undefined;
    const accs = activeShop.accounts || [];
    const selectedAccs = selectedAccountIds
      .map(id => accs.find(a => a.id === id))
      .filter((a): a is NonNullable<typeof a> => Boolean(a));
    const chosen =
      selectedAccs.find(a => a.session.valid === true) ||
      selectedAccs.find(a => a.session.exists) ||
      accs.find(a => a.session.valid === true) ||
      accs.find(a => a.session.exists);
    return chosen?.id;
  }, [activeShop, selectedAccountIds]);

  const { seatMap, seatMapLoading, seatMapError, fetchSeatMap } = usePraaoSeatMap(
    activeShop,
    selectedDate,
    person,
    preferredSeatMapAccountId
  );

  // Handlers
  const handleSelectShop = useCallback(
    (slug: string) => {
      if (slug !== activeShopSlug) {
        setActiveShopSlug(slug);
        const target = shops.find(s => s.slug === slug);
        if (target) applyShopDefaults(target);
      }
      setMobileNavOpen(false);
    },
    [activeShopSlug, shops, applyShopDefaults]
  );

  const handleOpenPayment = useCallback(
    async (shopSlug: string, url: string, orderId?: string | null, accountId?: string | null) => {
      setOpeningPaymentUrl(url);
      try {
        const res = await api.openPayment({
          shop: shopSlug,
          url,
          order_id: orderId,
          account_id: accountId || undefined,
        });
        if (res.already_open) {
          showToast('หน้าต่างชำระเงินนี้เปิดอยู่แล้ว (ดึงขึ้นมาด้านหน้าให้แล้ว)', 'info');
        } else if (res.used_session) {
          showToast('เปิดหน้าต่างชำระเงินพร้อม Session บอทแล้ว — สแกนจ่ายได้เลย', 'success');
        } else {
          showToast('เปิดหน้าต่างชำระเงินแล้ว (ไม่พบไฟล์ Session ของร้านนี้)', 'info');
        }
      } catch (e) {
        showToast((e as Error).message, 'error');
      } finally {
        setOpeningPaymentUrl(prev => (prev === url ? null : prev));
      }
    },
    [showToast]
  );

  const handleCheckSession = async (slug: string, accountId?: string) => {
    const key = `check:${slug}:${accountId || 'default'}`;
    if (!acquireBusy(key)) return;
    setCheckingSlug(slug);
    try {
      const sess = await api.checkSession(slug, accountId);
      showToast(
        sess.valid ? `Session ${slug} พร้อมใช้งาน` : `Session ${slug} หมดอายุ/ยังไม่ Login`,
        sess.valid ? 'success' : 'error'
      );
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      setCheckingSlug(prev => (prev === slug ? null : prev));
      releaseBusy(key);
    }
  };

  const handleStartLogin = async (slug: string, accountId?: string) => {
    const key = `login:${slug}:${accountId || 'default'}`;
    if (!acquireBusy(key)) return;
    try {
      const res = await api.startLogin(slug, accountId);
      showToast(
        res.already_open
          ? 'หน้าต่าง Login ของบัญชีนี้เปิดอยู่แล้ว — Login LINE ให้เสร็จ ระบบจะเซฟอัตโนมัติ'
          : 'เปิดหน้าต่าง Chromium แล้ว — Login LINE ให้เสร็จ ระบบจะเซฟอัตโนมัติ',
        'info'
      );
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const handleSaveLogin = async (slug: string, accountId?: string) => {
    const key = `login:${slug}:${accountId || 'default'}`;
    if (!acquireBusy(key)) return;
    try {
      await api.saveLogin(slug, accountId);
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const handleCancelLogin = async (slug: string, accountId?: string) => {
    const key = `login:${slug}:${accountId || 'default'}`;
    if (!acquireBusy(key)) return;
    try {
      await api.cancelLogin(slug, accountId);
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const handleCreateAccount = async (
    slug: string,
    label: string,
    defaultPhone: string
  ): Promise<boolean> => {
    try {
      const res = await api.createAccount(slug, { label, default_phone: defaultPhone });
      setShops(prev => prev.map(s => (s.slug === slug ? res.shop : s)));
      showToast(`เพิ่มบัญชี "${label}" แล้ว`, 'success');
      return true;
    } catch (e) {
      showToast((e as Error).message, 'error');
      return false;
    }
  };

  const handleUpdateAccount = async (
    slug: string,
    accountId: string,
    label: string,
    defaultPhone: string
  ): Promise<boolean> => {
    try {
      const res = await api.updateAccount(slug, accountId, { label, default_phone: defaultPhone });
      setShops(prev => prev.map(s => (s.slug === slug ? res.shop : s)));
      showToast(`อัปเดตบัญชี "${label}" แล้ว`, 'success');
      return true;
    } catch (e) {
      showToast((e as Error).message, 'error');
      return false;
    }
  };

  const handleDeleteAccount = async (slug: string, accountId: string): Promise<boolean> => {
    const key = `delacc:${slug}:${accountId}`;
    if (!acquireBusy(key)) return false;
    try {
      const res = await api.deleteAccount(slug, accountId);
      setShops(prev => prev.map(s => (s.slug === slug ? res.shop : s)));
      setSelectedAccountIds(prev => {
        const filtered = prev.filter(id => id !== accountId);
        return filtered.length > 0 ? filtered : ['default'];
      });
      showToast('ลบบัญชีแล้ว', 'info');
      return true;
    } catch (e) {
      showToast((e as Error).message, 'error');
      return false;
    } finally {
      releaseBusy(key);
    }
  };

  const handleCheckAllAccounts = async (slug: string) => {
    const key = `all:${slug}`;
    if (!acquireBusy(key)) return;
    try {
      const updated = await api.checkAllSessions(slug);
      setShops(prev => prev.map(s => (s.slug === slug ? updated : s)));
      const validCount = (updated.accounts || []).filter(a => a.session.valid === true).length;
      showToast(`เช็คครบทุกบัญชีแล้ว (${validCount}/${updated.accounts.length} พร้อมใช้งาน)`, 'success');
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const toggleAccountSelection = (accountId: string) => {
    const accs = activeShop?.accounts || [];
    const nextIds = selectedAccountIds.includes(accountId)
      ? selectedAccountIds.length === 1
        ? selectedAccountIds
        : selectedAccountIds.filter(id => id !== accountId)
      : [...selectedAccountIds, accountId];

    setSelectedAccountIds(nextIds);

    // Keep composer phone synced with per-account default_phone when switching single account
    if (activeShop && nextIds.length === 1) {
      const knownDefaults = new Set<string>([
        '',
        (activeShop.defaults.phone || '').trim(),
        ...accs.map(a => (a.default_phone || '').trim()),
      ]);
      if (knownDefaults.has(phone.trim())) {
        const targetAcc = accs.find(a => a.id === nextIds[0]);
        setPhone(targetAcc?.default_phone || activeShop.defaults.phone || '');
      }
    }
  };

  const handleApplyPreset = (preset: BookingPreset) => {
    const shopObj = shops.find(s => s.slug === preset.shop);
    if (preset.shop !== activeShopSlug) {
      setActiveShopSlug(preset.shop);
      if (shopObj && shopObj.dates.length > 0) {
        const nowSnap = Date.now();
        const nextSnipe = shopObj.dates.find(d => nowSnap < new Date(d.fire_at).getTime());
        setSelectedDate(nextSnipe ? nextSnipe.date : shopObj.dates[0].date);
      }
    }
    setGuestName(preset.guest_name || '');
    setPerson(preset.person || 4);
    const validAccs = (preset.account_ids || []).filter(id =>
      (shopObj?.accounts || []).some(a => a.id === id)
    );
    const nextAccs = validAccs.length > 0 ? validAccs : ['default'];
    setSelectedAccountIds(nextAccs);
    if (preset.phone) {
      setPhone(preset.phone);
    } else if (nextAccs.length === 1 && shopObj) {
      const singleAcc = shopObj.accounts.find(a => a.id === nextAccs[0]);
      setPhone(singleAcc?.default_phone || shopObj.defaults.phone || '');
    } else {
      setPhone('');
    }
    if (preset.arrival_time) {
      setArrivalTime(preset.arrival_time);
    } else if (shopObj?.arrival_plans?.length) {
      setArrivalTime(shopObj.defaults.arrival_time || shopObj.arrival_plans[0].time);
    }
    setSeatMode(preset.seat_mode === 'manual' && preset.seat_override.length > 0 ? 'manual' : 'auto');
    setManualSeats(preset.seat_override || []);
    setStrictSeats(Boolean(preset.strict_seats));
    setStopSiblingsOnWin(preset.stop_siblings_on_win !== false);
    setAutoOpenPayment(preset.auto_open_payment !== false);
    showToast(`โหลด Preset "${preset.name}" แล้ว`, 'success');
  };

  const handleSavePreset = async (name: string): Promise<boolean> => {
    if (!activeShop) return false;
    try {
      const created = await api.createPreset({
        name,
        shop: activeShop.slug,
        account_ids: selectedAccountIds.length > 0 ? selectedAccountIds : ['default'],
        guest_name: guestName,
        person,
        phone,
        arrival_time: activeShop.arrival_plans.length > 0 ? arrivalTime : null,
        seat_mode: seatMode,
        seat_override: seatMode === 'manual' ? manualSeats : [],
        strict_seats: seatMode === 'manual' ? strictSeats : false,
        stop_siblings_on_win: stopSiblingsOnWin,
        auto_open_payment: autoOpenPayment,
      });
      setPresets(prev => [created, ...prev.filter(p => p.id !== created.id)]);
      showToast(`บันทึก Preset "${name}" แล้ว`, 'success');
      return true;
    } catch (e) {
      showToast((e as Error).message, 'error');
      return false;
    }
  };

  const handleDeletePreset = async (presetId: string) => {
    try {
      await api.deletePreset(presetId);
      setPresets(prev => prev.filter(p => p.id !== presetId));
      showToast('ลบ Preset แล้ว', 'info');
    } catch (e) {
      showToast((e as Error).message, 'error');
    }
  };

  const handleSaveJobEdit = async (
    jobId: string,
    patch: {
      account_id: string;
      name: string;
      person: number;
      phone: string;
      target_date: string;
      arrival_time?: string;
      seat_override?: string[];
      strict_seats?: boolean;
      auto_open_payment: boolean;
    }
  ) => {
    setSavingJobEdit(true);
    try {
      await api.editJob(jobId, patch);
      setEditingJobId(null);
      showToast(`แก้ไขคิวจอง #${jobId} และตั้งเวลาใหม่แล้ว`, 'success');
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      setSavingJobEdit(false);
    }
  };

  const handleRetryJob = async (jobId: string) => {
    const key = `retry:${jobId}`;
    if (!acquireBusy(key)) return;
    try {
      const created = await api.retryJob(jobId);
      setSelectedJobId(created.id);
      showToast(`ยิงซ้ำคิว #${created.id} เรียบร้อย`, 'success');
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const handleCancelJob = async (jobId: string) => {
    const key = `cancel:${jobId}`;
    if (!acquireBusy(key)) return;
    try {
      const res = await api.cancelJob(jobId);
      if (res.cancelled) {
        showToast('ยกเลิกงานจองเรียบร้อยแล้ว', 'info');
      } else {
        showToast(`งานนี้สิ้นสุดแล้ว (${res.status || 'เสร็จสิ้น'})`, 'info');
      }
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const handleDeleteJob = async (jobId: string) => {
    const key = `delete:${jobId}`;
    if (!acquireBusy(key)) return;
    try {
      await api.deleteJob(jobId);
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      releaseBusy(key);
    }
  };

  const handleCloneJob = (job: BookingJob) => {
    const targetShop = shops.find(s => s.slug === job.shop);
    setActiveView('book');
    setActiveShopSlug(job.shop);
    setSelectedDate(job.target_date);
    setGuestName(job.name);
    setPerson(job.person);
    setPhone(job.phone);
    if (job.account_id && (!targetShop || targetShop.accounts.some(a => a.id === job.account_id))) {
      setSelectedAccountIds([job.account_id]);
    } else if (targetShop) {
      const logged = targetShop.accounts.find(a => a.session.exists);
      setSelectedAccountIds([logged ? logged.id : 'default']);
    }
    if (job.options?.arrival_time) {
      setArrivalTime(job.options.arrival_time);
    } else if (targetShop?.arrival_plans?.length) {
      setArrivalTime(targetShop.defaults.arrival_time || targetShop.arrival_plans[0].time);
    }
    if (job.options?.seat_override?.length) {
      setSeatMode('manual');
      setManualSeats(job.options.seat_override);
      setStrictSeats(Boolean(job.options.strict_seats));
    } else {
      setSeatMode('auto');
      setManualSeats([]);
      setStrictSeats(false);
    }
    setMobileBookTab('compose');
    showToast(`โหลดค่าจากคิว #${job.id} ลงฟอร์มแล้ว`, 'info');
  };

  const handleRebookHistory = (it: HistoryItem) => {
    const targetSlug = it.shop || 'ratchhour';
    const targetShop = shops.find(s => s.slug === targetSlug);
    setActiveShopSlug(targetSlug);
    setActiveView('book');
    setGuestName(it.name || '');
    setPerson(it.person || 4);

    let chosenAccId = 'default';
    if (it.account_id && (!targetShop || targetShop.accounts.some(a => a.id === it.account_id))) {
      chosenAccId = it.account_id;
    } else if (targetShop) {
      chosenAccId = targetShop.accounts.find(a => a.session.exists)?.id || 'default';
    }
    setSelectedAccountIds([chosenAccId]);
    if (targetShop) {
      const accObj = targetShop.accounts.find(a => a.id === chosenAccId);
      setPhone(accObj?.default_phone || targetShop.defaults.phone || '');
      if (targetShop.arrival_plans.length > 0) {
        setArrivalTime(targetShop.defaults.arrival_time || targetShop.arrival_plans[0].time);
      }
      if (targetShop.dates.length > 0) {
        const nowSnap = Date.now();
        const nextSnipe = targetShop.dates.find(d => nowSnap < new Date(d.fire_at).getTime());
        setSelectedDate(nextSnipe ? nextSnipe.date : targetShop.dates[0].date);
      }
    }
    if (it.seats?.length) {
      setSeatMode('manual');
      setManualSeats(it.seats);
      setStrictSeats(false);
    } else {
      setSeatMode('auto');
      setManualSeats([]);
      setStrictSeats(false);
    }
    setMobileBookTab('compose');
    showToast(`โหลดค่าจากประวัติ (${it.name} · ${it.person} คน) แล้ว — เลือกวันแล้วกดจองได้เลย`, 'info');
  };

  const handleSaveConfig = async (patch: {
    phone: string;
    prewarm_secs: number;
    fire_margin_ms: number;
    parallel_shots: number;
    max_retries: number;
    rtt_lead: boolean;
    block_assets: boolean;
    resync_before_secs: number;
    burst_offsets_ms: number[];
  }) => {
    if (!activeShop) return;
    setSavingConfig(true);
    try {
      await api.patchShopConfig(activeShop.slug, patch);
      setPhone(patch.phone);
      setSettingsOpen(false);
      showToast(`บันทึกการตั้งค่า ${activeShop.name} แล้ว`, 'success');
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      setSavingConfig(false);
    }
  };

  const handleCreateJob = async (dryRun: boolean, bypassDuplicateCheck = false) => {
    if (!activeShop || !selectedDate || submittingRef.current) return;
    const shopAccounts = activeShop.accounts || [];
    const chosenIds = selectedAccountIds.filter(id => shopAccounts.some(a => a.id === id));
    const effectiveAccountIds = chosenIds.length > 0 ? chosenIds : ['default'];
    const missingLoginAccs = effectiveAccountIds.filter(id => {
      const acc = shopAccounts.find(a => a.id === id);
      return !(acc ? acc.session.exists : activeShop.session.exists);
    });
    if (missingLoginAccs.length > 0) {
      showToast('กรุณา Login LINE สำหรับบัญชีที่เลือกก่อนเริ่มจอง', 'error');
      return;
    }

    if (effectiveAccountIds.length === 1) {
      const singleAcc = shopAccounts.find(a => a.id === effectiveAccountIds[0]);
      const effectivePhone =
        phone.trim() ||
        (singleAcc?.default_phone || '').trim() ||
        (activeShop.defaults.phone || '').trim();
      if (!effectivePhone) {
        showToast('กรุณาระบุเบอร์โทรศัพท์ก่อนเริ่มจอง', 'error');
        return;
      }
    }

    if (activeShop.has_seatmap && seatMode === 'manual') {
      if (manualSeats.length === 0) {
        showToast('โหมดจิ้มเลือกเอง: กรุณาคลิกเลือกโต๊ะบนแผนผังอย่างน้อย 1 โต๊ะ', 'error');
        return;
      }
      if (seatMap) {
        if (manualSeats.length > seatMap.max_tables) {
          showToast(
            `วันดังกล่าวจองได้สูงสุด ${seatMap.max_tables} โต๊ะ/ครั้ง (เลือกไว้ ${manualSeats.length} โต๊ะ)`,
            'error'
          );
          return;
        }
        const unavailable = manualSeats.filter(nm => {
          const s = seatMap.seats.find(x => x.name === nm);
          return !s || !s.available;
        });
        if (unavailable.length > 0) {
          showToast(
            `โต๊ะ ${unavailable.join(', ')} ถูกจองแล้วหรือไม่ว่าง — กรุณาเอาออกหรือเลือกโต๊ะใหม่`,
            'error'
          );
          return;
        }
      }
    }

    if (!dryRun && !bypassDuplicateCheck) {
      const dupes = jobs.filter(
        j =>
          j.shop === activeShop.slug &&
          j.target_date === selectedDate &&
          !j.dry_run &&
          ACTIVE_JOB_STATUSES.has(j.status)
      );
      if (dupes.length > 0) {
        setDuplicateConfirmJobs(dupes);
        return;
      }
    }
    requestBrowserNotificationPermission();
    submittingRef.current = true;
    setSubmitting(true);
    setDuplicateConfirmJobs(null);
    try {
      if (effectiveAccountIds.length >= 2) {
        const res = await api.createBatchJobs({
          shop: activeShop.slug,
          account_ids: effectiveAccountIds,
          name: guestName,
          person,
          phone: phone.trim(),
          target_date: selectedDate,
          dry_run: dryRun,
          arrival_time: activeShop.arrival_plans.length > 0 ? arrivalTime : undefined,
          seat_override: activeShop.has_seatmap && seatMode === 'manual' ? manualSeats : undefined,
          strict_seats: activeShop.has_seatmap && seatMode === 'manual' ? strictSeats : false,
          auto_open_payment: autoOpenPayment,
          stop_siblings_on_win: stopSiblingsOnWin,
        });
        if (res.jobs.length > 0) setSelectedJobId(res.jobs[0].id);
        setMobileBookTab('queue');
        showToast(
          dryRun
            ? `เริ่ม Dry Run พร้อมกัน ${res.jobs.length} บัญชี (${activeShop.name})`
            : `ตั้งคิวจองกลุ่ม ${res.jobs.length} บัญชี (${activeShop.name}) เรียบร้อย`,
          'success'
        );
      } else {
        const job = await api.createJob({
          shop: activeShop.slug,
          account_id: effectiveAccountIds[0],
          name: guestName,
          person,
          phone: phone.trim(),
          target_date: selectedDate,
          dry_run: dryRun,
          arrival_time: activeShop.arrival_plans.length > 0 ? arrivalTime : undefined,
          seat_override: activeShop.has_seatmap && seatMode === 'manual' ? manualSeats : undefined,
          strict_seats: activeShop.has_seatmap && seatMode === 'manual' ? strictSeats : false,
          auto_open_payment: autoOpenPayment,
          stop_siblings_on_win: stopSiblingsOnWin,
        });
        setSelectedJobId(job.id);
        setMobileBookTab('queue');
        showToast(
          dryRun ? `เริ่มทดสอบ Dry Run (${activeShop.name})` : `ตั้งคิวจอง ${activeShop.name} เรียบร้อย`,
          'success'
        );
      }
    } catch (e) {
      showToast((e as Error).message, 'error');
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  // Derived view values
  const activeJobsCount = useMemo(
    () => jobs.filter(j => ACTIVE_JOB_STATUSES.has(j.status)).length,
    [jobs]
  );

  const liveEditingJob = useMemo(
    () => (editingJobId ? jobs.find(j => j.id === editingJobId) ?? null : null),
    [jobs, editingJobId]
  );

  const liveShopDates = useMemo(() => {
    if (!activeShop) return [];
    return activeShop.dates.map(d => ({
      ...d,
      already_open: coarseNowMs >= new Date(d.fire_at).getTime(),
    }));
  }, [activeShop, coarseNowMs]);

  const selectedDateObj = useMemo(() => {
    if (!activeShop || !selectedDate) return null;
    return (
      liveShopDates.find(d => d.date === selectedDate) ||
      computeShopDateOption(selectedDate, activeShop, coarseNowMs)
    );
  }, [activeShop, selectedDate, liveShopDates, coarseNowMs]);

  const summarySeatsLabel = useMemo(() => {
    if (!activeShop?.has_seatmap) return null;
    if (seatMode === 'manual') {
      return manualSeats.length > 0 ? manualSeats.join('+') : 'ยังไม่เลือกโต๊ะ';
    }
    if (seatMap?.recommended?.names?.length) {
      return `อัตโนมัติ (${seatMap.recommended.names.join('+')})`;
    }
    return 'อัตโนมัติ';
  }, [activeShop?.has_seatmap, seatMode, manualSeats, seatMap]);

  const activeShopPresets = useMemo(
    () => (activeShop ? presets.filter(p => p.shop === activeShop.slug) : []),
    [presets, activeShop]
  );

  const selectedAccountIssue = useMemo(() => {
    if (!activeShop) return null;
    const accs = activeShop.accounts || [];
    const chosen = selectedAccountIds
      .map(id => accs.find(a => a.id === id))
      .filter((a): a is NonNullable<typeof a> => Boolean(a));
    if (chosen.length === 0) {
      if (!activeShop.session.exists || activeShop.session.valid === false) {
        return {
          accountId: 'default',
          accountLabel: 'บัญชีหลัก',
          session: activeShop.session,
        };
      }
      return null;
    }
    const problem = chosen.find(a => !a.session.exists || a.session.valid === false);
    if (!problem) return null;
    return {
      accountId: problem.id,
      accountLabel: problem.label,
      session: problem.session,
    };
  }, [activeShop, selectedAccountIds]);

  const canSubmitWithAccounts = useMemo(() => {
    if (!activeShop) return false;
    const accs = activeShop.accounts || [];
    if (accs.length === 0) return activeShop.session.exists;
    const chosen = selectedAccountIds
      .map(id => accs.find(a => a.id === id))
      .filter((a): a is NonNullable<typeof a> => Boolean(a));
    return chosen.length > 0 && chosen.every(a => a.session.exists);
  }, [activeShop, selectedAccountIds]);

  const isCustomDate = Boolean(
    activeShop && selectedDate && !activeShop.dates.some(d => d.date === selectedDate)
  );
  const minCalendarDate = getBangkokDateStr(coarseNowMs, 0);
  const maxCalendarDate = getBangkokDateStr(coarseNowMs, 90);
  const openTimeStr = activeShop
    ? `${String(activeShop.timing.open_hour).padStart(2, '0')}:${String(activeShop.timing.open_minute).padStart(2, '0')}`
    : '';

  const sidebarProps = {
    shops,
    activeShopSlug,
    activeView,
    historyCount: history.length,
    activeJobsCount,
    checkingSlug,
    onSelectShop: handleSelectShop,
    onSelectView: (v: 'book' | 'history') => {
      setActiveView(v);
      setMobileNavOpen(false);
    },
    onCheckSession: (slug: string) => handleCheckSession(slug),
    onStartLogin: (slug: string) => handleStartLogin(slug),
    onSaveLogin: (slug: string) => handleSaveLogin(slug),
    onCancelLogin: (slug: string) => handleCancelLogin(slug),
    onOpenSettings: () => setSettingsOpen(true),
    onOpenAccounts: () => setAccountsOpen(true),
  };

  return (
    <div className="flex h-screen h-[100dvh] w-screen overflow-hidden bg-background text-foreground">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          'hidden shrink-0 border-r border-border transition-all duration-150 lg:block',
          sidebarCollapsed ? 'w-14' : 'w-64'
        )}
      >
        <SidebarNav
          {...sidebarProps}
          collapsed={sidebarCollapsed}
          onToggleCollapse={() => setSidebarCollapsed(c => !c)}
        />
      </aside>

      {/* Mobile Sidebar Drawer */}
      {mobileNavOpen && (
        <div
          className="fixed inset-0 z-50 flex bg-black/70 lg:hidden"
          onMouseDown={e => {
            if (e.target === e.currentTarget) setMobileNavOpen(false);
          }}
        >
          <div className="h-full w-64 border-r border-border bg-card">
            <SidebarNav {...sidebarProps} collapsed={false} />
          </div>
        </div>
      )}

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <TopHeader
          activeShop={activeShop}
          activeView={activeView}
          openTimeStr={openTimeStr}
          keepAwakeActive={keepAwakeActive}
          telegramStatus={telegramStatus}
          sseState={sseState}
          selectedDateObj={selectedDateObj}
          submitting={submitting}
          canSubmit={canSubmitWithAccounts}
          onOpenMobileNav={() => setMobileNavOpen(true)}
          onOpenTelegram={async () => {
            setTelegramOpen(true);
            try {
              setTelegramStatus(await api.getTelegram());
            } catch {
              // ignore
            }
          }}
          onCreateJob={dryRun => handleCreateJob(dryRun)}
        />

        {/* Session Banner for any selected account missing/expired */}
        {activeView === 'book' && activeShop && selectedAccountIssue && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs">
            <div className="flex items-center gap-2 text-amber-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
              <span>
                {selectedAccountIssue.session.login_active
                  ? `กำลังเปิดหน้าต่าง Login ของ ${activeShop.name} (${selectedAccountIssue.accountLabel}) — Login LINE ให้เสร็จ ระบบจะเซฟให้อัตโนมัติ`
                  : `บัญชี "${selectedAccountIssue.accountLabel}" ของร้าน ${activeShop.name} ${!selectedAccountIssue.session.exists ? 'ยังไม่ได้ Login LINE' : 'Session หมดอายุ'} — Login ก่อนเริ่มจอง`}
              </span>
            </div>
            {selectedAccountIssue.session.login_active ? (
              <div className="flex items-center gap-1.5">
                <Button
                  size="xs"
                  disabled={busyKeys.has(`login:${activeShop.slug}:${selectedAccountIssue.accountId}`)}
                  onClick={() => handleSaveLogin(activeShop.slug, selectedAccountIssue.accountId)}
                >
                  <Save className="h-3 w-3" />
                  บันทึก Session ทันที
                </Button>
                <Button
                  variant="outline"
                  size="xs"
                  disabled={busyKeys.has(`login:${activeShop.slug}:${selectedAccountIssue.accountId}`)}
                  onClick={() => handleCancelLogin(activeShop.slug, selectedAccountIssue.accountId)}
                >
                  ยกเลิก
                </Button>
              </div>
            ) : (
              <Button
                size="xs"
                disabled={busyKeys.has(`login:${activeShop.slug}:${selectedAccountIssue.accountId}`)}
                onClick={() => handleStartLogin(activeShop.slug, selectedAccountIssue.accountId)}
              >
                <LogIn className="h-3 w-3" />
                Login LINE ({selectedAccountIssue.accountLabel})
              </Button>
            )}
          </div>
        )}

        {/* Mobile / Tablet View Switcher */}
        {activeView === 'book' && activeShop && (
          <div className="shrink-0 border-b border-border bg-card/50 px-3 py-2 xl:hidden">
            <div className="grid grid-cols-2 gap-1 rounded-md border border-border bg-background p-0.5">
              <button
                type="button"
                onClick={() => setMobileBookTab('compose')}
                className={cn(
                  'inline-flex items-center justify-center gap-1.5 rounded px-2.5 py-1.5 text-xs font-medium transition-colors',
                  mobileBookTab === 'compose'
                    ? 'bg-secondary text-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                <span>ตั้งค่าจอง</span>
              </button>
              <button
                type="button"
                onClick={() => setMobileBookTab('queue')}
                className={cn(
                  'inline-flex items-center justify-center gap-1.5 rounded px-2.5 py-1.5 text-xs font-medium transition-colors',
                  mobileBookTab === 'queue'
                    ? 'bg-secondary text-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                <ListChecks className="h-3.5 w-3.5" />
                <span>คิว & Live Log</span>
                {jobs.length > 0 && (
                  <span
                    className={cn(
                      'rounded px-1.5 py-0.5 font-mono text-[10px] leading-none',
                      activeJobsCount > 0 ? 'bg-primary/20 text-blue-300' : 'bg-zinc-800 text-zinc-400'
                    )}
                  >
                    {activeJobsCount > 0 ? activeJobsCount : jobs.length}
                  </span>
                )}
              </button>
            </div>
          </div>
        )}

        {/* Workspace Content */}
        <main className="flex-1 overflow-y-auto p-3 sm:p-4">
          {activeView === 'history' ? (
            <HistoryView
              items={history}
              openingPaymentUrl={openingPaymentUrl}
              onOpenPayment={handleOpenPayment}
              onRebook={handleRebookHistory}
              onDelete={async (idx, meta) => {
                try {
                  const res = await api.deleteHistory(idx, meta);
                  setHistory(res.items);
                  showToast('ลบรายการประวัติแล้ว', 'info');
                } catch (e) {
                  showToast((e as Error).message, 'error');
                }
              }}
            />
          ) : activeShop ? (
            <div className="mx-auto grid max-w-[1440px] grid-cols-1 gap-4 xl:grid-cols-12">
              <div
                className={cn(
                  'space-y-4 xl:col-span-7',
                  mobileBookTab !== 'compose' && 'hidden xl:block'
                )}
              >
                <PresetBar
                  presets={activeShopPresets}
                  onApply={handleApplyPreset}
                  onSaveCurrent={handleSavePreset}
                  onDelete={handleDeletePreset}
                />

                <BookingComposer
                  activeShop={activeShop}
                  selectedAccountIds={selectedAccountIds}
                  stopSiblingsOnWin={stopSiblingsOnWin}
                  liveShopDates={liveShopDates}
                  selectedDate={selectedDate}
                  selectedDateObj={selectedDateObj}
                  isCustomDate={isCustomDate}
                  minCalendarDate={minCalendarDate}
                  maxCalendarDate={maxCalendarDate}
                  openTimeStr={openTimeStr}
                  guestName={guestName}
                  randomNames={randomNames}
                  phone={phone}
                  person={person}
                  arrivalTime={arrivalTime}
                  autoOpenPayment={autoOpenPayment}
                  onToggleAccount={toggleAccountSelection}
                  onOpenAccounts={() => setAccountsOpen(true)}
                  onStopSiblingsChange={setStopSiblingsOnWin}
                  onSelectDate={d => {
                    setSelectedDate(d);
                    setManualSeats([]);
                  }}
                  onGuestNameChange={setGuestName}
                  onPhoneChange={setPhone}
                  onPersonChange={setPerson}
                  onArrivalTimeChange={setArrivalTime}
                  onAutoOpenPaymentChange={setAutoOpenPayment}
                />

                {activeShop.has_seatmap && (
                  <PraaoSeatMap
                    seatMap={seatMap}
                    loading={seatMapLoading}
                    error={seatMapError}
                    person={person}
                    mode={seatMode}
                    manualSeats={manualSeats}
                    strictSeats={strictSeats}
                    onModeChange={setSeatMode}
                    onManualSeatsChange={setManualSeats}
                    onStrictSeatsChange={setStrictSeats}
                    onRefresh={() => fetchSeatMap(true)}
                  />
                )}
              </div>

              <div
                className={cn(
                  'xl:sticky xl:top-0 xl:col-span-5 xl:h-[calc(100dvh-9.5rem)]',
                  mobileBookTab !== 'queue' && 'hidden xl:block'
                )}
              >
                <JobQueuePanel
                  jobs={jobs}
                  selectedJobId={selectedJobId}
                  busyKeys={busyKeys}
                  openingPaymentUrl={openingPaymentUrl}
                  onSelectJob={setSelectedJobId}
                  onEditJob={job => setEditingJobId(job.id)}
                  onRetryJob={handleRetryJob}
                  onCloneJob={handleCloneJob}
                  onOpenPayment={handleOpenPayment}
                  onCancelJob={handleCancelJob}
                  onDeleteJob={handleDeleteJob}
                />
              </div>
            </div>
          ) : (
            <div className="py-12 text-center text-xs text-muted-foreground">กำลังโหลดข้อมูลร้าน...</div>
          )}
        </main>

        {/* Sticky Bottom Summary & Action Bar */}
        {activeView === 'book' && activeShop && selectedDateObj && (
          <div
            aria-label="สรุปและปุ่มสั่งจอง"
            className="shrink-0 border-t border-border bg-card/95 px-3 py-2.5 backdrop-blur sm:px-4"
          >
            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                <span className="font-semibold text-foreground">{activeShop.name}</span>
                <span className="text-zinc-600">·</span>
                <span className="font-mono text-zinc-200">{selectedDateObj.short_label}</span>
                <span className="text-zinc-600">·</span>
                <span className="font-mono text-zinc-200">{person} คน</span>
                {summarySeatsLabel && (
                  <>
                    <span className="hidden text-zinc-600 sm:inline">·</span>
                    <span className="hidden font-mono text-emerald-400 sm:inline">
                      โต๊ะ: {summarySeatsLabel}
                    </span>
                  </>
                )}
                {!selectedDateObj.already_open && (
                  <Badge variant="default" className="hidden font-mono md:inline-flex">
                    <LiveCountdown fireAt={selectedDateObj.fire_at} prefix="อีก " />
                  </Badge>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => handleCreateJob(true)}
                  disabled={submitting || !canSubmitWithAccounts}
                >
                  <FlaskConical className="h-3.5 w-3.5" />
                  <span>Dry Run</span>
                </Button>
                <Button
                  size="sm"
                  onClick={() => handleCreateJob(false)}
                  disabled={submitting || !canSubmitWithAccounts}
                >
                  <Play className="h-3.5 w-3.5 fill-current" />
                  <span>{selectedDateObj.already_open ? 'ยิงจองทันที' : 'ตั้งคิวจอง'}</span>
                </Button>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Dialogs */}
      <SettingsDialog
        open={settingsOpen}
        shop={activeShop}
        saving={savingConfig}
        onClose={() => setSettingsOpen(false)}
        onSave={handleSaveConfig}
      />

      <AccountManagerDialog
        open={accountsOpen}
        shop={activeShop}
        busyKeys={busyKeys}
        onClose={() => setAccountsOpen(false)}
        onCreateAccount={handleCreateAccount}
        onUpdateAccount={handleUpdateAccount}
        onDeleteAccount={handleDeleteAccount}
        onCheckAccount={handleCheckSession}
        onCheckAll={handleCheckAllAccounts}
        onStartLogin={handleStartLogin}
        onSaveLogin={handleSaveLogin}
        onCancelLogin={handleCancelLogin}
      />

      <JobEditDialog
        open={Boolean(editingJobId)}
        job={liveEditingJob}
        shop={liveEditingJob ? shops.find(s => s.slug === liveEditingJob.shop) || activeShop : activeShop}
        saving={savingJobEdit}
        onClose={() => setEditingJobId(null)}
        onSave={handleSaveJobEdit}
      />

      <TelegramDialog
        open={telegramOpen}
        status={telegramStatus}
        busy={telegramBusy}
        onClose={() => setTelegramOpen(false)}
        onSave={async patch => {
          setTelegramBusy(true);
          try {
            const st = await api.saveTelegramConfig(patch);
            setTelegramStatus(st);
            showToast('บันทึกการตั้งค่า Telegram แล้ว', 'success');
            return true;
          } catch (e) {
            showToast(`บันทึก Telegram ไม่สำเร็จ: ${(e as Error).message}`, 'error');
            return false;
          } finally {
            setTelegramBusy(false);
          }
        }}
        onDetect={async () => {
          setTelegramBusy(true);
          try {
            const res = await api.detectTelegramChatId();
            if (res.status) setTelegramStatus(res.status);
            showToast(res.message, res.found ? 'success' : 'info');
            return res.found && res.chat_id ? res.chat_id : null;
          } catch (e) {
            showToast((e as Error).message, 'error');
            return null;
          } finally {
            setTelegramBusy(false);
          }
        }}
        onTest={async () => {
          setTelegramBusy(true);
          try {
            const res = await api.testTelegram();
            if (res.status) setTelegramStatus(res.status);
            showToast('ส่งข้อความทดสอบเข้า Telegram แล้ว!', 'success');
          } catch (e) {
            showToast(`ส่งทดสอบไม่สำเร็จ: ${(e as Error).message}`, 'error');
          } finally {
            setTelegramBusy(false);
          }
        }}
      />

      {/* Duplicate Active Job Confirmation Dialog */}
      <Dialog
        open={Boolean(duplicateConfirmJobs && duplicateConfirmJobs.length > 0)}
        onClose={() => setDuplicateConfirmJobs(null)}
        title="มีคิวจองสำหรับร้านและวันนี้อยู่แล้ว"
        subtitle="ตรวจสอบก่อนยืนยัน เพื่อป้องกันการจองซ้ำโดยไม่ตั้งใจ"
      >
        <div className="space-y-3 text-xs">
          <p className="text-muted-foreground">
            พบคิวจองที่กำลังทำงานอยู่ {duplicateConfirmJobs?.length || 0} รายการสำหรับ{' '}
            <strong className="text-foreground">{activeShop?.name}</strong> วันที่{' '}
            <strong className="text-foreground">{selectedDateObj?.full_label || selectedDate}</strong>:
          </p>
          <div className="max-h-40 space-y-1.5 overflow-y-auto rounded-md border border-border bg-background/60 p-2.5">
            {(duplicateConfirmJobs || []).map(j => (
              <div key={j.id} className="flex items-center justify-between gap-2 font-mono text-[11px]">
                <span className="truncate text-foreground">
                  #{j.id} · {j.name} ({j.person} คน)
                </span>
                <Badge variant="default">{j.status}</Badge>
              </div>
            ))}
          </div>
          <p className="text-[11px] text-muted-foreground">
            หากต้องการตั้งคิวเพิ่ม (เช่น จองหลายโต๊ะหรือหลายชื่อ) สามารถกดยืนยันได้ครับ
          </p>
          <div className="flex justify-end gap-2 border-t border-border pt-3">
            <Button variant="outline" size="sm" onClick={() => setDuplicateConfirmJobs(null)}>
              ยกเลิก
            </Button>
            <Button size="sm" disabled={submitting} onClick={() => handleCreateJob(false, true)}>
              ยืนยันตั้งคิวเพิ่ม
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Toast Banner */}
      {toast && (
        <div
          className={cn(
            'fixed bottom-16 right-4 z-50 flex items-center gap-2 rounded-md border px-3.5 py-2.5 text-xs shadow-xl',
            toast.kind === 'error'
              ? 'border-red-500/40 bg-zinc-900 text-red-300'
              : toast.kind === 'success'
                ? 'border-emerald-500/40 bg-zinc-900 text-emerald-300'
                : 'border-border bg-zinc-900 text-zinc-100'
          )}
        >
          <Bell className="h-3.5 w-3.5 shrink-0" />
          <span>{toast.msg}</span>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="ml-1 text-muted-foreground hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
