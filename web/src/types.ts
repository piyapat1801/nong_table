export interface ShopTiming {
  open_hour: number;
  open_minute: number;
  advance_days: number;
  select_days: number;
  prewarm_secs: number;
  fire_margin_ms: number;
  rtt_lead: boolean;
  resync_before_secs: number;
  block_assets: boolean;
  burst_offsets_ms: number[];
}

export interface ClockTelemetry {
  offset: number;
  rtt_ms: number;
  min_rtt_ms: number;
  uncertainty_ms: number;
  lead_ms: number;
  edges: number;
  source: string;
}

export interface ShopSession {
  exists: boolean;
  file: string;
  updated_at: string | null;
  valid: boolean | null;
  checked_at: string | null;
  login_active: boolean;
}

export interface ShopDateOption {
  date: string;
  day: number;
  weekday: string;
  month: string;
  short_label: string;
  full_label: string;
  fire_at: string;
  already_open: boolean;
  is_weekend: boolean;
  max_tables: number | null;
}

export interface ArrivalPlanOption {
  time: string;
  label: string;
}

export interface ShopAccount {
  id: string;
  label: string;
  default_phone: string;
  created_at?: string;
  session: ShopSession;
}

export interface ShopInfo {
  slug: string;
  name: string;
  driver: string;
  booking_url: string;
  timing: ShopTiming;
  defaults: { phone?: string; arrival_time?: string };
  parallel_shots: number;
  max_retries: number;
  has_seatmap: boolean;
  arrival_plans: ArrivalPlanOption[];
  seat_rules?: { max_tables_weekend?: number; max_tables_weekday?: number } | null;
  session: ShopSession;
  accounts: ShopAccount[];
  has_any_session?: boolean;
  dates: ShopDateOption[];
}

export interface BookingPreset {
  id: string;
  name: string;
  shop: string;
  account_ids: string[];
  guest_name: string;
  person: number;
  phone: string;
  arrival_time: string | null;
  seat_mode: 'auto' | 'manual';
  seat_override: string[];
  strict_seats: boolean;
  stop_siblings_on_win: boolean;
  auto_open_payment: boolean;
  created_at: string;
}

export interface SeatItem {
  id: string;
  name: string;
  x: number;
  y: number;
  w: number;
  h: number;
  rotation: number;
  shape: string;
  price: number;
  groupId: string | null;
  groupOrder: number;
  available: boolean;
}

export interface SeatMapResponse {
  date: string;
  person: number;
  is_weekend: boolean;
  max_tables: number;
  total_seats: number;
  available_seats: number;
  floor_image: string;
  seats: SeatItem[];
  plans: Array<{ label: string; value: string; time?: string; price?: number }>;
  recommended: {
    names: string[];
    seat_ids: string[];
    capacity: number;
    tier: string;
  } | null;
  recommended_error: string | null;
  fetched_at: string;
  cached?: boolean;
}

export type SseConnectionState = 'connecting' | 'connected' | 'reconnecting';

export type JobStatus =
  | 'queued'
  | 'countdown'
  | 'prewarming'
  | 'waiting_fire'
  | 'shooting'
  | 'success'
  | 'failed'
  | 'cancelled';

export interface JobLogLine {
  ts: string;
  level: string;
  msg: string;
}

export interface BookingJob {
  id: string;
  shop: string;
  shop_name: string;
  account_id?: string;
  account_label?: string;
  group_id?: string | null;
  stop_siblings_on_win?: boolean;
  name: string;
  person: number;
  phone: string;
  target_date: string;
  target_date_label: string;
  dry_run: boolean;
  auto_open_payment?: boolean;
  options: { arrival_time?: string; seat_override?: string[]; strict_seats?: boolean };
  status: JobStatus;
  fire_at: string;
  prewarm_at: string;
  already_open: boolean;
  restored?: boolean;
  session_warning?: string | null;
  server_offset: number | null;
  clock?: ClockTelemetry | null;
  created_at: string;
  finished_at: string | null;
  result: {
    dry_run?: boolean;
    order_id?: string;
    url?: string | null;
    price?: number;
    seats?: string[] | null;
    cascade_preview?: string[][];
    ms?: number;
    tablePlan?: string;
    clock?: ClockTelemetry;
    fire_jitter_ms?: number;
    telemetry?: {
      hold_ms?: number;
      call_ms?: number;
      cascade_attempts?: number;
      handoff_used?: boolean;
      shoot_ms?: number;
      shots_sent?: number;
    };
  } | null;
  error: string | null;
  logs: JobLogLine[];
}

export type JobUpdateEvent = Omit<BookingJob, 'logs'> & {
  logs?: JobLogLine[];
  log_count?: number;
};

export interface HistoryItem {
  index: number;
  booked_at: string;
  shop?: string;
  account_id?: string;
  account_label?: string;
  order_id?: string;
  url?: string | null;
  name: string;
  person: number;
  date: string;
  tablePlan?: string | null;
  seats?: string[];
  ms?: number;
  fire_jitter_ms?: number;
  clock?: {
    offset?: number | null;
    rtt_ms?: number | null;
    uncertainty_ms?: number | null;
  };
  telemetry?: {
    hold_ms?: number;
    shoot_ms?: number;
    call_ms?: number;
    cascade_attempts?: number;
  };
}

export interface TelegramStatus {
  has_token: boolean;
  token_masked: string;
  chat_id: string;
  enabled: boolean;
  configured: boolean;
  bot_name: string | null;
  bot_username: string | null;
}
