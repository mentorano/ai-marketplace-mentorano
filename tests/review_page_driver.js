// Drives the review page in headless Chromium for test_review_page_ui.py; prints one JSON line.
// Arguments: the flag of a scenario, then the page URL.
const fs = require('fs');
const { chromium } = require(require.resolve('playwright', { paths: [process.env.PLAYWRIGHT_DIR] }));
(async () => {
  const out = {};
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || undefined });
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    page.setDefaultTimeout(5000);
    // the page's own refresh runs only when a test calls poll(), unless it tests the timer itself
    if (!process.argv.includes('--timer')) await page.addInitScript(() => { window.setInterval = (f) => { window.poll = f; return 0; }; });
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
    const poll = async () => {
      const got = page.waitForResponse((r) => isComments(r.request(), 'GET'), { timeout: 3000 });
      await page.evaluate(() => window.poll());
      await got;
      await page.waitForTimeout(150);
    };
    const tested = () => page.$$eval('section[id] .tested', (l) => l.map((x) => x.textContent));
    const li = (ref) => `li[data-ref="${ref}"]`;
    const until = (f, arg) => page.waitForFunction(f, arg, { timeout: 3000 }).then(() => true, () => false);
    const lines = () => fs.readFileSync(process.env.COMMENTS_FILE, 'utf8').trim().split('\n').map((x) => JSON.parse(x));
    out.mode = await page.evaluate(() => document.body.dataset.mode);
    out.buttons = await page.$$eval('section[id] .box', (bs) => bs.map((b) => [...b.querySelectorAll('button[data-v]')].map((x) => x.textContent)));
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
    } else if (process.argv.includes('--authors')) {
      out.tested = await tested();
      out.navText = await page.$$eval('#nav a', (a) => a.map((x) => x.textContent.replace(/\s+/g, ' ').trim()));
      out.said = await said('PR1');
      out.buttons = await page.$$eval('.said li', (l) => l.map((x) => [x.dataset.ref, [...x.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))]));
      await page.click('#filter button[data-f="Not tested"]');
      out.visibleNotTested = await visible();
      await page.click('#filter button[data-f=""]');
      out.md = await download();
      out.touch = await page.$$eval('.said li button', (bs) => bs.every((b) => { const r = b.getBoundingClientRect(); return r.width >= 44 && r.height >= 44; }));
    } else if (process.argv.includes('--changes')) {
      // an "ok" by mistake: removed, brought back, removed again
      const removeBox = await page.locator(`${li('comment-2')} button.rm`).boundingBox();
      await page.click(`${li('comment-2')} button.rm`);
      out.removed = await until(() => document.querySelector('li.undo'));
      const undoBox = await page.locator('li.undo button').boundingBox();
      out.undoIsElsewhere = undoBox.x + undoBox.width < removeBox.x;
      out.msgRemoved = await msg();
      out.navAfterRemove = await navStatus();
      out.testedAfterRemove = (await tested())[0];
      await poll();
      out.undoKept = await page.$$eval('li.undo', (l) => l.length);
      await page.click('li.undo button');
      out.restored = await until(() => document.querySelector('li[data-ref="comment-2"] button.rm') && !document.querySelector('li.undo'));
      out.msgRestored = await msg();
      out.orderAfterRestore = await page.$$eval('.said li', (l) => l.map((x) => x.dataset.ref));
      out.navAfterRestore = await navStatus();
      await page.click(`${li('comment-2')} button.rm`);
      await until(() => document.querySelector('li.undo'));
      // an edit; the first comment holds markup
      await page.click(`${li('comment-1')} button.ed`);
      out.editorText = await page.inputValue(`${li('comment-1')} textarea`);
      out.editorFocused = await page.evaluate(() => document.activeElement.closest('li')?.dataset.ref);
      await page.fill(`${li('comment-1')} textarea`, '  ');
      await page.click(`${li('comment-1')} button.save`);
      await page.waitForTimeout(300);
      out.emptyEdit = [await msg(), await page.$$eval('.said li textarea', (t) => t.length)];
      await page.fill(`${li('comment-1')} textarea`, 'bigger <i>');
      const sent = lines().length;
      await page.click(`${li('comment-1')} button.save`);
      out.unchangedEdit = [await until(() => !document.querySelector('.said li textarea')), lines().length - sent, await msg()];
      await page.click(`${li('comment-1')} button.ed`);
      await page.fill(`${li('comment-1')} textarea`, 'cancelled');
      await page.click(`${li('comment-1')} button.cancel`);
      out.afterCancel = await page.$eval(li('comment-1'), (x) => x.textContent);
      await page.click(`${li('comment-1')} button.ed`);
      await page.fill(`${li('comment-1')} textarea`, 'smaller <b>');
      await page.click(`${li('comment-1')} button.save`);
      out.saved = await until(() => !document.querySelector('.said li textarea'));
      out.afterSave = await page.$eval(li('comment-1'), (x) => x.textContent);
      out.md = await download();
      out.rows = lines().slice(2).map((r) => [r.event, r.ref, r.text ?? null]);
    } else if (process.argv.includes('--refresh')) {
      await page.fill(`${sec('LH2')} .box > textarea`, 'still writing');
      await page.click(`${li('comment-1')} button.ed`);
      await page.fill(`${li('comment-1')} textarea`, 'new text');
      add({ ts: 't3', id: 'LH1', verdict: 'passes', text: '', author: 'tester', comment_id: 'tester-03' });
      add({ ts: 't4', event: 'remove', ref: 'comment-2', id: 'LH1' });
      await poll();
      out.refsAfterPoll = await page.$$eval('.said li', (l) => l.map((x) => x.dataset.ref));
      out.openEdit = await page.inputValue(`${li('comment-1')} textarea`);
      out.focusKept = await page.evaluate(() => document.activeElement.closest('li')?.dataset.ref);
      out.writing = await page.inputValue(`${sec('LH2')} .box > textarea`);
      // the comment being edited is removed on another device: the text is not lost
      add({ ts: 't5', event: 'remove', ref: 'comment-1', id: 'LH1' });
      await poll();
      out.editOfRemoved = await page.inputValue(`${li('comment-1')} textarea`);
      out.navWhileEditOfRemoved = await navStatus();
      await page.click(`${li('comment-1')} button.save`);
      await page.waitForTimeout(300);
      out.refusedEdit = [await msg(), await page.inputValue(`${li('comment-1')} textarea`)];
      await page.click(`${li('comment-1')} button.cancel`);
      out.goneAfterCancel = await page.$(li('comment-1')) === null;
      // a history answer older than a removal does not bring the comment back
      const get = await hold('GET');
      await page.evaluate(() => { window.poll(); });
      await get.fetched;
      await page.click(`${li('tester-03')} button.rm`);
      await until(() => document.querySelector('li.undo'));
      get.release();
      await get.done;
      await page.waitForTimeout(300);
      out.refsAfterOldGet = await page.$$eval('.said li:not(.undo)', (l) => l.map((x) => x.dataset.ref));
      await page.unrouteAll();
      // no connection: the removal fails and the comment stays
      add({ ts: 't6', id: 'LH1', verdict: 'ok', text: '', comment_id: 'comment-6' });
      await poll();
      await page.route('**/comments', (route) => route.abort());
      await page.click(`${li('comment-6')} button.rm`);
      out.offlineMsg = await until(() => document.getElementById('msg').textContent.includes('did not answer'));
      out.offlineKept = await page.$(`${li('comment-6')} button.rm`) !== null;
      // a comment kept only in the page: a failed refresh keeps its warning, and it can be removed
      await say('LH1', 'question', 'only local');
      await until(() => document.querySelector('.said').textContent.includes('only here'));
      await page.evaluate(() => window.poll());
      await page.waitForTimeout(300);
      out.localWarning = await msg();
      const local = await page.$$eval('.said li', (l) => l.find((x) => x.textContent.includes('only here')).dataset.ref);
      out.localButtons = await page.$$eval(`${li(local)} button`, (b) => b.map((x) => x.className));
      await page.click(`${li(local)} button.rm`);
      out.localGone = await until(() => !document.querySelector('.said').textContent.includes('only local'));
    } else if (process.argv.includes('--late')) {
      // the owner writes the next comment while the first one is on its way
      let post = await hold('POST');
      await say('LH2', 'question', 'first');
      await post.fetched;
      await page.fill(`${sec('LH2')} .box > textarea`, 'second');
      post.release(); await post.done;
      await page.waitForTimeout(200);
      out.nextText = await page.inputValue(`${sec('LH2')} .box > textarea`);
      await page.fill(`${sec('LH2')} .box > textarea`, '');
      await page.unrouteAll();
      // an edit on its way: nothing in the editor can be pressed or typed
      post = await hold('POST');
      await page.click(`${li('comment-1')} button.ed`);
      await page.fill(`${li('comment-1')} textarea`, 'new text');
      await page.click(`${li('comment-1')} button.save`);
      await post.fetched;
      out.whileSaving = await page.$$eval(`${li('comment-1')} button, ${li('comment-1')} textarea`, (l) => l.map((x) => x.disabled || x.readOnly === true));
      post.release(); await post.done;
      await until(() => !document.querySelector('.said li textarea'));
      await page.unrouteAll();
      // the answer to a new comment comes after the owner already removed it
      post = await hold('POST');
      await say('LH1', 'ok', '');
      await post.fetched;
      await poll();
      const ref = lines().at(-1).comment_id;
      await page.click(`${li(ref)} button.rm`);
      await until(() => document.querySelector('li.undo'));
      post.release(); await post.done;
      await page.waitForTimeout(200);
      out.msgAfterLateAnswer = await msg();
      out.undoAfterLateAnswer = await page.$$eval('li.undo', (l) => l.length);
      await page.unrouteAll();
      // two removed, brought back in the order they were removed
      for (const r of ['comment-1', 'comment-2']) {
        await page.click(`${li(r)} button.rm`);
        await until((x) => document.querySelector(`li.undo[data-ref="${x}"]`), r);
      }
      for (const r of ['comment-1', 'comment-2']) {
        await page.click(`${li(r)}.undo button`);
        await until((x) => document.querySelector(`li[data-ref="${x}"] button.rm`), r);
      }
      await page.waitForTimeout(200);
      out.orderAfterTwo = await page.$$eval('.said li:not(.undo)', (l) => l.map((x) => x.dataset.ref).filter((x) => x.startsWith('comment-')));
      out.navAfterTwo = await navStatus();
      // written by the server, the answer lost, removed here as a local comment: it stays removed
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST') return route.continue();
        await route.fetch();
        await route.abort();
      });
      await say('LH2', 'change', 'lost answer');
      await until(() => document.querySelector('section[id="LH2"] .said').textContent.includes('only here'));
      const lost = lines().at(-1).comment_id;
      await page.unrouteAll();
      await page.click(`${li(lost)} button.rm`);
      await poll();
      await page.waitForTimeout(200);
      out.lostShown = await page.$(`${li(lost)}:not(.undo)`) !== null;
      out.lostUndo = await page.$(`${li(lost)}.undo`) !== null;
      out.lostRemoved = lines().some((r) => r.event === 'remove' && r.ref === lost);
      await page.click(`${li(lost)}.undo button`);
      await page.waitForTimeout(300);
      await poll();
      out.lostRestored = await page.$(`${li(lost)}:not(.undo)`) !== null;
    } else if (process.argv.includes('--late-failure')) {
      // written by the server and shown by a refresh, removed by the owner; then the first request fails
      let release, fetched;
      const held = new Promise((r) => { release = r; }), got = new Promise((r) => { fetched = r; });
      let first = true;
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST' || !first) return route.continue();
        first = false;
        await route.fetch(); fetched();
        await held;
        await route.abort();
      });
      await say('LH1', 'ok', '');
      await got;
      await poll();
      await page.click('.said li button.rm');
      await until(() => document.querySelector('li.undo'));
      release();
      await page.waitForTimeout(300);
      out.afterLateFailure = [await page.$$eval('.said li', (l) => l.map((x) => x.className)), await msg()];
      await page.unrouteAll();
      // "Undo" pressed while the removal of a lost comment is on its way to the server
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST') return route.continue();
        await route.fetch();
        await route.abort();
      });
      await say('LH2', 'change', 'lost answer');
      await until(() => document.querySelector('section[id="LH2"] .said').textContent.includes('only here'));
      const lost = lines().at(-1).comment_id;
      await page.unrouteAll();
      await page.click(`${li(lost)} button.rm`);
      const removal = await hold('POST');
      await poll();
      await removal.fetched;
      await page.click(`${li(lost)}.undo button`);
      await page.waitForTimeout(100);
      removal.release(); await removal.done;
      await page.waitForTimeout(400);
      await poll();
      out.restoredDuringRemoval = [await page.$(`${li(lost)} button.rm`) !== null, lines().filter((r) => r.ref === lost).map((r) => r.event)];
      await page.unrouteAll();
      // the same, but the answers of the comment and of its removal are both lost
      const loseAnswers = () => page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST') return route.continue();
        await route.fetch();
        await route.abort();
      });
      await loseAnswers();
      await say('LH2', 'change', 'second lost');
      await until(() => document.querySelector('section[id="LH2"] .said').textContent.includes('only here'));
      const second = lines().at(-1).comment_id;
      await page.click(`${li(second)} button.rm`);
      await poll();
      await page.waitForTimeout(200);
      await page.unrouteAll();
      await page.click(`${li(second)}.undo button`);
      await page.waitForTimeout(300);
      out.restoredAfterLostRemoval = [await page.$(`${li(second)} button.rm`) !== null, lines().filter((r) => r.ref === second).map((r) => r.event)];
      // shown by a refresh, removed on another page, and only then the first request fails
      let release2, fetched2;
      const held2 = new Promise((r) => { release2 = r; }), got2 = new Promise((r) => { fetched2 = r; });
      await page.route('**/comments', async (route) => {
        if (route.request().method() !== 'POST') return route.continue();
        await route.fetch(); fetched2();
        await held2;
        await route.abort();
      });
      await say('LH1', 'question', 'removed elsewhere');
      await got2;
      await poll();
      add({ ts: 't9', event: 'remove', ref: lines().at(-1).comment_id, id: 'LH1' });
      await poll();
      release2();
      await page.waitForTimeout(300);
      out.removedElsewhere = (await said('LH1')).filter((x) => x.includes('removed elsewhere'));
    } else if (process.argv.includes('--testing')) {
      const busy = () => page.$$eval('.tested', (l) => l.map((x) => x.classList.contains('busy')));
      const barTime = () => page.$eval('.tested', (x) => x.getAnimations({ subtree: true })[0]?.currentTime ?? null);
      out.tested = await tested();
      out.busy = await busy();
      out.navText = await page.$$eval('#nav a', (a) => a.map((x) => x.textContent.replace(/\s+/g, ' ').trim()));
      const before = await barTime();
      await page.waitForTimeout(300);
      await poll();
      out.barGoesOn = before !== null && (await barTime()) > before + 300;
      add({ ts: new Date().toISOString(), id: 'LH1', verdict: 'note', text: 'slow', author: 'tester', comment_id: 'tester-03' });
      await poll();
      out.busyAfterNote = await busy();
      add({ ts: new Date().toISOString(), id: 'LH1', verdict: 'passes', text: '', author: 'tester', comment_id: 'tester-04' });
      await poll();
      out.testedAfter = await tested();
      out.busyAfter = await busy();
    } else if (process.argv.includes('--rebuild')) {
      const index = require('path').join(require('path').dirname(process.env.COMMENTS_FILE), 'index.html');
      let minutes = 0;
      const rebuild = (text) => {
        fs.writeFileSync(index, fs.readFileSync(index, 'utf8').replace(/(New deadline|Version)[^<]*/, text));
        const at = new Date(Date.now() + ++minutes * 60000);
        fs.utimesSync(index, at, at);
      };
      const box = `${sec('PR2')} .box > textarea`;
      const mark = () => page.evaluate(() => { window.sameLoad = true; });
      const check = async () => { await poll(); await page.waitForTimeout(400); return page.evaluate(() => window.sameLoad !== true); };
      await mark();
      out.reloadedWithoutBuild = await check();
      await page.fill(box, 'unfinished');
      rebuild('Version two.');
      out.reloadedWhileWriting = await check();
      out.textKept = await page.inputValue(box);
      out.msgWaiting = await msg();
      await page.fill(box, '');
      out.reloadedWhileFocused = await check();
      await page.evaluate(() => document.activeElement.blur());
      await page.click(`${sec('PR1')} .box button[data-v="Works"]`);
      await until(() => document.querySelector('.said li'));
      await page.click('.said li button.rm');
      await until(() => document.querySelector('li.undo'));
      out.reloadedDuringUndo = await check();
      await page.click('li.undo button');
      await until(() => document.querySelector('.said li button.rm') && !document.querySelector('li.undo'));
      await page.click('#filter button[data-f="Not tested"]');
      const top = () => page.$eval(sec('PR3'), (s) => Math.round(s.getBoundingClientRect().top));
      await page.setViewportSize({ width: 390, height: 300 });
      await page.evaluate((s) => { document.querySelector(s).scrollIntoView(); }, sec('PR3'));
      const before = await top();
      out.reloadedWhenFree = await check();
      out.newText = (await page.textContent(sec('PR2'))).includes('Version two.');
      out.filterKept = await visible();
      out.moved = Math.abs((await top()) - before);
      out.msgReloaded = await msg();
      await mark();
      out.reloadedTwice = await check();
      // a comment kept only in the page would be lost
      await page.route('**/comments', (route) => route.request().method() === 'POST' ? route.abort() : route.continue());
      await say('PR3', 'Problem', 'only here');
      await until(() => document.querySelector('section[id="PR3"] .said').textContent.includes('only here'));
      await page.fill(`${sec('PR3')} .box > textarea`, '');
      await page.evaluate(() => document.activeElement.blur());
      rebuild('Version three.');
      out.reloadedWithLocal = await check();
    } else if (process.argv.includes('--filtered')) {
      await page.click('#filter button[data-f="Problem"]');
      await page.click(`${li('comment-1')} button.rm`);
      await until(() => document.querySelector('li.undo'));
      out.visibleWithUndo = await visible();
      const bar = () => page.$eval('li.undo .left', (x) => x.getBoundingClientRect().width / x.parentElement.getBoundingClientRect().width);
      out.bar = [await bar()];
      await page.waitForTimeout(1500);
      await page.evaluate(() => window.poll());
      out.bar.push(await bar());
      // a failed "Undo" gives the whole time again, and the bar with it
      await page.route('**/comments', (route) => route.abort());
      await page.click('li.undo button');
      await until(() => document.querySelector('li.undo .err'));
      out.bar.push(await bar());
      out.bars = await page.$$eval('li.undo .left', (l) => l.length);
      await page.unrouteAll();
      await page.click('li.undo button');
      out.restored = await until(() => document.querySelector('li[data-ref="comment-1"] button.rm'));
      out.countAfterRestore = await count();
      await page.click(`${li('comment-1')} button.rm`);
      out.undoExpires = await page.waitForFunction(() => !document.querySelector('li.undo') && document.querySelector('section[id="PR1"]').hidden,
        null, { timeout: 11000 }).then(() => true, () => false);
      out.countAfterRemove = await count();
    } else if (process.argv.includes('--timer')) {
      add({ ts: 't1', id: 'LH1', verdict: 'testing', text: '', author: 'tester', comment_id: 'tester-01' });
      out.shownByTimer = await page.waitForFunction(() => document.querySelector('li[data-ref="tester-01"]'), null, { timeout: 8000 })
        .then(() => true, () => false);
      await page.evaluate(() => Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true }));
      const before = out.gets;
      await page.waitForTimeout(5500);
      out.getsWhileHidden = out.gets - before;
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
