/* Shows areas and temperatures in the units chosen under Settings. Same rules as app/units.py. */
const PREFS = Object.assign({ area: 'ha', temp: 'C', base: 'sat', province: '' }, window.USER_PREFS);

const Units = {
    area(ha, digits = 1) {
        if (typeof ha !== 'number' || !isFinite(ha)) return '—';
        const marla = ha * 10000 / (272.25 * 0.3048 ** 2);
        const number = v => v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
        if (PREFS.area === 'acre') return number(marla / 160) + ' acres';
        if (PREFS.area === 'kanal') {
            const total = Math.round(marla), kanal = Math.floor(total / 20), rest = total % 20;
            return [kanal && kanal.toLocaleString('en-US') + ' kanal', (rest || !kanal) && rest + ' marla'].filter(Boolean).join(' ');
        }
        return number(ha) + ' ha';
    },
    tempUnit: '°' + PREFS.temp,
    temp: c => PREFS.temp === 'F' ? c * 9 / 5 + 32 : c,
    // For sentences written by the server, which are always in °C.
    tempText: text => PREFS.temp === 'F' ? text.replace(/(-?\d+)°C/g, (_, c) => Math.round(Units.temp(Number(c))) + '°F') : text
};
