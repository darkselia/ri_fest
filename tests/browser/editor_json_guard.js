// Run with: playwright-cli run-code --filename tests/browser/editor_json_guard.js
async page => {
    const check = (condition, message) => {
        if (!condition) throw new Error(message);
    };
    await page.goto('about:blank');
    await page.setContent('<form id="form"><input type="hidden" name="data"><details id="editor"><summary>Редактор <span data-block-count>0</span></summary><div><button type="button">Изменить</button></div></details><button type="submit">Сохранить</button></form>');
    await page.addScriptTag({
        path: 'static/admin/editors/schema_controls.js'
    });
    for (const value of ['{broken', '{}', 'null']) {
        const state = await page.evaluate(value => {
            const field = document.querySelector('[name=data]');
            const root = document.querySelector('#editor');
            field.value = value;
            window.resumed = false;
            const valid = window.schemaControls.guardArray(field, root, () => {
                window.resumed = true;
            });
            const canceled = !field.form.dispatchEvent(new Event('submit', {
                bubbles: true,
                cancelable: true
            }));
            return {
                valid,
                canceled,
                value: field.value,
                source: root.querySelector('textarea').value,
                hidden: root.querySelector(':scope > div:last-child').hidden
            };
        }, value);
        check(!state.valid && state.canceled && state.hidden && state.value === value && state.source === value, `Corrupt input not protected: ${value}`);
        await page.getByRole('button', {
            name: 'Применить исправленные данные'
        }).click();
        check(await page.locator('[name=data]').inputValue() === value, 'Invalid recovery overwrote the source');
        await page.locator('#editor textarea').fill('[]');
        await page.getByRole('button', {
            name: 'Применить исправленные данные'
        }).click();
        check(await page.locator('[name=data]').inputValue() === '[]' && await page.evaluate(() => window.resumed), 'Recovery failed');
        check(await page.evaluate(() => document.querySelector('#form').dispatchEvent(new Event('submit', {
            bubbles: true,
            cancelable: true
        }))), 'Form still blocked after recovery');
    }
    check(await page.evaluate(() => window.schemaControls.guardArray(document.querySelector('[name=data]'), document.querySelector('#editor'), () => {})), 'Empty array rejected');
    const readOnly = await page.evaluate(() => {
        const field = document.querySelector('[name=data]');
        const root = document.querySelector('#editor');
        field.value = '{}';
        window.schemaControls.guardArray(field, root, () => {}, false);
        const source = root.querySelector('textarea');
        return source.readOnly && !source.parentElement.parentElement.querySelector('button');
    });
    check(readOnly, 'Read-only editor allowed recovery');
    await page.goto('about:blank');
    await page.setContent('<form id="form"><input type="hidden" name="data"><details id="editor"><summary>Редактор</summary><div></div></details><button type="submit">Сохранить</button></form>');
    await page.addScriptTag({
        path: 'static/admin/editors/schema_controls.js'
    });
    for (const [validator, invalid, valid] of [
            ['validBlocks', ['[null]', '[42]', '[{"kind":"text","title":{}}]'], '[{"kind":"text","title":"Текст"}]'],
            ['validSchema', ['[null]', '[42]', '[{"field_type":"single","options":{}}]', '[{"field_type":"service","services":[null]}]', '[{"field_type":"datefee","fee_periods":[{"amount":{}}]}]'], '[{"field_type":"service","options":[],"services":[{"label":"Услуга","price":"10.00","service_date":null}],"fee_periods":[]}]']
        ]) {
        for (const value of invalid) {
            const state = await page.evaluate(([validator, value]) => {
                const field = document.querySelector('[name=data]');
                const root = document.querySelector('#editor');
                field.value = value;
                const validate = data => window.schemaControls[validator](data);
                const accepted = window.schemaControls.guardArray(field, root, () => {}, true, validate);
                const blocked = !field.form.dispatchEvent(new Event('submit', {
                    bubbles: true,
                    cancelable: true
                }));
                return {
                    accepted,
                    blocked,
                    source: root.querySelector('textarea')?.value
                };
            }, [validator, value]);
            check(!state.accepted && state.blocked && state.source === value, `Invalid structure not protected: ${value}`);
            await page.getByRole('button', {
                name: 'Применить исправленные данные'
            }).click();
            check(await page.locator('[name=data]').inputValue() === value, 'Invalid structure overwrote the source');
            await page.locator('#editor textarea').fill(valid);
            await page.getByRole('button', {
                name: 'Применить исправленные данные'
            }).click();
            check(await page.locator('[name=data]').inputValue() === valid, 'Valid structure was not restored');
        }
    }
    return 'PASS: JSON guard preserves invalid input, blocks submit and permits explicit recovery';
}
