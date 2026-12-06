import type {
  BookingJob,
  BookingPreset,
  HistoryItem,
  SeatMapResponse,
  ShopAccount,
  ShopInfo,
  ShopSession,
  TelegramStatus,
} from './types';

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail =
      data && typeof data === 'object' && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export const api = {
  getHealth: () => req<{ ok: boolean; now: string; shops: string[]; keep_awake_active?: boolean }>('/api/health'),
  getShops: () => req<{ now: string; shops: ShopInfo[]; random_names: string[] }>('/api/shops'),
  checkSession: (slug: string, accountId?: string) =>
    req<ShopSession>(
      accountId
        ? `/api/shops/${encodeURIComponent(slug)}/accounts/${encodeURIComponent(accountId)}/check-session`
        : `/api/shops/${encodeURIComponent(slug)}/check-session`,
      { method: 'POST' }
    ),
  checkAllSessions: (slug: string) =>
    req<ShopInfo>(`/api/shops/${encodeURIComponent(slug)}/check-all-sessions`, { method: 'POST' }),
  createAccount: (slug: string, payload: { label: string; default_phone?: string }) =>
    req<{ account: ShopAccount; shop: ShopInfo }>(`/api/shops/${encodeURIComponent(slug)}/accounts`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateAccount: (slug: string, accountId: string, payload: { label?: string; default_phone?: string }) =>
    req<{ account: ShopAccount; shop: ShopInfo }>(
      `/api/shops/${encodeURIComponent(slug)}/accounts/${encodeURIComponent(accountId)}`,
      { method: 'PATCH', body: JSON.stringify(payload) }
    ),
  deleteAccount: (slug: string, accountId: string) =>
    req<{ deleted: boolean; shop: ShopInfo }>(
      `/api/shops/${encodeURIComponent(slug)}/accounts/${encodeURIComponent(accountId)}`,
      { method: 'DELETE' }
    ),
  startLogin: (slug: string, accountId?: string) =>
    req<{ started: boolean }>(
      accountId
        ? `/api/shops/${encodeURIComponent(slug)}/accounts/${encodeURIComponent(accountId)}/login/start`
        : `/api/shops/${encodeURIComponent(slug)}/login/start`,
      { method: 'POST' }
    ),
  saveLogin: (slug: string, accountId?: string) =>
    req<ShopSession>(
      accountId
        ? `/api/shops/${encodeURIComponent(slug)}/accounts/${encodeURIComponent(accountId)}/login/save`
        : `/api/shops/${encodeURIComponent(slug)}/login/save`,
      { method: 'POST' }
    ),
  cancelLogin: (slug: string, accountId?: string) =>
    req<ShopSession>(
      accountId
        ? `/api/shops/${encodeURIComponent(slug)}/accounts/${encodeURIComponent(accountId)}/login/cancel`
        : `/api/shops/${encodeURIComponent(slug)}/login/cancel`,
      { method: 'POST' }
    ),
  patchShopConfig: (
    slug: string,
    payload: {
      phone?: string;
      prewarm_secs?: number;
      fire_margin_ms?: number;
      parallel_shots?: number;
      max_retries?: number;
      rtt_lead?: boolean;
      block_assets?: boolean;
      resync_before_secs?: number;
      burst_offsets_ms?: number[];
    }
  ) =>
    req<ShopInfo>(`/api/shops/${encodeURIComponent(slug)}/config`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  getPraaoSeatMap: (date: string, person: number, refresh = false, signal?: AbortSignal) =>
    req<SeatMapResponse>(
      `/api/shops/praao/seatmap?date=${encodeURIComponent(date)}&person=${person}&refresh=${refresh ? 1 : 0}`,
      { signal }
    ),
  getJobs: () => req<{ jobs: BookingJob[] }>('/api/jobs'),
  createJob: (payload: {
    shop: string;
    account_id?: string;
    name: string;
    person: number;
    phone: string;
    target_date: string;
    dry_run: boolean;
    arrival_time?: string;
    seat_override?: string[];
    strict_seats?: boolean;
    auto_open_payment?: boolean;
    stop_siblings_on_win?: boolean;
  }) => req<BookingJob>('/api/jobs', { method: 'POST', body: JSON.stringify(payload) }),
  createBatchJobs: (payload: {
    shop: string;
    account_ids: string[];
    name: string;
    person: number;
    phone: string;
    target_date: string;
    dry_run: boolean;
    arrival_time?: string;
    seat_override?: string[];
    strict_seats?: boolean;
    auto_open_payment?: boolean;
    stop_siblings_on_win?: boolean;
  }) => req<{ group_id: string | null; jobs: BookingJob[] }>('/api/jobs/batch', { method: 'POST', body: JSON.stringify(payload) }),
  editJob: (
    jobId: string,
    payload: {
      account_id?: string;
      name?: string;
      person?: number;
      phone?: string;
      target_date?: string;
      arrival_time?: string;
      seat_override?: string[];
      strict_seats?: boolean;
      auto_open_payment?: boolean;
    }
  ) =>
    req<BookingJob>(`/api/jobs/${encodeURIComponent(jobId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  retryJob: (jobId: string) =>
    req<BookingJob>(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: 'POST' }),
  cancelJob: (jobId: string) =>
    req<{ cancelled: boolean }>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),
  deleteJob: (jobId: string) =>
    req<{ deleted: boolean }>(`/api/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE' }),
  getPresets: (shop?: string) =>
    req<{ presets: BookingPreset[] }>(
      shop ? `/api/presets?shop=${encodeURIComponent(shop)}` : '/api/presets'
    ),
  createPreset: (payload: {
    name: string;
    shop: string;
    account_ids: string[];
    guest_name: string;
    person: number;
    phone: string;
    arrival_time?: string | null;
    seat_mode: 'auto' | 'manual';
    seat_override: string[];
    strict_seats: boolean;
    stop_siblings_on_win: boolean;
    auto_open_payment: boolean;
  }) => req<BookingPreset>('/api/presets', { method: 'POST', body: JSON.stringify(payload) }),
  deletePreset: (presetId: string) =>
    req<{ deleted: boolean }>(`/api/presets/${encodeURIComponent(presetId)}`, { method: 'DELETE' }),
  getHistory: () => req<{ items: HistoryItem[] }>('/api/history'),
  deleteHistory: (index: number, meta?: { booked_at?: string; order_id?: string | null }) => {
    const params = new URLSearchParams();
    if (meta?.booked_at) params.set('booked_at', meta.booked_at);
    if (meta?.order_id) params.set('order_id', meta.order_id);
    const qs = params.toString();
    return req<{ items: HistoryItem[] }>(`/api/history/${index}${qs ? `?${qs}` : ''}`, { method: 'DELETE' });
  },
  openPayment: (payload: { shop: string; url: string; order_id?: string | null; account_id?: string | null }) =>
    req<{ opened: boolean; already_open?: boolean; used_session: boolean; account_id?: string; url: string }>(
      '/api/payments/open',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  getTelegram: () => req<TelegramStatus>('/api/telegram'),
  saveTelegramConfig: (payload: { bot_token?: string; chat_id?: string; enabled?: boolean }) =>
    req<TelegramStatus>('/api/telegram/config', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  detectTelegramChatId: () =>
    req<{
      ok: boolean;
      found: boolean;
      chat_id?: string;
      chat_label?: string;
      bot_username?: string;
      message: string;
      status?: TelegramStatus;
    }>('/api/telegram/detect', { method: 'POST' }),
  testTelegram: () => req<{ ok: boolean; status: TelegramStatus }>('/api/telegram/test', { method: 'POST' }),
};
