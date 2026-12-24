/* Shows areas, temperatures and times the way they were chosen under Settings. Same rules as app/units.py. */
const PREFS = Object.assign({ area: 'ha', temp: 'C', clock: '24', base: 'sat', province: '' }, window.USER_PREFS);

const Units = {
    area(ha, digits = 1) {
        if (typeof ha !== 'number' || !isFinite(ha)) return '—';
        const marla = ha * 10000 / (272.25 * 0.3048 ** 2);
        const number = v => v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
        if (PREFS.area === 'acre') return t(number(marla / 160) + ' acres');
        if (PREFS.area === 'kanal') {
            const total = Math.round(marla), kanal = Math.floor(total / 20), rest = total % 20;
            return t([kanal && kanal.toLocaleString('en-US') + ' kanal', (rest || !kanal) && rest + ' marla'].filter(Boolean).join(' '));
        }
        return t(number(ha) + ' ha');
    },
    // Takes 17:05. With `short`, whole hours lose their minutes: 5 PM.
    clock(at, short) {
        if (PREFS.clock !== '12') return at;
        const [h, m] = at.split(':');
        return (h % 12 || 12) + (short && m === '00' ? '' : ':' + m) + (h < 12 ? ' AM' : ' PM');
    },
    clockText: text => text.replace(/\b\d\d:\d\d\b/g, at => Units.clock(at)),
    tempUnit: '°' + PREFS.temp,
    temp: c => PREFS.temp === 'F' ? c * 9 / 5 + 32 : c,
    // For sentences written by the server, which are always in °C.
    tempText: text => PREFS.temp === 'F' ? text.replace(/(-?\d+)°C/g, (_, c) => Math.round(Units.temp(Number(c))) + '°F') : text
};
