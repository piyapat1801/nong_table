import React, { useState } from 'react';
import { Bookmark, BookmarkPlus, Trash2, X } from 'lucide-react';
import type { BookingPreset } from '@/types';
import { Button, Input } from './ui';

export interface PresetBarProps {
  presets: BookingPreset[];
  onApply: (preset: BookingPreset) => void;
  onSaveCurrent: (name: string) => Promise<boolean>;
  onDelete: (presetId: string) => Promise<void>;
}

export const PresetBar: React.FC<PresetBarProps> = ({
  presets,
  onApply,
  onSaveCurrent,
  onDelete,
}) => {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      const ok = await onSaveCurrent(name.trim());
      if (ok) {
        setName('');
        setCreating(false);
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="rounded-lg border border-border bg-card/70 px-3 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground">
            <Bookmark className="h-3 w-3 text-blue-400" />
            <span>Preset:</span>
          </span>
          {presets.length === 0 ? (
            <span className="text-[11px] text-zinc-500">ยังไม่มีชุดที่บันทึกไว้</span>
          ) : (
            presets.map(p => (
              <div
                key={p.id}
                className="inline-flex items-center overflow-hidden rounded-md border border-border bg-background/80 text-[11px]"
              >
                <button
                  type="button"
                  onClick={() => onApply(p)}
                  className="px-2 py-1 text-foreground transition-colors hover:bg-secondary/70"
                  title={`${p.person} คน${p.seat_override.length ? ` · โต๊ะ ${p.seat_override.join('+')}` : ''}${p.account_ids.length > 1 ? ` · ${p.account_ids.length} บัญชี` : ''}`}
                >
                  {p.name}
                </button>
                <button
                  type="button"
                  onClick={() => onDelete(p.id)}
                  title={`ลบ Preset "${p.name}"`}
                  aria-label={`ลบ Preset ${p.name}`}
                  className="border-l border-border/80 px-1.5 py-1 text-zinc-500 transition-colors hover:bg-red-500/15 hover:text-red-400"
                >
                  <Trash2 className="h-2.5 w-2.5" />
                </button>
              </div>
            ))
          )}
        </div>

        {!creating && (
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="h-6 px-2 text-[11px]"
            onClick={() => setCreating(true)}
          >
            <BookmarkPlus className="h-3 w-3" />
            <span>บันทึก Preset</span>
          </Button>
        )}
      </div>

      {creating && (
        <form onSubmit={handleSave} className="mt-2 flex items-center gap-1.5 border-t border-border/80 pt-2">
          <Input
            value={name}
            onChange={e => setName(e.target.value)}
            placeholder="ชื่อ Preset เช่น ศุกร์ 10 คน หน้าเวที"
            className="h-7 flex-1 text-xs"
            autoFocus
          />
          <Button type="submit" size="xs" disabled={saving || !name.trim()}>
            {saving ? 'กำลังบันทึก...' : 'บันทึก'}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            aria-label="ปิดการสร้าง Preset"
            onClick={() => {
              setCreating(false);
              setName('');
            }}
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        </form>
      )}
    </div>
  );
};
