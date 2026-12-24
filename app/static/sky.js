/* The sky above a field right now: the sun by day, the moon by night, each at its real place on its path.
   Heights and times come from the server (app/services/sky.py); this file only draws them. */
(function () {
    'use strict';

    const HORIZON = -0.833, TWILIGHT = -6, HOUR = 3600;
    const COMPASS = ['north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west'];
    const HEIGHT = 330, GROUND = 62;
    // Sky colours from top to horizon. The tops stay dark enough for white text.
    const LOOKS = {
        dawn: { name: 'Dawn', sky: ['#28335F', '#6E5488', '#EE9F78'], land: ['#2C4A42', '#1D3530'] },
        morning: { name: 'Morning', sky: ['#1C67A8', '#5FA5D6', '#F8DFB4'], land: ['#447F50', '#2B613E'] },
        midday: { name: 'Midday', sky: ['#1560A4', '#4594D4', '#B4DCF4'], land: ['#478A53', '#2D6A42'] },
        afternoon: { name: 'Afternoon', sky: ['#1B629F', '#5A9FD0', '#F3D9A4'], land: ['#478250', '#2C633E'] },
        evening: { name: 'Evening', sky: ['#393B74', '#AE5A74', '#F5A257'], land: ['#4A6B48', '#2C4A38'] },
        dusk: { name: 'Dusk', sky: ['#1C234C', '#554580', '#D38473'], land: ['#263F3B', '#182C2A'] },
        night: { name: 'Night', sky: ['#070D22', '#132049', '#2C3D76'], land: ['#152A2C', '#0C1B1E'] }
    };
    const STARS = Array.from({ length: 90 }, (_, i) => {
        const random = n => { const v = Math.sin(i * 127.1 + n * 311.7) * 43758.5453; return v - Math.floor(v); };
        return { x: random(1), y: random(2), r: 0.5 + random(3) * 1.1, o: 0.35 + random(4) * 0.65 };
    });

    const node = (tag, className, text) => {
        const n = document.createElement(tag);
        if (className) n.className = className;
        if (text !== undefined) n.textContent = t(text);
        return n;
    };
    const draw = (parent, tag, attrs, text) => {
        const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.keys(attrs).forEach(k => n.setAttribute(k, attrs[k]));
        if (text !== undefined) n.textContent = chartText(text);
        return parent.appendChild(n);
    };
    const span = seconds => {
        const m = Math.max(1, Math.round(seconds / 60)), h = Math.floor(m / 60);
        return [h && h + ' h', (m % 60 || !h) && m % 60 + ' min'].filter(Boolean).join(' ');
    };

    let scenes = 0;
    window.fieldSky = function (sky, current, top) {
        const field = at => new Date((at + sky.utc_offset) * 1000); // read with getUTC...
        const clock = at => Units.clock(field(at).toISOString().slice(11, 16));
        const date = at => field(at).toISOString().slice(0, 10);
        const events = kind => sky.events.filter(e => e.kind === kind).map(e => e.at);
        const next = (kind, at) => events(kind).find(e => e > at);
        const last = (kind, at) => events(kind).filter(e => e <= at).pop();

        function place(body, at) {
            const track = sky[body];
            const i = Math.max(0, Math.min(track.length - 1.001, (at - sky.start) / sky.step)), k = Math.floor(i);
            return {
                height: track[k][0] + (track[k + 1][0] - track[k][0]) * (i - k),
                side: COMPASS[Math.round(track[Math.round(i)][1] / 45) % 8]
            };
        }

        /* What to show at a moment: which part of the day, and the stretch of time the scene covers. */
        function moment(at) {
            const height = place('sun', at).height;
            const rising = place('sun', at + 300).height > height;
            if (height <= TWILIGHT) {
                return { phase: 'night', body: 'moon', from: last('sunset', at), to: next('sunrise', at) };
            }
            const from = height > HORIZON ? last('sunrise', at) : rising ? next('sunrise', at) : last('sunrise', at);
            const to = next('sunset', from);
            const noon = (from + to) / 2;
            const phase = height <= HORIZON ? (rising ? 'dawn' : 'dusk')
                : at > to - HOUR ? 'evening'
                : Math.abs(at - noon) < 0.75 * HOUR ? 'midday'
                : at < noon ? 'morning' : 'afternoon';
            return { phase, body: 'sun', from, to };
        }

        const cloudy = /partly|cloud|fog|drizzle|rain|snow|storm/.test(current.icon);
        const dull = cloudy && !/partly/.test(current.icon), foggy = current.icon === 'fog';
        const wet = /drizzle|rain|storm/.test(current.icon), snow = current.icon === 'snow';
        const root = node('div', 'sky');
        const canvas = root.appendChild(node('div', 'sky-canvas'));
        const head = root.appendChild(node('div', 'sky-head'));
        head.appendChild(top);
        const side = head.appendChild(node('div', 'sky-when'));
        const phaseName = side.appendChild(node('div', 'sky-phase'));
        const time = side.appendChild(node('div', 'sky-clock'));
        const story = root.appendChild(node('p', 'sky-story'));
        const facts = node('dl', 'sky-facts');
        const prefix = 'sky' + ++scenes + '-', paintOf = id => 'url(#' + prefix + id + ')'; // unique on the page
        let drawn = '', move = null;

        function storyFor(at, m) {
            const sun = place('sun', at), moon = place('moon', at);
            if (m.phase === 'dawn') return t('The sun rises in ' + span(m.from - at) + '.');
            if (m.phase === 'dusk') return t('The sun set ' + span(at - m.to) + ' ago. It will soon be dark.');
            if (m.phase !== 'night') {
                return t('The sun is ' + Math.max(0, Math.round(sun.height)) + '° high in the ' + sun.side + '.') + ' ' + t('Sunset in ' + span(m.to - at) + '.');
            }
            const sunrise = ' ' + t('Sunrise in ' + span(m.to - at) + '.');
            if (moon.height > HORIZON) {
                return t('The moon is ' + Math.max(0, Math.round(moon.height)) + '° high in the ' + moon.side + '.') + sunrise;
            }
            const rise = next('moonrise', at);
            return t(rise && rise < m.to ? 'The moon rises at ' + clock(rise) + '.' : 'The moon is below the horizon.') + sunrise;
        }

        function showFacts(at) {
            const today = kind => { const found = events(kind).find(e => date(e) === date(at)); return found ? clock(found) : 'None today'; };
            const rise = events('sunrise').find(e => date(e) === date(at)), set = events('sunset').find(e => date(e) === date(at));
            const row = (name, value, note) => {
                const cell = node('div');
                cell.append(node('dt', '', name), node('dd', '', value));
                if (note) cell.appendChild(node('span', 'sky-note', note));
                return cell;
            };
            facts.replaceChildren(
                row('Sunrise', today('sunrise')), row('Sunset', today('sunset')),
                row('Daylight', rise && set ? span(set - rise) : '—'),
                row('Moonrise', today('moonrise')), row('Moonset', today('moonset')),
                row('Moon', sky.moon_phase.name, Math.round(sky.moon_phase.lit * 100) + '% lit'));
        }

        function paint(m, width) {
            const look = LOOKS[m.phase], horizon = HEIGHT - GROUND;
            const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            svg.setAttribute('viewBox', '0 0 ' + width + ' ' + HEIGHT);
            svg.setAttribute('width', width);
            svg.setAttribute('height', HEIGHT);
            const defs = draw(svg, 'defs', {});
            const fade = (name, colours, kind) => {
                const id = prefix + name;
                const g = draw(defs, kind || 'linearGradient', kind ? { id } : { id, x1: 0, y1: 0, x2: 0, y2: 1 });
                colours.forEach(([offset, colour, opacity]) => draw(g, 'stop', { offset, 'stop-color': colour, 'stop-opacity': opacity }));
            };
            fade('air', look.sky.map((c, i) => [i / 2, c, 1]));
            fade('land', look.land.map((c, i) => [i, c, 1]));
            fade('glow', m.body === 'sun' ? [[0, '#FFE9A8', 0.95], [0.35, '#FFD873', 0.4], [1, '#FFD873', 0]]
                : [[0, '#DCE6FF', 0.5], [0.4, '#B9C9F5', 0.18], [1, '#B9C9F5', 0]], 'radialGradient');
            draw(svg, 'rect', { width, height: HEIGHT, fill: paintOf('air') });
            if (m.phase === 'night') {
                STARS.forEach((s, i) => draw(svg, 'circle', {
                    cx: s.x * width, cy: s.y * (horizon - 20), r: s.r, fill: '#FFFFFF', opacity: s.o * (cloudy ? 0.35 : 1), class: i % 6 ? '' : 'sky-twinkle'
                }));
            }

            // The path. Height is true to scale within the day, so noon is always the top.
            const margin = (m.to - m.from) * 0.1;
            const start = m.from - margin, end = m.to + margin;
            const x = at => (at - start) / (end - start) * width;
            const steps = Array.from({ length: 97 }, (_, i) => start + (end - start) * i / 96);
            const peak = Math.max(35, ...steps.map(at => place(m.body, at).height));
            const y = at => horizon - (place(m.body, at).height - HORIZON) / (peak - HORIZON) * (horizon - 138);
            const line = list => list.map(at => x(at).toFixed(1) + ',' + y(at).toFixed(1)).join(' ');
            draw(svg, 'polyline', { points: line(steps), class: 'sky-path' });
            const past = draw(svg, 'polyline', { class: 'sky-path sky-path-past' });

            const glow = draw(svg, 'circle', { r: m.body === 'sun' ? 74 : 60, fill: paintOf('glow') });
            const body = draw(svg, 'g', {});
            if (m.body === 'sun') {
                draw(body, 'circle', { r: 17, fill: '#FFF3C9' });
                draw(body, 'circle', { r: 14.5, fill: '#FFD75E' });
            } else {
                const r = 17, lit = sky.moon_phase.lit, bulge = r * Math.abs(1 - 2 * lit);
                draw(body, 'circle', { r, fill: '#33406B' });
                const face = draw(body, 'g', sky.moon_phase.waxing ? {} : { transform: 'scale(-1,1)' });
                draw(face, 'path', { d: `M0 ${-r}A${r} ${r} 0 0 1 0 ${r}A${bulge} ${r} 0 0 ${lit > 0.5 ? 1 : 0} 0 ${-r}Z`, fill: '#F4F1E4' });
                if (lit > 0.7) [[-5, -5, 3.4], [5, 2, 2.6], [-3, 7, 2.2], [6, -8, 1.6]].forEach(c =>
                    draw(body, 'circle', { cx: c[0], cy: c[1], r: c[2], fill: '#CFCBBB', opacity: 0.55 }));
            }

            if (dull) draw(svg, 'rect', { width, height: HEIGHT, fill: '#2B3442', opacity: 0.36 });
            const white = m.phase === 'night' ? '#8793B8' : '#FFFFFF';
            if (foggy) {
                fade('fog', [[0, white, 0], [0.5, white, 0.5], [1, white, 0]]);
                [[0.3, 150], [0.75, 185], [0.45, 225]].forEach(([cx, cy], i) => draw(svg, 'ellipse', {
                    cx: cx * width, cy, rx: width * 0.6, ry: 26, fill: paintOf('fog'), class: 'sky-drift', style: 'animation-delay:' + -i * 9 + 's'
                }));
            } else if (cloudy) {
                (dull ? [[0.34, 122, 1], [0.58, 96, 1.2], [0.82, 140, 1]] : [[0.42, 112, 0.9], [0.8, 142, 1.1]]).forEach(([cx, cy, size], i) => {
                    const drift = draw(svg, 'g', { class: 'sky-drift', style: 'animation-delay:' + -i * 9 + 's' });
                    draw(drift, 'path', {
                        d: 'M-52 14h104a21 21 0 0 0 3-41.5A32 32 0 0 0-6-38 25 25 0 0 0-46-23 19 19 0 0 0-52 14Z',
                        transform: `translate(${cx * width} ${cy}) scale(${size * Math.min(1, Math.max(0.55, width / 850))})`,
                        fill: white, opacity: m.phase === 'night' ? 0.3 : 0.72
                    });
                });
            }
            if (wet || snow) {
                for (let i = 0; i < 46; i++) {
                    const s = STARS[i], px = s.x * width, py = 100 + s.y * (horizon - 110);
                    if (snow) draw(svg, 'circle', { cx: px, cy: py, r: 1.8, fill: '#FFFFFF', opacity: 0.8 });
                    else draw(svg, 'line', { x1: px, y1: py, x2: px - 4, y2: py + 13, stroke: '#D6EAF8', 'stroke-width': 1.3, opacity: 0.6 });
                }
            }

            // Land in front, so whatever is below the horizon is hidden.
            draw(svg, 'path', { d: `M0 ${horizon}H${width}V${HEIGHT}H0Z`, fill: paintOf('land') });
            for (let i = 1; i <= 9; i++) { // crop rows running to the horizon
                const far = width / 2 + (i - 5) * width * 0.055, near = width / 2 + (i - 5) * width * 0.2;
                draw(svg, 'line', { x1: far, y1: horizon, x2: near, y2: HEIGHT, stroke: '#FFFFFF', opacity: 0.07, 'stroke-width': 2 });
            }
            const mark = (at, name, anchor) => {
                draw(svg, 'line', { x1: x(at), x2: x(at), y1: horizon - 5, y2: horizon + 5, class: 'sky-tick' });
                const label = draw(svg, 'text', { x: Math.max(14, Math.min(width - 14, x(at) + (anchor === 'end' ? 24 : -24))), y: horizon + 26, class: 'sky-label', 'text-anchor': anchor });
                label.textContent = t(name);
                draw(svg, 'text', { x: label.getAttribute('x'), y: horizon + 44, class: 'sky-label sky-label-time', 'text-anchor': anchor }, clock(at));
            };
            mark(m.from, m.body === 'sun' ? 'Sunrise' : 'Sunset', 'start');
            mark(m.to, m.body === 'sun' ? 'Sunset' : 'Sunrise', 'end');
            const pin = draw(svg, 'g', {});
            draw(pin, 'path', { d: `M0 ${horizon - 1}l-5 8h10Z`, fill: '#FFFFFF' });
            draw(pin, 'text', { x: 0, y: horizon + 22, class: 'sky-label', 'text-anchor': 'middle' }, 'Now');
            canvas.replaceChildren(svg);

            return at => {
                const spot = `translate(${x(at).toFixed(1)} ${y(at).toFixed(1)})`;
                body.setAttribute('transform', spot);
                glow.setAttribute('transform', spot);
                past.setAttribute('points', line(steps.filter(s => s < at).concat(at)));
                pin.setAttribute('transform', `translate(${x(at).toFixed(1)} 0)`);
                // Leave room for the labels at both ends.
                pin.lastChild.setAttribute('visibility', x(at) > 105 && x(at) < width - 105 ? 'visible' : 'hidden');
            };
        }

        function update() {
            const at = root.testTime || Date.now() / 1000;
            const width = Math.floor(root.clientWidth);
            const m = moment(at);
            if (!width || !m.from || !m.to) return;
            const key = [m.phase, m.from, width].join();
            if (key !== drawn) { move = paint(m, width); drawn = key; }
            move(at);
            phaseName.textContent = t(LOOKS[m.phase].name);
            time.textContent = t(clock(at));
            story.textContent = storyFor(at, m);
            showFacts(at);
        }

        canvas.setAttribute('aria-hidden', 'true'); // the sentence below says the same
        if (window.ResizeObserver) new ResizeObserver(update).observe(root);
        else { requestAnimationFrame(update); window.addEventListener('resize', update); }
        const timer = setInterval(() => root.isConnected ? update() : clearInterval(timer), 20000);
        root.update = update;
        return [root, facts];
    };
})();
