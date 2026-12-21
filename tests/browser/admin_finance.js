// Run with: playwright-cli run-code --filename tests/browser/admin_finance.js
async page => {
    const check = (value, message) => {
        if (!value) throw new Error(message);
    };
    await page.goto('http://localhost:8081/');
    await page.setContent(`
        <form id="application_form" data-application-form>
            <input name="version" value="answers-old"><input name="answer" value="Несохранённый ответ">
        </form>
        <button form="application_form" type="submit" id="save">Сохранить</button>
        <div data-payment-panel><span data-payment-amount>0,00</span>
            <form data-payment-form action="/payment-check/">
                <input type="hidden" name="payment_version" value="payment-old">
                <input name="amount"><button type="submit" value="add">Прибавить</button>
                <div data-payment-status></div><button type="button" data-payment-refresh hidden>Обновить</button>
            </form>
        </div>
        <div data-fees-container>
            <form id="fee-form-1" data-fee-form><input name="field_id" value="1"></form>
            <div data-fee-row="1"><label hidden><input type="checkbox" data-fee-toggle></label>
                <select form="fee-form-1"><option value="1">Тариф</option></select>
                <input type="checkbox" disabled id="original-disabled"></div>
            <div data-fee-status></div><button type="button" data-fee-refresh hidden>Обновить</button>
        </div>
    `);
    const initialFeeHtml = await page.locator('[data-fees-container]').innerHTML();
    await page.evaluate(() => {
        window.calls = [];
        window.fetch = (url, options) => new Promise((resolve, reject) => {
            window.calls.push({
                url,
                options,
                resolve,
                reject
            });
        });
        window.reply = (index, data, status = 200) => window.calls[index].resolve(new Response(JSON.stringify(data), {
            status,
            headers: {
                'Content-Type': 'application/json'
            }
        }));
    });
    for (const script of ['admin_finance.js', 'admin_payment.js', 'admin_fees.js']) {
        await page.addScriptTag({
            path: `static/admin/applications/${script}`
        });
    }
    const payment = page.locator('[data-payment-form]');
    const fee = page.locator('[data-fee-toggle]');
    const save = page.locator('#save');
    await page.locator('[name=answer]').evaluate(input => {
        input.required = true;
    });
    await page.locator('[name=answer]').fill('');
    await save.click();
    check(!await page.evaluate(() => window.adminFinance.blocked), 'Invalid form left finance blocked');
    await page.locator('[name=answer]').fill('Несохранённый ответ');
    await page.locator('#application_form').evaluate(form => form.addEventListener('submit', e => e.preventDefault()));
    await save.click();
    await page.waitForFunction(() => !window.adminFinance.blocked);
    check(await payment.locator('button[type=submit]').isEnabled(), 'Cancelled save left finance blocked');

    await payment.locator('[name=amount]').fill('100');
    await payment.locator('button[type=submit]').click();
    check(await payment.locator('button[type=submit]').isDisabled(), 'Payment not locked');
    check(await fee.isDisabled() && await save.isDisabled(), 'Parallel operations not locked');
    await payment.evaluate(form => form.requestSubmit());
    check(await page.evaluate(() => window.calls.length) === 1, 'Double submit sent two requests');
    await page.evaluate(() => window.reply(0, {
        amount_display: '100,00',
        paid_kopecks: '10000',
        payment_version: 'payment-new',
        can_change_payment: true,
        errors: [],
        answer_version: 'answers-new'
    }));
    await page.waitForFunction(() => !window.adminFinance.blocked);
    check(await page.locator('[name=answer]').inputValue() === 'Несохранённый ответ', 'Answers lost');
    check(await page.locator('[name=version]').inputValue() === 'answers-new', 'Answer version lost');
    check(await page.locator('#original-disabled').isDisabled(), 'Originally disabled control enabled');

    await fee.check();
    check(await payment.locator('button[type=submit]').isDisabled(), 'Payment not blocked during fee operation');
    await page.evaluate(() => window.calls[1].reject(new Error('Network error')));
    await page.locator('[data-fee-refresh]').waitFor({
        state: 'visible'
    });
    check(!await fee.isChecked(), 'Fee selection not rolled back');
    check(await payment.locator('button[type=submit]').isDisabled() && await save.isDisabled(), 'Uncertain fee did not block actions');
    await page.locator('[data-fee-refresh]').click();
    await page.evaluate(html => window.reply(2, {
        html,
        errors: [],
        blocks: [],
        can_change_fee: true
    }), initialFeeHtml);
    await page.waitForFunction(() => !window.adminFinance.blocked);
    check(await payment.locator('button[type=submit]').isEnabled(), 'Refresh did not release payment');

    await page.locator('[data-fee-toggle]').check();
    const readonly = '<p>Только чтение</p><div data-fee-status></div><button type="button" data-fee-refresh hidden>Обновить</button>';
    await page.evaluate(html => window.reply(3, {
        html,
        errors: ['Доступ отозван'],
        blocks: [],
        can_change_fee: false
    }, 403), readonly);
    await page.waitForFunction(() => !window.adminFinance.blocked);
    check((await page.locator('[data-fee-status]').textContent()).includes('Доступ отозван'), 'Fee 403 not shown');
    check(await payment.locator('button[type=submit]').isEnabled(), 'Fee 403 blocked unrelated payment');

    await payment.locator('[name=amount]').fill('5');
    await payment.locator('button[type=submit]').click();
    await page.evaluate(() => window.reply(4, {
        can_change_payment: true,
        errors: []
    }, 500));
    await payment.locator('[data-payment-refresh]').waitFor({
        state: 'visible'
    });
    check(await save.isDisabled(), 'Server error did not block saving');
    await payment.locator('[data-payment-refresh]').click();
    await page.evaluate(() => window.reply(5, {
        amount_display: '100,00',
        paid_kopecks: '10000',
        payment_version: 'payment-after-refresh',
        operation_status: 'completed',
        message: 'Прибавлено 5,00 ₽.',
        can_change_payment: true,
        errors: []
    }));
    await page.waitForFunction(() => !window.adminFinance.blocked);
    await payment.locator('button[type=submit]').click();
    await page.evaluate(() => window.reply(6, {
        can_change_payment: false,
        errors: ['Нет доступа']
    }, 403));
    await page.waitForFunction(() => !window.adminFinance.blocked);
    check(await payment.locator('button[type=submit]').isDisabled(), 'Payment 403 did not lock payment');
    check(await save.isEnabled(), 'Payment 403 blocked saving');
    check(await page.locator('[name=answer]').inputValue() === 'Несохранённый ответ', 'Answer changed after errors');
    check(await page.locator('[name=version]').inputValue() === 'answers-new', 'Answer version changed after errors');
    return 'PASS: cancelled submit, double submit, parallel requests, network error, refresh, 403, versions and disabled state';
}
