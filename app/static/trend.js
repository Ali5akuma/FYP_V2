/* Crop health over time: one measure at a time, one point for each clear satellite picture. */
(function () {
    'use strict';
    const box = document.getElementById('trend');
    if (!box) return;
    const all = JSON.parse(document.getElementById('trend-data').textContent);
    const frame = box.querySelector('.trend-chart'), canvas = frame.querySelector('.trend-canvas');
    const tip = frame.querySelector('.trend-tip'), words = document.getElementById('trend-words');
    const two = v => v.toFixed(2), share = v => Math.round(v * 100) + '%';
    const MEASURES = {
        greenness: { name: 'Greenness', format: two, low: 0, high: 1, ticks: [0, 0.25, 0.5, 0.75, 1] },
        moisture: { name: 'Leaf moisture', format: two, low: -0.25, high: 0.75, ticks: [-0.25, 0, 0.25, 0.5, 0.75] },
        weak: { name: 'Weak area', format: share, low: 0, high: 1, ticks: [0, 0.25, 0.5, 0.75, 1] }
    };
    const day = text => Date.parse(text + 'T00:00:00Z') / 86400000;
    const label = text => t(new Date(text + 'T00:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }));
    let measure = 'greenness', points = [], x = null, y = null, chosen = null, cross = null, touch = false;

    const node = (parent, tag, attrs, text) => {
        const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.keys(attrs).forEach(k => n.setAttribute(k, attrs[k]));
        if (text !== undefined) n.textContent = chartText(text);
        return parent.appendChild(n);
    };

    function paint() {
        const width = Math.floor(frame.clientWidth);
        if (!width) return;
        const m = MEASURES[measure], height = 250, left = 44, right = 46, top = 26, bottom = 212;
        points = all.filter(p => typeof p[measure] === 'number');
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        Object.entries({ width, height, viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true' }).forEach(([k, v]) => svg.setAttribute(k, v));
        canvas.replaceChildren(svg);
        chosen = null;
        tip.hidden = true;
        if (!points.length) { words.textContent = t('There is no reading for this yet.'); return; }
        const first = day(points[0].date), last = Math.max(day(points[points.length - 1].date), first + 1);
        x = p => left + (day(p.date) - first) / (last - first) * (width - left - right);
        y = v => bottom - (Math.max(m.low, Math.min(m.high, v)) - m.low) / (m.high - m.low) * (bottom - top);

        // Pictures from before planting show another crop, so they are shaded and not joined to this one.
        const before = points.filter(p => p.before_planting), after = points.filter(p => !p.before_planting);
        if (before.length) {
            const edge = after.length ? (x(before[before.length - 1]) + x(after[0])) / 2 : width - right;
            node(svg, 'rect', { x: left, y: top, width: Math.max(8, edge - left), height: bottom - top, class: 'trend-before' });
            node(svg, 'text', { x: left + 6, y: top - 9, class: 'trend-zone' }, 'Before planting');
            if (after.length) node(svg, 'text', { x: width - right, y: top - 9, class: 'trend-zone', 'text-anchor': 'end' }, 'This crop');
        }
        m.ticks.forEach(v => {
            node(svg, 'line', { x1: left, x2: width - right, y1: y(v), y2: y(v), class: v === m.low ? 'wc-axis' : 'wc-grid' });
            node(svg, 'text', { x: left - 8, y: y(v) + 4, 'text-anchor': 'end' }, m.format(v));
        });
        let free = -Infinity;
        points.forEach(p => {
            if (x(p) < free) return;
            free = x(p) + 62;
            node(svg, 'text', { x: x(p), y: bottom + 20, 'text-anchor': 'middle' }, label(p.date));
        });
        cross = node(svg, 'line', { x1: 0, x2: 0, y1: top, y2: bottom, class: 'wc-cross', visibility: 'hidden' });
        [before, after].forEach(list => {
            if (list.length > 1) node(svg, 'polyline', { points: list.map(p => x(p) + ',' + y(p[measure])).join(' '), class: 'trend-line' });
        });
        points.forEach(p => node(svg, 'circle', { cx: x(p), cy: y(p[measure]), r: 4.5, class: 'trend-dot' }));
        const end = points[points.length - 1];
        node(svg, 'text', { x: x(end) + 9, y: y(end[measure]) + 4, class: 'trend-end' }, m.format(end[measure]));

        const same = points.filter(p => p.before_planting === end.before_planting), prior = same[same.length - 2];
        words.textContent = prior
            ? t('{what} was {value} on {date} and {value2} on {date2}.', {
                what: t(m.name), value: m.format(prior[measure]), date: label(prior.date), value2: m.format(end[measure]), date2: label(end.date) })
            : t('{what} was {value} on {date}.', { what: t(m.name), value: m.format(end[measure]), date: label(end.date) });
    }

    function choose(i) {
        if (!points.length) return;
        chosen = Math.max(0, Math.min(points.length - 1, i));
        const p = points[chosen];
        cross.setAttribute('x1', x(p));
        cross.setAttribute('x2', x(p));
        cross.setAttribute('visibility', 'visible');
        const line = (tag, text) => { const n = document.createElement(tag); n.textContent = t(text); return n; };
        tip.replaceChildren(line('strong', MEASURES[measure].format(p[measure])),
            line('span', label(p.date) + (p.before_planting ? ' · ' + t('before planting') : '')), line('span', touch ? 'Tap again to open' : 'Click to open'));
        tip.hidden = false;
        const beside = x(p) + 12;
        tip.style.left = (beside + tip.offsetWidth > frame.clientWidth ? x(p) - 12 - tip.offsetWidth : beside) + 'px';
    }
    function clear() {
        chosen = null;
        tip.hidden = true;
        if (cross) cross.setAttribute('visibility', 'hidden');
    }
    const open = () => { if (chosen !== null) location.href = box.dataset.results + '?obs_id=' + points[chosen].obs; };
    const nearest = e => {
        touch = e.pointerType !== 'mouse';
        if (!points.length) return;
        const at = e.clientX - frame.getBoundingClientRect().left;
        choose(points.reduce((best, p, i) => Math.abs(x(p) - at) < Math.abs(x(points[best]) - at) ? i : best, 0));
    };
    frame.addEventListener('pointermove', nearest);
    // On a touch screen the first tap reads a point and a second tap on it opens the result.
    frame.addEventListener('pointerdown', e => { const old = chosen; nearest(e); frame.dataset.ready = e.pointerType === 'mouse' || old === chosen ? 'yes' : ''; });
    frame.addEventListener('click', () => { if (frame.dataset.ready) open(); });
    frame.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') clear(); });
    frame.addEventListener('blur', clear);
    frame.addEventListener('keydown', e => {
        const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
        if (move) { e.preventDefault(); choose(chosen === null ? points.length - 1 : chosen + move); }
        else if (e.key === 'Enter') open();
        else if (e.key === 'Escape') clear();
    });
    box.querySelectorAll('[data-measure]').forEach(b => b.addEventListener('click', () => {
        measure = b.dataset.measure;
        box.querySelectorAll('[data-measure]').forEach(o => {
            o.classList.toggle('active', o === b);
            o.setAttribute('aria-pressed', o === b);
        });
        paint();
    }));
    let width = 0;
    new ResizeObserver(() => { if (frame.clientWidth !== width) { width = frame.clientWidth; paint(); } }).observe(frame);
})();
