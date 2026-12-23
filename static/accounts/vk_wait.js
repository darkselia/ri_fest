const vkWait = document.querySelector('[data-vk-wait]');
document.querySelectorAll('[data-copy]').forEach((button) => {
    button.addEventListener('click', async () => {
        const status = document.querySelector('[data-copy-status]');
        status.hidden = false;
        try {
            await navigator.clipboard.writeText(button.dataset.copy);
            status.textContent = 'Скопировано.';
        } catch (error) {
            status.textContent = 'Не удалось скопировать. Выделите текст вручную.';
        }
    });
});
if (vkWait) {
    const status = vkWait.querySelector('[data-vk-status]');
    const active = document.querySelector('[data-vk-active]');
    const expired = document.querySelector('[data-vk-expired]');
    const timer = document.querySelector('[data-vk-timer]');
    const countdown = timer.querySelector('[data-vk-countdown]');
    let deadline = performance.now() + Number(vkWait.dataset.remainingSeconds) * 1000;

    const renderCountdown = () => {
        const remaining = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
        const minutes = Math.floor(remaining / 60);
        const seconds = String(remaining % 60).padStart(2, '0');
        countdown.textContent = `${minutes}:${seconds}`;
    };

    renderCountdown();
    timer.hidden = false;
    const ticker = window.setInterval(renderCountdown, 250);
    const poll = async () => {
        try {
            const response = await fetch(vkWait.dataset.statusUrl, {
                cache: 'no-store'
            });
            const data = await response.json();
            if (data.status === 'confirmed') {
                window.clearInterval(ticker);
                timer.hidden = true;
                status.hidden = false;
                status.textContent = vkWait.dataset.confirmedMessage;
                vkWait.submit();
                return;
            }
            if (data.status === 'expired') {
                window.clearInterval(ticker);
                const focusWasOnRequest = active.contains(document.activeElement);
                active.hidden = true;
                expired.hidden = false;
                if (focusWasOnRequest) expired.querySelector('button')?.focus();
                return;
            }
            if (data.status !== 'waiting' || !Number.isInteger(data.remaining_seconds)) {
                throw new Error('Unexpected VK attempt status');
            }
            deadline = performance.now() + data.remaining_seconds * 1000;
            renderCountdown();
            status.hidden = true;
        } catch (error) {
            status.hidden = false;
            status.textContent = 'Нет связи с сайтом. Повторяем проверку…';
        }
        window.setTimeout(poll, 2000);
    };
    poll();
}
