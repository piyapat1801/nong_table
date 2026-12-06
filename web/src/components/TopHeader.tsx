import React from 'react';
import {
  Clock,
  FlaskConical,
  Menu,
  Play,
  Send,
  Wifi,
  WifiOff,
  Zap,
} from 'lucide-react';
import type { ShopDateOption, ShopInfo, SseConnectionState, TelegramStatus } from '@/types';
import { LiveIctClock } from '@/hooks/useNow';
import { cn } from '@/lib/utils';
import { Badge, Button } from './ui';

export interface TopHeaderProps {
  activeShop: ShopInfo | null;
  activeView: 'book' | 'history';
  openTimeStr: string;
  keepAwakeActive: boolean;
  telegramStatus: TelegramStatus | null;
  sseState: SseConnectionState;
  selectedDateObj: ShopDateOption | null;
  submitting: boolean;
  canSubmit: boolean;
  onOpenMobileNav: () => void;
  onOpenTelegram: () => void;
  onCreateJob: (dryRun: boolean) => void;
}

export const TopHeader: React.FC<TopHeaderProps> = ({
  activeShop,
  activeView,
  openTimeStr,
  keepAwakeActive,
  telegramStatus,
  sseState,
  selectedDateObj,
  submitting,
  canSubmit,
  onOpenMobileNav,
  onOpenTelegram,
  onCreateJob,
}) => {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-border bg-card/70 px-3 backdrop-blur sm:px-4">
      <div className="flex min-w-0 items-center gap-2.5">
        <Button
          variant="ghost"
          size="icon"
          className="lg:hidden"
          onClick={onOpenMobileNav}
          aria-label="เปิดเมนู"
        >
          <Menu className="h-4 w-4" />
        </Button>
        {activeShop && (
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate text-sm font-semibold text-foreground">
              {activeView === 'history' ? 'ประวัติการจอง' : activeShop.name}
            </span>
            {activeView === 'book' && (
              <Badge variant="outline" className="hidden font-mono sm:inline-flex">
                <Clock className="h-3 w-3" />
                เปิดจอง {openTimeStr} น.
              </Badge>
            )}
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-2">
        {keepAwakeActive && (
          <div
            title="Windows Keep-Awake ทำงานอัตโนมัติระหว่างมีคิวรอ (จอดับได้แต่เครื่องไม่เข้า Sleep)"
            className="hidden items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-1 text-[11px] font-medium text-emerald-300 md:inline-flex"
          >
            <Zap className="h-3 w-3 shrink-0" />
            <span>กันหลับ</span>
          </div>
        )}

        {/* Telegram Notification Button */}
        <Button
          variant="outline"
          size="sm"
          onClick={onOpenTelegram}
          title={
            telegramStatus?.configured
              ? `Telegram พร้อมแจ้งเตือน (Chat ID: ${telegramStatus.chat_id})`
              : 'ตั้งค่าแจ้งเตือน Telegram'
          }
          className="relative px-2 sm:px-2.5"
        >
          <Send className="h-3.5 w-3.5" />
          <span className="hidden md:inline">Telegram</span>
          <span
            className={cn(
              'h-1.5 w-1.5 rounded-full',
              telegramStatus?.configured
                ? 'bg-emerald-500'
                : telegramStatus?.has_token && telegramStatus?.enabled
                  ? 'bg-amber-400'
                  : 'bg-zinc-500'
            )}
          />
        </Button>

        {/* SSE Connection Status + Live ICT Clock */}
        <div
          aria-label="สถานะเชื่อมต่อเซิร์ฟเวอร์"
          title={
            sseState === 'connected'
              ? 'เชื่อมต่อ SSE แบบเรียลไทม์ปกติ'
              : sseState === 'reconnecting'
                ? 'ขาดการเชื่อมต่อกับเซิร์ฟเวอร์ — กำลังเชื่อมต่อใหม่และซิงค์อัตโนมัติ'
                : 'กำลังเชื่อมต่อเซิร์ฟเวอร์...'
          }
          className={cn(
            'flex items-center gap-1.5 rounded-md border px-2 py-1 font-mono text-xs tabular-nums transition-colors sm:px-2.5',
            sseState === 'reconnecting'
              ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
              : 'border-border bg-background text-zinc-300'
          )}
        >
          {sseState === 'reconnecting' ? (
            <>
              <WifiOff className="h-3 w-3 shrink-0 text-amber-400 pulse-live" />
              <span className="text-[11px]">กำลังต่อใหม่...</span>
            </>
          ) : (
            <>
              <span
                className={cn(
                  'h-1.5 w-1.5 shrink-0 rounded-full',
                  sseState === 'connected' ? 'bg-emerald-500' : 'bg-zinc-400 pulse-live'
                )}
              />
              <Wifi className="hidden h-3 w-3 text-emerald-400/80 md:inline" />
              <span className="hidden sm:inline">
                <LiveIctClock />
              </span>
              <span className="text-[11px] sm:hidden">
                {sseState === 'connected' ? 'Live' : '...'}
              </span>
            </>
          )}
        </div>

        {activeView === 'book' && activeShop && (
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onCreateJob(true)}
              disabled={submitting || !canSubmit}
            >
              <FlaskConical className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Dry Run</span>
            </Button>
            <Button
              size="sm"
              onClick={() => onCreateJob(false)}
              disabled={submitting || !canSubmit}
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              <span>{selectedDateObj?.already_open ? 'ยิงจองทันที' : 'ตั้งคิวจอง'}</span>
            </Button>
          </>
        )}
      </div>
    </header>
  );
};
