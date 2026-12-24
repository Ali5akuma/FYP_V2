/* Drawing a field: one bar under the map holds every action, so nothing covers the picture.
   Leaflet.draw does the drawing itself; its own floating toolbar is not used. */

function makeFieldDrawer({ map, layers, style, areaOf, onChange, onBusy }) {
    const status = document.getElementById('draw-status');
    const actions = document.getElementById('draw-actions');
    const bar = document.getElementById('draw-bar');
    let pen = null, editor = null, warning = '';

    const corners = () => pen && pen._markers ? pen._markers.map(m => m.getLatLng()) : [];
    const shape = () => layers.getLayers()[0];
    const ringArea = points => points.length < 3 ? 0
        : areaOf([...points, points[0]].map(p => [p.lng, p.lat]));

    // The library checks each side as it is drawn, but not the one that closes the field.
    function closingSideCrosses() {
        const p = corners().map(c => map.latLngToLayerPoint(c)), last = p.length - 1;
        for (let i = 1; i < last - 1; i++) {
            if (L.LineUtil.segmentsIntersect(p[last], p[0], p[i], p[i + 1])) return true;
        }
        return false;
    }

    function button(text, kind, onClick, disabled) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn btn-sm btn-' + kind;
        b.textContent = t(text);
        b.disabled = !!disabled;
        b.addEventListener('click', onClick);
        return b;
    }

    function refresh() {
        const points = corners();
        const size = points.length > 2 ? ' · ' + t('about {area}', { area: Units.area(ringArea(points), 2) }) : '';
        let text, buttons;
        if (pen) {
            text = !points.length ? 'Tap the first corner of your field.'
                : points.length < 3 ? points.length + (points.length === 1 ? ' corner. Tap the next corner.' : ' corners. Tap the next corner.')
                : t(points.length + ' corners') + size;
            buttons = [button('Finish', 'primary', finish, points.length < 3),
                       button('Delete last point', 'secondary', undo, !points.length),
                       button('Cancel', 'ghost', cancel)];
        } else if (editor) {
            text = t('Drag the corners into place') + ' · ' + t('about {area}', { area: Units.area(ringArea(shape().getLatLngs()[0]), 2) });
            buttons = [button('Save changes', 'primary', saveEdit), button('Cancel', 'ghost', cancel)];
        } else if (shape()) {
            text = 'Your field is marked.';
            buttons = [button('Edit corners', 'secondary', edit), button('Draw again', 'secondary', start),
                       button('Delete', 'ghost', () => onChange(null))];
        } else {
            text = 'Find your field, then mark its corners.';
            buttons = [button('Draw field', 'primary', start)];
        }
        status.textContent = t(warning || text);
        status.classList.toggle('draw-warning', !!warning);
        actions.replaceChildren(...buttons);
        onBusy(!!(pen || editor));
    }

    function step(fn) {
        warning = '';
        fn();
        refresh();
    }

    function start() {
        step(() => {
            stop();
            pen = new L.Draw.Polygon(map, { allowIntersection: false, showArea: false, shapeOptions: style });
            pen.enable();
            // Escape also leaves full screen, and must not throw the drawing away.
            L.DomEvent.off(map.getContainer(), 'keyup', pen._cancelDrawing, pen);
        });
    }

    function undo() {
        if (corners().length === 1) start(); // the library keeps the first corner
        else step(() => pen.deleteLastVertex());
    }

    function finish() {
        step(() => {
            if (corners().length < 3) return;
            if (!closingSideCrosses()) pen._finishShape(); // fires CREATED
            if (pen) warning = 'The sides cross each other. Delete the last point and try again.';
        });
    }

    function edit() {
        step(() => {
            editor = new L.EditToolbar.Edit(map, {
                featureGroup: layers, poly: { allowIntersection: false },
                selectedPathOptions: Object.assign({}, style, { dashArray: '8 6', maintainColor: true })
            });
            editor.enable();
        });
    }

    function saveEdit() {
        step(() => {
            editor.save();
            stop();
            onChange(shape().toGeoJSON().geometry);
        });
    }

    function stop() {
        const oldPen = pen, oldEditor = editor;
        pen = editor = null;
        if (oldPen) oldPen.disable();
        if (oldEditor) oldEditor.disable();
    }

    function cancel() {
        step(() => {
            if (editor) editor.revertLayers();
            stop();
        });
    }

    map.on(L.Draw.Event.CREATED, e => {
        pen = null; // it switches itself off
        layers.clearLayers();
        layers.addLayer(e.layer);
        onChange(e.layer.toGeoJSON().geometry);
        refresh();
    });
    map.on(L.Draw.Event.DRAWVERTEX, () => { warning = ''; setTimeout(refresh); });
    map.on(L.Draw.Event.EDITVERTEX, refresh);

    refresh();
    return {
        refresh, cancel,
        warn(text) { warning = text; refresh(); },
        setVisible(on) { bar.hidden = !on; },
        // Called when the form is sent. Returns a message if the drawing is not usable yet.
        finishPending() {
            if (editor) saveEdit();
            return pen ? 'Finish or cancel your drawing first.' : '';
        }
    };
}

/* Real full screen where the browser allows it (iPhones do not), otherwise the whole window. */
function makeFullScreen(stage, button, onResize) {
    const label = button.querySelector('span');

    function show(on) {
        stage.classList.toggle('stage-full', on);
        document.body.classList.toggle('no-scroll', on);
        button.setAttribute('aria-pressed', on);
        label.textContent = t(on ? 'Exit full screen' : 'Full screen');
        setTimeout(onResize, 80);
    }

    button.addEventListener('click', async () => {
        if (stage.classList.contains('stage-full')) {
            if (document.fullscreenElement) await document.exitFullscreen();
            show(false);
            return;
        }
        show(true);
        try {
            if (stage.requestFullscreen) await stage.requestFullscreen();
        } catch (err) { /* refused: the stage still fills the window */ }
    });
    document.addEventListener('fullscreenchange', () => show(document.fullscreenElement === stage));
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && !document.fullscreenElement && stage.classList.contains('stage-full')) show(false);
    });
}
