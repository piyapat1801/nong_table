import React, { useEffect, useState } from 'react';
import { formatBangkokClock, formatCountdown } from '@/lib/utils';

export function useNow(intervalMs = 1000): number {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return nowMs;
}

export const LiveIctClock: React.FC = () => {
  const nowMs = useNow(1000);
  return <>ICT {formatBangkokClock(nowMs)}</>;
};

export const LiveCountdown: React.FC<{ fireAt: string; prefix?: string }> = ({ fireAt, prefix = '' }) => {
  const nowMs = useNow(1000);
  return (
    <>
      {prefix}
      {formatCountdown(fireAt, nowMs)}
    </>
  );
};
