import React from 'react';
import {
  Calendar,
  CreditCard,
  Dice5,
  Minus,
  Plus,
  ShieldCheck,
  Users,
} from 'lucide-react';
import type { ShopDateOption, ShopInfo } from '@/types';
import { LiveCountdown } from '@/hooks/useNow';
import {
  cn,
  formatBangkokDateTime,
  isValidThaiPhone,
} from '@/lib/utils';
import { Button, Input } from './ui';

const QUICK_PERSONS = [2, 4, 6, 8, 10, 12, 15];

export interface BookingComposerProps {
  activeShop: ShopInfo;
  selectedAccountIds: string[];
  stopSiblingsOnWin: boolean;
  liveShopDates: ShopDateOption[];
  selectedDate: string;
  selectedDateObj: ShopDateOption | null;
  isCustomDate: boolean;
  minCalendarDate: string;
  maxCalendarDate: string;
  openTimeStr: string;
  guestName: string;
  randomNames: string[];
  phone: string;
  person: number;
  arrivalTime: string;
  autoOpenPayment: boolean;
  onToggleAccount: (accountId: string) => void;
  onOpenAccounts: () => void;
  onStopSiblingsChange: (v: boolean) => void;
  onSelectDate: (dateStr: string) => void;
  onGuestNameChange: (v: string) => void;
  onPhoneChange: (v: string) => void;
  onPersonChange: (n: number) => void;
  onArrivalTimeChange: (t: string) => void;
  onAutoOpenPaymentChange: (v: boolean) => void;
}

export const BookingComposer: React.FC<BookingComposerProps> = ({
  activeShop,
  selectedAccountIds,
  stopSiblingsOnWin,
  liveShopDates,
  selectedDate,
  selectedDateObj,
  isCustomDate,
  minCalendarDate,
  maxCalendarDate,
  openTimeStr,
  guestName,
  randomNames,
  phone,
  person,
  arrivalTime,
  autoOpenPayment,
  onToggleAccount,
  onOpenAccounts,
  onStopSiblingsChange,
  onSelectDate,
  onGuestNameChange,
  onPhoneChange,
  onPersonChange,
  onArrivalTimeChange,
  onAutoOpenPaymentChange,
}) => {
  return (
    <div className="space-y-4 rounded-lg border border-border bg-card p-4">
      {/* Multi-account selector */}
      <div className="rounded-md border border-border/80 bg-background/50 p-2.5">
        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Users className="h-3.5 w-3.5 text-blue-400" />
            <span>บัญชีที่ใช้ยิง ({selectedAccountIds.length} บัญชี)</span>
          </span>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="h-6 px-2 text-[11px]"
            onClick={onOpenAccounts}
          >
            + จัดการ / เพิ่มบัญชี
          </Button>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {(activeShop.accounts || []).map(acc => {
            const checked = selectedAccountIds.includes(acc.id);
            return (
              <button
                key={acc.id}
                type="button"
                onClick={() => onToggleAccount(acc.id)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs transition-colors',
                  checked
                    ? 'border-primary bg-primary/15 font-medium text-foreground'
                    : 'border-border bg-card text-muted-foreground hover:text-foreground',
                  !acc.session.exists && 'opacity-70'
                )}
              >
                <span
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    acc.session.valid === true
                      ? 'bg-emerald-500'
                      : acc.session.valid === false || !acc.session.exists
                        ? 'bg-red-500'
                        : 'bg-amber-400'
                  )}
                />
                <span>{acc.label}</span>
                {!acc.session.exists ? (
                  <span className="text-[10px] text-red-400">(ยังไม่ Login)</span>
                ) : acc.session.valid === false ? (
                  <span className="text-[10px] text-red-400">(หมดอายุ)</span>
                ) : null}
              </button>
            );
          })}
        </div>
        {selectedAccountIds.length >= 2 && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-2 text-[11px]">
            <div className="flex items-center gap-1.5 text-zinc-300">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
              <span>โหมดยิงพร้อมกัน {selectedAccountIds.length} บัญชี:</span>
            </div>
            <div className="inline-flex rounded border border-border bg-card p-0.5">
              <button
                type="button"
                onClick={() => onStopSiblingsChange(true)}
                className={cn(
                  'rounded px-2 py-0.5 transition-colors',
                  stopSiblingsOnWin
                    ? 'bg-emerald-600/25 font-medium text-emerald-300'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                หยุด retry เมื่อมีบัญชีติด
              </button>
              <button
                type="button"
                onClick={() => onStopSiblingsChange(false)}
                className={cn(
                  'rounded px-2 py-0.5 transition-colors',
                  !stopSiblingsOnWin
                    ? 'bg-blue-600/25 font-medium text-blue-300'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                ยิงอิสระทุกบัญชี
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Date Picker Strip */}
      <div>
        <div className="mb-2 flex items-center justify-between gap-2">
          <label className="text-xs font-medium text-muted-foreground">
            เลือกวันที่ต้องการจอง
          </label>
          {selectedDateObj && (
            <span className="font-mono text-[11px] text-muted-foreground">
              {selectedDateObj.already_open
                ? 'เปิดจองแล้ว (ยิงได้ทันที)'
                : `เปิดจอง ${selectedDateObj.fire_at.slice(0, 16).replace('T', ' ')} น.`}
            </span>
          )}
        </div>
        <div className="grid grid-cols-4 gap-1.5 sm:grid-cols-7">
          {liveShopDates.map(d => {
            const isSel = d.date === selectedDate;
            return (
              <button
                key={d.date}
                type="button"
                onClick={() => onSelectDate(d.date)}
                className={cn(
                  'flex flex-col items-center rounded-md border px-2 py-2 text-center transition-colors',
                  isSel
                    ? 'border-primary bg-primary/15 text-foreground shadow-sm'
                    : 'border-border bg-background/60 text-muted-foreground hover:border-zinc-600 hover:text-foreground'
                )}
              >
                <span className="text-[11px]">{d.weekday}</span>
                <span className="font-mono text-base font-semibold leading-tight text-foreground">
                  {d.day}
                </span>
                <span className="text-[10px]">{d.month}</span>
                <span
                  className={cn(
                    'mt-1 rounded px-1 py-0.5 text-[9px] font-medium',
                    d.already_open
                      ? 'bg-emerald-500/15 text-emerald-400'
                      : 'bg-blue-500/15 text-blue-400'
                  )}
                >
                  {d.already_open ? 'เปิดแล้ว' : `เปิด ${openTimeStr}`}
                </span>
              </button>
            );
          })}
        </div>

        {/* Custom Far-Future Calendar Picker */}
        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-background/50 px-3 py-2">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Calendar className="h-3.5 w-3.5 shrink-0 text-blue-400" />
            <span>เลือกวันอื่นจากปฏิทิน (ล่วงหน้าสูงสุด 90 วัน)</span>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="date"
              aria-label="เลือกวันอื่นจากปฏิทิน"
              min={minCalendarDate}
              max={maxCalendarDate}
              value={selectedDate}
              onChange={e => {
                const val = e.target.value;
                if (!val) return;
                onSelectDate(val);
              }}
              className="h-8 rounded-md border border-border bg-card px-2.5 font-mono text-xs text-foreground [color-scheme:dark] focus:border-primary focus:outline-none"
            />
            {isCustomDate && liveShopDates.length > 0 && (
              <Button
                type="button"
                variant="ghost"
                size="xs"
                onClick={() => {
                  const nextSnipe = liveShopDates.find(d => !d.already_open);
                  onSelectDate(nextSnipe ? nextSnipe.date : liveShopDates[0].date);
                }}
              >
                กลับ 7 วันใกล้สุด
              </Button>
            )}
          </div>
        </div>

        {isCustomDate && selectedDateObj && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-blue-500/30 bg-blue-500/10 px-3 py-2 text-xs">
            <div className="space-y-0.5">
              <div className="font-medium text-blue-200">
                วันที่เลือก: {selectedDateObj.full_label}
              </div>
              <div className="text-[11px] text-blue-200/80">
                {selectedDateObj.already_open
                  ? 'วันนี้เปิดจองแล้ว — กดยิงจองได้ทันที'
                  : `จะเปิดจอง ${formatBangkokDateTime(selectedDateObj.fire_at)} · บอทจะบันทึกคิวลงไฟล์และนับถอยหลังรออัตโนมัติ`}
              </div>
            </div>
            {!selectedDateObj.already_open && (
              <span className="rounded border border-blue-400/30 bg-background/70 px-2 py-1 font-mono text-[11px] font-semibold tabular-nums text-blue-300">
                <LiveCountdown fireAt={selectedDateObj.fire_at} prefix="อีก " />
              </span>
            )}
          </div>
        )}
      </div>

      {/* Name + Phone + Guests */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            ชื่อผู้จอง (เว้นว่าง = สุ่ม)
          </label>
          <div className="flex gap-1.5">
            <Input
              value={guestName}
              onChange={e => onGuestNameChange(e.target.value)}
              placeholder="สุ่มชื่ออัตโนมัติ"
            />
            <Button
              variant="outline"
              size="icon"
              className="h-9 w-9 shrink-0"
              title="สุ่มชื่อ"
              onClick={() => {
                if (randomNames.length > 0) {
                  onGuestNameChange(randomNames[Math.floor(Math.random() * randomNames.length)]);
                }
              }}
            >
              <Dice5 className="h-4 w-4" />
            </Button>
          </div>
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            เบอร์โทรศัพท์
          </label>
          <Input
            value={phone}
            onChange={e => onPhoneChange(e.target.value)}
            placeholder="0XXXXXXXXX"
            className={cn(
              phone.trim().length > 0 && !isValidThaiPhone(phone) && 'border-amber-500/60'
            )}
          />
          {phone.trim().length > 0 && !isValidThaiPhone(phone) && (
            <p className="mt-1 text-[10.5px] text-amber-400">
              ควรขึ้นต้นด้วย 0 ยาว 9–10 หลัก
            </p>
          )}
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            จำนวนคน (1–30)
          </label>
          <div className="flex items-center gap-1.5">
            <Button
              variant="outline"
              size="icon"
              className="h-9 w-9 shrink-0"
              onClick={() => onPersonChange(Math.max(1, person - 1))}
            >
              <Minus className="h-3.5 w-3.5" />
            </Button>
            <Input
              type="number"
              min={1}
              max={30}
              value={person}
              onChange={e => onPersonChange(Math.min(30, Math.max(1, Number(e.target.value) || 1)))}
              className="text-center font-mono font-semibold"
            />
            <Button
              variant="outline"
              size="icon"
              className="h-9 w-9 shrink-0"
              onClick={() => onPersonChange(Math.min(30, person + 1))}
            >
              <Plus className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      </div>

      {/* Quick Guest Chips */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-[11px] text-muted-foreground">เลือกเร็ว:</span>
        {QUICK_PERSONS.map(n => (
          <button
            key={n}
            type="button"
            onClick={() => onPersonChange(n)}
            className={cn(
              'rounded border px-2 py-0.5 font-mono text-xs transition-colors',
              person === n
                ? 'border-primary bg-primary/20 font-semibold text-blue-300'
                : 'border-border bg-background text-muted-foreground hover:text-foreground'
            )}
          >
            {n} คน
          </button>
        ))}
      </div>

      {/* Arrival Time Plans (PRAAO) */}
      {activeShop.arrival_plans.length > 0 && (
        <div className="border-t border-border pt-3">
          <label className="mb-2 block text-xs font-medium text-muted-foreground">
            รอบเวลารับโต๊ะ
          </label>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {activeShop.arrival_plans.map(ap => {
              const active = arrivalTime === ap.time;
              return (
                <button
                  key={ap.time}
                  type="button"
                  onClick={() => onArrivalTimeChange(ap.time)}
                  className={cn(
                    'rounded-md border px-3 py-2 text-left text-xs transition-colors',
                    active
                      ? 'border-primary bg-primary/15 font-medium text-foreground'
                      : 'border-border bg-background/60 text-muted-foreground hover:text-foreground'
                  )}
                >
                  {ap.label}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Auto-open Payment Browser Toggle */}
      <div className="border-t border-border pt-3">
        <label className="flex cursor-pointer items-center justify-between gap-3 rounded-md border border-border/80 bg-background/50 px-3 py-2 text-xs transition-colors hover:border-zinc-600">
          <div className="flex items-center gap-2 min-w-0">
            <CreditCard className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
            <div className="min-w-0">
              <div className="font-medium text-foreground">
                เปิดหน้าจ่ายเงินด้วย Session บอทอัตโนมัติเมื่อจองติด
              </div>
              <div className="text-[11px] text-muted-foreground">
                เด้งหน้าต่างชำระเงินพร้อม LINE Session เดิมทันที ไม่ต้องล็อกอินใหม่ (ยังกดเปิดเองทีหลังได้)
              </div>
            </div>
          </div>
          <input
            type="checkbox"
            checked={autoOpenPayment}
            onChange={e => onAutoOpenPaymentChange(e.target.checked)}
            className="h-4 w-4 shrink-0 accent-emerald-500"
          />
        </label>
      </div>
    </div>
  );
};
