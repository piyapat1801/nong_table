import React, { useMemo, useState } from 'react';
import {
  Check,
  Copy,
  CreditCard,
  ExternalLink,
  Loader2,
  RotateCcw,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import type { HistoryItem } from '@/types';
import { copyToClipboard } from '@/lib/utils';
import { Badge, Button, Input } from './ui';

export interface HistoryViewProps {
  items: HistoryItem[];
  openingPaymentUrl: string | null;
  onOpenPayment: (shop: string, url: string, orderId?: string | null, accountId?: string | null) => void;
  onRebook: (item: HistoryItem) => void;
  onDelete: (index: number, meta: { booked_at: string; order_id?: string | null }) => void;
}

export const HistoryView: React.FC<HistoryViewProps> = ({
  items,
  openingPaymentUrl,
  onOpenPayment,
  onRebook,
  onDelete,
}) => {
  const [filterShop, setFilterShop] = useState<string>('all');
  const [filterAccount, setFilterAccount] = useState<string>('all');
  const [searchText, setSearchText] = useState<string>('');
  const [confirmKey, setConfirmKey] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const shops = useMemo(
    () => Array.from(new Set(items.map(i => i.shop || 'ratchhour'))),
    [items]
  );

  const accounts = useMemo(() => {
    const map = new Map<string, string>();
    for (const it of items) {
      if (filterShop !== 'all' && (it.shop || 'ratchhour') !== filterShop) continue;
      const aid = it.account_id || 'default';
      const label = it.account_label || (aid === 'default' ? 'บัญชีหลัก' : aid);
      if (!map.has(aid) || (it.account_label && map.get(aid) === aid)) {
        map.set(aid, label);
      }
    }
    return Array.from(map.entries());
  }, [items, filterShop]);

  const visible = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return items.filter(it => {
      if (filterShop !== 'all' && (it.shop || 'ratchhour') !== filterShop) return false;
      if (filterAccount !== 'all' && (it.account_id || 'default') !== filterAccount) return false;
      if (!q) return true;
      const haystack = [
        it.name,
        it.order_id,
        it.date,
        it.shop,
        it.account_label,
        ...(it.seats || []),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [items, filterShop, filterAccount, searchText]);

  const handleCopyOrder = async (rowKey: string, orderId: string) => {
    const ok = await copyToClipboard(orderId);
    if (ok) {
      setCopiedKey(rowKey);
      window.setTimeout(() => setCopiedKey(prev => (prev === rowKey ? null : prev)), 1800);
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-base font-semibold text-foreground">ประวัติการจอง</h1>
          <p className="text-xs text-muted-foreground">
            บันทึกอัตโนมัติจาก booking_history.json · แสดง {visible.length}/{items.length} รายการ
          </p>
        </div>
        {shops.length > 1 && (
          <div className="inline-flex rounded-md border border-border bg-card p-0.5 text-xs">
            <button
              type="button"
              onClick={() => {
                setFilterShop('all');
                setFilterAccount('all');
              }}
              className={`rounded px-2.5 py-1 transition-colors ${filterShop === 'all' ? 'bg-secondary text-foreground font-medium' : 'text-muted-foreground hover:text-foreground'}`}
            >
              ทั้งหมด ({items.length})
            </button>
            {shops.map(s => (
              <button
                key={s}
                type="button"
                onClick={() => {
                  setFilterShop(s);
                  setFilterAccount('all');
                }}
                className={`rounded px-2.5 py-1 transition-colors ${filterShop === s ? 'bg-secondary text-foreground font-medium' : 'text-muted-foreground hover:text-foreground'}`}
              >
                {s}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Search & Account Filter Bar */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={searchText}
            onChange={e => setSearchText(e.target.value)}
            placeholder="ค้นหาชื่อผู้จอง, Order ID, วันที่ หรือเลขโต๊ะ..."
            className="h-8 pl-8 pr-7 text-xs"
          />
          {searchText && (
            <button
              type="button"
              onClick={() => setSearchText('')}
              aria-label="ล้างคำค้นหา"
              className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {accounts.length > 1 && (
          <select
            aria-label="กรองตามบัญชี"
            value={filterAccount}
            onChange={e => setFilterAccount(e.target.value)}
            className="h-8 rounded-md border border-border bg-card px-2.5 text-xs text-foreground focus:border-primary focus:outline-none"
          >
            <option value="all">ทุกบัญชี</option>
            {accounts.map(([aid, label]) => (
              <option key={aid} value={aid}>
                {label}
              </option>
            ))}
          </select>
        )}
      </div>

      <div className="rounded-lg border border-border bg-card">
        {visible.length === 0 ? (
          <div className="px-4 py-12 text-center text-xs text-muted-foreground">
            {items.length === 0 ? 'ยังไม่มีประวัติการจองที่สำเร็จ' : 'ไม่พบรายการที่ตรงกับเงื่อนไขค้นหา'}
          </div>
        ) : (
          <div className="divide-y divide-border">
            {visible.map(it => {
              const rowKey = `${it.index}-${it.booked_at}`;
              const isConfirming = confirmKey === rowKey;
              const hasTelemetry =
                it.ms !== undefined ||
                it.fire_jitter_ms !== undefined ||
                Boolean(it.clock?.rtt_ms !== undefined && it.clock?.rtt_ms !== null);

              return (
                <div
                  key={rowKey}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-secondary/20"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="default">{it.shop || 'ratchhour'}</Badge>
                      {it.account_label && (
                        <Badge variant="secondary" className="text-[10px]">
                          {it.account_label}
                        </Badge>
                      )}
                      <span className="font-mono text-xs font-semibold text-foreground">{it.date}</span>
                      <span className="text-xs text-foreground">{it.name}</span>
                      <span className="text-xs text-muted-foreground">· {it.person} คน</span>
                      {it.seats && it.seats.length > 0 && (
                        <Badge variant="success" className="font-mono">
                          {it.seats.join(', ')}
                        </Badge>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-muted-foreground">
                      <span>Order: {it.order_id || '-'}</span>
                      {it.order_id && (
                        <button
                          type="button"
                          onClick={() => handleCopyOrder(rowKey, it.order_id!)}
                          className="inline-flex items-center gap-1 rounded border border-border/80 bg-background px-1.5 py-0.5 text-[10px] text-zinc-300 transition-colors hover:border-zinc-500 hover:text-foreground"
                          title="คัดลอก Order ID"
                        >
                          {copiedKey === rowKey ? (
                            <>
                              <Check className="h-2.5 w-2.5 text-emerald-400" />
                              <span className="text-emerald-400">คัดลอกแล้ว</span>
                            </>
                          ) : (
                            <>
                              <Copy className="h-2.5 w-2.5" />
                              <span>คัดลอก</span>
                            </>
                          )}
                        </button>
                      )}
                      <span>· จองเมื่อ: {it.booked_at.slice(0, 19).replace('T', ' ')}</span>
                    </div>

                    {hasTelemetry && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-0.5 font-mono text-[10px] text-zinc-400">
                        {it.ms !== undefined && (
                          <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-blue-300">
                            ⚡ {it.ms}ms
                          </span>
                        )}
                        {it.telemetry?.hold_ms !== undefined && (
                          <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-zinc-300">
                            hold {it.telemetry.hold_ms}ms
                          </span>
                        )}
                        {it.clock?.offset !== undefined && it.clock?.offset !== null && (
                          <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-zinc-300">
                            offset {it.clock.offset >= 0 ? '+' : ''}
                            {Number(it.clock.offset).toFixed(3)}s
                          </span>
                        )}
                        {it.clock?.rtt_ms !== undefined && it.clock?.rtt_ms !== null && (
                          <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-zinc-300">
                            RTT {Math.round(Number(it.clock.rtt_ms))}ms
                          </span>
                        )}
                        {it.fire_jitter_ms !== undefined && (
                          <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-zinc-300">
                            jitter {it.fire_jitter_ms >= 0 ? '+' : ''}
                            {it.fire_jitter_ms}ms
                          </span>
                        )}
                      </div>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5">
                    <Button
                      variant="outline"
                      size="xs"
                      onClick={() => onRebook(it)}
                      title="โหลดค่าการจองนี้กลับไปหน้าจอง"
                    >
                      <RotateCcw className="h-3 w-3" />
                      <span>ใช้ค่านี้อีกครั้ง</span>
                    </Button>
                    {it.url && (
                      <>
                        <Button
                          size="xs"
                          className="bg-emerald-600 text-white hover:bg-emerald-500"
                          disabled={openingPaymentUrl === it.url}
                          onClick={() =>
                            onOpenPayment(
                              it.shop || 'ratchhour',
                              it.url!,
                              it.order_id,
                              it.account_id
                            )
                          }
                          title="เปิดหน้าต่าง Chromium ที่ใช้ Session บอท (ไม่ต้อง Login LINE ใหม่)"
                        >
                          {openingPaymentUrl === it.url ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <CreditCard className="h-3 w-3" />
                          )}
                          <span>จ่ายเงิน (Session บอท)</span>
                        </Button>
                        <a
                          href={it.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          title="เปิดลิงก์ในแท็บเบราว์เซอร์ปกติ"
                          aria-label="เปิดลิงก์ชำระในแท็บใหม่"
                          className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-border bg-secondary text-foreground hover:bg-secondary/80"
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                      </>
                    )}
                    {isConfirming ? (
                      <div className="flex items-center gap-1">
                        <Button
                          variant="destructive"
                          size="xs"
                          onClick={() => {
                            setConfirmKey(null);
                            onDelete(it.index, { booked_at: it.booked_at, order_id: it.order_id });
                          }}
                        >
                          ยืนยันลบ
                        </Button>
                        <Button
                          variant="outline"
                          size="xs"
                          onClick={() => setConfirmKey(null)}
                        >
                          ยกเลิก
                        </Button>
                      </div>
                    ) : (
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 text-muted-foreground hover:text-red-400"
                        onClick={() => setConfirmKey(rowKey)}
                        title="ลบรายการนี้"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
