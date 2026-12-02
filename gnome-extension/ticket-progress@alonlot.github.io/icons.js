// Makes St.Icon actors from the SVG icon set in icon-data.js, in any status color.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import {STATUS_HEX, STEP_ICONS, svg} from './icon-data.js';

const encoder = new TextEncoder();
const cache = new Map();

// color: a status name (done, active, waiting, blocked, failed, pending, muted, white) or a #hex.
export function gicon(name, color) {
    const hex = STATUS_HEX[color] ?? color;
    const key = `${name}:${hex}`;
    let icon = cache.get(key);
    if (!icon) {
        icon = Gio.BytesIcon.new(new GLib.Bytes(encoder.encode(svg(name, hex))));
        cache.set(key, icon);
    }
    return icon;
}

export function icon(name, color, size = 16, styleClass = 'tp-icon') {
    return new St.Icon({
        gicon: gicon(name, color),
        icon_size: size,
        style_class: styleClass,
        y_align: Clutter.ActorAlign.CENTER,
    });
}

export function stepIconName(n) {
    return STEP_ICONS[n - 1] ?? 'info';
}

export function statusIconName(status) {
    return {
        done: 'status-done', active: 'status-active', waiting: 'status-waiting',
        blocked: 'status-blocked', failed: 'status-failed',
    }[status] ?? 'status-pending';
}

// Turns forever (spinner). Use for the step that runs now.
export function spin(actor) {
    actor.set_pivot_point(0.5, 0.5);
    actor.ease({
        rotation_angle_z: 360,
        duration: 1100,
        mode: Clutter.AnimationMode.LINEAR,
        repeatCount: -1,
    });
}

// Fades out and in forever. Use when Claude needs the human.
export function pulse(actor) {
    actor.ease({
        opacity: 70,
        duration: 850,
        mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
        repeatCount: -1,
        autoReverse: true,
    });
}

export function stopAnimation(actor) {
    actor.remove_all_transitions();
    actor.opacity = 255;
    actor.rotation_angle_z = 0;
}

export function clearIconCache() {
    cache.clear();
}
