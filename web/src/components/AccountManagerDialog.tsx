import React, { useState } from 'react';
import {
  Check,
  Edit3,
  LogIn,
  Plus,
  RefreshCw,
  Save,
  Trash2,
  Users,
  X,
} from 'lucide-react';
import type { ShopAccount, ShopInfo } from '@/types';
import { cn } from '@/lib/utils';
import { Badge, Button, Dialog, Input } from './ui';

export interface AccountManagerDialogProps {
  open: boolean;
  shop: ShopInfo | null;
  busyKeys: Set<string>;
  onClose: () => void;
  onCreateAccount: (slug: string, label: string, defaultPhone: string) => Promise<boolean>;
  onUpdateAccount: (slug: string, accountId: string, label: string, defaultPhone: string) => Promise<boolean>;
  onDeleteAccount: (slug: string, accountId: string) => Promise<boolean>;
  onCheckAccount: (slug: string, accountId: string) => Promise<void>;
  onCheckAll: (slug: string) => Promise<void>;
  onStartLogin: (slug: string, accountId: string) => Promise<void>;
  onSaveLogin: (slug: string, accountId: string) => Promise<void>;
  onCancelLogin: (slug: string, accountId: string) => Promise<void>;
}

function accountDot(acc: ShopAccount): string {
  if (acc.session.login_active) return 'bg-amber-400 pulse-live';
  if (acc.session.valid === true) return 'bg-emerald-500';
  if (acc.session.valid === false || !acc.session.exists) return 'bg-red-500';
  return 'bg-amber-400';
}

function accountStatusText(acc: ShopAccount): string {
  if (acc.session.login_active) return 'รอ Login ในเบราว์เซอร์...';
  if (acc.session.valid === true) return 'Session พร้อมใช้งาน';
  if (!acc.session.exists) return 'ยังไม่ได้ Login';
  if (acc.session.valid === false) return 'Session หมดอายุ';
  return 'มีไฟล์ Session (ยังไม่เช็ค)';
}

export const AccountManagerDialog: React.FC<AccountManagerDialogProps> = ({
  open,
  shop,
  busyKeys,
  onClose,
  onCreateAccount,
  onUpdateAccount,
  onDeleteAccount,
  onCheckAccount,
  onCheckAll,
  onStartLogin,
  onSaveLogin,
  onCancelLogin,
}) => {
  const [newLabel, setNewLabel] = useState('');
  const [newPhone, setNewPhone] = useState('');
  const [adding, setAdding] = useState(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editLabel, setEditLabel] = useState('');
  const [editPhone, setEditPhone] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  if (!shop) return null;

  const accounts = shop.accounts || [];

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newLabel.trim()) return;
    setAdding(true);
    try {
      const ok = await onCreateAccount(shop.slug, newLabel.trim(), newPhone.trim());
      if (ok) {
        setNewLabel('');
        setNewPhone('');
      }
    } finally {
      setAdding(false);
    }
  };

  const startEdit = (acc: ShopAccount) => {
    setEditingId(acc.id);
    setEditLabel(acc.label);
    setEditPhone(acc.default_phone || '');
    setConfirmDeleteId(null);
  };

  const commitEdit = async (accId: string) => {
    if (!editLabel.trim() || savingEdit) return;
    setSavingEdit(true);
    try {
      const ok = await onUpdateAccount(shop.slug, accId, editLabel.trim(), editPhone.trim());
      if (ok) {
        setEditingId(null);
      }
    } finally {
      setSavingEdit(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`จัดการบัญชี — ${shop.name}`}
      subtitle="เพิ่มหลายบัญชี LINE ต่อร้าน ตั้งเบอร์โทรประจำบัญชี และตรวจ Session แยกได้อิสระ"
    >
      <div className="space-y-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <Users className="h-3.5 w-3.5 text-blue-400" />
            <span>ทั้งหมด {accounts.length} บัญชี</span>
          </div>
          <Button
            variant="outline"
            size="xs"
            disabled={busyKeys.has(`all:${shop.slug}`)}
            onClick={() => onCheckAll(shop.slug)}
          >
            <RefreshCw
              className={cn('h-3 w-3', busyKeys.has(`all:${shop.slug}`) && 'animate-spin')}
            />
            <span>เช็คทุกบัญชี</span>
          </Button>
        </div>

        {/* Account List */}
        <div className="max-h-72 space-y-2 overflow-y-auto pr-0.5">
          {accounts.map(acc => {
            const isEditing = editingId === acc.id;
            const isChecking = busyKeys.has(`check:${shop.slug}:${acc.id}`);
            const isLoginBusy = busyKeys.has(`login:${shop.slug}:${acc.id}`);
            const isDeletingBusy = busyKeys.has(`delacc:${shop.slug}:${acc.id}`);
            const isDeleting = confirmDeleteId === acc.id;

            return (
              <div
                key={acc.id}
                className="rounded-md border border-border bg-background/60 p-3 text-xs"
              >
                {isEditing ? (
                  <div className="space-y-2">
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <div>
                        <label className="mb-1 block text-[11px] text-muted-foreground">
                          ชื่อเรียกบัญชี
                        </label>
                        <Input
                          value={editLabel}
                          onChange={e => setEditLabel(e.target.value)}
                          placeholder="เช่น บัญชีหลัก / บัญชีแฟน"
                          className="h-8 text-xs"
                        />
                      </div>
                      <div>
                        <label className="mb-1 block text-[11px] text-muted-foreground">
                          เบอร์โทรประจำบัญชี (ไม่บังคับ)
                        </label>
                        <Input
                          value={editPhone}
                          onChange={e => setEditPhone(e.target.value)}
                          placeholder={shop.defaults.phone || 'ใช้เบอร์ default ของร้าน'}
                          className="h-8 text-xs"
                        />
                      </div>
                    </div>
                    <div className="flex justify-end gap-1.5">
                      <Button variant="outline" size="xs" onClick={() => setEditingId(null)} disabled={savingEdit}>
                        ยกเลิก
                      </Button>
                      <Button size="xs" onClick={() => commitEdit(acc.id)} disabled={savingEdit || !editLabel.trim()}>
                        <Check className="h-3 w-3" />
                        <span>{savingEdit ? 'กำลังบันทึก...' : 'บันทึก'}</span>
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={cn('h-2 w-2 shrink-0 rounded-full', accountDot(acc))} />
                          <span className="font-semibold text-foreground">{acc.label}</span>
                          {acc.id === 'default' && (
                            <Badge variant="secondary" className="text-[10px]">
                              default
                            </Badge>
                          )}
                          {acc.default_phone && (
                            <span className="font-mono text-[10.5px] text-zinc-400">
                              · {acc.default_phone}
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                          <span>{accountStatusText(acc)}</span>
                          <span className="font-mono text-[10px] text-zinc-500">
                            sessions/{acc.session.file}
                          </span>
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-7 w-7"
                          title="แก้ไขชื่อ/เบอร์บัญชี"
                          onClick={() => startEdit(acc)}
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </Button>
                        {acc.id !== 'default' && !isDeleting && (
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-7 w-7 text-red-400 hover:text-red-300"
                            title="ลบบัญชีนี้"
                            onClick={() => setConfirmDeleteId(acc.id)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        )}
                      </div>
                    </div>

                    {isDeleting ? (
                      <div className="flex items-center justify-between gap-2 rounded border border-red-500/30 bg-red-500/10 px-2.5 py-1.5">
                        <span className="text-[11px] text-red-200">ยืนยันลบบัญชี &ldquo;{acc.label}&rdquo; และไฟล์ Session?</span>
                        <div className="flex items-center gap-1">
                          <Button
                            variant="destructive"
                            size="xs"
                            disabled={isDeletingBusy}
                            onClick={async () => {
                              const ok = await onDeleteAccount(shop.slug, acc.id);
                              if (ok) setConfirmDeleteId(null);
                            }}
                          >
                            {isDeletingBusy ? 'กำลังลบ...' : 'ยืนยันลบ'}
                          </Button>
                          <Button variant="outline" size="xs" disabled={isDeletingBusy} onClick={() => setConfirmDeleteId(null)}>
                            ยกเลิก
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-wrap items-center gap-1.5">
                        {acc.session.login_active ? (
                          <>
                            <Button size="xs" disabled={isLoginBusy} onClick={() => onSaveLogin(shop.slug, acc.id)}>
                              <Save className="h-3 w-3" />
                              <span>บันทึก Session</span>
                            </Button>
                            <Button
                              variant="outline"
                              size="xs"
                              disabled={isLoginBusy}
                              onClick={() => onCancelLogin(shop.slug, acc.id)}
                            >
                              <X className="h-3 w-3" />
                              <span>ยกเลิก Login</span>
                            </Button>
                          </>
                        ) : (
                          <>
                            <Button
                              variant={acc.session.valid === true ? 'outline' : 'default'}
                              size="xs"
                              disabled={isLoginBusy}
                              onClick={() => onStartLogin(shop.slug, acc.id)}
                            >
                              <LogIn className="h-3 w-3" />
                              <span>{acc.session.exists ? 'Login ใหม่' : 'Login LINE'}</span>
                            </Button>
                            <Button
                              variant="outline"
                              size="xs"
                              disabled={isChecking || !acc.session.exists}
                              onClick={() => onCheckAccount(shop.slug, acc.id)}
                            >
                              <RefreshCw className={cn('h-3 w-3', isChecking && 'animate-spin')} />
                              <span>เช็ค Session</span>
                            </Button>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Add New Account Form */}
        <form onSubmit={handleAdd} className="space-y-2.5 border-t border-border pt-3">
          <div className="text-xs font-medium text-foreground">เพิ่มบัญชีใหม่</div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <Input
              value={newLabel}
              onChange={e => setNewLabel(e.target.value)}
              placeholder="ชื่อเรียกบัญชี เช่น บัญชีสำรอง 2"
              className="h-8 text-xs"
            />
            <Input
              value={newPhone}
              onChange={e => setNewPhone(e.target.value)}
              placeholder="เบอร์โทรประจำบัญชี (เว้นว่างได้)"
              className="h-8 text-xs"
            />
          </div>
          <div className="flex justify-end">
            <Button type="submit" size="xs" disabled={adding || !newLabel.trim()}>
              <Plus className="h-3.5 w-3.5" />
              <span>เพิ่มบัญชี</span>
            </Button>
          </div>
        </form>
      </div>
    </Dialog>
  );
};
