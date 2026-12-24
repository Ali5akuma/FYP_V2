/* t('English text') gives the text in the chosen language. Same rules as app/i18n.py; the words are in lang-ur.js. */
const t = (function () {
    'use strict';
    const texts = window.TEXTS;
    const PLACE = /\{(\w+)\}/g;
    const fill = (text, values) => text.replace(PLACE, (all, name) => name in values ? values[name] : all);
    if (!texts) return (text, values) => values ? fill(text, values) : text;

    const DATE = /^(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun) )?(?:(\d{1,2}) )?(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)(?: (\d{4}))?$/;
    const escape = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const patterns = Object.keys(texts).filter(key => /\{\w+\}/.test(key))
        .sort((a, b) => b.replace(PLACE, '').length - a.replace(PLACE, '').length)
        .map(key => {
            const names = [];
            const source = key.split(/\{(\w+)\}/).map((part, i) => {
                if (i % 2 === 0) return escape(part);
                names.push(part);
                return /^n\d*$/.test(part) ? '(-?[0-9][0-9.,:]*)' : '([^]+?)';
            }).join('');
            return { key, names, find: new RegExp('^' + source + '$') };
        });

    // Keeps "9°C", "5:17 PM" and "-0.12" in one piece, because right-to-left text would turn them around.
    const NUMBER = /(?<![\w.\u2066-])(?:[-−+]?[0-9][0-9.,:]*(?:°[CF]?| [AP]M)|[-−+][0-9][0-9.]*|°[CF])(?!\w)/g;

    // Leaflet has English names for its buttons.
    window.addEventListener('load', () => document.querySelectorAll('.leaflet-control-zoom a').forEach(a => {
        a.title = translate(a.title);
        a.setAttribute('aria-label', a.title);
    }));

    return (text, values) => {
        const result = translate(text, values);
        return typeof result === 'string' ? result.replace(NUMBER, '\u2066$&\u2069') : result;
    };

    function translate(text, values) {
        if (typeof text !== 'string') return text;
        const own = Object.prototype.hasOwnProperty.call(texts, text);
        if (values) return fill(own ? texts[text] : text, values);
        if (own) return texts[text];
        const date = DATE.exec(text);
        if (date) return [date[1] && texts[date[1]] + '،', date[2], texts[date[3].slice(0, 3)], date[4]].filter(Boolean).join(' ');
        for (const p of patterns) {
            const found = p.find.exec(text);
            if (found) return fill(texts[p.key], Object.fromEntries(p.names.map((name, i) => [name, translate(found[i + 1])])));
        }
        return text;
    }
})();
/* Charts run from left to right, so Urdu words in them need their own direction. */
const chartText = text => { const s = t(text); return /[\u0600-\u06FF]/.test(s) ? '\u2067' + s + '\u2069' : s; };
