document.querySelectorAll('input[type="password"]').forEach((input) => {
    if (input.closest('[x-data*="showPassword"]')) return;

    const wrapper = document.createElement('div');
    wrapper.className = 'password-visibility';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'password-visibility__toggle';
    const icon = document.createElement('span');
    icon.className = 'site-material-symbol';
    icon.setAttribute('aria-hidden', 'true');
    button.append(icon);
    if (input.id) button.setAttribute('aria-controls', input.id);

    const update = () => {
        const visible = input.type === 'text';
        const label = visible ? 'Скрыть пароль' : 'Показать пароль';
        button.setAttribute('aria-label', label);
        button.title = label;
        icon.textContent = visible ? 'visibility_off' : 'visibility';
    };
    button.addEventListener('click', () => {
        input.type = input.type === 'password' ? 'text' : 'password';
        update();
    });
    input.before(wrapper);
    wrapper.append(input, button);
    update();
});
