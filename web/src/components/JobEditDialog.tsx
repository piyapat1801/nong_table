import React, { useEffect, useState } from 'react';
import { Save } from 'lucide-react';
import type { BookingJob, ShopInfo } from '@/types';
import { getBangkokDateStr } from '@/lib/utils';
import { Button, Dialog, Input } from './ui';

export interface JobEditDialogProps {
  open: boolean;
  job: BookingJob | null;
  shop: ShopInfo | null;
  saving: boolean;
  onClose: () => void;
  onSave: (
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
  ) => Promise<void>;
}

export const JobEditDialog: React.FC<JobEditDialogProps> = ({
  open,
  job,
  shop,
  saving,
  onClose,
  onSave,
}) => {
  const [accountId, setAccountId] = useState('default');
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [person, setPerson] = useState(4);
  const [targetDate, setTargetDate] = useState('');
  const [arrivalTime, setArrivalTime] = useState('');
  const [seatsText, setSeatsText] = useState('');
  const [strictSeats, setStrictSeats] = useState(false);
  const [autoOpenPayment, setAutoOpenPayment] = useState(true);

  useEffect(() => {
    if (!job || !open) return;
    const accs = shop?.accounts || [];
    const rawAcc = job.account_id || 'default';
    const validAcc = accs.some(a => a.id === rawAcc)
      ? rawAcc
      : (accs.find(a => a.session.exists)?.id || accs[0]?.id || 'default');
    setAccountId(validAcc);
    setName(job.name || '');
    setPhone(job.phone || '');
    setPerson(job.person || 4);
    setTargetDate(job.target_date || '');
    const defaultArrival = shop?.arrival_plans?.[0]?.time || '';
    setArrivalTime(job.options?.arrival_time || defaultArrival);
    setSeatsText((job.options?.seat_override || []).join(', '));
    setStrictSeats(Boolean(job.options?.strict_seats));
    setAutoOpenPayment(job.auto_open_payment !== false);
    // Re-initialize only when dialog opens or switches to a different job id
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.id, open]);

  if (!job) return null;

  const isEditable = job.status === 'queued' || job.status === 'countdown';
  const accounts = shop?.accounts || [];
  const arrivalPlans = shop?.arrival_plans || [];
  const minDate = getBangkokDateStr(Date.now(), 0);
  const maxDate = getBangkokDateStr(Date.now(), 90);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isEditable) return;
    const seats = seatsText
      .split(/[,\s]+/)
      .map(s => s.trim().toUpperCase())
      .filter(Boolean);
    await onSave(job.id, {
      account_id: accountId,
      name: name.trim(),
      person,
      phone: phone.trim(),
      target_date: targetDate,
      arrival_time: arrivalPlans.length > 0 ? arrivalTime : undefined,
      seat_override: shop?.has_seatmap ? seats : undefined,
      strict_seats: shop?.has_seatmap ? strictSeats && seats.length > 0 : undefined,
      auto_open_payment: autoOpenPayment,
    });
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`แก้ไขคิวจอง #${job.id}`}
      subtitle={`${job.shop_name} · ยกเลิก timer เก่าและตั้งเวลาใหม่ให้อัตโนมัติ`}
    >
      <form onSubmit={handleSubmit} className="space-y-3 text-xs">
        {!isEditable && (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
            งานนี้เปลี่ยนสถานะเป็น <strong className="font-mono">{job.status}</strong> แล้ว จึงไม่สามารถบันทึกการแก้ไขได้
          </div>
        )}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-muted-foreground">วันที่จอง</label>
            <input
              type="date"
              required
              min={minDate}
              max={maxDate}
              value={targetDate}
              onChange={e => setTargetDate(e.target.value)}
              className="h-9 w-full rounded-md border border-border bg-background px-2.5 font-mono text-xs text-foreground [color-scheme:dark] focus:border-primary focus:outline-none"
            />
          </div>

          {accounts.length > 0 && (
            <div>
              <label className="mb-1 block text-muted-foreground">บัญชีที่ใช้ยิง</label>
              <select
                value={accountId}
                onChange={e => setAccountId(e.target.value)}
                className="h-9 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus:border-primary focus:outline-none"
              >
                {accounts.map(acc => (
                  <option key={acc.id} value={acc.id} disabled={!acc.session.exists}>
                    {acc.label}
                    {!acc.session.exists ? ' (ยังไม่ Login)' : ''}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label className="mb-1 block text-muted-foreground">ชื่อผู้จอง</label>
            <Input
              value={name}
              onChange={e => setName(e.target.value)}
              placeholder="เว้นว่าง = สุ่มใหม่"
            />
          </div>
          <div>
            <label className="mb-1 block text-muted-foreground">เบอร์โทร</label>
            <Input
              required
              value={phone}
              onChange={e => setPhone(e.target.value)}
              placeholder="0XXXXXXXXX"
            />
          </div>
          <div>
            <label className="mb-1 block text-muted-foreground">จำนวนคน (1–30)</label>
            <Input
              type="number"
              min={1}
              max={30}
              value={person}
              onChange={e => setPerson(Math.min(30, Math.max(1, Number(e.target.value) || 1)))}
              className="font-mono"
            />
          </div>
        </div>

        {arrivalPlans.length > 0 && (
          <div>
            <label className="mb-1 block text-muted-foreground">รอบเวลารับโต๊ะ</label>
            <select
              value={arrivalTime}
              onChange={e => setArrivalTime(e.target.value)}
              className="h-9 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus:border-primary focus:outline-none"
            >
              {arrivalPlans.map(ap => (
                <option key={ap.time} value={ap.time}>
                  {ap.label}
                </option>
              ))}
            </select>
          </div>
        )}

        {shop?.has_seatmap && (
          <div className="space-y-2 rounded-md border border-border bg-background/50 p-2.5">
            <div>
              <label className="mb-1 block text-muted-foreground">
                ระบุเลขโต๊ะ (คั่นด้วยจุลภาค เช่น RR1, RR2 — เว้นว่าง = อัตโนมัติ)
              </label>
              <Input
                value={seatsText}
                onChange={e => setSeatsText(e.target.value)}
                placeholder="อัตโนมัติหน้าเวที"
                className="font-mono"
              />
            </div>
            {seatsText.trim() && (
              <label className="flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
                <input
                  type="checkbox"
                  checked={strictSeats}
                  onChange={e => setStrictSeats(e.target.checked)}
                  className="h-3.5 w-3.5 accent-primary"
                />
                <span>เอาเฉพาะโต๊ะที่ระบุเท่านั้น (strict)</span>
              </label>
            )}
          </div>
        )}

        <label className="flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
          <input
            type="checkbox"
            checked={autoOpenPayment}
            onChange={e => setAutoOpenPayment(e.target.checked)}
            className="h-3.5 w-3.5 accent-emerald-500"
          />
          <span>เปิดหน้าชำระเงินด้วย Session บัญชีนี้ให้อัตโนมัติเมื่อจองติด</span>
        </label>

        <div className="flex justify-end gap-2 border-t border-border pt-3">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            ยกเลิก
          </Button>
          <Button type="submit" size="sm" disabled={saving || !isEditable || !phone.trim() || !targetDate}>
            <Save className="h-3.5 w-3.5" />
            <span>{saving ? 'กำลังบันทึก...' : 'บันทึกการแก้ไข'}</span>
          </Button>
        </div>
      </form>
    </Dialog>
  );
};
