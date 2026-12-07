#!/usr/bin/env python3
"""
End-to-end test of the Studio in a headless browser (Playwright).

Drives every menu item, typed command and view on the practice grid, the NZ South
Island case and an uploaded PSS/E v35 file, then checks for page errors, console
errors, failed engine requests and ERROR lines in the Studio's output window.
Screenshots and a report go to --out.

    python3 tools/studio_e2e.py --url http://localhost:5173 --out /tmp/e2e
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import re
import time

from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
V35 = ROOT / "engine" / "tests" / "data" / "IEEE_14_bus_completed_rev35.raw"


class Run:
    def __init__(self, page, out):
        self.pg, self.out = page, out
        self.steps, self.page_errors, self.console, self.http = [], [], [], []
        self.n = 0
        self.log_seen = 0
        page.on("pageerror", lambda e: self.page_errors.append((self.n, str(e))))
        page.on("console", lambda m: m.type == "error" and self.console.append((self.n, m.text)))
        page.on("response", lambda r: r.status >= 400 and "/api/engine" in r.url and self.http.append((self.n, r.status, r.url)))

    @property
    def cmd(self):
        return self.pg.locator(".st-cmd input").first

    async def idle(self, limit=600):
        for _ in range(limit * 4):
            await self.pg.wait_for_timeout(250)
            if await self.pg.locator(".st-status .spin").count() == 0 and await self.cmd.is_enabled():
                break
        await self.pg.wait_for_timeout(400)

    async def new_log(self):
        if not await self.pg.locator(".st-out pre").count():
            return ["ERROR the output window is gone (the page may have crashed)"]
        txt = await self.pg.locator(".st-out pre").inner_text(timeout=5000)
        lines = txt.split("\n")
        new = lines[self.log_seen:]
        self.log_seen = len(lines)
        return new

    async def step(self, name, action, expect=None, allow_error=None, shot=True):
        self.n += 1
        t0 = time.time()
        ok, note = True, ""
        try:
            await action()
            await self.idle()
        except Exception as e:  # noqa: BLE001
            ok, note = False, f"{type(e).__name__}: {e}"[:300]
        new = await self.new_log()
        errs = [l for l in new if "ERROR" in l and not (allow_error and re.search(allow_error, l))]
        if errs:
            ok, note = False, (note + " " + " | ".join(errs))[:400]
        if expect and ok:
            body = await self.pg.locator(".studio").inner_text()
            if not re.search(expect, body + "\n" + "\n".join(new), re.S | re.I):
                ok, note = False, f"expected /{expect}/ not on screen"
        if shot:
            await self.pg.screenshot(path=str(self.out / f"{self.n:03d}-{re.sub(r'[^a-z0-9]+', '-', name.lower())[:40]}.png"))
        self.steps.append(dict(n=self.n, name=name, ok=ok, note=note, secs=round(time.time() - t0, 1)))
        print(f"{'ok  ' if ok else 'FAIL'} {self.n:3d} {name} ({time.time() - t0:.1f}s) {note}")

    async def type(self, text):
        await self.cmd.fill(text)
        await self.cmd.press("Enter")

    async def menu(self, label, item):
        await self.pg.get_by_role("button", name=f"{label} ▾").click()
        await self.pg.get_by_role("menuitem", name=re.compile(re.escape(item))).click()

    async def tree(self, label):
        await self.pg.locator(".st-tree button", has_text=label).first.click()


async def main(url, out, nz=True, big=None, only_big=False):
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
        pg = await ctx.new_page()
        r = Run(pg, out)
        T = r.type

        await r.step("open studio", lambda: pg.goto(url + "/#/studio"), expect="Practice grid")
        await pg.wait_for_timeout(2500)
        # ---------------- practice grid: power flow
        await r.step("help", lambda: T("help"), expect="Commands:")
        await r.step("solve (FNSL)", lambda: T("FNSL"), expect="Solved")
        for sheet in ("Bus", "Load", "Machine", "Branch", "2W transformer", "Fixed shunt", "Area"):
            await r.step(f"sheet {sheet}", lambda s=sheet: r.tree(s))
        await r.step("diagram", lambda: r.tree("Single-line diagram"))
        await r.step("bus report", lambda: T("pout 13"), expect="13")
        await r.step("limit check", lambda: T("limits"))

        async def edit_load():
            await r.tree("Load")
            cell = pg.locator(".sheet td.edit input").first
            await cell.fill("25")
            await cell.press("Enter")
        await r.step("edit a load in the sheet", edit_load, expect="change")
        await r.step("pin", lambda: T("pin"), expect="Pinned")
        await r.step("solve with the edit", lambda: T("solve"), expect="Solved")
        await r.step("compare", lambda: T("compare"), expect="Compared with the pinned")
        await r.step("solution options panel", lambda: r.menu("Power flow", "Solution options"))
        await r.step("flat start solve", lambda: (pg.locator("label.chk", has_text="Flat start").locator("input").check()))
        await r.step("solve flat", lambda: T("solve"), expect="Solved")
        await r.step("DC load flow", lambda: r.menu("Power flow", "DC load flow"), expect="DC load flow")
        await r.step("data check", lambda: r.menu("Power flow", "Data check"))
        await r.step("scale 110", lambda: T("scale 110"), expect="110%")
        await r.step("solve at 110%", lambda: T("solve"), expect="Solved")
        await r.step("scale back", lambda: T("scale 100"))
        await r.step("rating 60", lambda: T("rating 60"), expect="60 MVA")
        # ---------------- contingency
        await r.step("AC N-1 whole", lambda: r.menu("Contingency", "AC N-1, whole network"), expect="N-1")
        await r.step("AC N-1 near 9", lambda: T("n1 9 2"))
        await r.step("DC contingency", lambda: T("dcc"), expect="DC contingency")
        await r.step("PTDF", lambda: T("ptdf"), expect="Reference")
        await r.step("transfer command", lambda: T("transfer zone 1 to zone 2"), expect="Transfer limit")

        async def tlti_panel():
            await r.menu("Contingency", "Transfer limit")
            sels = pg.locator(".st-sub select")
            await sels.nth(0).select_option("areas")
            await pg.wait_for_timeout(200)
            opts = await sels.nth(1).locator("option").all_inner_texts()
            if len(opts) < 3:
                return                      # one area only: nothing to transfer between
            await sels.nth(1).select_option(index=1)
            await sels.nth(2).select_option(index=2)
            await pg.get_by_role("button", name="Calculate").click()
        await r.step("transfer panel (areas)", tlti_panel)
        await r.step("N-1-1", lambda: T("n-1-1"), expect="N-1-1")
        await r.step("redispatch", lambda: T("redispatch"), expect="Redispatch")
        await r.step("apply redispatch", lambda: pg.get_by_role("button", name=re.compile("Apply to the case")).click(), expect="Applied")
        await r.step("solve after redispatch", lambda: T("solve"), expect="Solved")
        await r.step("redispatch base", lambda: T("redispatch base"))
        # ---------------- faults
        await r.step("3-phase faults", lambda: r.menu("Fault", "Three-phase fault levels"))
        await r.step("short circuit view", lambda: r.tree("Short circuit"))
        await r.step("all fault types", lambda: T("faults"), expect="Fault study")
        await r.step("fault detail", lambda: T("faults 4"), expect="Branch contributions")
        await r.step("fault LLG tab", lambda: pg.get_by_role("button", name="Double line to ground").click())
        await r.step("zero-seq sheet", lambda: pg.get_by_role("button", name=re.compile("Zero-sequence data")).click())

        async def zero_seq_edit():
            sel = pg.locator(".sheet-wrap select").first
            await sel.select_option("Yd")
            await pg.get_by_role("button", name="Run again with this data").click()
        await r.step("zero-seq edit + rerun", zero_seq_edit, expect="set by you|Fault")
        # ---------------- voltage stability, dynamics
        await r.step("PV curve", lambda: r.menu("Voltage stability", "PV curve"), expect="PV curve")
        await r.step("QV curve", lambda: T("qv 14"), expect="QV curve")
        await r.step("QV on a generator bus (refused)", lambda: T("qv 1"), allow_error=r"generator|machine|PV")

        async def dynamics():
            await r.tree("Dynamics plots")
            await pg.get_by_role("button", name="Run simulation").click()
        await r.step("dynamics fault", dynamics, expect="Run simulation")
        # ---------------- commands that should be safe
        await r.step("find bus", lambda: T("find BUS9"), expect="BUS9|Bus 9")
        await r.step("unknown bus", lambda: T("pout 9999"), expect="No bus matches")
        await r.step("agent without key", lambda: T("which bus is weakest?"), expect="isn't a command|agent")
        await r.step("agent panel", lambda: pg.get_by_role("button", name=re.compile("^Agent")).click())
        await r.step("save RAW on practice (not RAW)", lambda: T("save"), allow_error=r"RAW file")
        await r.step("keyboard Ctrl+K", lambda: pg.keyboard.press("Control+k"))

        if nz:
            # ---------------- NZ South Island
            await r.step("open nz", lambda: T("open nz"), expect="South Island.*reset for the new case")
            await pg.wait_for_timeout(2500)
            await r.step("taps + shunts on", lambda: (T("taps on")))
            await r.step("shunts on", lambda: T("shunts on"))
            await r.step("solve NZ adjusted", lambda: T("solve"), expect="Solved")
            await r.step("NZ report summary", lambda: (r.tree("Reports")))
            await r.step("NZ diagram around Islington", lambda: T("find Islington"))

            async def save():
                async with pg.expect_download() as dl:
                    await T("save")
                    await r.idle()
                d = await dl.value
                await d.save_as(str(out / "nz-saved.raw"))
            await r.step("NZ save RAW", save, expect="Downloaded")
            await r.step("NZ faults at 44960", lambda: T("faults 44960"), expect="Branch contributions")
            await r.step("NZ DC contingency", lambda: T("dcc"))
            await r.step("NZ N-1 around 44960", lambda: T("n1 44960 2"))
            await r.step("NZ redispatch", lambda: T("redispatch"), expect="Redispatch")
            await r.step("NZ transfer", lambda: T("transfer zone 5 to zone 1"), expect="Transfer limit")
            await r.step("NZ QV 44960", lambda: T("qv 44960"))
            await r.step("NZ data check", lambda: T("check"))

        # ---------------- a national case (a .zip or .raw kept outside the repository)
        if big:
            async def upload_big():
                await pg.get_by_role("button", name="Open…").click()
                await pg.locator("input[name=main]").set_input_files(str(big))
                await pg.locator("form.st-panel button.go").click()
                await pg.wait_for_timeout(5000)
            await r.step("big: upload", upload_big, expect="Read as PSS/E|buses")
            await r.step("big: solve", lambda: T("solve"), expect="Solved")
            await r.step("big: find a bus", lambda: T("find DADRI"))
            await r.step("big: buses sheet", lambda: T("sheet buses"))
            await r.step("big: diagram", lambda: T("diagram"))
            await r.step("big: limits", lambda: T("limits"))
            await r.step("big: DC load flow", lambda: T("dcpf"), expect="DC load flow")
            await r.step("big: DC contingency 400 kV", lambda: T("dcc 400kv"), expect="DC contingency")
            await r.step("big: transfer UP to Delhi", lambda: T("transfer area 1005 to area 1004"), expect="Transfer limit")
            await r.step("big: short circuit", lambda: T("sc"), expect="Fault levels")
            await r.step("big: N-1-1 400 kV", lambda: T("n-1-1 400kv"), expect="N-1-1")
            await r.step("big: redispatch", lambda: T("redispatch"), expect="Redispatch")
            await r.step("big: data check", lambda: T("check"), expect="Data check")
            await r.step("big: AC N-1 (DC-screened)", lambda: T("n1"), expect="DC screen")
            if only_big:
                await b.close()
                return finish(r, out)

        # ---------------- upload a v35 RAW
        async def upload():
            await pg.get_by_role("button", name="Open…").click()
            await pg.locator("input[name=main]").set_input_files(str(V35))
            await pg.locator("form.st-panel button.go").click()
            await pg.wait_for_timeout(3000)
        await r.step("upload v35 RAW", upload, expect="IEEE_14|14 buses|Read")
        await r.step("uploaded: solve", lambda: T("solve"), expect="Solved")
        await r.step("uploaded: faults", lambda: T("faults"), expect="Fault study")

        async def save_up():
            async with pg.expect_download() as dl:
                await T("save data")
                await r.idle()
            d = await dl.value
            await d.save_as(str(out / "uploaded-saved.raw"))
        await r.step("uploaded: save RAW", save_up, expect="Downloaded")
        await r.step("light theme", lambda: pg.locator("button.theme").click())
        await pg.set_viewport_size({"width": 1100, "height": 800})
        await r.step("narrow window", lambda: T("diagram"))
        await b.close()
    return finish(r, out)


def finish(r, out):
    bad = [s for s in r.steps if not s["ok"]]
    rep = dict(steps=r.steps, page_errors=r.page_errors, console_errors=r.console, http_errors=r.http, failed=len(bad))
    (out / "report.json").write_text(json.dumps(rep, indent=1))
    print(f"\n{len(r.steps) - len(bad)}/{len(r.steps)} steps passed; page errors {len(r.page_errors)}, "
          f"console errors {len(r.console)}, engine HTTP errors {len(r.http)}")
    for e in r.page_errors + r.console:
        print("  JS", e)
    for e in r.http:
        print("  HTTP", e)
    return rep


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:5173")
    ap.add_argument("--out", default="/tmp/e2e")
    ap.add_argument("--no-nz", action="store_true")
    ap.add_argument("--big", help="a national case (.zip or .raw) to upload and run every study on")
    ap.add_argument("--only-big", action="store_true", help="with --big: skip the other cases")
    a = ap.parse_args()
    asyncio.run(main(a.url.rstrip("/"), pathlib.Path(a.out), not a.no_nz, a.big, a.only_big))
