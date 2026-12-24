/* A text box with a list of matches underneath: type to search, then click, tap or use the arrow keys.
   options.input   the <input>
   options.search  (text, signal) => array or promise of { name, detail, ... }
   options.onPick  (item) => void
   options.minLength, options.delay (ms), options.credit (optional line under the matches) */
function makeCombobox(options) {
    'use strict';
    const input = options.input;
    const minLength = options.minLength || 0;
    const list = document.createElement('div');
    list.className = 'combo-list';
    list.id = input.id + '-list';
    list.setAttribute('role', 'listbox');
    list.hidden = true;
    input.insertAdjacentElement('afterend', list);
    input.autocomplete = 'off';
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id);
    input.setAttribute('aria-expanded', 'false');

    let items = [], active = -1, timer = null, request = null, picked = '';

    function setOpen(open) {
        list.hidden = !open;
        input.setAttribute('aria-expanded', String(open));
        if (!open) input.removeAttribute('aria-activedescendant');
    }

    function line(className, text) {
        const node = document.createElement('div');
        node.className = className;
        node.textContent = text;
        return node;
    }

    function message(text) {
        items = [];
        active = -1;
        const note = line('combo-note', t(text));
        note.setAttribute('role', 'status');
        list.replaceChildren(note);
        setOpen(true);
    }

    function highlight(index) {
        const rows = list.querySelectorAll('.combo-option');
        if (!rows.length) return;
        active = (index + rows.length) % rows.length;
        rows.forEach((row, i) => row.setAttribute('aria-selected', String(i === active)));
        rows[active].scrollIntoView({ block: 'nearest' });
        input.setAttribute('aria-activedescendant', rows[active].id);
    }

    function show(found) {
        if (!found.length) {
            message(options.empty || 'No match found.');
            return;
        }
        items = found;
        active = -1;
        input.removeAttribute('aria-activedescendant');
        list.replaceChildren(...found.map((item, i) => {
            const row = document.createElement('div');
            row.className = 'combo-option';
            row.id = list.id + '-' + i;
            row.setAttribute('role', 'option');
            row.setAttribute('aria-selected', 'false');
            row.append(line('combo-name', item.name));
            if (item.detail) row.append(line('combo-detail', t(item.detail)));
            row.addEventListener('click', () => pick(item));
            return row;
        }));
        if (options.credit) list.append(line('combo-note', t(options.credit)));
        list.scrollTop = 0;
        setOpen(true);
    }

    function cancel() {
        clearTimeout(timer);
        if (request) request.abort();
        request = null;
    }

    function pick(item) {
        cancel();
        picked = input.value = item.name;
        setOpen(false);
        options.onPick(item);
    }

    // pickFirst: the person pressed Enter before the matches arrived.
    async function run(pickFirst) {
        cancel();
        const text = input.value.trim();
        if (text.length < minLength) {
            setOpen(false);
            return;
        }
        const mine = request = new AbortController();
        try {
            // Showing the chosen name counts as an empty search, so the whole list can be browsed again.
            const result = options.search(text === picked && !minLength ? '' : text, mine.signal);
            if (!Array.isArray(result) && (list.hidden || !list.querySelector('.combo-option'))) message('Searching…');
            const found = await result;
            if (mine.signal.aborted) return;
            if (pickFirst && found.length === 1) pick(found[0]);
            else show(found);
        } catch (err) {
            if (!mine.signal.aborted) message(err.userMessage || 'Search is not working right now. Please try again.');
        }
    }

    input.addEventListener('input', () => {
        picked = '';
        items = []; // Enter must not pick a match for the previous text
        cancel();
        timer = setTimeout(run, options.delay || 0);
    });
    input.addEventListener('focus', () => { input.select(); if (!minLength) run(); });
    input.addEventListener('click', () => { if (list.hidden) run(); });
    input.addEventListener('blur', () => { cancel(); setOpen(false); });
    list.addEventListener('mousedown', e => e.preventDefault()); // keep focus while clicking or scrolling the list
    input.addEventListener('keydown', e => {
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (list.hidden) run();
            else highlight(e.key === 'ArrowDown' ? active + 1 : active < 0 ? -1 : active - 1);
        } else if (e.key === 'Enter') {
            e.preventDefault(); // never submits the form around it
            if (!list.hidden && items.length) pick(items[Math.max(active, 0)]);
            else run(true);
        } else if (e.key === 'Escape') {
            cancel();
            setOpen(false);
        }
    });

    return { clear() { cancel(); picked = input.value = ''; setOpen(false); } };
}
