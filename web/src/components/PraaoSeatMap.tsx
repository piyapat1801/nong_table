import React, { useMemo, useState } from 'react';
import { AlertCircle, CheckCircle2, MousePointerClick, RefreshCw, Sparkles, X } from 'lucide-react';
import type { SeatItem, SeatMapResponse } from '@/types';
import { cn, seatsCapacity } from '@/lib/utils';
import { Badge, Button } from './ui';

export interface PraaoSeatMapProps {
  seatMap: SeatMapResponse | null;
  loading: boolean;
  error: string | null;
  person: number;
  mode: 'auto' | 'manual';
  manualSeats: string[];
  strictSeats: boolean;
  onModeChange: (mode: 'auto' | 'manual') => void;
  onManualSeatsChange: (seats: string[]) => void;
  onStrictSeatsChange: (strict: boolean) => void;
  onRefresh: () => void;
}

function seatRect(s: SeatItem) {
  const cx = s.x + s.w / 2;
  const cy = s.y + s.h / 2;
  const rot90 = Math.abs((s.rotation || 0) % 180) === 90;
  const w = rot90 ? s.h : s.w;
  const h = rot90 ? s.w : s.h;
  return { cx, cy, x: cx - w / 2, y: cy - h / 2, w, h };
}

export const PraaoSeatMap: React.FC<PraaoSeatMapProps> = ({
  seatMap,
  loading,
  error,
  person,
  mode,
  manualSeats,
  strictSeats,
  onModeChange,
  onManualSeatsChange,
  onStrictSeatsChange,
  onRefresh,
}) => {
  const [clickHint, setClickHint] = useState<string | null>(null);
  const [hoveredSeat, setHoveredSeat] = useState<SeatItem | null>(null);

  const seatByName = useMemo(() => {
    const m = new Map<string, SeatItem>();
    for (const s of seatMap?.seats || []) m.set(s.name, s);
    return m;
  }, [seatMap]);

  const manualSeatObjs = useMemo(
    () => manualSeats.map(nm => seatByName.get(nm)).filter(Boolean) as SeatItem[],
    [manualSeats, seatByName]
  );

  const activeGroupId = useMemo(() => {
    if (mode !== 'manual' || manualSeatObjs.length === 0) return null;
    return manualSeatObjs[0].groupId;
  }, [mode, manualSeatObjs]);

  const activeNames = useMemo(() => {
    if (mode === 'manual') return manualSeats;
    return seatMap?.recommended?.names || [];
  }, [mode, manualSeats, seatMap]);

  const activeSet = useMemo(() => new Set(activeNames), [activeNames]);
  const activeCapacity = useMemo(() => seatsCapacity(activeNames), [activeNames]);

  const activeBoxes = useMemo(() => {
    const list = activeNames
      .map(nm => seatByName.get(nm))
      .filter(Boolean) as SeatItem[];
    list.sort((a, b) => a.groupOrder - b.groupOrder);
    return list.map(seatRect);
  }, [activeNames, seatByName]);

  const invalidSelectedNames = useMemo(() => {
    if (mode !== 'manual' || !seatMap) return [];
    return manualSeats.filter(nm => {
      const s = seatByName.get(nm);
      return !s || !s.available;
    });
  }, [mode, seatMap, manualSeats, seatByName]);

  const exceedsMaxTables = Boolean(
    mode === 'manual' && seatMap && manualSeats.length > seatMap.max_tables
  );

  const handleSeatClick = (s: SeatItem) => {
    // Allow deselecting a seat that is already in manualSeats even if it just became unavailable
    if (mode === 'manual' && manualSeats.includes(s.name)) {
      setClickHint(null);
      const next = manualSeats.filter(nm => nm !== s.name);
      if (next.length > 1) {
        const orders = next
          .map(nm => seatByName.get(nm)?.groupOrder ?? -1)
          .sort((a, b) => a - b);
        if (orders[orders.length - 1] - orders[0] + 1 !== orders.length) {
          setClickHint('ลบโต๊ะตรงกลางไม่ได้ (โต๊ะที่เลือกต้องเรียงติดกันห้ามเว้น)');
          return;
        }
      }
      onManualSeatsChange(next);
      return;
    }

    if (!s.available) return;
    setClickHint(null);
    if (mode !== 'manual') {
      onModeChange('manual');
      onManualSeatsChange([s.name]);
      return;
    }

    const maxTbl = seatMap?.max_tables || 3;
    if (manualSeats.length >= maxTbl) {
      setClickHint(`วันดังกล่าวจองได้สูงสุด ${maxTbl} โต๊ะ/ครั้ง`);
      return;
    }

    if (manualSeatObjs.length > 0) {
      const gid = manualSeatObjs[0].groupId;
      if (!gid || s.groupId !== gid) {
        setClickHint('ร้านไม่อนุญาตให้จองข้ามกลุ่ม — ล้างที่เลือกก่อนหรือเลือกโต๊ะในกลุ่มเดียวกัน');
        return;
      }
      const nextOrders = [...manualSeatObjs.map(x => x.groupOrder), s.groupOrder].sort((a, b) => a - b);
      if (nextOrders[nextOrders.length - 1] - nextOrders[0] + 1 !== nextOrders.length) {
        setClickHint('ต้องเลือกโต๊ะเรียงติดกันในกลุ่ม ห้ามเว้น');
        return;
      }
    }

    onManualSeatsChange([...manualSeats, s.name]);
  };

  return (
    <div className="rounded-lg border border-border bg-card">
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold text-foreground">แผนผังร้าน PRAAO</span>
          {seatMap && (
            <Badge variant="outline" className="font-mono">
              ว่าง {seatMap.available_seats}/{seatMap.total_seats}
            </Badge>
          )}
          {seatMap && (
            <Badge variant="secondary">
              สูงสุด {seatMap.max_tables} โต๊ะ ({seatMap.is_weekend ? 'ศ.–ส.' : 'อา.–พฤ.'})
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <div className="inline-flex rounded-md border border-border bg-background p-0.5">
            <button
              type="button"
              onClick={() => {
                onModeChange('auto');
                setClickHint(null);
              }}
              className={cn(
                'inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium transition-colors',
                mode === 'auto'
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              <Sparkles className="h-3 w-3" />
              อัตโนมัติ (หน้าเวที)
            </button>
            <button
              type="button"
              onClick={() => {
                onModeChange('manual');
                setClickHint(null);
              }}
              className={cn(
                'inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium transition-colors',
                mode === 'manual'
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              <MousePointerClick className="h-3 w-3" />
              จิ้มเลือกเอง
            </button>
          </div>
          <Button
            variant="outline"
            size="icon"
            className="h-7 w-7"
            onClick={onRefresh}
            disabled={loading}
            title="รีเฟรชผังโต๊ะสด"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', loading && 'animate-spin')} />
          </Button>
        </div>
      </div>

      {/* Selected / Recommended Summary Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-background/50 px-3.5 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {mode === 'auto' ? (
            seatMap?.recommended ? (
              <>
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                <span className="text-muted-foreground">บอทจะเลือก:</span>
                <span className="font-mono font-semibold text-foreground">
                  {seatMap.recommended.names.join(' + ')}
                </span>
                <Badge variant="success">รองรับ {seatMap.recommended.capacity} คน</Badge>
                <span className="text-[11px] text-muted-foreground">
                  ({seatMap.recommended.tier})
                </span>
              </>
            ) : seatMap?.recommended_error ? (
              <span className="flex items-center gap-1.5 text-amber-400">
                <AlertCircle className="h-3.5 w-3.5" />
                {seatMap.recommended_error}
              </span>
            ) : (
              <span className="text-muted-foreground">
                {loading ? 'กำลังโหลดผังโต๊ะสด...' : 'เลือกวันที่เพื่อดูตำแหน่งโต๊ะ'}
              </span>
            )
          ) : manualSeats.length > 0 ? (
            <>
              <span className="text-muted-foreground">โต๊ะที่จิ้มไว้:</span>
              <span className="font-mono font-semibold text-blue-400">
                {manualSeats.join(' + ')}
              </span>
              <Badge variant={activeCapacity >= person ? 'success' : 'warning'}>
                รองรับ {activeCapacity} คน (ต้องการ {person})
              </Badge>
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-border bg-card px-2 py-0.5 text-[11px] text-zinc-300">
                <input
                  type="checkbox"
                  checked={strictSeats}
                  onChange={e => onStrictSeatsChange(e.target.checked)}
                  className="h-3 w-3 accent-amber-500"
                />
                <span>เอาเฉพาะโต๊ะนี้เท่านั้น</span>
              </label>
              <button
                type="button"
                onClick={() => {
                  onManualSeatsChange([]);
                  setClickHint(null);
                }}
                className="inline-flex items-center gap-0.5 text-[11px] text-muted-foreground hover:text-foreground"
              >
                <X className="h-3 w-3" />
                ล้าง
              </button>
            </>
          ) : (
            <span className="text-muted-foreground">
              คลิกโต๊ะที่ว่างบนแผนผังเพื่อล็อกเป้าหมาย (เลือกหลายโต๊ะต้องอยู่กลุ่มเดียวกันและติดกัน)
            </span>
          )}
        </div>

        {hoveredSeat && (
          <div className="font-mono text-[11px] text-muted-foreground">
            {hoveredSeat.name} · {hoveredSeat.available ? 'ว่าง' : 'เต็ม'}
            {hoveredSeat.price > 0 ? ` · ${hoveredSeat.price}฿` : ''}
          </div>
        )}
      </div>

      {clickHint && (
        <div className="flex items-center gap-1.5 border-b border-amber-500/30 bg-amber-500/10 px-3.5 py-1.5 text-xs text-amber-300">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          <span>{clickHint}</span>
        </div>
      )}

      {error && (
        <div className="flex flex-wrap items-center justify-between gap-2 p-4 text-xs text-red-400">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          <Button variant="outline" size="xs" onClick={onRefresh} disabled={loading}>
            <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
            ลองใหม่
          </Button>
        </div>
      )}

      {/* Initial Loading Skeleton */}
      {!seatMap && loading && !error && (
        <div className="p-3">
          <div className="flex aspect-[1000/570] w-full flex-col items-center justify-center gap-2 rounded border border-border/60 bg-zinc-950/90 text-xs text-muted-foreground">
            <RefreshCw className="h-5 w-5 animate-spin text-primary" />
            <span>กำลังดึงข้อมูลผังโต๊ะสดจาก PRAAO...</span>
          </div>
        </div>
      )}

      {/* Invalid Manual Selection Warning */}
      {(invalidSelectedNames.length > 0 || exceedsMaxTables) && seatMap && !error && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-200">
          <span>
            {invalidSelectedNames.length > 0
              ? `โต๊ะที่เลือกไว้ (${invalidSelectedNames.join(', ')}) ถูกจองแล้วหรือไม่ว่างในวันนี้ — คลิกโต๊ะเดิมเพื่อเอาออกหรือกดล้าง`
              : `เลือกไว้ ${manualSeats.length} โต๊ะ เกินสิทธิ์สูงสุดของวันนี้ (${seatMap.max_tables} โต๊ะ)`}
          </span>
          <Button
            variant="outline"
            size="xs"
            onClick={() => onManualSeatsChange([])}
          >
            ล้างที่เลือก
          </Button>
        </div>
      )}

      {/* Interactive SVG Map */}
      {seatMap && !error && (
        <div className="relative bg-zinc-950 p-2">
          {loading && (
            <div className="pointer-events-none absolute right-4 top-4 z-10 inline-flex items-center gap-1.5 rounded-full border border-border bg-zinc-900/90 px-2.5 py-1 text-[11px] text-zinc-200 shadow-md backdrop-blur">
              <RefreshCw className="h-3 w-3 animate-spin text-primary" />
              กำลังอัปเดตผัง...
            </div>
          )}
          <div className="overflow-x-auto rounded border border-border/60">
            <svg
              viewBox="0 215 1000 570"
              className="h-auto w-full min-w-[680px] select-none sm:min-w-0"
            >
              <image
                href={seatMap.floor_image}
                x="0"
                y="0"
                width="1000"
                height="1000"
                preserveAspectRatio="xMidYMid meet"
              />

              {/* Connecting line between selected/recommended seats */}
              {activeBoxes.length > 1 && (
                <polyline
                  points={activeBoxes.map(b => `${b.cx},${b.cy}`).join(' ')}
                  fill="none"
                  stroke={mode === 'auto' ? '#10b981' : '#3b82f6'}
                  strokeWidth="5"
                  strokeLinecap="round"
                  strokeDasharray="7 4"
                  opacity="0.95"
                />
              )}

              {/* Seat hit areas */}
              {seatMap.seats.map(s => {
                const b = seatRect(s);
                const isSelected = activeSet.has(s.name);
                const isManualSelected = mode === 'manual' && manualSeats.includes(s.name);
                const dimmed =
                  mode === 'manual' &&
                  activeGroupId !== null &&
                  !isSelected &&
                  s.groupId !== activeGroupId;
                const rx = Math.min(b.w, b.h) / 2;

                let fill = 'rgba(24, 24, 27, 0.08)';
                let stroke = 'rgba(255, 255, 255, 0.25)';
                let strokeW = 1.2;

                if (!s.available && isManualSelected) {
                  fill = 'rgba(239, 68, 68, 0.65)';
                  stroke = '#fbbf24';
                  strokeW = 3.2;
                } else if (!s.available) {
                  fill = 'rgba(239, 68, 68, 0.55)';
                  stroke = 'rgba(248, 113, 113, 0.85)';
                } else if (isSelected) {
                  fill = mode === 'auto' ? 'rgba(16, 185, 129, 0.38)' : 'rgba(37, 99, 235, 0.45)';
                  stroke = mode === 'auto' ? '#34d399' : '#60a5fa';
                  strokeW = 3.2;
                } else if (dimmed) {
                  fill = 'rgba(9, 9, 11, 0.55)';
                  stroke = 'rgba(255, 255, 255, 0.08)';
                }

                return (
                  <g
                    key={s.id}
                    onClick={() => handleSeatClick(s)}
                    onMouseEnter={() => setHoveredSeat(s)}
                    onMouseLeave={() => setHoveredSeat(null)}
                    style={{ cursor: s.available || isManualSelected ? 'pointer' : 'not-allowed' }}
                  >
                    <rect
                      x={b.x - 1}
                      y={b.y - 1}
                      width={b.w + 2}
                      height={b.h + 2}
                      rx={rx}
                      fill={fill}
                      stroke={stroke}
                      strokeWidth={strokeW}
                    />
                    {!s.available && (
                      <text
                        x={b.cx}
                        y={b.cy + 4}
                        textAnchor="middle"
                        fill="#ffffff"
                        fontSize="12"
                        fontWeight="700"
                        pointerEvents="none"
                      >
                        ×
                      </text>
                    )}
                  </g>
                );
              })}
            </svg>
          </div>

          {/* Compact Legend */}
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-muted-foreground">
            <div className="flex flex-wrap items-center gap-3">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full border border-emerald-400 bg-emerald-500/40" />
                บอทเลือกอัตโนมัติ
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full border border-blue-400 bg-blue-500/40" />
                จิ้มเลือกเอง
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full border border-red-400 bg-red-500/60" />
                จองแล้ว
              </span>
            </div>
            <span className="font-mono text-[10px]">
              L/R=4 คน · LL/RR=6 คน · V/VV=โซฟา
            </span>
          </div>
        </div>
      )}
    </div>
  );
};
