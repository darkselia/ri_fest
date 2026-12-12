// Log in as a local test administrator before running. No form is submitted.
async page => {
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Network.enable');
    await cdp.send('Network.setCacheDisabled', {
        cacheDisabled: true
    });
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    const origin = new URL(page.url()).origin;
    for (const mode of ['select2', 'native-jquery', 'native-no-jquery']) {
        await page.goto(`${origin}/admin/content/page/add/`);
        await page.evaluate(mode => {
            window.__savedJQuery = window.django.jQuery;
            if (mode === 'native-jquery') delete window.django.jQuery.fn.djangoCustomSelect2;
            if (mode === 'native-no-jquery') window.django.jQuery = undefined;
        }, mode);
        await page.locator('[data-block-add]').click();
        await page.locator('[data-block-editor] [data-field=kind]').selectOption('image');
        const result = await page.evaluate(mode => {
            const field = document.querySelector('[name=blocks]');
            const select = document.querySelector('[data-block-editor] select.unfold-admin-autocomplete');
            const id = [...select.options].find(item => item.value)?.value;
            if (!id) throw new Error('No image fixture exists');
            let changes = 0;
            field.addEventListener('input', () => changes++);
            const change = value => {
                select.value = value;
                if (mode === 'select2') window.django.jQuery(select).trigger('change');
                else select.dispatchEvent(new Event('change', {
                    bubbles: true
                }));
                return {
                    id: JSON.parse(field.value)[0].file_id,
                    changes
                };
            };
            return {
                id,
                selected: change(id),
                cleared: change('')
            };
        }, mode);
        check(result.selected.id === result.id && result.selected.changes === 1, `${mode}: page selection not synchronized exactly once`);
        check(result.cleared.id === '' && result.cleared.changes === 2, `${mode}: page clearing not synchronized exactly once`);

        if (mode === 'native-no-jquery') {
            await page.route('**/static/admin/editors/site_settings.js*', async route => {
                const response = await route.fetch();
                let source = await response.text();
                source = source.replace('window.addEventListener("load", () => {', 'window.addEventListener("load", () => { const savedJQuery = window.django.jQuery; window.django.jQuery = undefined;');
                source = source.replace(/\}\);\s*$/, 'window.django.jQuery = savedJQuery;\n});');
                await route.fulfill({
                    response,
                    body: source
                });
            });
        }
        await page.goto(`${origin}/admin/content/sitesettings/1/change/`);
        const settings = await page.evaluate(mode => {
            const container = document.querySelector('[data-site-image-select]');
            const select = container.querySelector('select');
            const preview = container.querySelector('[data-site-image-preview]');
            const descriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'hidden');
            let updates = 0;
            Object.defineProperty(preview, 'hidden', {
                get() {
                    return descriptor.get.call(this);
                },
                set(value) {
                    updates++;
                    descriptor.set.call(this, value);
                }
            });
            const id = [...select.options].find(item => item.value && item.value !== select.value)?.value;
            if (!id) throw new Error('Need two existing images');
            select.value = id;
            if (mode === 'select2') window.django.jQuery(select).trigger('change');
            else select.dispatchEvent(new Event('change', {
                bubbles: true
            }));
            const selected = {
                id: select.value,
                updates,
                hidden: preview.hidden
            };
            container.querySelector('[data-site-image-clear]').click();
            return {
                id,
                selected,
                cleared: {
                    id: select.value,
                    updates,
                    hidden: preview.hidden
                }
            };
        }, mode);
        check(settings.selected.id === settings.id && settings.selected.updates === 1 && !settings.selected.hidden, `${mode}: settings selection updated incorrectly`);
        check(settings.cleared.id === '' && settings.cleared.updates === 2 && settings.cleared.hidden, `${mode}: settings clearing updated incorrectly`);
        await page.evaluate(() => {
            window.uploadContentFile = async () => ({
                id: 7654321,
                name: 'synthetic.png'
            });
        });
        const image = page.locator('[data-site-image-select]').first();
        await image.locator('[data-site-image-file]').setInputFiles({
            name: 'synthetic.png',
            mimeType: 'image/png',
            buffer: Buffer.from('synthetic')
        });
        await image.locator('xpath=following-sibling::*[1]').getByText('Файл добавлен').waitFor();
        check(await image.locator('select').inputValue() === '7654321', `${mode}: uploaded file was not selected`);
        if (mode === 'native-no-jquery') {
            await page.unroute('**/static/admin/editors/site_settings.js*');
            await page.reload();
        }
    }
    check(!errors.length, `Unexpected browser error: ${errors.join('; ')}`);
    return 'PASS: selection and clearing update once with Select2, native jQuery and without jQuery';
}
