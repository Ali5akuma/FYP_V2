/* Field weather panel: loads /farms/{id}/weather and renders it. */
(function () {
    'use strict';

    const panel = document.getElementById('weather-panel');
    if (!panel) return;
    const body = document.getElementById('weather-body');
    const updated = document.getElementById('weather-updated');
    const loadingHTML = body.querySelector('.weather-loading').outerHTML;
    const REQUEST_TIMEOUT_MS = 20000;

    // --- Icons (static markup only) ---------------------------------------
    const CLOUD = '<path d="M7 18h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.1 11.1 3.5 3.5 0 0 0 7 18Z"/>';
    const HIGH_CLOUD = '<path d="M7 14.5h10a3.7 3.7 0 0 0 .5-7.4A5.6 5.6 0 0 0 6.7 8.2 3.2 3.2 0 0 0 7 14.5Z"/>';
    const SMALL_CLOUD = '<path d="M9 19h8.5a3 3 0 0 0 .3-6 4.6 4.6 0 0 0-8.8.9A2.6 2.6 0 0 0 9 19Z"/>';
    const ICONS = {
        clear: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
        'clear-night': '<path d="M20 14.5A8.2 8.2 0 0 1 9.5 4 8.2 8.2 0 1 0 20 14.5Z"/>',
        partly: SMALL_CLOUD + '<path d="M6.2 12.4A3.6 3.6 0 1 1 11.6 8M8 2.5v1.2M2.5 9h1.2M4.1 5.1l.9.9M12 5.1l-.9.9"/>',
        'partly-night': SMALL_CLOUD + '<path d="M6.3 14.6A5.2 5.2 0 0 1 8 4.6a4.6 4.6 0 0 0 3.6 4"/>',
        cloud: CLOUD,
        fog: HIGH_CLOUD + '<path d="M5 18h14M8 21h8"/>',
        drizzle: HIGH_CLOUD + '<path d="M9 18v1M15 18v1M12 20v1"/>',
        rain: HIGH_CLOUD + '<path d="M8.5 17.5 7.5 21M12.5 17.5l-1 3.5M16.5 17.5l-1 3.5"/>',
        snow: HIGH_CLOUD + '<path d="M8 18.5h.01M12 18.5h.01M16 18.5h.01M10 21.5h.01M14 21.5h.01"/>',
        storm: HIGH_CLOUD + '<path d="m12.8 13-2.6 4.2h3.6L11.2 21.5"/>',
        drop: '<path d="M12 3.5s6 6.3 6 10.6a6 6 0 0 1-12 0C6 9.8 12 3.5 12 3.5Z"/>',
        wind: '<path d="M3 9h10.5a2.5 2.5 0 1 0-2.4-3.2M3 13h15a2.5 2.5 0 1 1-2.4 3.2M3 17h7.5a2 2 0 1 1-1.9 2.6"/>',
        frost: '<path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9M9.5 4.5 12 7l2.5-2.5M9.5 19.5 12 17l2.5 2.5"/>',
        heat: '<path d="M10 13.8V5a2 2 0 1 1 4 0v8.8a4 4 0 1 1-4 0ZM12 9v7.5"/>',
        dry: '<path d="M12 3.5s6 6.3 6 10.6a6 6 0 0 1-12 0C6 9.8 12 3.5 12 3.5ZM4 4l16 17"/>',
        ok: '<circle cx="12" cy="12" r="9"/><path d="m8 12.3 2.7 2.7L16 9.5"/>'
    };

    function icon(name, className) {
        const span = el('span', 'weather-icon ' + (className || ''));
        span.setAttribute('aria-hidden', 'true');
        span.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
            (ICONS[name] || ICONS.cloud) + '</svg>';
        return span;
    }

    // --- Helpers -----------------------------------------------------------
    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = t(text);
        return node;
    }

    function add(parent, ...children) {
        children.forEach(child => { if (child) parent.appendChild(child); });
        return parent;
    }

    const has = v => typeof v === 'number' && isFinite(v);
    const whole = v => String(Math.round(v) + 0);
    const degrees = v => has(v) ? whole(Units.temp(v)) + Units.tempUnit : '—';
    const percent = v => has(v) ? whole(v) + '%' : '—';
    const speed = v => has(v) ? whole(v) + ' km/h' : '—';
    const rain = v => has(v) ? (v >= 10 ? whole(v) : String(Math.round(v * 10) / 10)) + ' mm' : '—';
    const dayName = d => d.period === 'today' ? 'Today' : d.weekday + ' ' + d.day_label;

    // --- Sections ----------------------------------------------------------
    function stat(iconName, label, value) {
        return add(el('div', 'weather-stat'),
            icon(iconName),
            add(el('div'), el('div', 'kpi-label', label), el('div', 'weather-stat-value', value)));
    }

    /* The sky scene carries the temperature; the other readings follow below it. */
    function renderCurrent(now, sky, today) {
        const top = add(el('div'),
            el('div', 'sky-temp', degrees(now.temp)),
            el('div', 'sky-condition', now.label),
            el('div', 'sky-feels', 'Feels like ' + degrees(now.feels_like)));
        const stats = add(el('div', 'weather-stats'),
            stat('rain', 'Rain', now.rain_mm === 0 ? 'None' : rain(now.rain_mm)),
            stat('drop', 'Humidity', percent(now.humidity)),
            stat('wind', 'Wind', speed(now.wind_kmh)),
            stat('heat', 'High / low today', degrees(today.temp_max) + ' / ' + degrees(today.temp_min)));
        return [...window.fieldSky(sky, now, top), add(el('div', 'weather-section'), stats)];
    }

    // --- Humidity: now, and hour by hour for the next day --------------------
    function renderHumidity(data) {
        const hours = data.hours.filter(h => has(h.humidity));
        const ring = el('div', 'humid-ring');
        const round = 2 * Math.PI * 46;
        const dial = ring.appendChild(svg('svg', { viewBox: '0 0 104 104', 'aria-hidden': 'true' }));
        dial.appendChild(svg('circle', { cx: 52, cy: 52, r: 46 }));
        dial.appendChild(svg('circle', { cx: 52, cy: 52, r: 46, class: 'humid-level', transform: 'rotate(-90 52 52)',
            'stroke-dasharray': (data.now || 0) / 100 * round + ' ' + round }));
        ring.appendChild(el('strong', '', percent(data.now)));

        const facts = el('div');
        facts.appendChild(el('div', 'humid-word', data.word || 'Not reported'));
        const box = add(el('div', 'humid'), add(el('div', 'humid-now'), ring, facts));
        if (hours.length > 2) {
            const by = pick => hours.reduce((a, b) => pick(b.humidity, a.humidity) ? b : a);
            const high = by((a, b) => a > b), low = by((a, b) => a < b);
            facts.appendChild(el('div', 'humid-facts', 'Highest ' + percent(high.humidity) + ' at ' + Units.clock(high.at)));
            facts.appendChild(el('div', 'humid-facts', 'Lowest ' + percent(low.humidity) + ' at ' + Units.clock(low.at)));
            if (has(hours[0].dew_point)) facts.appendChild(el('div', 'humid-facts', 'Dew forms below ' + degrees(hours[0].dew_point)));
            box.appendChild(humidityChart(hours));
        }
        if (data.note) {
            box.appendChild(add(el('div', 'weather-note weather-note-' + data.note.level), icon('drop'), el('span', '', Units.clockText(data.note.text))));
        }
        return add(el('div', 'weather-section'), sectionTitle('Humidity', 'Next 24 hours, forecast'), box);
    }

    function humidityChart(hours) {
        const frame = el('div', 'humid-chart');
        const canvas = frame.appendChild(el('div'));
        const read = frame.appendChild(el('div', 'humid-read'));
        read.setAttribute('role', 'status');
        frame.tabIndex = 0;
        frame.setAttribute('role', 'group');
        frame.setAttribute('aria-label', t('Chart of humidity for the next 24 hours. Use the left and right arrow keys to read each hour.'));
        const left = 42, right = 10, top = 10, bottom = 112;
        let x = null, dot = null, chosen = 0;
        const y = v => bottom - v / 100 * (bottom - top);

        function choose(i) {
            if (!x) return;
            chosen = Math.max(0, Math.min(hours.length - 1, i));
            const h = hours[chosen];
            dot.setAttribute('cx', x(chosen));
            dot.setAttribute('cy', y(h.humidity));
            read.textContent = t('{time}: {n}% humidity, {temp}', { time: chosen ? Units.clock(h.at) : t('This hour'), n: whole(h.humidity), temp: degrees(h.temp) });
        }

        function paint() {
            const width = Math.floor(frame.clientWidth);
            if (!width) return;
            x = i => left + (width - left - right) * i / (hours.length - 1);
            const root = svg('svg', { width: width, height: 132, viewBox: '0 0 ' + width + ' 132', 'aria-hidden': 'true' });
            const put = (tag, attrs, text) => root.appendChild(svg(tag, attrs, text));
            put('rect', { x: left, y: y(100), width: width - left - right, height: y(90) - y(100), class: 'humid-damp' });
            [0, 50, 100].forEach(v => {
                put('line', { x1: left, x2: width - right, y1: y(v), y2: y(v), class: v ? 'wc-grid' : 'wc-axis' });
                put('text', { x: left - 6, y: y(v) + 4, 'text-anchor': 'end' }, v + '%');
            });
            const line = hours.map((h, i) => x(i) + ',' + y(h.humidity)).join(' ');
            put('polygon', { points: x(0) + ',' + bottom + ' ' + line + ' ' + x(hours.length - 1) + ',' + bottom, class: 'humid-area' });
            put('polyline', { points: line, class: 'humid-line' });
            const every = width < 420 ? 6 : 3;
            hours.forEach((h, i) => {
                if (i % every === 0) put('text', { x: x(i), y: bottom + 16, 'text-anchor': i ? i === hours.length - 1 ? 'end' : 'middle' : 'start' }, Units.clock(h.at, true));
            });
            dot = put('circle', { r: 5, class: 'humid-dot' });
            canvas.replaceChildren(root);
            choose(chosen);
        }

        const point = e => choose(Math.round((e.clientX - frame.getBoundingClientRect().left - left) / (frame.clientWidth - left - right) * (hours.length - 1)));
        frame.addEventListener('pointermove', point);
        frame.addEventListener('pointerdown', point);
        frame.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') choose(0); });
        frame.addEventListener('keydown', e => {
            const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
            if (move) { e.preventDefault(); choose(chosen + move); }
        });
        let lastWidth = 0;
        new ResizeObserver(() => {
            if (frame.clientWidth !== lastWidth) { lastWidth = frame.clientWidth; paint(); }
        }).observe(frame);
        return frame;
    }

    function renderNotes(notes) {
        const list = el('ul', 'weather-notes');
        notes.forEach(note => {
            const text = el('span');
            if (note.level === 'warning') add(text, el('strong', '', t('Take care:') + ' '));
            text.appendChild(document.createTextNode(t(Units.tempText(note.text))));
            add(list, add(el('li', 'weather-note weather-note-' + note.level), icon(note.icon), text));
        });
        return add(el('div', 'weather-section'),
            sectionTitle('Farming note'),
            list,
            el('p', 'weather-hint', 'General guidance from the weather only. Check your field and crop before acting.'));
    }

    function sectionTitle(text, tag) {
        return add(el('div', 'weather-section-title'), el('h3', '', text), tag && el('span', 'provenance-tag', tag));
    }

    function renderDay(d) {
        let rainText = rain(d.rain_mm);
        if (has(d.rain_chance)) rainText = t('{rain} ({n}% chance)', { rain: t(rainText), n: whole(d.rain_chance) });
        const detail = (label, value) => add(el('span'), el('span', 'weather-day-key', t(label) + ' '), el('span', '', value));
        return add(el('li', 'weather-day'),
            icon(d.icon),
            add(el('div', 'weather-day-main'),
                add(el('div', 'weather-day-head'),
                    add(el('span'), el('strong', '', d.weekday + ' ' + d.day_label), el('span', 'weather-day-label', d.label)),
                    add(el('span', 'weather-day-temps'),
                        detail('High', degrees(d.temp_max)), detail('Low', degrees(d.temp_min)))),
                add(el('div', 'weather-day-details'),
                    detail('Rain', rainText),
                    detail('Humidity', percent(d.humidity)),
                    detail('Wind', speed(d.wind_kmh)))));
    }

    function dayGroup(title, tag, days, className) {
        const list = el('ul', 'weather-days');
        days.forEach(d => list.appendChild(renderDay(d)));
        return add(el('div', 'weather-group ' + className), sectionTitle(title, tag), list);
    }

    function renderDays(days) {
        const of = period => days.filter(d => d.period === period);
        const chevron = el('span');
        chevron.innerHTML = '<svg class="details-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
        const groups = add(el('div', 'weather-groups'),
            dayGroup('Today', 'Full day, part forecast', of('today'), 'weather-group-today'),
            dayGroup('Past 7 days', 'Estimate', of('past'), 'weather-group-past'),
            dayGroup('Next 7 days', 'Forecast', of('forecast'), 'weather-group-next'));
        return add(el('details', 'details weather-daily'),
            add(el('summary'), el('span', 'surface-title', 'Day by day'), chevron.firstChild),
            groups);
    }

    // --- Chart: temperature above rainfall, sharing one date axis ----------
    function svg(tag, attrs, text) {
        const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.keys(attrs).forEach(k => node.setAttribute(k, attrs[k]));
        if (text !== undefined) node.textContent = chartText(text);
        return node;
    }

    function niceStep(range, options) {
        return options.find(s => range / s <= 4) || options[options.length - 1];
    }

    function renderChart(days) {
        const section = add(el('div', 'weather-section'), sectionTitle('Temperature and rainfall by day'));
        const frame = el('div', 'weather-chart');
        frame.tabIndex = 0;
        frame.setAttribute('role', 'group');
        frame.setAttribute('aria-label', t('Chart of daily temperature and rainfall for the past 7 days, today and the 7-day forecast. Use the left and right arrow keys to read each day. The same values are listed below.'));
        const canvas = el('div');
        const tip = el('div', 'weather-tip');
        tip.setAttribute('role', 'status');
        tip.hidden = true;
        add(frame, canvas, tip);
        section.appendChild(frame);

        const todayIndex = days.findIndex(d => d.period === 'today');
        let selected = null;
        let geo = null;

        function draw() {
            const width = Math.floor(frame.clientWidth);
            if (!width) return;
            const left = 32, right = 6;
            const band = (width - left - right) / days.length;
            const x = i => left + band * (i + 0.5);
            const T = { top: 58, bottom: 168 }, R = { top: 208, bottom: 278 };
            const height = 316;
            const root = svg('svg', { width: width, height: height, viewBox: '0 0 ' + width + ' ' + height, 'aria-hidden': 'true' });
            const put = (tag, attrs, text) => root.appendChild(svg(tag, attrs, text));

            // Past | Today | Forecast zones
            const todayLeft = left + band * todayIndex, todayRight = todayLeft + band;
            put('rect', { x: todayRight, y: 24, width: width - right - todayRight, height: R.bottom - 24, class: 'wc-forecast' });
            put('rect', { x: todayLeft, y: 24, width: band, height: R.bottom - 24, class: 'wc-today' });
            put('text', { x: left, y: 14, class: 'wc-zone' }, 'Past 7 days');
            put('text', { x: width - right, y: 14, class: 'wc-zone', 'text-anchor': 'end' }, 'Forecast');
            put('rect', { x: x(todayIndex) - 25, y: 0, width: 50, height: 20, rx: 10, class: 'wc-pill' });
            put('text', { x: x(todayIndex), y: 14, class: 'wc-pill-text', 'text-anchor': 'middle' }, 'Today');
            put('line', { x1: x(todayIndex), x2: x(todayIndex), y1: 20, y2: R.bottom, class: 'wc-today-line' });

            // Temperature
            const temps = days.flatMap(d => [d.temp_max, d.temp_min]).filter(has).map(Units.temp);
            put('text', { x: left + 4, y: 40, class: 'wc-title' }, 'Temperature (' + Units.tempUnit + ')');
            if (temps.length) {
                const step = niceStep(Math.max(...temps) - Math.min(...temps), [2, 5, 10, 20]);
                const lo = Math.floor(Math.min(...temps) / step) * step;
                const hi = Math.max(Math.ceil(Math.max(...temps) / step) * step, lo + step);
                const y = v => T.bottom - (v - lo) / (hi - lo) * (T.bottom - T.top);
                for (let v = lo; v <= hi; v += step) {
                    put('line', { x1: left, x2: width - right, y1: y(v), y2: y(v), class: 'wc-grid' });
                    put('text', { x: left - 6, y: y(v) + 4, class: 'wc-tick', 'text-anchor': 'end' }, String(v));
                }
                // Split at missing days so gaps stay visible as gaps.
                const runs = [];
                let run = [];
                days.forEach((d, i) => {
                    if (has(d.temp_max) && has(d.temp_min)) run.push(i);
                    else if (run.length) { runs.push(run); run = []; }
                });
                if (run.length) runs.push(run);
                const points = (r, key) => r.map(i => x(i) + ',' + y(Units.temp(days[i][key])));
                runs.forEach(r => {
                    put('polygon', { points: points(r, 'temp_max').concat(points(r, 'temp_min').reverse()).join(' '), class: 'wc-band' });
                    ['temp_max', 'temp_min'].forEach(key => {
                        put('polyline', { points: points(r, key).join(' '), class: 'wc-temp' });
                        r.forEach(i => put('circle', { cx: x(i), cy: y(Units.temp(days[i][key])), r: i === todayIndex ? 5 : 3, class: 'wc-dot' }));
                    });
                });
                if (runs.length) {
                    const first = runs[0][0];
                    put('text', { x: x(first) - 5, y: y(Units.temp(days[first].temp_max)) - 9, class: 'wc-label' }, 'High');
                    put('text', { x: x(first) - 5, y: y(Units.temp(days[first].temp_min)) - 9, class: 'wc-label' }, 'Low');
                }
            }

            // Rainfall. The scale never drops below 10 mm, so drizzle looks small.
            put('text', { x: left + 4, y: 198, class: 'wc-title' }, 'Rainfall (mm)');
            const most = Math.max(0, ...days.map(d => d.rain_mm).filter(has));
            const rainStep = niceStep(Math.max(most, 10), [5, 10, 20, 50, 100, 200]);
            const rainTop = Math.max(10, Math.ceil(most / rainStep) * rainStep);
            const ry = v => R.bottom - v / rainTop * (R.bottom - R.top);
            [0, rainTop / 2, rainTop].forEach(v => {
                put('line', { x1: left, x2: width - right, y1: ry(v), y2: ry(v), class: v ? 'wc-grid' : 'wc-axis' });
                put('text', { x: left - 6, y: ry(v) + 4, class: 'wc-tick', 'text-anchor': 'end' }, String(v));
            });
            const bar = Math.min(24, band * 0.6);
            days.forEach((d, i) => {
                if (!has(d.rain_mm) || d.rain_mm <= 0) return;
                const h = Math.max(2, R.bottom - ry(d.rain_mm)), r = Math.min(4, h, bar / 2), x0 = x(i) - bar / 2, y0 = R.bottom - h;
                put('path', { d: `M${x0} ${R.bottom}V${y0 + r}Q${x0} ${y0} ${x0 + r} ${y0}H${x0 + bar - r}Q${x0 + bar} ${y0} ${x0 + bar} ${y0 + r}V${R.bottom}Z`, class: 'wc-rain' });
            });
            const wettest = days.findIndex(d => d.rain_mm === most);
            if (most >= 0.1) {
                put('text', { x: x(wettest), y: Math.min(ry(most), R.bottom - 2) - 5, class: 'wc-label', 'text-anchor': 'middle' }, rain(most).replace(' mm', ''));
            } else if (days.every(d => has(d.rain_mm))) {
                put('text', { x: left + 8, y: R.bottom - 12, class: 'wc-label' }, 'No rain in this period');
            }

            // Date axis: every day when it fits, otherwise every second day around today
            const every = band >= 44 ? 1 : band >= 21 ? 2 : 3;
            days.forEach((d, i) => {
                if ((i - todayIndex) % every) return;
                put('text', { x: x(i), y: R.bottom + 16, class: 'wc-tick', 'text-anchor': 'middle' }, d.weekday);
                put('text', { x: x(i), y: R.bottom + 30, class: 'wc-tick', 'text-anchor': 'middle' }, d.day_label.split(' ')[0]);
            });

            const cross = put('line', { x1: 0, x2: 0, y1: 24, y2: R.bottom, class: 'wc-cross', visibility: 'hidden' });
            canvas.replaceChildren(root);
            geo = { x: x, left: left, band: band, width: width, cross: cross };
            if (selected !== null) select(selected);
        }

        function select(i) {
            if (!geo) return;
            selected = Math.max(0, Math.min(days.length - 1, i));
            const d = days[selected];
            geo.cross.setAttribute('x1', geo.x(selected));
            geo.cross.setAttribute('x2', geo.x(selected));
            geo.cross.setAttribute('visibility', 'visible');
            const row = (key, value, label) => add(el('div', 'weather-tip-row'), el('i', key), el('strong', '', value), el('span', '', label));
            tip.replaceChildren(
                el('div', 'weather-tip-day', dayName(d) + (d.period === 'forecast' ? ' · Forecast' : '')),
                row('key-temp', degrees(d.temp_max), 'high'),
                row('key-temp', degrees(d.temp_min), 'low'),
                row('key-rain', rain(d.rain_mm), 'rain'));
            tip.hidden = false;
            const beside = geo.x(selected) + 10;
            const flipped = geo.x(selected) - 10 - tip.offsetWidth;
            tip.style.left = Math.max(0, beside + tip.offsetWidth > geo.width ? flipped : beside) + 'px';
        }

        function clear() {
            selected = null;
            tip.hidden = true;
            if (geo) geo.cross.setAttribute('visibility', 'hidden');
        }

        const pick = e => {
            if (geo) select(Math.floor((e.clientX - frame.getBoundingClientRect().left - geo.left) / geo.band));
        };
        frame.addEventListener('pointermove', pick);
        frame.addEventListener('pointerdown', pick);
        frame.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') clear(); });
        frame.addEventListener('blur', clear);
        frame.addEventListener('keydown', e => {
            const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
            if (move) {
                e.preventDefault();
                select(selected === null ? todayIndex : selected + move);
            } else if (e.key === 'Escape') {
                clear();
            }
        });

        if (window.ResizeObserver) {
            let lastWidth = 0;
            new ResizeObserver(() => {
                if (frame.clientWidth !== lastWidth) { lastWidth = frame.clientWidth; draw(); }
            }).observe(frame);
        } else {
            requestAnimationFrame(draw);
            window.addEventListener('resize', draw);
        }
        return section;
    }

    // --- Loading and errors ------------------------------------------------
    function showError(message, canRetry) {
        const box = add(el('div', 'alert alert-error weather-error'), el('span', '', message));
        box.setAttribute('role', 'alert');
        if (canRetry) {
            const retry = el('button', 'btn btn-secondary btn-sm', 'Try again');
            retry.type = 'button';
            retry.addEventListener('click', () => load());
            box.appendChild(retry);
        }
        body.replaceChildren(add(el('div', 'weather-section'), box));
    }

    const REFRESH_MS = 31 * 60000; // the server keeps a reply for 30 minutes
    let askedAt = 0;

    /* A quiet load replaces the readings on an open page, and leaves them alone if it fails. */
    async function load(quiet) {
        askedAt = Date.now();
        if (!quiet) {
            body.innerHTML = loadingHTML;
            body.setAttribute('aria-busy', 'true');
            updated.hidden = true;
        }
        const abort = new AbortController();
        const timer = setTimeout(() => abort.abort(), REQUEST_TIMEOUT_MS);
        try {
            const resp = await fetch(panel.dataset.url, { signal: abort.signal, headers: { Accept: 'application/json' } });
            if (resp.status === 401 && !quiet) {
                showError('Your session has ended. Please sign in again to see the weather.', false);
                return;
            }
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            const data = await resp.json();
            const parts = [...renderCurrent(data.current, data.sky, data.days.find(d => d.period === 'today')), renderHumidity(data.humidity), renderNotes(data.notes), renderChart(data.days), renderDays(data.days)];
            const wasOpen = body.querySelector('.weather-daily[open]');
            body.replaceChildren(...parts);
            if (wasOpen) body.querySelector('.weather-daily').open = true;
            updated.textContent = t('Updated {time} (field time)', { time: Units.clock(data.updated) });
            updated.hidden = false;
        } catch (err) {
            console.warn('Weather panel:', err.name, err.message);
            if (!quiet) showError('We could not load the weather right now. The rest of this page still works. Please try again in a few minutes.', true);
        } finally {
            clearTimeout(timer);
            body.setAttribute('aria-busy', 'false');
        }
    }

    // --- Location, worked out from the farmer's boundary ---------------------
    async function loadPlace() {
        const show = (id, text) => { document.getElementById(id).textContent = text; };
        const unknown = t('Not available');
        try {
            const resp = await fetch(panel.dataset.placeUrl, { headers: { Accept: 'application/json' } });
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            const p = await resp.json();
            let nearest = p.nearest.join(', ');
            if (nearest && has(p.nearest_km)) nearest += ' ' + (p.nearest_km < 1 ? t('(under 1 km away)') : t('(about {n} km away)', { n: whole(p.nearest_km) }));
            show('place-province', [p.province, p.country].filter(Boolean).map(name => t(name)).join(', ') || unknown);
            show('place-city', p.city || unknown);
            show('place-nearest', [nearest, p.tehsil].filter(Boolean).join(' · ') || unknown);
        } catch (err) {
            console.warn('Field location:', err.name, err.message);
            ['place-province', 'place-city', 'place-nearest'].forEach(id => show(id, unknown));
        }
    }

    loadPlace();
    load();
    const refresh = () => { if (!document.hidden && askedAt && Date.now() - askedAt > REFRESH_MS) load(true); };
    setInterval(refresh, 60000);
    document.addEventListener('visibilitychange', refresh);
})();
