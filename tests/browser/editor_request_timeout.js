// Run with: playwright-cli run-code --filename tests/browser/editor_request_timeout.js
async page => {
    await page.goto('about:blank');
    await page.addScriptTag({
        path: 'static/admin/editors/schema_controls.js'
    });
    const result = await page.evaluate(async () => {
        const originalFetch = window.fetch;
        const originalTimeout = window.setTimeout;
        window.setTimeout = (fn, delay, ...args) => originalTimeout(fn, delay === 30000 ? 20 : delay, ...args);
        const results = [];
        try {
            for (const phase of ['fetch', 'body']) {
                let aborted = false;
                window.fetch = (_, options) => {
                    const pending = () => new Promise((resolve, reject) => options.signal.addEventListener('abort', () => {
                        aborted = true;
                        reject(new DOMException('Aborted', 'AbortError'));
                    }, {
                        once: true
                    }));
                    return phase === 'fetch' ? pending() : Promise.resolve({
                        json: pending
                    });
                };
                try {
                    await window.schemaControls.request('/test', {}, response => response.json());
                    throw new Error('Request unexpectedly succeeded');
                } catch (error) {
                    results.push(aborted && error.message.includes('слишком много времени'));
                }
            }
        } finally {
            window.fetch = originalFetch;
            window.setTimeout = originalTimeout;
        }
        return results;
    });
    if (!result.every(Boolean)) throw new Error(`Timeout failed: ${result}`);
    return 'PASS: timeout aborts stalled request and response body';
}
