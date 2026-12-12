// Run with: playwright-cli run-code --filename tests/browser/admin_confirmation.js
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    await page.goto('about:blank');
    await page.setContent('<div data-save-archive-url="/check"></div><form id="festival_form"><input name="title" value="A"><button name="_save" type="submit">Save</button></form><div id="modal-content"></div>');
    await page.evaluate(() => {
        window.jobs = [];
        window.modalState = {
            openModal: false
        };
        window.htmx = {
            process() {},
            trigger(target, name) {
                target.dispatchEvent(new Event(name, {
                    bubbles: true
                }));
            }
        };
        window.Alpine = {
            initTree() {},
            $data() {
                return window.modalState;
            }
        };
        window.fetch = (url, options) => new Promise(resolve => {
            let finish;
            const body = new Promise(done => {
                finish = done;
            });
            window.jobs.push({
                resolve,
                finish,
                title: options.body.get('title'),
                body
            });
        });
    });
    await page.addScriptTag({
        path: 'static/admin/admin_confirmation_dialog.js'
    });
    await page.evaluate(() => {
        document.dispatchEvent(new Event('DOMContentLoaded'));
        document.querySelector('#festival_form').addEventListener('submit', event => {
            if (!event.defaultPrevented) {
                window.fallback = (window.fallback || 0) + 1;
                event.preventDefault();
            }
        });
    });
    await page.locator('[name=_save]').click();
    await page.evaluate(() => window.jobs[0].resolve({
        status: 200,
        text: () => window.jobs[0].body
    }));
    await page.locator('[name=title]').fill('B');
    await page.evaluate(() => window.jobs[0].finish('<div id="dialog"><div data-confirmation-dialog><h1>OLD</h1><div><a href="#">Cancel</a><button type="submit">Confirm</button></div></div></div>'));
    await page.waitForFunction(() => window.jobs.length === 2);
    check(await page.evaluate(() => !window.modalState.openModal && window.jobs[1].title === 'B'), 'Stale response was shown or retry used stale data');
    await page.evaluate(() => {
        window.jobs[1].resolve({
            status: 200,
            text: () => window.jobs[1].body
        });
        window.jobs[1].finish('<div id="dialog"><div data-confirmation-dialog><h1>NEW</h1><div><a href="#">Cancel</a><button type="submit">Confirm</button></div></div></div>');
    });
    await page.waitForFunction(() => window.modalState.openModal);
    await page.waitForFunction(() => document.activeElement?.textContent === 'Отмена');
    check(await page.locator('#dialog h1').textContent() === 'NEW', 'Wrong confirmation displayed');
    await page.locator('[name=_save]').click();
    await page.evaluate(() => window.jobs[2].resolve({
        status: 400
    }));
    await page.waitForFunction(() => window.fallback === 1);
    return 'PASS: stale response body retried with current data, focus and fallback';
}
