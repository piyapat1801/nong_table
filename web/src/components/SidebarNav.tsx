import React from 'react';
import {
  CalendarCheck,
  Clock,
  History,
  KeyRound,
  LogIn,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Save,
  Settings,
  Store,
  Users,
  X,
} from 'lucide-react';
import type { ShopInfo } from '@/types';
import { cn } from '@/lib/utils';
import { Button } from './ui';

export interface SidebarNavProps {
  collapsed: boolean;
  onToggleCollapse?: () => void;
  shops: ShopInfo[];
  activeShopSlug: string;
  activeView: 'book' | 'history';
  historyCount: number;
  activeJobsCount: number;
  checkingSlug: string | null;
  onSelectShop: (slug: string) => void;
  onSelectView: (view: 'book' | 'history') => void;
  onCheckSession: (slug: string) => void;
  onStartLogin: (slug: string) => void;
  onSaveLogin: (slug: string) => void;
  onCancelLogin: (slug: string) => void;
  onOpenSettings: () => void;
  onOpenAccounts: () => void;
}

function sessionDotColor(shop: ShopInfo): string {
  if (shop.session.login_active) return 'bg-amber-400 pulse-live';
  if (shop.session.valid === true) return 'bg-emerald-500';
  if (shop.session.valid === false || !shop.session.exists) return 'bg-red-500';
  return 'bg-amber-400';
}

function sessionLabel(shop: ShopInfo): string {
  if (shop.session.login_active) return 'รอ Login ในเบราว์เซอร์...';
  if (shop.session.valid === true) return 'Session พร้อมใช้งาน';
  if (!shop.session.exists) return 'ยังไม่ได้ Login';
  if (shop.session.valid === false) return 'Session หมดอายุ';
  return 'มีไฟล์ Session (ยังไม่เช็ค)';
}

export const SidebarNav: React.FC<SidebarNavProps> = ({
  collapsed,
  onToggleCollapse,
  shops,
  activeShopSlug,
  activeView,
  historyCount,
  activeJobsCount,
  checkingSlug,
  onSelectShop,
  onSelectView,
  onCheckSession,
  onStartLogin,
  onSaveLogin,
  onCancelLogin,
  onOpenSettings,
  onOpenAccounts,
}) => {
  const activeShop = shops.find(s => s.slug === activeShopSlug) || shops[0];

  return (
    <div className="flex h-full flex-col bg-card/40">
      {/* Brand Header */}
      <div
        className={cn(
          'flex h-14 shrink-0 items-center border-b border-border px-3',
          collapsed ? 'justify-center' : 'justify-between'
        )}
      >
        {!collapsed && (
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-primary/15 text-primary">
              <CalendarCheck className="h-4 w-4" />
            </div>
            <div className="leading-tight">
              <div className="text-sm font-semibold tracking-tight text-foreground">TableDeck</div>
              <div className="text-[10px] text-muted-foreground">Booking Control Room</div>
            </div>
          </div>
        )}
        {onToggleCollapse && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'ขยายแถบด้านข้าง' : 'ย่อแถบด้านข้าง'}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4 text-muted-foreground" />
            ) : (
              <PanelLeftClose className="h-4 w-4 text-muted-foreground" />
            )}
          </Button>
        )}
      </div>

      {/* Navigation + Shops */}
      <div className="flex-1 space-y-5 overflow-y-auto p-2.5">
        <div>
          {!collapsed && (
            <div className="mb-1.5 px-2 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
              ร้านค้า ({shops.length})
            </div>
          )}
          <div className="space-y-1">
            {shops.map(shop => {
              const selected = activeView === 'book' && shop.slug === activeShopSlug;
              const openStr = `${String(shop.timing.open_hour).padStart(2, '0')}:${String(shop.timing.open_minute).padStart(2, '0')}`;
              return (
                <button
                  key={shop.slug}
                  type="button"
                  onClick={() => {
                    onSelectShop(shop.slug);
                    onSelectView('book');
                  }}
                  title={collapsed ? `${shop.name} (${openStr})` : undefined}
                  className={cn(
                    'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm transition-colors',
                    selected
                      ? 'bg-secondary text-foreground font-medium'
                      : 'text-muted-foreground hover:bg-secondary/50 hover:text-foreground',
                    collapsed && 'justify-center px-0'
                  )}
                >
                  <div className="relative flex h-6 w-6 shrink-0 items-center justify-center rounded bg-background border border-border">
                    <Store className="h-3.5 w-3.5" />
                    <span
                      className={cn(
                        'absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full ring-2 ring-card',
                        sessionDotColor(shop)
                      )}
                    />
                  </div>
                  {!collapsed && (
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] leading-snug">{shop.name}</div>
                      <div className="flex items-center gap-1.5 font-mono text-[11px] text-muted-foreground">
                        <Clock className="h-2.5 w-2.5" />
                        <span>เปิด {openStr}</span>
                        <span>·</span>
                        <span>{shop.has_seatmap ? 'Seat Map' : 'Form'}</span>
                      </div>
                    </div>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        <div>
          {!collapsed && (
            <div className="mb-1.5 px-2 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
              มุมมอง
            </div>
          )}
          <div className="space-y-1">
            <button
              type="button"
              onClick={() => onSelectView('book')}
              className={cn(
                'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors',
                activeView === 'book'
                  ? 'bg-secondary text-foreground font-medium'
                  : 'text-muted-foreground hover:bg-secondary/50 hover:text-foreground',
                collapsed && 'justify-center px-0'
              )}
            >
              <CalendarCheck className="h-4 w-4 shrink-0" />
              {!collapsed && (
                <>
                  <span className="flex-1 text-left text-[13px]">หน้าจอง & คิวงาน</span>
                  {activeJobsCount > 0 && (
                    <span className="rounded bg-primary/20 px-1.5 py-0.5 font-mono text-[11px] text-blue-400">
                      {activeJobsCount}
                    </span>
                  )}
                </>
              )}
            </button>
            <button
              type="button"
              onClick={() => onSelectView('history')}
              className={cn(
                'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors',
                activeView === 'history'
                  ? 'bg-secondary text-foreground font-medium'
                  : 'text-muted-foreground hover:bg-secondary/50 hover:text-foreground',
                collapsed && 'justify-center px-0'
              )}
            >
              <History className="h-4 w-4 shrink-0" />
              {!collapsed && (
                <>
                  <span className="flex-1 text-left text-[13px]">ประวัติการจอง</span>
                  <span className="font-mono text-[11px] text-muted-foreground">{historyCount}</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>

      {/* Footer: Active Shop Session Control */}
      {activeShop && (
        <div className="border-t border-border p-2.5">
          {collapsed ? (
            <div className="flex flex-col items-center gap-1.5">
              <Button
                variant="outline"
                size="icon"
                title="Login LINE"
                onClick={() => onStartLogin(activeShop.slug)}
              >
                <KeyRound className="h-4 w-4" />
              </Button>
              <Button variant="ghost" size="icon" title="ตั้งค่าร้าน" onClick={onOpenSettings}>
                <Settings className="h-4 w-4" />
              </Button>
            </div>
          ) : (
            <div className="space-y-2.5 rounded-md border border-border bg-background/70 p-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className={cn('h-2 w-2 shrink-0 rounded-full', sessionDotColor(activeShop))} />
                  <span className="truncate text-xs font-medium text-foreground">
                    {activeShop.name}
                  </span>
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  onClick={() => onCheckSession(activeShop.slug)}
                  disabled={checkingSlug === activeShop.slug || activeShop.session.login_active}
                  title="เช็ค Session"
                >
                  <RefreshCw
                    className={cn('h-3.5 w-3.5', checkingSlug === activeShop.slug && 'animate-spin')}
                  />
                </Button>
              </div>
              <div className="text-[11px] text-muted-foreground">
                <div>{sessionLabel(activeShop)}</div>
                <div className="font-mono text-[10px] text-zinc-500">
                  sessions/{activeShop.session.file}
                </div>
              </div>
              {activeShop.session.login_active ? (
                <div className="flex gap-1.5">
                  <Button
                    size="xs"
                    className="flex-1"
                    onClick={() => onSaveLogin(activeShop.slug)}
                  >
                    <Save className="h-3 w-3" />
                    บันทึก Session
                  </Button>
                  <Button
                    variant="outline"
                    size="xs"
                    onClick={() => onCancelLogin(activeShop.slug)}
                    aria-label="ยกเลิก Login"
                  >
                    <X className="h-3 w-3" />
                  </Button>
                </div>
              ) : (
                <div className="space-y-1.5">
                  <div className="flex gap-1.5">
                    <Button
                      variant={activeShop.session.valid === true ? 'outline' : 'default'}
                      size="xs"
                      className="flex-1"
                      onClick={() => onStartLogin(activeShop.slug)}
                    >
                      <LogIn className="h-3 w-3" />
                      {activeShop.session.exists ? 'Login ใหม่' : 'Login LINE'}
                    </Button>
                    <Button
                      variant="outline"
                      size="xs"
                      onClick={onOpenSettings}
                      title="ตั้งค่าร้าน"
                    >
                      <Settings className="h-3 w-3" />
                    </Button>
                  </div>
                  <Button
                    variant="ghost"
                    size="xs"
                    className="w-full justify-between border border-border/70 bg-card/60 px-2 text-[11px]"
                    onClick={onOpenAccounts}
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <Users className="h-3 w-3 text-blue-400" />
                      <span>จัดการบัญชี ({activeShop.accounts?.length || 1})</span>
                    </span>
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {(activeShop.accounts || []).filter(a => a.session.exists).length}/
                      {activeShop.accounts?.length || 1} พร้อม
                    </span>
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
