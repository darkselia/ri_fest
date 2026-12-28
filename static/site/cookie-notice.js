const cookieNotice = document.querySelector('.cookie-notice');
const cookieNoticeKey = 'ri-fest-cookie-notice-dismissed';

let cookieNoticeDismissed = false;
try {
    cookieNoticeDismissed = localStorage.getItem(cookieNoticeKey) === '1';
} catch {
    // The notice can still be dismissed on this page if storage is unavailable.
}

if (!cookieNoticeDismissed) {
    cookieNotice.hidden = false;
    cookieNotice.querySelector('button').addEventListener('click', () => {
        cookieNotice.hidden = true;
        try {
            localStorage.setItem(cookieNoticeKey, '1');
        } catch {
            // The browser may block local storage.
        }
        document.querySelector('#main-content').focus({
            preventScroll: true
        });
    });
}
