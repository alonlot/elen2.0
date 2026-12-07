// Small GTK helpers that the app windows share.
import Adw from 'gi://Adw?version=1';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk?version=4.0';
import Pango from 'gi://Pango';

import {STATUS_HEX, svg} from './icon-data.js';
import {str} from './model.js';

const encoder = new TextEncoder();
const iconCache = new Map();

// Light grey is too faint on a light background: use a darker grey there.
function hexOf(color) {
    if (color === 'muted' && !Adw.StyleManager.get_default().dark)
        return '#6b7380';
    if (color === 'white' && !Adw.StyleManager.get_default().dark)
        return '#ffffff';
    return STATUS_HEX[color] ?? color;
}

export function gicon(name, color) {
    const hex = hexOf(color);
    const key = `${name}:${hex}`;
    let icon = iconCache.get(key);
    if (!icon) {
        icon = Gio.BytesIcon.new(new GLib.Bytes(encoder.encode(svg(name, hex))));
        iconCache.set(key, icon);
    }
    return icon;
}

export function img(name, color, size = 16) {
    return new Gtk.Image({gicon: gicon(name, color), pixel_size: size, valign: Gtk.Align.CENTER});
}

export function lbl(text, classes = [], opts = {}) {
    const l = new Gtk.Label({
        label: str(text), xalign: 0, css_classes: classes,
        wrap: !!opts.wrap, wrap_mode: Pango.WrapMode.WORD_CHAR,
        ellipsize: opts.wrap ? Pango.EllipsizeMode.NONE : Pango.EllipsizeMode.END,
        selectable: !!opts.selectable, hexpand: !!opts.hexpand,
    });
    return l;
}

export function hbox(spacing, ...children) {
    const box = new Gtk.Box({spacing, valign: Gtk.Align.CENTER});
    for (const c of children)
        box.append(c);
    return box;
}
