"""Server-time sync — Edge-Detection HTTP Date Probing + RTT Lead Telemetry

จับจังหวะที่ HTTP `Date` header ของ server เปลี่ยนวินาที (T → T+1) เป๊ะๆ
แทนการสุ่มอ่านหยาบๆ ซึ่งเดิมคลาดได้ถึง ±500ms
วิธี Edge-Detection บีบความคลาดเคลื่อนเหลือระดับ ~±15–35ms และได้ค่า RTT จริง
สำหรับชดเชยเวลาเดินทางขาไป (RTT Lead)
"""
import asyncio
import time
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urlparse


@dataclass
class ClockSync:
    offset: float              # วินาที: server_clock − local_clock (+ = server เร็วกว่าเครื่อง)
    rtt_ms: float              # median RTT ของ warm HTTP/2 connection (ms)
    min_rtt_ms: float          # min RTT ที่วัดได้ (ms)
    uncertainty_ms: float      # ความคลาดเคลื่อนประมาณการ (±ms)
    edges: int                 # จำนวน edge transition ที่จับได้
    source: str = "edge"       # "page-edge" | "api-edge" | "fallback"

    @property
    def lead_ms(self) -> float:
        """ครึ่งหนึ่งของ RTT สำหรับยิงล่วงหน้าให้แพ็กเก็ตไปถึง server พอดี (cap ที่ 250ms)"""
        return min(max(self.rtt_ms / 2.0, 0.0), 250.0)

    def to_dict(self) -> dict:
        return {
            "offset": round(self.offset, 4),
            "rtt_ms": round(self.rtt_ms, 1),
            "min_rtt_ms": round(self.min_rtt_ms, 1),
            "uncertainty_ms": round(self.uncertainty_ms, 1),
            "lead_ms": round(self.lead_ms, 1),
            "edges": self.edges,
            "source": self.source,
        }


def _parse_http_date(date_hdr: str) -> Optional[float]:
    if not date_hdr:
        return None
    try:
        dt = parsedate_to_datetime(date_hdr)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


async def _probe_via_page(page, path_or_url: str, *, timeout_ms: int = 1200):
    """ยิง HEAD ภายใน browser context เพื่อใช้ HTTP/2 socket เดียวกับตอนยิงจริง (มี AbortController timeout)"""
    try:
        res = await asyncio.wait_for(
            page.evaluate("""async ({ url, timeoutMs }) => {
                const t0 = Date.now();
                const p0 = performance.now();
                const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
                const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
                try {
                    const r = await fetch(url, {
                        method: "HEAD",
                        cache: "no-store",
                        signal: ctrl ? ctrl.signal : undefined,
                    });
                    const p1 = performance.now();
                    const t1 = Date.now();
                    return {
                        ok: true,
                        date: r.headers.get("date") || "",
                        t0: t0 / 1000,
                        t1: t1 / 1000,
                        rtt: (p1 - p0) / 1000,
                    };
                } catch (e) {
                    return { ok: false, err: String(e) };
                } finally {
                    if (timer) clearTimeout(timer);
                }
            }""", {"url": path_or_url, "timeoutMs": int(timeout_ms)}),
            timeout=(timeout_ms / 1000.0) + 0.8,
        )
    except Exception:
        return None
    if not res or not res.get("ok") or not res.get("date"):
        return None
    srv = _parse_http_date(res["date"])
    if srv is None:
        return None
    mid = (res["t0"] + res["t1"]) / 2.0
    return (srv, mid, float(res["rtt"]))


async def _probe_via_api(api_request, url: str, *, timeout_ms: int = 2500):
    t0 = time.time()
    p0 = time.perf_counter()
    try:
        resp = await api_request.head(url, timeout=timeout_ms)
        date_hdr = resp.headers.get("date")
    except Exception:
        return None
    p1 = time.perf_counter()
    t1 = time.time()
    srv = _parse_http_date(date_hdr or "")
    if srv is None:
        return None
    return (srv, (t0 + t1) / 2.0, p1 - p0)


async def keepalive_ping(page, url: str, *, timeout_ms: int = 1200) -> Optional[float]:
    """อุ่น HTTP/2 + TLS socket ใน browser ก่อนเวลายิงจริง คืนค่า RTT (ms)"""
    try:
        parsed = urlparse(url)
        target = parsed.path or "/"
        res = await asyncio.wait_for(
            page.evaluate("""async ({ u, timeoutMs }) => {
                const p0 = performance.now();
                const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
                const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
                try {
                    await fetch(u, {
                        method: "HEAD",
                        cache: "no-store",
                        signal: ctrl ? ctrl.signal : undefined,
                    });
                    return performance.now() - p0;
                } catch {
                    return null;
                } finally {
                    if (timer) clearTimeout(timer);
                }
            }""", {"u": target, "timeoutMs": int(timeout_ms)}),
            timeout=(timeout_ms / 1000.0) + 0.5,
        )
        return float(res) if res is not None else None
    except Exception:
        return None


async def measure_clock(
    api_request,
    url: str,
    *,
    page=None,
    edges_target: int = 2,
    fast: bool = False,
    logger=None,
) -> ClockSync:
    """วัด server clock ด้วย Second-Edge Probing (T → T+1)

    - ถ้าส่ง `page` มาด้วย (และโหลด origin เดียวกันแล้ว) จะยิงผ่าน browser fetch()
      เพื่อวัด RTT ของ socket เดียวกับตอนยิงจริง + อุ่น TLS ไปในตัว
    - fast=True: จับ 1 edge transition (~1.1s) เหมาะสำหรับ re-sync ก่อนยิง 8 วินาที
    """
    want_edges = 1 if fast else max(1, edges_target)
    use_page = False
    probe_target = url

    if page is not None:
        try:
            cur_host = urlparse(page.url).netloc
            tgt_parsed = urlparse(url)
            if cur_host and cur_host == tgt_parsed.netloc:
                probe_target = tgt_parsed.path or "/"
                warm = await _probe_via_page(page, probe_target)
                if warm is not None:
                    use_page = True
        except Exception:
            use_page = False

    async def do_probe():
        if use_page:
            return await _probe_via_page(page, probe_target)
        return await _probe_via_api(api_request, url)

    # 1) Warm-up TCP/TLS handshake (ทิ้งค่า RTT แรกเพราะรวม handshake)
    if not use_page:
        await do_probe()

    edge_offsets = []
    edge_uncertainties_ms = []
    rtts_ms = []
    fallback_offsets = []

    max_duration = 1.6 if fast else 3.2
    deadline = time.perf_counter() + max_duration

    prev_srv = None
    prev_mid = None

    while len(edge_offsets) < want_edges and time.perf_counter() < deadline:
        sample = await do_probe()
        if sample is None:
            await asyncio.sleep(0.05)
            continue

        srv, mid, rtt = sample
        rtt_ms = rtt * 1000.0
        rtts_ms.append(rtt_ms)
        # Fallback sample (ชดเชย bias +0.5s จากการปัดเศษวินาทีลงของ HTTP Date)
        fallback_offsets.append((srv + 0.5) - mid)

        if prev_srv is not None:
            delta_srv = srv - prev_srv
            gap_s = mid - prev_mid
            # จับจังหวะเปลี่ยนวินาทีเป๊ะ (ข้ามทีละ 1s และช่องว่างระหว่าง 2 probe แคบพอ)
            if 0.9 <= delta_srv <= 1.1 and 0.0 < gap_s <= 0.35:
                tick_local = (prev_mid + mid) / 2.0
                off = srv - tick_local
                # ความไม่แน่นอน = ครึ่งของช่องว่างระหว่าง 2 probe รวมกับ half-RTT ขั้นต่ำ
                unc_ms = max((gap_s * 500.0), (rtt_ms / 2.0))
                edge_offsets.append(off)
                edge_uncertainties_ms.append(unc_ms)
                if logger:
                    logger.debug(
                        "timesync edge #%d: offset=%+.4fs gap=%.0fms rtt=%.0fms unc=±%.0fms",
                        len(edge_offsets), off, gap_s * 1000.0, rtt_ms, unc_ms,
                    )
                if len(edge_offsets) >= want_edges:
                    break
                # รออีก ~0.72s เพื่อข้ามช่วงกลางวินาทีไปดัก edge ถัดไป (ประหยัด request)
                await asyncio.sleep(0.72)
                prev_srv = None
                prev_mid = None
                continue

        prev_srv = srv
        prev_mid = mid

        # ถ้ายังอยู่ห่างจากขอบวินาที (เช่น เพิ่งเปลี่ยนไป) จะ sleep นานหน่อย; ปกติ probe ถี่ ~25ms
        await asyncio.sleep(0.025)

    rtts_ms.sort()
    med_rtt = rtts_ms[len(rtts_ms) // 2] if rtts_ms else 80.0
    min_rtt = rtts_ms[0] if rtts_ms else med_rtt

    if edge_offsets:
        # เลือกค่า offset จาก edge ที่ uncertainty แคบที่สุด (หรือ median ถ้า >= 3)
        paired = sorted(zip(edge_uncertainties_ms, edge_offsets), key=lambda x: x[0])
        if len(paired) >= 3:
            offs_sorted = sorted(edge_offsets)
            final_off = offs_sorted[len(offs_sorted) // 2]
            final_unc = paired[0][0]
        else:
            final_unc, final_off = paired[0]
        src = "page-edge" if use_page else "api-edge"
        sync = ClockSync(
            offset=final_off,
            rtt_ms=med_rtt,
            min_rtt_ms=min_rtt,
            uncertainty_ms=final_unc,
            edges=len(edge_offsets),
            source=src,
        )
        if logger:
            logger.info(
                "  🕐 clock sync: offset %+.3fs (±%.0fms) · RTT %.0fms (min %.0fms) · lead %.0fms [%s]",
                sync.offset, sync.uncertainty_ms, sync.rtt_ms, sync.min_rtt_ms, sync.lead_ms, src,
            )
        return sync

    if fallback_offsets:
        fallback_offsets.sort()
        final_off = fallback_offsets[len(fallback_offsets) // 2]
        sync = ClockSync(
            offset=final_off,
            rtt_ms=med_rtt,
            min_rtt_ms=min_rtt,
            uncertainty_ms=350.0,
            edges=0,
            source="fallback",
        )
        if logger:
            logger.warning(
                "  ⚠️  timesync fallback: offset %+.2fs (±350ms) · RTT %.0fms",
                sync.offset, sync.rtt_ms,
            )
        return sync

    if logger:
        logger.warning("  ⚠️  timesync ล้มเหลว — ใช้นาฬิกาเครื่อง")
    return ClockSync(offset=0.0, rtt_ms=80.0, min_rtt_ms=80.0, uncertainty_ms=500.0, edges=0, source="none")


async def measure_offset(api_request, url: str, samples: int = 5, logger=None) -> float:
    """Backwards-compatible wrapper — คืนค่า offset (วินาที)"""
    sync = await measure_clock(api_request, url, edges_target=2, logger=logger)
    return sync.offset
