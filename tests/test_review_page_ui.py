#!/usr/bin/env python3
"""The owner review page (utils:review-page) in headless Chromium: its buttons per mode, the
counter, the filter and the history reload of an accept page, the export. Playwright from
PLAYWRIGHT_DIR (a node_modules parent); skipped without node or Playwright. Fixtures:
test_review_page.py.

Run:  PLAYWRIGHT_DIR=<folder with node_modules/playwright> python3 tests/test_review_page_ui.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import unittest

from test_review_page import Folder, build, serve


NODE = shutil.which("node")


def have_playwright() -> bool:
    pw_dir = os.environ.get("PLAYWRIGHT_DIR")
    if not (NODE and pw_dir):
        return False
    r = subprocess.run([NODE, "-e", "require.resolve('playwright', {paths: [process.argv[1]]})", pw_dir],
                       capture_output=True)
    return r.returncode == 0


# Drives the page; prints one JSON line. argv: page URL.
DRIVER = r"""
const fs = require('fs');
const { chromium } = require(require.resolve('playwright', { paths: [process.env.PLAYWRIGHT_DIR] }));
(async () => {
  const out = {};
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || undefined });
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    out.gets = 0;
    page.on('request', (r) => { if (r.method() === 'GET' && new URL(r.url()).pathname === '/comments') out.gets++; });
    if (process.argv.includes('--no-history')) {
      await page.route('**/comments', (route) => route.request().method() === 'GET' ? route.abort() : route.continue());
    }
    await page.goto(process.argv.at(-1));
    const n = await page.$$eval('section[id]', (s) => s.length);
    await page.waitForFunction((n) => document.querySelectorAll('#nav a').length === n, n);
    const sec = (id) => `section[id="${id}"]`;
    const visible = () => page.$$eval('section[id]', (s) => s.filter((x) => !x.hidden).map((x) => x.id));
    const navIds = () => page.$$eval('#nav a', (a) => a.map((x) => decodeURIComponent(x.getAttribute('href').slice(1))));
    const count = () => page.$eval('#count', (c) => c.textContent).catch(() => null);
    const msg = () => page.$eval('#msg', (m) => m.textContent);
    const download = async () => {
      const [file] = await Promise.all([page.waitForEvent('download'), page.click('#dl')]);
      return fs.readFileSync(await file.path(), 'utf8');
    };
    const navStatus = () => page.$$eval('#nav a .st', (s) => s.map((x) => x.textContent));
    // someone else comments from another device while the page is open
    const add = (row) => fs.appendFileSync(process.env.COMMENTS_FILE, JSON.stringify(row) + '\n');
    const showAgain = () => page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    const statusBecomes = (want) => page.waitForFunction((w) => JSON.stringify(
      [...document.querySelectorAll('#nav a .st')].map((x) => x.textContent)) === w, JSON.stringify(want), { timeout: 3000 })
      .then(() => true, () => false);
    const isComments = (r, method) => r.method() === method && new URL(r.url()).pathname === '/comments';
    // the next request of this method reaches the server at once; its answer waits for release()
    const hold = async (method) => {
      let fetched, release, done;
      const h = { fetched: new Promise((r) => { fetched = r; }), held: new Promise((r) => { release = r; }),
                  done: new Promise((r) => { done = r; }) };
      h.release = release;
      let first = true;
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== method || !first) return route.continue();
        first = false;
        const answer = await route.fetch();
        fetched();
        await h.held;
        await route.fulfill({ response: answer });
        done();
      });
      return h;
    };
    const reload = async () => {
      const got = page.waitForResponse((r) => isComments(r.request(), 'GET'), { timeout: 3000 });
      await showAgain();
      await got;
      await page.waitForTimeout(300);
    };
    const said = (id) => page.$$eval(`${sec(id)} .said li`, (l) => l.map((x) => x.textContent));
    const say = async (id, verdict, text) => {
      await page.fill(`${sec(id)} textarea`, text);
      await page.click(`${sec(id)} .box button[data-v="${verdict}"]`);
    };
    out.mode = await page.evaluate(() => document.body.dataset.mode);
    out.buttons = await page.$$eval('section[id] .box', (bs) => bs.map((b) => [...b.querySelectorAll('button')].map((x) => x.textContent)));
    out.navStatus = await page.$$eval('#nav a .st', (s) => s.map((x) => x.textContent));
    out.countAfterLoad = await count();
    out.hasFilter = await page.$('#filter') !== null;
    if (process.argv.includes('--no-history')) {
      out.md = await download();
    } else if (process.argv.includes('--old-server')) {
      // a server started before comment IDs answers without one
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST') return route.continue();
        const answer = await route.fetch();
        const { comment_id, ...row } = await answer.json();
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(row) });
      });
      await say('LH1', 'ok', 'first');
      await page.waitForFunction(() => document.getElementById('msg').textContent.startsWith('Saved: LH1'));
      await say('LH2', 'ok', 'second');
      await page.waitForFunction(() => document.getElementById('msg').textContent.startsWith('Saved: LH2'));
      out.md = await download();
    } else if (process.argv.includes('--twice')) {
      await page.click(`${sec('LH1')} .box button[data-v="ok"]`);
      await page.click(`${sec('LH1')} .box button[data-v="ok"]`);
      await page.waitForTimeout(500);
      out.twice = await said('LH1');
      out.md = await download();
    } else if (process.argv.includes('--ids')) {
      const offline = () => page.route('**/comments', (route) => route.request().method() === 'POST' ? route.abort() : route.continue());
      // the same verdict from this page without a connection and from another device
      await offline();
      await say('PR2', 'Works', '');
      await page.waitForFunction(() => document.querySelectorAll('section[id="PR2"] .said li').length === 1);
      add({ ts: new Date().toISOString(), id: 'PR2', verdict: 'Works', text: '', comment_id: 'laptop-0001' });
      // another device marks a section first, this page later and without a connection
      add({ ts: new Date().toISOString(), id: 'PR1', verdict: 'Works', text: '', comment_id: 'laptop-0002' });
      await page.waitForTimeout(1100);  // past the second of the server time
      await say('PR1', 'Problem', 'on the phone');
      await page.waitForFunction(() => document.querySelectorAll('section[id="PR1"] .said li').length === 1);
      await page.unrouteAll();
      await reload();
      out.sameVerdictTwice = await said('PR2');
      out.laterLocal = await said('PR1');
      out.navAfterIds = await navStatus();
      out.md = await download();
    } else if (process.argv.includes('--merge')) {
      // a comment the server never got, then a later verdict on the same section
      await page.route('**/comments', (route) => route.request().method() === 'POST' ? route.abort() : route.continue());
      await say('PR2', 'Problem', 'offline');
      await page.waitForFunction(() => document.querySelectorAll('section[id="PR2"] .said li').length === 1);
      await page.unrouteAll();
      await say('PR2', 'Works', '');
      await page.waitForFunction(() => document.querySelectorAll('section[id="PR2"] .said li').length === 2);
      await reload();
      out.localKeptInOrder = await said('PR2');
      out.statusAfterLocal = await navStatus();
      // a comment the server wrote, but its answer was lost
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST') return route.continue();
        await route.fetch();
        await route.abort();
      });
      await say('PR1', 'Problem', 'duplicate');
      await page.waitForFunction(() => document.querySelector('section[id="PR1"] .said').textContent.includes('only here'));
      await page.unrouteAll();
      await reload();
      out.lostAnswer = await said('PR1');
      out.msgAfterLostAnswer = await msg();
      // a late answer to a comment a reload already showed
      const post = await hold('POST');
      await say('PR3', 'Works', '');
      await post.fetched;
      await reload();
      out.shownBeforeAnswer = await said('PR3');
      post.release();
      await post.done;
      await page.waitForTimeout(300);
      out.lateAnswer = await said('PR3');
      await page.unrouteAll();
      // an older history answer after a comment was sent and confirmed
      const get = await hold('GET');
      await showAgain();
      await get.fetched;
      await say('PR1', 'question', 'new question');
      await page.waitForFunction(() => document.querySelector('section[id="PR1"] .said').textContent.includes('new question'));
      get.release();
      await get.done;
      await page.waitForTimeout(300);
      out.sentAfterOldGet = await said('PR1');
      await page.unrouteAll();
      // a reload that works again clears the warning of a failed one
      await page.route('**/comments', (route) => route.request().method() === 'GET' ? route.abort() : route.continue());
      await showAgain();
      await page.waitForFunction(() => document.getElementById('msg').textContent.startsWith('No connection'), null, { timeout: 3000 });
      await page.unrouteAll();
      await reload();
      out.msgAfterBack = await msg();
    } else if (process.argv.includes('--reload')) {
      add({ ts: 't1', id: 'PR2', verdict: 'Works', text: '' });
      await showAgain();
      out.reloadedOnShow = await statusBecomes(['Not tested', 'Works', 'question']);
      out.countAfterShow = await count();
      add({ ts: 't2', id: 'PR1', verdict: 'Problem', text: 'white screen' });
      out.mdFresh = await download();
      // the next GET answers with the history of now, but only after a newer GET was applied
      let release, answered, fetched;
      const held = new Promise((r) => { release = r; });
      const heldFetched = new Promise((r) => { fetched = r; });
      const heldDone = new Promise((r) => { answered = r; });
      let first = true;
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'GET' || !first) return route.continue();
        first = false;
        const old = await route.fetch();
        fetched();
        await held;
        await route.fulfill({ response: old });
        answered();
      });
      await showAgain();
      await Promise.race([heldFetched, page.waitForTimeout(3000)]);
      add({ ts: 't3', id: 'PR1', verdict: 'Works', text: '' });
      await showAgain();
      out.newerApplied = await statusBecomes(['Works', 'Works', 'question']);
      release();
      await Promise.race([heldDone, page.waitForTimeout(3000)]);  // a page that never reloads holds nothing
      await page.waitForTimeout(300);
      out.statusAfterOld = await navStatus();
      await page.unrouteAll();
      await page.route('**/comments', (route) => route.request().method() === 'GET' ? route.abort() : route.continue());
      const countBeforeFail = await count();
      await showAgain();
      await page.waitForFunction(() => document.getElementById('msg').textContent.startsWith('No connection'), null, { timeout: 3000 })
        .catch(() => {});
      out.msgAfterFail = await msg();
      out.statusAfterFail = await navStatus();
      out.countKeptAfterFail = (await count()) === countBeforeFail;
      // a comment the server never got stays in the page after a reload
      await page.unrouteAll();
      await page.route('**/comments', (route) => route.request().method() === 'POST' ? route.abort() : route.continue());
      await say('PR2', 'Problem', 'only locally');
      await page.waitForFunction(() => document.querySelector('section[id="PR2"] .said').textContent.includes('only here'));
      const reloaded = page.waitForResponse((r) => r.request().method() === 'GET' && new URL(r.url()).pathname === '/comments',
        { timeout: 3000 }).then(() => true, () => false);
      await showAgain();
      out.reloadedWithLocal = await reloaded;
      await page.waitForTimeout(300);
      out.localAfterReload = await page.$eval('section[id="PR2"] .said', (u) => u.textContent);
    } else if (out.mode === 'accept') {
      await say('PR1', 'Problem', '');
      out.msgEmptyProblem = await msg();
      out.countAfterEmptyProblem = await count();
      await say('PR1', 'Problem', 'white screen');
      await page.waitForFunction(() => document.querySelectorAll('section[id="PR1"] .said li').length === 1);
      out.countAfterProblem = await count();
      await page.click('#filter button[data-f="Problem"]');
      out.visibleProblem = await visible();
      out.navProblem = await navIds();
      await page.click('#filter button[data-f="Not tested"]');
      out.visibleNotTested = await visible();
      out.navNotTested = await navIds();
      await page.click('#filter button[data-f="Problem"]');
      await say('PR1', 'Works', '');
      await page.waitForFunction(() => document.querySelectorAll('section[id="PR1"] .said li').length === 2);
      out.countAfterWorks = await count();
      out.visibleProblemAfterWorks = await visible();
      out.md = await download();  // the filter "Problem" still on
      await page.click('#filter button[data-f=""]');
      out.visibleAll = await visible();
      out.navStatusAfterWorks = await page.$$eval('#nav a .st', (s) => s.map((x) => x.textContent));
    } else {
      await say('LH1', 'change', '');
      out.msgEmptyChange = await msg();
      out.md = await download();
      await showAgain();
      await page.waitForTimeout(300);
    }
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(have_playwright(), "needs node and PLAYWRIGHT_DIR with Playwright")
class PageTest(Folder):
    """The real page: its buttons per mode, the counter and the filter, the export."""

    def drive(self, *flags: str) -> dict:
        env = {**os.environ, "COMMENTS_FILE": str(self.dir / "comments.jsonl")}
        build.build(self.dir)
        server = serve.make_server(self.dir, port=0, quiet=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
            proc = subprocess.run([NODE, "-e", DRIVER, "--", *flags, url], capture_output=True, text=True, timeout=120,
                                  env=env)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_review_page_buttons_and_export_are_unchanged(self):
        out = self.drive()
        self.assertEqual(out["mode"], "review")
        self.assertEqual(out["buttons"], [["ok", "change", "question"]] * 2)
        self.assertEqual(out["navStatus"], ["—", "—"])
        self.assertIsNone(out["countAfterLoad"])
        self.assertFalse(out["hasFilter"])
        self.assertIn("write what to change or what you ask", out["msgEmptyChange"])
        self.assertIn("## LH2 — Privacy\n\n- (none)\n", out["md"])
        self.assertFalse((self.dir / "comments.jsonl").exists())
        self.assertEqual(out["gets"], 1)  # a review page loads its history once, also when shown again or exported

    def test_accept_page_counts_filters_and_exports_every_section(self):
        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive()
        self.assertEqual(out["mode"], "accept")
        self.assertEqual(out["buttons"], [["Works", "Problem", "question"]] * 3)
        self.assertIn("write", out["msgEmptyProblem"])
        self.assert_counter_and_filter(out)
        self.assert_export_has_every_section(out["md"])  # exported with the filter "Problem" still on

    def assert_counter_and_filter(self, out: dict) -> None:
        self.assertTrue(out["hasFilter"])
        self.assertEqual(out["countAfterLoad"], "Works 0 · Problem 0 · Question 1 · Not tested 2")
        self.assertEqual(out["navStatus"], ["Not tested", "Not tested", "question"])
        self.assertEqual(out["countAfterEmptyProblem"], out["countAfterLoad"])
        self.assertEqual(out["countAfterProblem"], "Works 0 · Problem 1 · Question 1 · Not tested 1")
        self.assertEqual((out["visibleProblem"], out["navProblem"]), (["PR1"], ["PR1"]))
        self.assertEqual((out["visibleNotTested"], out["navNotTested"]), (["PR2"], ["PR2"]))
        # the counter covers every section whatever the filter
        self.assertEqual(out["countAfterWorks"], "Works 1 · Problem 0 · Question 1 · Not tested 1")
        self.assertEqual(out["visibleProblemAfterWorks"], [])
        self.assertEqual(out["visibleAll"], ["PR1", "PR2", "PR3"])
        self.assertEqual(out["navStatusAfterWorks"], ["Works", "Not tested", "question"])

    def assert_export_has_every_section(self, md: str) -> None:
        self.assertIn("## PR1 — The login\n\n", md)
        self.assertRegex(md, r"- [^\n]+ · \*\*Problem\*\*: white screen\n- [^\n]+ · \*\*Works\*\*\n")
        self.assertIn("## PR2 — The rating\n\n- Not tested\n", md)
        self.assertIn("## PR3 — The ban\n\n- t0 · **question**: which?\n", md)
        self.assertLess(md.index("## PR1"), md.index("## PR2"))
        self.assertLess(md.index("## PR2"), md.index("## PR3"))
        self.assertNotIn("History not loaded", md)

    def test_accept_page_without_its_history_says_the_count_is_partial(self):
        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR1", "verdict": "Problem", "text": "white screen"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--no-history")
        self.assertTrue(out["countAfterLoad"].startswith("History not loaded — the counter is incomplete: "),
                        out["countAfterLoad"])
        self.assertTrue(out["md"].startswith("# Acceptance — TEST: comments\n\nHistory not loaded"), out["md"])

    def test_accept_page_reloads_its_history_when_shown_again_and_before_an_export(self):
        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--reload")
        self.assertTrue(out["reloadedOnShow"], out)
        self.assertEqual(out["countAfterShow"], "Works 1 · Problem 0 · Question 1 · Not tested 1")
        self.assertIn("## PR1 — The login\n\n- t2 · **Problem**: white screen\n", out["mdFresh"])
        self.assertIn("## PR2 — The rating\n\n- t1 · **Works**\n", out["mdFresh"])
        self.assertTrue(out["newerApplied"], out)
        # the held older answer (without t3) came last and changed nothing
        self.assertEqual(out["statusAfterOld"], ["Works", "Works", "question"])
        # a failed reload keeps the view: the verdicts and the counter stay
        self.assertTrue(out["msgAfterFail"].startswith("No connection"), out["msgAfterFail"])
        self.assertEqual(out["statusAfterFail"], ["Works", "Works", "question"])
        self.assertTrue(out["countKeptAfterFail"])
        self.assertTrue(out["reloadedWithLocal"])
        self.assertIn("only here", out["localAfterReload"])
        self.assertIn("only locally", out["localAfterReload"])
    def test_accept_page_reload_merges_comments_kept_only_in_the_page(self):
        def verdicts(items: list[str]) -> list[str]:  # "<ts> · <verdict>[ · only here]\n<text>"
            return [item.split("\n")[0].split(" · ")[1] for item in items]

        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--merge")
        self.assertEqual(verdicts(out["localKeptInOrder"]), ["Problem", "Works"], out["localKeptInOrder"])
        self.assertIn("only here", out["localKeptInOrder"][0])
        self.assertEqual(out["statusAfterLocal"][1], "Works")
        self.assertEqual(len(out["lostAnswer"]), 1, out["lostAnswer"])
        self.assertNotIn("only here", out["lostAnswer"][0])
        self.assertNotIn("only in the page", out["msgAfterLostAnswer"])
        self.assertEqual(verdicts(out["shownBeforeAnswer"]), ["question", "Works"], out["shownBeforeAnswer"])
        self.assertEqual(out["lateAnswer"], out["shownBeforeAnswer"])
        self.assertIn("new question", out["sentAfterOldGet"][-1])
        self.assertFalse(out["msgAfterBack"].startswith("No connection"), out["msgAfterBack"])
    def test_rows_without_a_comment_id_from_an_old_server_are_all_kept(self):
        out = self.drive("--old-server")
        self.assertIn("**ok**: first", out["md"])
        self.assertIn("**ok**: second", out["md"])

    def test_two_equal_comments_on_a_review_page_are_two_rows(self):
        out = self.drive("--twice")
        self.assertEqual(len(out["twice"]), 2, out["twice"])
        self.assertEqual(out["md"].split("## LH1")[1].split("## LH2")[0].count("**ok**"), 2, out["md"])
        rows = (self.dir / "comments.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len({json.loads(r)["comment_id"] for r in rows}), 2)

    def test_accept_page_merges_by_comment_id_and_orders_by_time(self):
        def verdicts(items: list[str]) -> list[str]:  # "<ts> · <verdict>[ · only here]\n<text>"
            return [item.split("\n")[0].split(" · ")[1] for item in items]

        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(  # an old record without a comment_id
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--ids")
        self.assertEqual(verdicts(out["sameVerdictTwice"]), ["Works", "Works"], out["sameVerdictTwice"])
        self.assertEqual(verdicts(out["laterLocal"]), ["Works", "Problem"], out["laterLocal"])
        self.assertEqual(out["navAfterIds"], ["Problem", "Works", "question"])
        self.assertRegex(out["md"], r"## PR1 — The login\n\n- [^\n]+ · \*\*Works\*\*\n- [^\n]+ · \*\*Problem\*\*: on the phone\n")
        self.assertEqual(out["md"].split("## PR2")[1].split("## PR3")[0].count("**Works**"), 2, out["md"])
        self.assertIn("## PR3 — The ban\n\n- t0 · **question**: which?\n", out["md"])

if __name__ == "__main__":
    unittest.main()
