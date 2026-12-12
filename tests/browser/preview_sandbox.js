async page => {
    const check = (v, m) => {
        if (!v) throw new Error(m);
    };
    // Open a disposable festival with a 500-ruble service before running.
    const root = page.locator('#schema-editor');
    if (!await root.evaluate(el => el.open)) await root.locator('summary').first().click();
    await root.locator('[data-show-preview]').click();
    await page.waitForFunction(() => document.querySelector('#schema-preview-dialog iframe').contentDocument?.querySelector('[data-service-group]'));
    const frame = page.frameLocator('#schema-preview-dialog iframe');
    await frame.locator('[data-service-group] input').first().check();
    check((await frame.locator('[data-application-total]').textContent()).includes('500'), 'Service total did not update');
    await frame.locator('[data-validate-preview]').click();
    await frame.locator('[data-server-result]').waitFor();
    check((await frame.locator('[data-server-result]').textContent()).includes('500'), 'Server validation did not retain amount');
    await page.evaluate(() => {
        window.ri007 = 0;
        const doc = document.querySelector('#schema-preview-dialog iframe').contentDocument;
        const link = doc.createElement('a');
        link.href = 'https://example.invalid/';
        link.textContent = 'Проверочная ссылка';
        doc.body.append(link);
        const script = doc.createElement('script');
        script.textContent = 'parent.ri007 = 1';
        doc.body.append(script);
    });
    await frame.getByText('Проверочная ссылка').click();
    check(await page.evaluate(() => window.ri007 === 0 && document.querySelector('#schema-preview-dialog iframe').contentDocument.querySelector('[data-application-form]') !== null), 'Schema iframe allowed a script or link navigation');
    await page.locator('#schema-preview-dialog [data-preview-close]').click();
    check(!await page.locator('#schema-preview-dialog').evaluate(el => el.open), 'Schema preview did not close');
    await page.goto('http://127.0.0.1:8081/admin/content/page/add/');
    const clean = await page.evaluate(async () => {
        const data = new FormData(document.getElementById('page_form'));
        data.set('title', 'Проверка');
        data.set('blocks', JSON.stringify([{
            kind: 'text',
            text: '<script>parent.ri007=1</script><a href="javascript:alert(1)" onclick="parent.ri007=2">ссылка</a><form action="/admin/"><button>отправить</button></form>',
            visible: true
        }]));
        const response = await fetch(document.querySelector('[data-page-preview-url]').dataset.pagePreviewUrl, {
            method: 'POST',
            body: data
        });
        return {
            status: response.status,
            html: await response.text()
        };
    });
    check(clean.status === 200 && !clean.html.includes('parent.ri007') && !clean.html.includes('javascript:alert'), 'Dangerous content was not sanitized');
    await page.locator('[data-page-preview]').click();
    await page.locator('#page-preview').waitFor({
        state: 'visible'
    });
    await page.evaluate(() => {
        window.ri007 = 0;
        document.querySelector('#page-preview iframe').srcdoc = `<script>try { parent.ri007=1; } catch(e) {}<\/script><form action="/admin/"><button id="send">send</button></form>`;
    });
    await page.frameLocator('#page-preview iframe').locator('#send').waitFor();
    await page.frameLocator('#page-preview iframe').locator('#send').click();
    check(await page.evaluate(() => window.ri007 === 0 && document.querySelector('#page-preview').open), 'Sandbox allowed parent modification or form navigation');
    check(await page.frameLocator('#page-preview iframe').locator('#send').count() === 1, 'Form left preview');
    return 'PASS: schema total and validation, sanitized HTML, isolated parent and blocked form';
}
