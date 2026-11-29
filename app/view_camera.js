// Streamlit hashes the complete Plotly spec even when a key is supplied. Its
// remounted chart therefore cannot use Plotly's uirevision to recover a camera.
// Store only camera vectors in page memory, scoped to this model/view/object.
export default function ({data, parentElement}) {
    parentElement.style.display = 'none';
    const states = window.__bimViewCameras ||= new Map();
    const root = document.querySelector('.st-key-' + data.container);
    if (!root) return;
    let plot = null, timer = null, frame = null;
    const scene = () => plot?._fullLayout?.scene?._scene;
    const save = () => {
        try {
            if (!scene()?.camera) return;
            const camera = scene().getCamera();
            if (!['eye','center','up'].every(v => ['x','y','z'].every(k => Number.isFinite(camera[v]?.[k])))) return;
            states.set(data.scope, JSON.parse(JSON.stringify(camera)));
            if (states.size > 100) states.delete(states.keys().next().value);
        } catch (_) { /* Old WebGL scene may already be disposed on remount. */ }
    };
    const changed = () => {
        save();
        clearTimeout(timer);
        timer = setTimeout(save, 180); // Include the camera's final interpolated position.
    };
    const detach = () => {
        clearTimeout(timer);
        if (!plot) return;
        plot.removeListener?.('plotly_relayout', changed);
        plot.removeListener?.('plotly_relayouting', changed);
        plot.removeEventListener('wheel', changed);
        plot.removeEventListener('mouseup', changed);
    };
    const attach = () => {
        const next = root.querySelector('.js-plotly-plot');
        if (!next?._fullLayout?.scene?._scene?.camera || next === plot) return;
        detach(); plot = next;
        const camera = states.get(data.scope);
        if (camera) {
            const s = scene();
            // Isolate the pinned Plotly scene API in this adapter. Preserve the
            // new mesh aspect ratio; restore only user-controlled camera vectors.
            s.setViewport({...s.fullSceneLayout, camera});
            s.saveLayout(plot.layout);
            s.glplot.redraw();
        }
        plot.on('plotly_relayout', changed);
        plot.on('plotly_relayouting', changed);
        plot.addEventListener('wheel', changed, {passive:true});
        plot.addEventListener('mouseup', changed);
    };
    const schedule = () => {
        if (frame !== null) return;
        frame = requestAnimationFrame(() => { frame = null; attach(); });
    };
    const observer = new MutationObserver(schedule);
    observer.observe(root, {childList:true,subtree:true});
    schedule();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); detach(); };
}
