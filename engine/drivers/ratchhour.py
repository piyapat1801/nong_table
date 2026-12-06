"""Ratch Hour driver — Zero-Sleep Fast Path + tRPC plan pre-fetch + Duplicate-Safe Staggered Shoot"""
import asyncio
import json
import re
import time
from datetime import date
from urllib.parse import quote

from .base import BookingDriver

MONTHS_FULL_TH = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
                  "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
MONTHS_EN      = ["", "January", "February", "March", "April", "May", "June",
                  "July", "August", "September", "October", "November", "December"]


class RatchHourDriver(BookingDriver):
    def __init__(self, profile, logger):
        super().__init__(profile, logger)
        self._last_target_date = None
        self._prefetched_plan = None

    # ── payload ────────────────────────────────────────────────────────────
    def build_payload(self, name, person, phone, target_date: date, note=None) -> dict:
        self._last_target_date = target_date
        suffix   = self.p.payload.get("date_time_suffix", "T12:00:00.000Z")
        date_iso = f"{target_date.strftime('%Y-%m-%d')}{suffix}"
        meta = {"date": ["Date"]}
        if note is None:
            meta["note"] = ["undefined"]
        json_body = {
            "tablePlan": "__pending__",   # overwrite ตอน prepare_form
            "date": date_iso,
            "name": name, "person": person,
            "contactPhone": phone, "note": note,
        }
        json_body.update(self.p.payload.get("extra", {}))
        return {"0": {"json": json_body, "meta": {"values": meta}}}

    # ── pre-fetch tablePlan ผ่าน tRPC ตรง (ทำงานได้แม้หน้าเว็บซ่อนฟอร์มก่อน 12:00) ──
    async def _fetch_plans_trpc(self, page, target_date: date) -> list:
        suffix = self.p.payload.get("date_time_suffix", "T12:00:00.000Z")
        date_iso = f"{target_date.strftime('%Y-%m-%d')}{suffix}"
        inp = {"0": {"json": {"date": date_iso}, "meta": {"values": {"date": ["Date"]}}}}
        url = f"/api/trpc/table.checkTablePlanDate?batch=1&input={quote(json.dumps(inp, separators=(',', ':')))}"
        try:
            res = await page.evaluate("""async (u) => {
                const r = await fetch(u, { cache: "no-store" });
                if (!r.ok) return null;
                return await r.json();
            }""", url)
            if isinstance(res, list) and res:
                item = res[0]
                if isinstance(item, dict) and "error" not in item:
                    plans = ((item.get("result") or {}).get("data") or {}).get("json")
                    if isinstance(plans, list):
                        out = []
                        for pl in plans:
                            pid = pl.get("value") or pl.get("id")
                            if pid:
                                out.append({"id": pid, "label": pl.get("label") or str(pid)})
                        return out
        except Exception:
            pass
        return []

    # ── plan detection (DOM fallback) ────────────────────────────────────────
    async def detect_plans(self, page) -> list:
        sel = self.p.sel("plan_checkbox")
        try:
            await page.wait_for_selector(sel, timeout=4000)
            boxes = await page.locator(sel).all()
            out = []
            for cb in boxes:
                val = await cb.get_attribute("value")
                if not val or len(val) < 10:
                    continue
                label = await cb.evaluate("""el => {
                    const lbl = el.closest('label') || el.parentElement;
                    return lbl ? lbl.innerText.replace(/\\n/g,' ').trim() : el.value;
                }""")
                out.append({"id": val, "label": label})
            return out
        except Exception:
            return []

    # ── zero-sleep date picker (event-driven + assert) ───────────────────────
    async def _pick_date(self, page, target: date):
        # ถ้า URL ?date=YYYY-MM-DD ตั้งวันใน trigger ตรงอยู่แล้ว ไม่ต้องเปิดปฏิทินให้เสียเวลา
        try:
            trig_txt = await page.locator(self.p.sel("date_trigger")).first.inner_text(timeout=1500)
            day_ok = bool(re.search(rf"(?<!\d)0?{target.day}(?!\d)", trig_txt))
            m_ok = (MONTHS_EN[target.month] in trig_txt or MONTHS_FULL_TH[target.month] in trig_txt)
            y_ok = (str(target.year) in trig_txt or str(target.year + 543) in trig_txt)
            if day_ok and m_ok and y_ok:
                self.log.debug("  ✓ date trigger ตรงวันที่ %s อยู่แล้ว (skip calendar)", target)
                return
        except Exception:
            pass

        await page.locator(self.p.sel("date_trigger")).first.click()
        await page.wait_for_selector(self.p.sel("calendar"), timeout=8000)
        cap_loc = page.locator(self.p.sel("calendar_caption")).first
        await cap_loc.wait_for(state="visible", timeout=5000)

        matched = False
        for _ in range(6):
            caption = await cap_loc.inner_text()
            y_ok = str(target.year) in caption or str(target.year + 543) in caption
            m_ok = (MONTHS_EN[target.month] in caption
                    or MONTHS_FULL_TH[target.month] in caption)
            if y_ok and m_ok:
                matched = True
                break
            await page.locator(self.p.sel("next_month")).click()
            # รอ caption เปลี่ยนจริงแบบ event-driven แทน sleep 300ms
            try:
                await page.wait_for_function(
                    """({sel, prev}) => {
                        const el = document.querySelector(sel);
                        return el && el.innerText.trim() !== prev.trim();
                    }""",
                    arg={"sel": self.p.sel("calendar_caption"), "prev": caption},
                    timeout=2000,
                )
            except Exception:
                pass

        if not matched:
            raise RuntimeError(
                f"หาเดือน {MONTHS_EN[target.month]} {target.year} ในปฏิทินไม่เจอ — ยกเลิกกันจองผิดวัน"
            )

        day_sel = self.p.sel("day_button")
        day_btn = page.locator(f"{day_sel}:not(.rdp-day_outside)").filter(
            has_text=re.compile(rf"^{target.day}$")
        ).first
        await day_btn.wait_for(state="visible", timeout=3000)
        await day_btn.click()
        # รอปฏิทินปิดเองแบบ event-driven แทน sleep 400ms
        try:
            await page.locator(self.p.sel("calendar")).first.wait_for(state="hidden", timeout=1500)
        except Exception:
            pass

    # ── prepare ────────────────────────────────────────────────────────────
    async def prepare_form(self, page, payload: dict, target_date: date,
                           *, already_open: bool = True, dry_run: bool = False) -> bool:
        self._last_target_date = target_date
        pjson = payload["0"]["json"]
        date_str = target_date.strftime("%Y-%m-%d")

        # ส่ง ?date=YYYY-MM-DD ให้ Barism pre-select วันที่ทันที
        target_url = f"{self.p.booking_url}?date={date_str}"
        await page.goto(target_url, wait_until="domcontentloaded", timeout=20000)

        # พยายาม pre-fetch tablePlan ผ่าน tRPC ทันที (แม้ก่อน 12:00 ที่ฟอร์มยังไม่โชว์)
        trpc_plans = await self._fetch_plans_trpc(page, target_date)
        if trpc_plans:
            self._prefetched_plan = trpc_plans[0]
            payload["0"]["json"]["tablePlan"] = trpc_plans[0]["id"]

        try:
            await page.wait_for_selector(
                self.p.sel("name"),
                timeout=4000 if (not already_open or dry_run) else 15000,
            )
        except Exception:
            body_txt = ""
            try:
                body_txt = await page.locator("body").inner_text(timeout=2000)
            except Exception:
                pass
            if "ยังไม่สามารถจองโต๊ะได้" in body_txt or "ยังไม่ถึงเวลา" in body_txt:
                if not already_open and not dry_run:
                    plan_note = f" · pre-fetch plan {self._prefetched_plan['id']}" if self._prefetched_plan else ""
                    self.log.info(
                        "  ✓ Pre-warm Ratch Hour พร้อม (ยังไม่ถึง 12:00%s) — จะเปิดฟอร์ม+ยิงทันทีตอน 12:00:00",
                        plan_note,
                    )
                    return False
                raise RuntimeError("Ratch Hour ปิดรับจองนอกเวลา (เปิดเฉพาะ 12:00–17:00 น.) — ลอง --dry-run ช่วง 12:00–17:00 หรือตั้งคิวรอ 12:00")
            raise

        await self._pick_date(page, target_date)

        # เลือก tablePlan (ใช้ที่ pre-fetch มาก่อน ถ้าไม่มีค่อย detect จาก DOM → cache)
        plans = trpc_plans or await self.detect_plans(page)
        if plans:
            live_id = plans[0]["id"]
            payload["0"]["json"]["tablePlan"] = live_id
            try:
                cb = page.locator(f'{self.p.sel("plan_checkbox")}[value="{live_id}"]').first
                if await cb.count() > 0:
                    checked = await cb.is_checked()
                    if not checked:
                        await cb.click(timeout=2000)
            except Exception:
                pass
            self.log.info("  ✓ tablePlan  : %s (%s)", live_id, plans[0]["label"][:45])
            if len(plans) > 1:
                self.log.info("  ℹ️  มี %d slot — ใช้ slot แรก", len(plans))
        else:
            cached = self._cached_plan_id()
            if cached:
                payload["0"]["json"]["tablePlan"] = cached
                self.log.warning("  ⚠️  ไม่พบ plan บนหน้า — ใช้ cache: %s", cached)
            else:
                raise RuntimeError("ไม่พบ tablePlan ทั้งจากหน้าเว็บและ cache")

        # กรอกฟอร์มเร็วแบบขนาน
        fill_tasks = [
            page.locator(self.p.sel("name")).fill(pjson["name"]),
            page.locator(self.p.sel("person")).fill(str(pjson["person"])),
            page.locator(self.p.sel("phone")).fill(pjson["contactPhone"]),
        ]
        await asyncio.gather(*fill_tasks)
        if pjson.get("note"):
            try:
                await page.locator(self.p.sel("note")).fill(pjson["note"])
            except Exception:
                pass

        # pre-click ปุ่มจองล่วงหน้าเพื่อเปิด section ยืนยัน
        try:
            await page.locator(self.p.sel("submit_advance")).click()
            await page.wait_for_selector(self.p.sel("captcha_section"), timeout=10000)
            self.log.info("  ✓ ฟอร์ม Ratch Hour พร้อมยิง (fast path)")
            return True
        except Exception as e:
            self.log.warning("  ⚠️  pre-click ไม่ได้ผล (%s) → fallback ยิงตอนเปิด", e)
            return False

    def _cached_plan_id(self):
        from pathlib import Path
        f = Path(__file__).resolve().parent.parent.parent / "captured_request.json"
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            for r in data.get("requests", []):
                if "createTableOrder" in r.get("proc", ""):
                    return json.loads(r["body"])["0"]["json"]["tablePlan"]
        except Exception:
            pass
        return None

    async def _fast_gate_open_prepare(self, page, payload: dict, target_date: date) -> bool:
        """ตอน 12:00:00 ถ้ายิงไวไป 10–30ms แล้วหน้ายังขึ้นปิดอยู่ → reload ถี่ทันทีจนประตูเปิด"""
        deadline = time.perf_counter() + 3.5
        gate_tries = 0
        while time.perf_counter() < deadline:
            gate_tries += 1
            try:
                return await self.prepare_form(page, payload, target_date, already_open=True, dry_run=False)
            except RuntimeError as e:
                if "ปิดรับจองนอกเวลา" in str(e) and time.perf_counter() < deadline:
                    self.log.debug("  ⏳ gate ยังไม่เปิด (ลอง #%d) — reload ทันที...", gate_tries)
                    await asyncio.sleep(0.06)
                    continue
                raise
        return await self.prepare_form(page, payload, target_date, already_open=True, dry_run=False)

    # ── shoot (duplicate-safe staggered wave) ────────────────────────────────
    async def shoot(
        self,
        page,
        payload: dict,
        pre_clicked: bool,
        parallel: int = 1,
        *,
        clock=None,
        burst_offsets_ms: list = None,
        already_open: bool = True,
    ) -> dict:
        t0 = time.perf_counter()
        if not pre_clicked:
            if await page.locator(self.p.sel("name")).count() == 0 and self._last_target_date:
                pre_clicked = await self._fast_gate_open_prepare(page, payload, self._last_target_date)
            if not pre_clicked:
                await page.locator(self.p.sel("submit_advance")).click()
                await page.wait_for_selector(self.p.sel("captcha_section"), timeout=10000)

        await page.wait_for_selector(self.p.sel("confirm"), timeout=30000)

        # Duplicate-safe staggered burst:
        # ถ้านัดแรกสำเร็จทันที → ยกเลิก timer ของนัดถัดไปทั้งหมด (ลดโอกาสจองซ้ำ)
        # ถ้านัดแรกโดน "ยังไม่เปิด" → นัดถัดไปที่เหลื่อมเวลาไว้ (+35ms, +90ms) จะยิงต่อทันที
        raw_offsets = sorted(int(x) for x in (burst_offsets_ms or [0]))
        n_shots = max(1, min(int(parallel), len(raw_offsets))) if parallel > 1 else 1
        if already_open or n_shots == 1:
            rel_delays = [0]
        else:
            base = raw_offsets[0]
            rel_delays = [max(0, x - base) for x in raw_offsets[:n_shots]]

        res = await page.evaluate("""
            async ({ url, payload, relDelays }) => {
                const isOk = (r) =>
                    Array.isArray(r) ? !("error" in (r[0] || {})) : (r && !("error" in r) && !r._neterr);

                const fire = () => fetch(url, {
                    method: "POST",
                    headers: { "content-type": "application/json" },
                    body: JSON.stringify(payload),
                }).then(r => r.json()).catch(e => ({ _neterr: String(e) }));

                if (relDelays.length <= 1) {
                    const r = await fire();
                    return { results: [r], okCount: isOk(r) ? 1 : 0, winner: r };
                }

                return await new Promise((resolve) => {
                    let done = false;
                    let pending = relDelays.length;
                    const timers = [];
                    const results = [];
                    let okCount = 0;
                    let winner = null;

                    const finish = () => {
                        if (done) return;
                        done = true;
                        for (const t of timers) clearTimeout(t);
                        resolve({ results, okCount, winner: winner || results[0] });
                    };

                    relDelays.forEach((delay) => {
                        const tid = setTimeout(async () => {
                            if (done) {
                                pending -= 1;
                                return;
                            }
                            const r = await fire();
                            results.push(r);
                            pending -= 1;
                            if (isOk(r)) {
                                okCount += 1;
                                if (!winner) winner = r;
                                finish();
                                return;
                            }
                            if (pending <= 0) finish();
                        }, delay);
                        timers.push(tid);
                    });
                });
            }
        """, {"url": self.p.trpc_url, "payload": payload, "relDelays": rel_delays})

        res["_telemetry"] = {
            "shoot_ms": round((time.perf_counter() - t0) * 1000),
            "shots_sent": len(res.get("results") or []),
        }
        return res

    def parse_result(self, resp) -> dict:
        if isinstance(resp, dict) and "winner" in resp:
            if resp.get("okCount", 0) > 1:
                self.log.warning("  ⚠️  มี %d request สำเร็จพร้อมกัน — เช็ค booking ซ้ำ!", resp["okCount"])
            item = resp["winner"]
        else:
            item = resp
        item = item[0] if isinstance(item, list) else item
        if not isinstance(item, dict):
            raise RuntimeError(f"response ผิดรูป: {item}")
        if "_neterr" in item:
            raise RuntimeError(f"network error: {item['_neterr']}")
        if "error" in item:
            err = item["error"]
            msg = (err.get("json", {}).get("message")
                   or err.get("message") or str(err))
            raise RuntimeError(msg)
        res = item.get("result")
        data = res.get("data") if isinstance(res, dict) else None
        out = data.get("json") if isinstance(data, dict) else None
        if not isinstance(out, dict):
            raise RuntimeError(f"response ไม่มี result.data.json: {item}")
        return out
