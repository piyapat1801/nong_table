import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
import type { ShopDateOption, ShopInfo } from '@/types';

const DAYS_TH = ['จ.', 'อ.', 'พ.', 'พฤ.', 'ศ.', 'ส.', 'อา.'];
const DAYS_FULL_TH = ['จันทร์', 'อังคาร', 'พุธ', 'พฤหัส', 'ศุกร์', 'เสาร์', 'อาทิตย์'];
const MONTHS_TH = ['', 'ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.'];

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function isBigSeat(name: string): boolean {
  const u = name.toUpperCase();
  return u.startsWith('LL') || u.startsWith('RR') || u.startsWith('VV');
}

export function seatsCapacity(seatNames: string[]): number {
  if (!seatNames.length) return 0;
  const nBig = seatNames.filter(isBigSeat).length;
  const nSmall = seatNames.length - nBig;
  if (nBig === 0) {
    return nSmall === 1 ? 4 : 6 + 3 * (nSmall - 2);
  }
  return 6 * nBig + 3 * nSmall;
}

export function formatBangkokClock(ms: number): string {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Bangkok',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(new Date(ms));
}

export function formatCountdown(targetIso: string, nowMs: number): string {
  const diff = Math.max(0, Math.floor((new Date(targetIso).getTime() - nowMs) / 1000));
  const days = Math.floor(diff / 86400);
  const rem = diff % 86400;
  const h = Math.floor(rem / 3600);
  const m = Math.floor((rem % 3600) / 60);
  const s = rem % 60;
  const hms = [h, m, s].map(n => String(n).padStart(2, '0')).join(':');
  return days > 0 ? `${days} วัน ${hms}` : hms;
}

export function getBangkokDateStr(nowMs: number, offsetDays = 0): string {
  const bkkMs = nowMs + 7 * 3600 * 1000 + offsetDays * 86400 * 1000;
  const d = new Date(bkkMs);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, '0');
  const day = String(d.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function formatBangkokDateTime(iso: string): string {
  const ms = new Date(iso).getTime();
  if (Number.isNaN(ms)) return iso;
  const bkk = new Date(ms + 7 * 3600 * 1000);
  const pyW = (bkk.getUTCDay() + 6) % 7;
  const day = bkk.getUTCDate();
  const month = MONTHS_TH[bkk.getUTCMonth() + 1];
  const hh = String(bkk.getUTCHours()).padStart(2, '0');
  const mm = String(bkk.getUTCMinutes()).padStart(2, '0');
  return `${DAYS_TH[pyW]} ${day} ${month} ${hh}:${mm} น.`;
}

export function computeShopDateOption(
  dateStr: string,
  shop: ShopInfo,
  nowMs: number
): ShopDateOption | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr);
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  const targetUtc = new Date(Date.UTC(y, mo - 1, d));
  if (
    targetUtc.getUTCFullYear() !== y ||
    targetUtc.getUTCMonth() !== mo - 1 ||
    targetUtc.getUTCDate() !== d
  ) {
    return null;
  }
  const pyW = (targetUtc.getUTCDay() + 6) % 7;
  const openUtc = new Date(Date.UTC(y, mo - 1, d - shop.timing.advance_days));
  const openY = openUtc.getUTCFullYear();
  const openM = String(openUtc.getUTCMonth() + 1).padStart(2, '0');
  const openD = String(openUtc.getUTCDate()).padStart(2, '0');
  const openH = String(shop.timing.open_hour).padStart(2, '0');
  const openMin = String(shop.timing.open_minute).padStart(2, '0');
  const fireAt = `${openY}-${openM}-${openD}T${openH}:${openMin}:00+07:00`;
  const alreadyOpen = nowMs >= new Date(fireAt).getTime();
  const isWeekend = pyW === 4 || pyW === 5;
  const sr = shop.seat_rules;
  const maxTables = sr
    ? isWeekend
      ? (sr.max_tables_weekend ?? 3)
      : (sr.max_tables_weekday ?? 5)
    : null;

  return {
    date: dateStr,
    day: d,
    weekday: DAYS_TH[pyW],
    month: MONTHS_TH[mo],
    short_label: `${DAYS_TH[pyW]} ${d} ${MONTHS_TH[mo]}`,
    full_label: `${DAYS_FULL_TH[pyW]}ที่ ${d} ${MONTHS_TH[mo]} ${y + 543}`,
    fire_at: fireAt,
    already_open: alreadyOpen,
    is_weekend: isWeekend,
    max_tables: maxTables,
  };
}

export function normalizePhoneDigits(phone: string): string {
  return phone.replace(/[\s-]/g, '').trim();
}

export function isValidThaiPhone(phone: string): boolean {
  const digits = normalizePhoneDigits(phone);
  return /^0\d{8,9}$/.test(digits);
}

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}
