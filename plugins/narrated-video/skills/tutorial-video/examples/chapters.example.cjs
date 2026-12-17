// Chapters of the example video (beats.example.json) against examples/demo-page.html:
//   cp examples/beats.example.json "$VIDEO_DIR/beats.json"   # then the audio of every beat into $VIDEO_DIR/audio/
//   APP_BASE="file://$PWD/examples/demo-page.html" CHAPTERS=examples/chapters.example.cjs node scripts/record.cjs c1
// A video's own module has the same shape: module.exports = (h) => ({ hooks, chapters }), h from helpers.cjs.
// Each chapter runs in a fresh browser context, so its setup (off camera, before the returned body) builds its own state.
module.exports = (h) => {
  const { beat, move, click, spot, spotRect, union, zoom, typeSlow, selectOption, sleep, DIALOG } = h;
  const { BASE } = h.rt;
  // h.page is a getter: the page exists only once the chapter runs.
  const page = () => h.page;
  const field = () => page().getByLabel('New task');
  const addButton = () => page().getByRole('button', { name: 'Add', exact: true });

  async function open() {
    await page().goto(BASE); await page().waitForLoadState('load');
    await page().mouse.move(640, 400);
  }
  // Off-camera setup: add tasks without the slow typing of a beat.
  async function addTasks(texts) {
    for (const t of texts) { await field().fill(t); await addButton().click(); }
  }

  return {
    hooks: {
      // The demo page loads nothing, so there is no context setup, no login and no expected error.
      expectedErrors: [],
    },
    chapters: {
      async c1() {
        await open();
        return async () => {
          // The first line plays over the title card; it is still timed so the timeline lists every beat.
          await beat('c1a', async () => {});
          await beat('c1b', async () => {
            await click(field()); await spot(field(), 6);
            await typeSlow('Buy coffee beans'); await spot(null);
          });
          await beat('c1c', async () => {
            await click(addButton());
            const item = page().getByRole('listitem').filter({ hasText: 'Buy coffee beans' });
            await zoom(item, 1.4); await sleep(1500); await zoom(null, 1);
          });
        };
      },
      // "card": false: the title shows as an in-page caption while c2a plays, so c2a is recorded too.
      async c2() {
        await open();
        await addTasks(['Buy coffee beans', 'Call the plumber', 'Water the plants']);
        return async () => {
          // The caption sits below the list (caption_top in beats.json); a spotlight now would dim it.
          await beat('c2a', async () => { await move(page().getByRole('list', { name: 'Tasks' })); });
          await beat('c2b', async () => {
            const box = page().getByRole('checkbox', { name: 'Done: Call the plumber' });
            await click(box);
          });
          await beat('c2c', async () => {
            const filter = page().getByLabel('Filter');
            // Each selectOption takes about 2.5 s; two fit the line, a third leaves a long silence after it.
            await selectOption(filter, 'open');
            await selectOption(filter, 'all');
          });
        };
      },
      async c3() {
        await open();
        await addTasks(['Buy coffee beans', 'Call the plumber', 'Water the plants']);
        await page().getByRole('checkbox', { name: 'Done: Buy coffee beans' }).check();
        await page().getByRole('checkbox', { name: 'Done: Water the plants' }).check();
        return async () => {
          await beat('c3a', async () => {});
          await beat('c3b', async () => {
            await click(page().getByRole('button', { name: 'Clear done' }));
            const dlg = page().locator(DIALOG);
            await dlg.waitFor(); await spot(dlg, 6); await sleep(1200); await spot(null);
          });
          await beat('c3c', async () => {
            await click(page().locator(DIALOG).getByRole('button', { name: 'Clear' }));
            const r = await union([page().getByRole('list', { name: 'Tasks' }), page().locator('#count')]);
            await spotRect(r, 8); await sleep(1500); await spot(null);
            await move(field());
          });
        };
      },
    },
  };
};
