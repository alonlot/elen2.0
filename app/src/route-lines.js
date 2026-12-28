// The arrows next to a list of stages: from a stage output to the stage where it goes.
//   amber  back to an earlier stage      blue  skip to a later stage
//   red    a stop for the human (a short line with a dot)
import Gtk from 'gi://Gtk?version=4.0';

import {STATUS_HEX} from './icon-data.js';

const COLOR = {back: STATUS_HEX.waiting, skip: STATUS_HEX.active, human: STATUS_HEX.blocked};
const LANE = 13;    // px between two vertical lines
const FIRST = 20;   // px from the list to the first vertical line

function rgb(hex) {
    return [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
}

// Give each arrow its own vertical line where arrows overlap. Short arrows go near the list.
// spans: [[a, b], ...] row numbers. Returns the lane number of each span.
export function assignLanes(spans) {
    const lanes = [];
    const out = new Array(spans.length).fill(0);
    const order = spans.map(([a, b], i) => ({i, lo: Math.min(a, b), hi: Math.max(a, b)}))
        .sort((x, y) => (x.hi - x.lo) - (y.hi - y.lo) || x.lo - y.lo);
    for (const s of order) {
        let lane = lanes.findIndex(used => used.every(u => s.hi < u.lo || s.lo > u.hi));
        if (lane < 0)
            lane = lanes.push([]) - 1;
        lanes[lane].push(s);
        out[s.i] = lane;
    }
    return out;
}

// edges: [{from, to, a, b, kind, dim, dy}]
//   from, to  the row widgets (to = null for a stop)      a, b  their row numbers
//   dim       draw it faint      dy  move the start down (px), for more outputs on one row
// Returns a widget to put on the right of the list, or null when there is nothing to draw.
export function routeLines(edges) {
    if (!edges.length)
        return null;
    const moves = edges.filter(e => e.to);
    const lanes = assignLanes(moves.map(e => [e.a, e.b]));
    const width = FIRST + 8 + LANE * (moves.length ? Math.max(...lanes) : 0);
    const area = new Gtk.DrawingArea({content_width: width, vexpand: true});
    const middle = w => {
        const [ok, r] = w.compute_bounds(area);
        return ok ? r.get_y() + r.get_height() / 2 : null;
    };
    // The arrows into the same row end a little apart from each other.
    const into = new Map();
    moves.forEach((e, i) => into.set(e.to, [...(into.get(e.to) ?? []), i]));
    area.set_draw_func((_area, cr) => {
        cr.setLineWidth(2);
        const color = e => cr.setSourceRGBA(...rgb(COLOR[e.kind] ?? STATUS_HEX.pending), e.dim ? 0.4 : 1);
        for (const e of edges.filter(x => !x.to)) {
            const y = middle(e.from);
            if (y === null)
                continue;
            color(e);
            cr.moveTo(2, y + (e.dy ?? 0));
            cr.lineTo(8, y + (e.dy ?? 0));
            cr.stroke();
            cr.arc(11, y + (e.dy ?? 0), 4, 0, 2 * Math.PI);
            cr.fill();
        }
        // The faint lines first, so that the used ones are on top.
        const order = moves.map((e, i) => i).sort((i, j) => Number(!!moves[j].dim) - Number(!!moves[i].dim));
        for (const i of order) {
            const e = moves[i];
            const from = middle(e.from), to = middle(e.to);
            if (from === null || to === null)
                continue;
            const group = into.get(e.to);
            const y1 = from + (e.dy ?? 0);
            const y2 = to + (group.indexOf(i) - (group.length - 1) / 2) * 9;
            const x = FIRST + lanes[i] * LANE;
            const dir = y2 < y1 ? -1 : 1;
            const r = Math.min(7, Math.abs(y2 - y1) / 2);
            color(e);
            cr.moveTo(2, y1);
            cr.lineTo(x - r, y1);
            cr.curveTo(x, y1, x, y1, x, y1 + dir * r);
            cr.lineTo(x, y2 - dir * r);
            cr.curveTo(x, y2, x, y2, x - r, y2);
            cr.lineTo(7, y2);
            cr.stroke();
            cr.moveTo(1, y2);
            cr.lineTo(9, y2 - 4.5);
            cr.lineTo(9, y2 + 4.5);
            cr.closePath();
            cr.fill();
        }
        cr.$dispose();
    });
    return area;
}

// The list with its arrows on the right.
export function withRouteLines(list, edges) {
    const lines = routeLines(edges);
    if (!lines)
        return list;
    list.hexpand = true;
    const box = new Gtk.Box({spacing: 4});
    box.append(list);
    box.append(lines);
    return box;
}
