import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  CopyPlus,
  CreditCard,
  Edit3,
  ExternalLink,
  Flame,
  Loader2,
  RotateCcw,
  Square,
  Terminal,
  Trash2,
  XCircle,
} from 'lucide-react';
import type { BookingJob, JobStatus } from '@/types';
import { LiveCountdown } from '@/hooks/useNow';
import { cn, copyToClipboard, formatBangkokDateTime } from '@/lib/utils';
import { Badge, Button } from './ui';

export interface JobQueuePanelProps {
  jobs: BookingJob[];
  selectedJobId: string | null;
  busyKeys: Set<string>;
  openingPaymentUrl: string | null;
  onSelectJob: (id: string) => void;
  onEditJob: (job: BookingJob) => void;
  onRetryJob: (id: string) => void;
  onCloneJob: (job: BookingJob) => void;
  onCancelJob: (id: string) => void;
  onDeleteJob: (id: string) => void;
  onOpenPayment: (shop: string, url: string, orderId?: string | null, accountId?: string | null) => void;
}

const ACTIVE_STATUSES = new Set<JobStatus>(['queued', 'countdown', 'prewarming', 'waiting_fire', 'shooting']);

function statusBadge(job: BookingJob) {
  switch (job.status) {
    case 'queued':
    case 'countdown':
      return (
        <Badge variant="default">
          <Clock className="h-3 w-3" />
          รอเวลาเปิดจอง
        </Badge>
      );
    case 'prewarming':
      return (
        <Badge variant="warning">
          <Flame className="h-3 w-3" />
          Pre-warming
        </Badge>
      );
    case 'waiting_fire':
      return (
        <Badge variant="warning">
          <Loader2 className="h-3 w-3 animate-spin" />
          พร้อมยิง
        </Badge>
      );
    case 'shooting':
      return (
        <Badge variant="default">
          <Loader2 className="h-3 w-3 animate-spin" />
          กำลังยิง
        </Badge>
      );
    case 'success':
      return (
        <Badge variant="success">
          <CheckCircle2 className="h-3 w-3" />
          {job.dry_run ? 'Dry Run ผ่าน' : 'จองสำเร็จ'}
        </Badge>
      );
    case 'failed':
      return (
        <Badge variant="destructive">
          <XCircle className="h-3 w-3" />
          ล้มเหลว
        </Badge>
      );
    case 'cancelled':
      return <Badge variant="secondary">ยกเลิกแล้ว</Badge>;
  }
}

export const JobQueuePanel: React.FC<JobQueuePanelProps> = ({
  jobs,
  selectedJobId,
  busyKeys,
  openingPaymentUrl,
  onSelectJob,
  onEditJob,
  onRetryJob,
  onCloneJob,
  onCancelJob,
  onDeleteJob,
  onOpenPayment,
}) => {
  const logBoxRef = useRef<HTMLDivElement>(null);
  const selectedJob = jobs.find(j => j.id === selectedJobId) || jobs[0] || null;
  const [pinnedToBottom, setPinnedToBottom] = useState(true);
  const [copiedLog, setCopiedLog] = useState(false);

  const scrollToBottom = useCallback((smooth = false) => {
    const el = logBoxRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    setPinnedToBottom(true);
  }, []);

  // Reset pin when switching selected job
  useEffect(() => {
    setPinnedToBottom(true);
    setCopiedLog(false);
    const id = window.requestAnimationFrame(() => scrollToBottom(false));
    return () => window.cancelAnimationFrame(id);
  }, [selectedJob?.id, scrollToBottom]);

  // Smart auto-scroll: track `logs` array reference so scrolling keeps working even after 250-line cap
  useEffect(() => {
    if (pinnedToBottom) {
      scrollToBottom(false);
    }
  }, [selectedJob?.logs, pinnedToBottom, scrollToBottom]);

  const handleLogScroll = () => {
    const el = logBoxRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setPinnedToBottom(distanceFromBottom <= 36);
  };

  const handleCopyLogs = async () => {
    if (!selectedJob || selectedJob.logs.length === 0) return;
    const txt = selectedJob.logs
      .map(l => `[${l.ts}] [${l.level}] ${l.msg}`)
      .join('\n');
    const ok = await copyToClipboard(txt);
    if (ok) {
      setCopiedLog(true);
      window.setTimeout(() => setCopiedLog(false), 1800);
    }
  };

  return (
    <div className="flex h-full flex-col gap-3">
      {/* Job List */}
      <div className="rounded-lg border border-border bg-card">
        <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold text-foreground">คิวจอง (Booking Queue)</span>
            <Badge variant="secondary" className="font-mono">
              {jobs.length}
            </Badge>
          </div>
          <span className="text-[11px] text-muted-foreground">บันทึกคิวลงไฟล์ · กู้คืนอัตโนมัติ</span>
        </div>

        <div className="max-h-[340px] divide-y divide-border overflow-y-auto">
          {jobs.length === 0 ? (
            <div className="px-4 py-8 text-center text-xs text-muted-foreground">
              ยังไม่มีคิวจอง — ตั้งค่าทางซ้ายแล้วกด <strong className="text-foreground">ทดสอบ Dry Run</strong> หรือ{' '}
              <strong className="text-foreground">เริ่มตั้งคิวจอง</strong>
            </div>
          ) : (
            jobs.map(job => {
              const isActive = ACTIVE_STATUSES.has(job.status);
              const isSelected = selectedJob?.id === job.id;
              const showCountdown =
                (job.status === 'countdown' || job.status === 'waiting_fire' || job.status === 'queued') &&
                !job.dry_run &&
                !job.already_open;
              const seats = job.result?.seats || job.options?.seat_override;

              return (
                <div
                  key={job.id}
                  onClick={() => onSelectJob(job.id)}
                  className={cn(
                    'cursor-pointer px-3.5 py-3 transition-colors',
                    isSelected ? 'bg-secondary/60' : 'hover:bg-secondary/30'
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-semibold text-foreground">
                          {job.shop_name}
                        </span>
                        {job.account_label && (
                          <Badge variant="secondary" className="text-[10px]">
                            {job.account_label}
                          </Badge>
                        )}
                        {job.group_id && (
                          <Badge variant="outline" className="font-mono text-[10px] text-blue-300">
                            {job.stop_siblings_on_win ? 'กลุ่ม·หยุดเมื่อติด' : 'กลุ่ม·อิสระ'}
                          </Badge>
                        )}
                        {job.dry_run && <Badge variant="outline">DRY RUN</Badge>}
                        {job.restored && <Badge variant="outline">กู้คืนจากไฟล์</Badge>}
                        {statusBadge(job)}
                      </div>
                      <div className="mt-1 text-xs text-muted-foreground">
                        {job.target_date_label} · <span className="text-foreground">{job.name}</span> ·{' '}
                        {job.person} คน
                      </div>
                      {showCountdown && (
                        <div className="mt-0.5 font-mono text-[11px] text-blue-300/90">
                          เปิดจอง: {formatBangkokDateTime(job.fire_at)}
                        </div>
                      )}
                      {seats && seats.length > 0 && (
                        <div className="mt-1 font-mono text-[11px] text-emerald-400">
                          โต๊ะ: {seats.join(', ')}
                          {job.options?.strict_seats ? ' (strict)' : ''}
                        </div>
                      )}
                      {(job.clock || job.result?.clock || job.result?.telemetry) && (
                        <div className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-[10.5px] text-zinc-400">
                          {(() => {
                            const clk = job.clock || job.result?.clock;
                            const tel = job.result?.telemetry;
                            return (
                              <>
                                {clk && (
                                  <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-zinc-300">
                                    RTT {Math.round(clk.rtt_ms)}ms · ±{Math.round(clk.uncertainty_ms)}ms · lead {Math.round(clk.lead_ms)}ms
                                  </span>
                                )}
                                {tel?.hold_ms !== undefined && (
                                  <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-blue-300">
                                    ⚡ hold {tel.hold_ms}ms
                                    {tel.cascade_attempts && tel.cascade_attempts > 1
                                      ? ` (Cascade ${tel.cascade_attempts} รอบ)`
                                      : ''}
                                  </span>
                                )}
                              </>
                            );
                          })()}
                        </div>
                      )}
                      {job.dry_run && job.result?.cascade_preview && job.result.cascade_preview.length > 1 && (
                        <div className="mt-1 truncate font-mono text-[10.5px] text-zinc-400">
                          Cascade: {job.result.cascade_preview.slice(0, 4).map(c => c.join('+')).join(' → ')}
                        </div>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-1">
                      {showCountdown && (
                        <div className="rounded border border-border bg-background px-2 py-1 text-right font-mono text-xs font-semibold tabular-nums text-blue-400">
                          <LiveCountdown fireAt={job.fire_at} />
                        </div>
                      )}
                      {isActive ? (
                        <>
                          {(job.status === 'queued' || job.status === 'countdown') && !job.dry_run && (
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-7 w-7 text-muted-foreground hover:text-foreground"
                              disabled={busyKeys.has(`cancel:${job.id}`)}
                              onClick={e => {
                                e.stopPropagation();
                                onEditJob(job);
                              }}
                              title="แก้ไขคิวจอง"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                            </Button>
                          )}
                          <Button
                            variant="outline"
                            size="icon"
                            className="h-7 w-7 text-red-400 hover:text-red-300"
                            disabled={busyKeys.has(`cancel:${job.id}`)}
                            onClick={e => {
                              e.stopPropagation();
                              onCancelJob(job.id);
                            }}
                            title="ยกเลิกงานนี้"
                          >
                            <Square className="h-3 w-3 fill-current" />
                          </Button>
                        </>
                      ) : (
                        <>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-blue-400 hover:text-blue-300"
                            disabled={busyKeys.has(`retry:${job.id}`)}
                            onClick={e => {
                              e.stopPropagation();
                              onRetryJob(job.id);
                            }}
                            title="ยิงซ้ำทันที (Retry)"
                          >
                            <RotateCcw className={cn('h-3.5 w-3.5', busyKeys.has(`retry:${job.id}`) && 'animate-spin')} />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-muted-foreground hover:text-foreground"
                            onClick={e => {
                              e.stopPropagation();
                              onCloneJob(job);
                            }}
                            title="โหลดค่ากลับลงฟอร์ม (Clone)"
                          >
                            <CopyPlus className="h-3.5 w-3.5" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-muted-foreground hover:text-foreground"
                            disabled={busyKeys.has(`delete:${job.id}`)}
                            onClick={e => {
                              e.stopPropagation();
                              onDeleteJob(job.id);
                            }}
                            title="ลบออกจากรายการ"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Result Banner */}
                  {job.status === 'success' && !job.dry_run && job.result && (
                    <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-2">
                      <div className="text-xs">
                        <div className="font-mono text-[11px] text-emerald-300">
                          Order: {job.result.order_id}
                          {job.result.ms ? ` (${job.result.ms}ms)` : ''}
                        </div>
                        <div className="text-[11px] text-emerald-200/80">
                          {job.result.url ? 'โอนค่าจองภายใน 15 นาที' : 'ยืนยันเรียบร้อย (ฟรี)'}
                        </div>
                      </div>
                      {job.result.url && (
                        <div className="flex items-center gap-1.5" onClick={e => e.stopPropagation()}>
                          <button
                            type="button"
                            disabled={openingPaymentUrl === job.result.url}
                            onClick={() =>
                              onOpenPayment(job.shop, job.result!.url!, job.result?.order_id, job.account_id)
                            }
                            className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 px-2.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-emerald-500 disabled:opacity-60"
                            title="เปิดหน้าต่าง Chromium ที่ใช้ Session บอท (ไม่ต้อง Login LINE ใหม่)"
                          >
                            {openingPaymentUrl === job.result.url ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <CreditCard className="h-3.5 w-3.5" />
                            )}
                            <span>จ่ายเงิน (Session บอท)</span>
                          </button>
                          <a
                            href={job.result.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            title="เปิดลิงก์ในแท็บเบราว์เซอร์ปกติ"
                            aria-label="เปิดลิงก์ชำระเงินในแท็บใหม่"
                            className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-emerald-500/40 bg-emerald-500/10 text-emerald-300 transition-colors hover:bg-emerald-500/20"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        </div>
                      )}
                    </div>
                  )}

                  {job.session_warning && isActive && (
                    <div className="mt-2 flex items-center gap-1.5 rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                      <span>{job.session_warning}</span>
                    </div>
                  )}

                  {job.status === 'failed' && job.error && (
                    <div className="mt-2 rounded border border-red-500/30 bg-red-500/10 px-2.5 py-1.5 text-[11px] text-red-300">
                      {job.error}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Live Monospace Console */}
      <div className="relative flex min-h-[260px] flex-1 flex-col overflow-hidden rounded-lg border border-border bg-zinc-950">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2">
          <div className="flex min-w-0 items-center gap-2 text-xs font-medium text-zinc-300">
            <Terminal className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            <span>Live Log</span>
            {selectedJob && (
              <span className="truncate font-mono text-[11px] text-muted-foreground">
                #{selectedJob.id} · {selectedJob.shop}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {selectedJob?.clock ? (
              <span className="hidden font-mono text-[11px] text-zinc-400 sm:inline">
                offset {selectedJob.clock.offset >= 0 ? '+' : ''}
                {selectedJob.clock.offset.toFixed(3)}s (±{Math.round(selectedJob.clock.uncertainty_ms)}ms) · RTT{' '}
                {Math.round(selectedJob.clock.rtt_ms)}ms
              </span>
            ) : (
              selectedJob?.server_offset !== null &&
              selectedJob?.server_offset !== undefined && (
                <span className="hidden font-mono text-[11px] text-zinc-400 sm:inline">
                  offset {selectedJob.server_offset >= 0 ? '+' : ''}
                  {selectedJob.server_offset.toFixed(2)}s
                </span>
              )
            )}
            <Button
              variant="ghost"
              size="xs"
              className="h-6 px-2 text-[11px] text-zinc-400 hover:text-zinc-100"
              onClick={handleCopyLogs}
              disabled={!selectedJob || selectedJob.logs.length === 0}
              title="คัดลอก Log ทั้งหมด"
            >
              {copiedLog ? (
                <>
                  <Check className="h-3 w-3 text-emerald-400" />
                  <span className="text-emerald-400">คัดลอกแล้ว</span>
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" />
                  <span>คัดลอก Log</span>
                </>
              )}
            </Button>
          </div>
        </div>
        <div
          ref={logBoxRef}
          onScroll={handleLogScroll}
          className="flex-1 overflow-y-auto p-3 font-mono text-[11.5px] leading-relaxed"
        >
          {!selectedJob || selectedJob.logs.length === 0 ? (
            <div className="text-zinc-600">รอข้อความ log...</div>
          ) : (
            selectedJob.logs.map((line, i) => (
              <div key={i} className="flex gap-2">
                <span className="shrink-0 text-zinc-600 tabular-nums">{line.ts}</span>
                <span
                  className={cn(
                    'whitespace-pre-wrap break-words',
                    line.level === 'ERROR'
                      ? 'text-red-400'
                      : line.level === 'WARNING'
                        ? 'text-amber-300'
                        : 'text-zinc-200'
                  )}
                >
                  {line.msg}
                </span>
              </div>
            ))
          )}
        </div>
        {!pinnedToBottom && selectedJob && selectedJob.logs.length > 0 && (
          <button
            type="button"
            onClick={() => scrollToBottom(true)}
            className="absolute bottom-3 right-3 inline-flex items-center gap-1 rounded-full border border-primary/40 bg-zinc-900/95 px-2.5 py-1 text-[11px] font-medium text-blue-300 shadow-lg backdrop-blur hover:bg-zinc-800"
          >
            <ArrowDown className="h-3 w-3" />
            เลื่อนลงล่างสุด
          </button>
        )}
      </div>
    </div>
  );
};
