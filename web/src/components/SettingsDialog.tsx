import React, { useEffect, useState } from 'react';
import type { ShopInfo } from '@/types';
import { isValidThaiPhone } from '@/lib/utils';
import { Button, Dialog, Input } from './ui';

export interface SettingsDialogProps {
  open: boolean;
  shop: ShopInfo | null;
  saving: boolean;
  onClose: () => void;
  onSave: (patch: {
    phone: string;
    prewarm_secs: number;
    fire_margin_ms: number;
    parallel_shots: number;
    max_retries: number;
    rtt_lead: boolean;
    block_assets: boolean;
    resync_before_secs: number;
    burst_offsets_ms: number[];
  }) => void;
}

export const SettingsDialog: React.FC<SettingsDialogProps> = ({
  open,
  shop,
  saving,
  onClose,
  onSave,
}) => {
  const [phone, setPhone] = useState('');
  const [prewarmSecs, setPrewarmSecs] = useState('90');
  const [marginMs, setMarginMs] = useState('10');
  const [parallelShots, setParallelShots] = useState('1');
  const [maxRetries, setMaxRetries] = useState('3');
  const [rttLead, setRttLead] = useState(true);
  const [blockAssets, setBlockAssets] = useState(true);
  const [resyncBeforeSecs, setResyncBeforeSecs] = useState('12');
  const [burstText, setBurstText] = useState('-15, 10, 40, 80');

  useEffect(() => {
    if (!open || !shop) return;
    setPhone(shop.defaults.phone || '');
    setPrewarmSecs(String(shop.timing.prewarm_secs));
    setMarginMs(String(shop.timing.fire_margin_ms));
    setParallelShots(String(shop.parallel_shots));
    setMaxRetries(String(shop.max_retries));
    setRttLead(shop.timing.rtt_lead ?? true);
    setBlockAssets(shop.timing.block_assets ?? true);
    setResyncBeforeSecs(String(shop.timing.resync_before_secs ?? 12));
    const burst = shop.timing.burst_offsets_ms?.length ? shop.timing.burst_offsets_ms : [0];
    setBurstText(burst.join(', '));
    // Only reset form when dialog opens or active shop changes (not on background SSE session_update)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, shop?.slug]);

  if (!shop) return null;

  const parseBurst = (txt: string): number[] => {
    const nums = txt
      .split(/[,\s]+/)
      .filter(Boolean)
      .map(s => Number(s.trim()))
      .filter(n => Number.isFinite(n))
      .slice(0, 8)
      .map(n => Math.max(-500, Math.min(2000, Math.round(n))));
    return nums.length > 0 ? nums.sort((a, b) => a - b) : [0];
  };

  const clampInt = (raw: string, min: number, max: number, fallback: number): number => {
    const n = Number(raw);
    if (!raw.trim() || !Number.isFinite(n)) return fallback;
    return Math.max(min, Math.min(max, Math.round(n)));
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`ตั้งค่า — ${shop.name}`}
      subtitle={`บันทึกตรงลงไฟล์ shops/${shop.slug}.json`}
    >
      <form
        className="space-y-3.5"
        onSubmit={e => {
          e.preventDefault();
          onSave({
            phone,
            prewarm_secs: clampInt(prewarmSecs, 10, 600, shop.timing.prewarm_secs || 90),
            fire_margin_ms: clampInt(marginMs, -200, 5000, shop.timing.fire_margin_ms ?? 10),
            parallel_shots: clampInt(parallelShots, 1, 5, shop.parallel_shots || 1),
            max_retries: clampInt(maxRetries, 1, 10, shop.max_retries || 3),
            rtt_lead: rttLead,
            block_assets: blockAssets,
            resync_before_secs: clampInt(resyncBeforeSecs, 4, 60, shop.timing.resync_before_secs ?? 12),
            burst_offsets_ms: parseBurst(burstText),
          });
        }}
      >
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            เบอร์โทรเริ่มต้น (Default Phone)
          </label>
          <Input value={phone} onChange={e => setPhone(e.target.value)} placeholder="0XXXXXXXXX" />
          {phone.trim().length > 0 && !isValidThaiPhone(phone) && (
            <p className="mt-1 text-[11px] text-amber-400">
              รูปแบบเบอร์โทรควรขึ้นต้นด้วย 0 และยาว 9–10 หลัก
            </p>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Pre-warm ล่วงหน้า (วินาที)
            </label>
            <Input
              type="number"
              min={10}
              max={600}
              value={prewarmSecs}
              onChange={e => setPrewarmSecs(e.target.value)}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Fire Margin (ms)
            </label>
            <Input
              type="number"
              min={-200}
              max={5000}
              value={marginMs}
              onChange={e => setMarginMs(e.target.value)}
            />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Parallel Shots
            </label>
            <Input
              type="number"
              min={1}
              max={5}
              value={parallelShots}
              onChange={e => setParallelShots(e.target.value)}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Max Retries
            </label>
            <Input
              type="number"
              min={1}
              max={10}
              value={maxRetries}
              onChange={e => setMaxRetries(e.target.value)}
            />
          </div>
        </div>

        <div className="rounded-md border border-border bg-background/50 p-3 space-y-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-blue-400">
            ⚡ Speed Engine
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label className="mb-1 block text-xs font-medium text-muted-foreground">
                Smart Staggered Burst Offsets (ms คร่อมเวลาเปิด)
              </label>
              <Input
                value={burstText}
                onChange={e => setBurstText(e.target.value)}
                placeholder="-15, 10, 40, 80"
                className="font-mono text-xs"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">
                Re-sync ก่อนยิง (วิ)
              </label>
              <Input
                type="number"
                min={4}
                max={60}
                value={resyncBeforeSecs}
                onChange={e => setResyncBeforeSecs(e.target.value)}
                aria-label="Re-sync ก่อนยิง (วินาที)"
                className="font-mono text-xs"
              />
            </div>
          </div>
          <p className="-mt-1 text-[10.5px] text-muted-foreground">
            คั่น Burst ด้วยจุลภาคสูงสุด 8 ค่า เช่น <code className="text-zinc-300">-15, 10, 40, 80</code> · Re-sync วัดเวลาเซิร์ฟเวอร์ซ้ำก่อนยิง (4–60 วิ)
          </p>

          <label className="flex cursor-pointer items-center justify-between gap-2 text-xs">
            <span className="text-foreground">
              ชดเชย RTT ขาไป (RTT Lead)
              <span className="block text-[10.5px] text-muted-foreground">
                ปล่อยกระสุนล่วงหน้าครึ่ง RTT ให้ถึง server พอดี 00:00 / 12:00
              </span>
            </span>
            <input
              type="checkbox"
              checked={rttLead}
              onChange={e => setRttLead(e.target.checked)}
              className="h-4 w-4 accent-blue-500"
            />
          </label>

          <label className="flex cursor-pointer items-center justify-between gap-2 text-xs">
            <span className="text-foreground">
              บล็อกรูป/ฟอนต์ระหว่างจอง (Block Assets)
              <span className="block text-[10.5px] text-muted-foreground">
                ลดเวลาโหลดหน้าเว็บตอน pre-warm และรีเฟรชผัง
              </span>
            </span>
            <input
              type="checkbox"
              checked={blockAssets}
              onChange={e => setBlockAssets(e.target.checked)}
              className="h-4 w-4 accent-blue-500"
            />
          </label>
        </div>

        <div className="flex justify-end gap-2 border-t border-border pt-3">
          <Button variant="outline" size="sm" onClick={onClose}>
            ยกเลิก
          </Button>
          <Button type="submit" size="sm" disabled={saving}>
            {saving ? 'กำลังบันทึก...' : 'บันทึกการตั้งค่า'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
};
