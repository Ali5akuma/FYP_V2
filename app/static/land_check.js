/* Fetches the land type notice the first time a field is opened. */
(function () {
    'use strict';
    const pending = document.querySelector('#land-check[data-url]');
    if (!pending) return;
    fetch(pending.dataset.url)
        .then(resp => {
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            return resp.text();
        })
        .then(html => { pending.outerHTML = html; }) // our own server-rendered, escaped template
        .catch(err => {
            console.warn('Land check:', err.message);
            pending.querySelector('.land-title').textContent = 'We could not check the land type right now';
            pending.querySelector('p').textContent = 'Make sure the boundary covers a crop field. Reload this page to try again.';
        });
})();
