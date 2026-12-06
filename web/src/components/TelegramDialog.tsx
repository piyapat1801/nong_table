import React, { useEffect, useState } from 'react';
import { ExternalLink, RefreshCw, Send } from 'lucide-react';
import type { TelegramStatus } from '@/types';
import { Badge, Button, Dialog, Input } from './ui';

export interface TelegramDialogProps {
  open: boolean;
  status: TelegramStatus | null;
  busy: boolean;
  onClose: () => void;
  onSave: (patch: { bot_token?: string; chat_id?: string; enabled?: boolean }) => Promise<boolean>;
  onDetect: () => Promise<string | null>;
  onTest: () => Promise<void>;
}

export const TelegramDialog: React.FC<TelegramDialogProps> = ({
  open,
  status,
  busy,
  onClose,
  onSave,
  onDetect,
  onTest,
}) => {
  const [tokenInput, setTokenInput] = useState('');
  const [chatId, setChatId] = useState('');
  const [enabled, setEnabled] = useState(true);
  const initializedRef = React.useRef(false);

  useEffect(() => {
    if (!open) {
      initializedRef.current = false;
      return;
    }
    if (!status || initializedRef.current) return;
    initializedRef.current = true;
    setTokenInput('');
    setChatId(status.chat_id || '');
    setEnabled(status.enabled);
  }, [open, status]);

  const botUsername = status?.bot_username || 'table_nong_bot';
  const botLink = `https://t.me/${botUsername}`;
  const hasUnsavedChatId = chatId.trim() !== (status?.chat_id || '').trim();
  const canSendTest = Boolean(status?.has_token && status?.chat_id && !hasUnsavedChatId && !tokenInput.trim());

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="แจ้งเตือนผ่าน Telegram"
      subtitle="ส่งผลจองโต๊ะ (สำเร็จ / ล้มเหลว) พร้อมปุ่มลิงก์ชำระเงินทันที · บันทึกลงไฟล์ .env"
    >
      <form
        className="space-y-3.5"
        onSubmit={async e => {
          e.preventDefault();
          const ok = await onSave({
            bot_token: tokenInput.trim() || undefined,
            chat_id: chatId.trim(),
            enabled,
          });
          if (ok) {
            setTokenInput('');
          }
        }}
      >
        {/* Status Banner */}
        <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-background/70 px-3 py-2.5 text-xs">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="font-medium text-foreground">
                {status?.bot_name || 'Telegram Bot'}
              </span>
              {status?.bot_username && (
                <a
                  href={botLink}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 font-mono text-[11px] text-blue-400 hover:underline"
                >
                  @{status.bot_username}
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
            <div className="mt-0.5 text-[11px] text-muted-foreground">
              {status?.configured
                ? `พร้อมส่งแจ้งเตือนไปที่ Chat ID ${status.chat_id}`
                : !status?.enabled
                  ? 'ปิดการแจ้งเตือนชั่วคราว'
                  : !status?.has_token
                    ? 'ยังไม่ได้ใส่ Bot Token'
                    : 'ยังไม่มี Chat ID — กด Start ที่บอทแล้วกด "ดึง Chat ID อัตโนมัติ"'}
            </div>
          </div>
          <Badge variant={status?.configured ? 'success' : status?.enabled ? 'warning' : 'outline'}>
            {status?.configured ? 'พร้อมใช้งาน' : !status?.enabled ? 'ปิดอยู่' : 'รอ Chat ID'}
          </Badge>
        </div>

        {/* Enable Toggle */}
        <label className="flex cursor-pointer items-center justify-between rounded-md border border-border bg-background/40 px-3 py-2 text-xs">
          <div>
            <div className="font-medium text-foreground">เปิดแจ้งเตือนอัตโนมัติ</div>
            <div className="text-[11px] text-muted-foreground">
              ส่งข้อความเข้า Telegram ทุกครั้งที่จองจริงสำเร็จหรือพลาด (ไม่ส่งตอน Dry Run)
            </div>
          </div>
          <input
            type="checkbox"
            checked={enabled}
            onChange={e => setEnabled(e.target.checked)}
            className="h-4 w-4 accent-blue-500"
          />
        </label>

        {/* Chat ID + Auto-Detect */}
        <div>
          <div className="mb-1 flex items-center justify-between">
            <label className="text-xs font-medium text-muted-foreground">Chat ID ผู้รับแจ้งเตือน</label>
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={busy || !status?.has_token}
              onClick={async () => {
                const detected = await onDetect();
                if (detected) setChatId(detected);
              }}
            >
              <RefreshCw className={`h-3 w-3 ${busy ? 'animate-spin' : ''}`} />
              ดึง Chat ID อัตโนมัติ
            </Button>
          </div>
          <Input
            value={chatId}
            onChange={e => setChatId(e.target.value)}
            placeholder="กด Start ที่บอทใน Telegram แล้วกดปุ่มดึงอัตโนมัติด้านบน"
            className="font-mono text-xs"
          />
          <p className="mt-1 text-[11px] text-muted-foreground">
            1) เปิด{' '}
            <a href={botLink} target="_blank" rel="noreferrer" className="text-blue-400 hover:underline">
              t.me/{botUsername}
            </a>{' '}
            แล้วกด <strong>Start</strong> → 2) กดปุ่ม <strong>ดึง Chat ID อัตโนมัติ</strong>
          </p>
        </div>

        {/* Bot Token (optional update) */}
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            Bot Token {status?.has_token ? `(ปัจจุบัน: ${status.token_masked})` : ''}
          </label>
          <Input
            type="password"
            value={tokenInput}
            onChange={e => setTokenInput(e.target.value)}
            placeholder={status?.has_token ? 'เว้นว่างไว้หากใช้ Token เดิม' : '123456:ABC-DEF...'}
            className="font-mono text-xs"
          />
        </div>

        {/* Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy || !canSendTest}
            title={
              !canSendTest && (hasUnsavedChatId || tokenInput.trim())
                ? 'กรุณากดบันทึกการตั้งค่าก่อนส่งข้อความทดสอบ'
                : undefined
            }
            onClick={onTest}
          >
            <Send className="h-3.5 w-3.5" />
            ส่งข้อความทดสอบ
          </Button>
          <div className="flex items-center gap-2">
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
              ปิด
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? 'กำลังบันทึก...' : 'บันทึกการตั้งค่า'}
            </Button>
          </div>
        </div>
      </form>
    </Dialog>
  );
};
