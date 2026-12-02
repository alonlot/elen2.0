// Panel button (progress ring + ticket ID) and the popup with the full progress.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

// Colors as [r, g, b]. They agree with stylesheet.css.
const COLORS = {
    done: [0.34, 0.83, 0.47],
    active: [0.29, 0.62, 1.0],
    waiting: [1.0, 0.72, 0.25],
    blocked: [1.0, 0.33, 0.36],
    failed: [1.0, 0.33, 0.36],
    pending: [0.55, 0.58, 0.62],
};

const STEP_GLYPH = {done: '✓', active: '▸', failed: '✕', waiting: '◆', pending: '○'};
const CRITERION_GLYPH = {done: '✓', partial: '◐', missing: '✕', open: '○'};
const STATUS_TEXT = {
    active: 'IN PROGRESS',
    waiting: 'WAITING FOR YOU',
    blocked: 'STOPPED, NEEDS YOU',
    done: 'HANDED OVER',
};
const LOG_ROWS = 6;

function str(value) {
    return value === null || value === undefined ? '' : String(value);
}

function int(value) {
    return Number.isInteger(value) ? value : 0;
}

function ago(seconds) {
    if (!seconds)
        return '';
    const s = Math.max(0, Math.round(Date.now() / 1000 - seconds));
    if (s < 60)
        return 'now';
    if (s < 3600)
        return `${Math.floor(s / 60)} min ago`;
    if (s < 86400)
        return `${Math.floor(s / 3600)} h ago`;
    return `${Math.floor(s / 86400)} d ago`;
}

function statusOf(ticket) {
    return STATUS_TEXT[ticket?.status] ? ticket.status : 'active';
}

function steps(ticket) {
    return Array.isArray(ticket?.steps) ? ticket.steps : [];
}

// The ticket that needs the human first, then the newest one that is not done.
export function pickTicket(tickets, wantedId) {
    if (!tickets.length)
        return null;
    const wanted = tickets.find(t => t.id === wantedId);
    if (wanted)
        return wanted;
    return tickets.find(t => t.status === 'blocked') ??
        tickets.find(t => t.status === 'waiting') ??
        tickets.find(t => t.status !== 'done') ??
        tickets[0];
}

function label(text, styleClass, wrap = false) {
    const l = new St.Label({text: str(text), style_class: styleClass, y_align: Clutter.ActorAlign.CENTER});
    if (wrap) {
        l.clutter_text.line_wrap = true;
        l.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
        l.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    } else {
        l.clutter_text.ellipsize = Pango.EllipsizeMode.END;
    }
    return l;
}

function openUrl(url) {
    // Only web links. The state file is written by an agent: do not open file:// or others.
    if (!/^https?:\/\//.test(url))
        return;
    try {
        Gio.AppInfo.launch_default_for_uri(url, global.create_app_launch_context(0, -1));
    } catch (e) {
        console.error(`Ticket Progress: cannot open ${url}: ${e.message}`);
    }
}

// Small ring in the panel: one segment per step, the center shows the ticket status.
const Ring = GObject.registerClass(
class Ring extends St.DrawingArea {
    _init(size) {
        super._init({width: size, height: size, style_class: 'tp-ring', y_align: Clutter.ActorAlign.CENTER});
        this._steps = [];
        this._status = 'pending';
    }

    update(stepList, status) {
        this._steps = stepList.map(s => str(s.status));
        this._status = status;
        this.queue_repaint();
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const [w, h] = this.get_surface_size();
        const cx = w / 2, cy = h / 2;
        const r = Math.min(w, h) / 2 - 0.5;
        const n = Math.max(1, this._steps.length);
        const gap = n > 1 ? 0.12 : 0;
        cr.setLineWidth(Math.max(2.5, r * 0.36));
        for (let i = 0; i < n; i++) {
            const state = this._steps[i] ?? 'pending';
            const [red, green, blue] = COLORS[state] ?? COLORS.pending;
            cr.setSourceRGBA(red, green, blue, state === 'pending' ? 0.4 : 1);
            const start = -Math.PI / 2 + (i * 2 * Math.PI) / n + gap / 2;
            cr.arc(cx, cy, r * 0.8, start, start + (2 * Math.PI) / n - gap);
            cr.stroke();
        }
        const [red, green, blue] = COLORS[this._status] ?? COLORS.active;
        cr.setSourceRGBA(red, green, blue, 1);
        cr.arc(cx, cy, r * 0.34, 0, 2 * Math.PI);
        cr.fill();
        cr.$dispose();
    }
});

export const TicketIndicator = GObject.registerClass(
class TicketIndicator extends PanelMenu.Button {
    _init(settings, actions) {
        super._init(0.5, 'Ticket Progress', false);
        this._settings = settings;
        this._actions = actions;
        this._tickets = [];
        this._selectedId = null;

        const box = new St.BoxLayout({style_class: 'tp-panel-box'});
        this._ring = new Ring(20);
        box.add_child(this._ring);
        this._panelLabel = new St.Label({text: '', style_class: 'tp-panel-label', y_align: Clutter.ActorAlign.CENTER});
        box.add_child(this._panelLabel);
        this.add_child(box);

        this.menu.actor.add_style_class_name('tp-popup');
        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false, style_class: 'tp-item'});
        this._scroll = new St.ScrollView({
            style_class: 'tp-scroll',
            hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC,
            overlay_scrollbars: true,
            x_expand: true,
        });
        this._content = new St.BoxLayout({vertical: true, style_class: 'tp-content', x_expand: true});
        this._scroll.set_child(this._content);
        item.add_child(this._scroll);
        this.menu.addMenuItem(item);

        this.menu.connect('open-state-changed', (_m, open) => {
            if (open)
                this._rebuild();
        });
        this._settingsId = settings.connect('changed::hide-when-empty', () => this._syncVisible());
        this._update();
    }

    setTickets(tickets) {
        this._tickets = tickets;
        this._update();
    }

    _syncVisible() {
        this.container.visible = this._tickets.length > 0 || !this._settings.get_boolean('hide-when-empty');
    }

    _update() {
        this._syncVisible();
        const ticket = pickTicket(this._tickets, this._selectedId);
        // The panel always shows the ticket that needs attention, not the selected one.
        const shown = pickTicket(this._tickets, null);
        if (!shown) {
            this._ring.update([], 'pending');
            this._panelLabel.text = 'No ticket';
            this._setPanelStatus('none');
        } else {
            const list = steps(shown);
            const done = list.filter(s => s.status === 'done').length;
            const status = statusOf(shown);
            this._ring.update(list, status);
            let text = `${str(shown.id)}  ${done}/${list.length}`;
            if (status === 'waiting')
                text = `${str(shown.id)}  needs approval`;
            else if (status === 'blocked')
                text = `${str(shown.id)}  stopped`;
            const others = this._tickets.length - 1;
            if (others > 0)
                text += `  +${others}`;
            this._panelLabel.text = text;
            this._setPanelStatus(status);
        }
        if (this.menu.isOpen)
            this._rebuild(ticket);
    }

    _setPanelStatus(status) {
        for (const s of ['none', 'active', 'waiting', 'blocked', 'done'])
            this._panelLabel.remove_style_class_name(s);
        this._panelLabel.add_style_class_name(status);
    }

    _rebuild(ticket = pickTicket(this._tickets, this._selectedId)) {
        this._content.destroy_all_children();
        if (!ticket) {
            this._content.add_child(label('No ticket yet.', 'tp-empty-title'));
            this._content.add_child(label(
                'Claude shows a ticket here when it calls the ticket_start tool of the ' +
                'ticket-progress MCP server.', 'tp-dim', true));
            return;
        }
        if (this._tickets.length > 1)
            this._content.add_child(this._buildTabs(ticket));
        this._content.add_child(this._buildHeader(ticket));
        if (ticket.attention?.message)
            this._content.add_child(this._buildAttention(ticket.attention));
        if (ticket.status === 'done' && ticket.summary)
            this._content.add_child(this._buildBanner('done', 'HANDED OVER', ticket.summary));
        this._content.add_child(this._buildSteps(ticket));
        this._content.add_child(this._buildLoops(ticket));
        if (Array.isArray(ticket.criteria) && ticket.criteria.length)
            this._content.add_child(this._buildCriteria(ticket.criteria));
        if (Array.isArray(ticket.log) && ticket.log.length)
            this._content.add_child(this._buildLog(ticket.log));
        this._content.add_child(this._buildFooter(ticket));
    }

    _buildTabs(selected) {
        const bar = new St.BoxLayout({style_class: 'tp-tabs', x_expand: true});
        for (const t of this._tickets) {
            const button = new St.Button({
                style_class: `tp-tab ${statusOf(t)}${t.id === selected.id ? ' selected' : ''}`,
                label: str(t.id),
                can_focus: true,
            });
            button.connect('clicked', () => {
                this._selectedId = t.id;
                this._rebuild();
            });
            bar.add_child(button);
        }
        return bar;
    }

    _buildHeader(ticket) {
        const box = new St.BoxLayout({vertical: true, style_class: 'tp-header'});
        const top = new St.BoxLayout({x_expand: true});
        top.add_child(label(ticket.id, 'tp-ticket-id'));
        top.add_child(new St.Widget({x_expand: true}));
        const status = statusOf(ticket);
        top.add_child(label(STATUS_TEXT[status], `tp-chip ${status}`));
        box.add_child(top);
        if (ticket.title)
            box.add_child(label(ticket.title, 'tp-title', true));
        if (ticket.branch)
            box.add_child(label(`branch  ${ticket.branch}`, 'tp-branch'));

        const links = [['Jira', ticket.jira_url], ['Merge request', ticket.mr_url], ['Pipeline', ticket.pipeline_url]]
            .filter(([, url]) => /^https?:\/\//.test(str(url)));
        if (links.length) {
            const row = new St.BoxLayout({style_class: 'tp-links'});
            for (const [name, url] of links) {
                const button = new St.Button({style_class: 'tp-link', label: `${name} ↗`, can_focus: true});
                button.connect('clicked', () => {
                    this.menu.close();
                    openUrl(url);
                });
                row.add_child(button);
            }
            box.add_child(row);
        }
        return box;
    }

    _buildAttention(attention) {
        const blocked = attention.kind === 'blocked';
        return this._buildBanner(blocked ? 'blocked' : 'waiting',
            blocked ? 'CLAUDE STOPPED AND NEEDS YOU' : 'WAITING FOR YOUR APPROVAL',
            `${str(attention.message)}${attention.since ? `\n${ago(attention.since)}` : ''}`);
    }

    _buildBanner(kind, title, text) {
        const box = new St.BoxLayout({vertical: true, style_class: `tp-banner ${kind}`});
        box.add_child(label(title, 'tp-banner-title'));
        box.add_child(label(text, 'tp-banner-text', true));
        return box;
    }

    _section(title) {
        const box = new St.BoxLayout({vertical: true, style_class: 'tp-section'});
        box.add_child(label(title, 'tp-section-title'));
        return box;
    }

    _buildSteps(ticket) {
        const box = this._section('STEPS');
        for (const step of steps(ticket)) {
            const status = STEP_GLYPH[step.status] ? step.status : 'pending';
            const row = new St.BoxLayout({style_class: `tp-step ${status}`, x_expand: true});
            row.add_child(label(STEP_GLYPH[status], `tp-glyph ${status}`));
            row.add_child(label(`${int(step.n)}. ${str(step.name)}`, 'tp-step-name'));
            if (step.gate)
                row.add_child(label('HUMAN', 'tp-tag'));
            if (int(step.runs) > 1)
                row.add_child(label(`×${int(step.runs)}`, 'tp-tag runs'));
            const note = label(step.note, 'tp-step-note');
            note.x_expand = true;
            note.x_align = Clutter.ActorAlign.END;
            row.add_child(note);
            box.add_child(row);
        }
        return box;
    }

    _dots(count, limit, colorOf) {
        const box = new St.BoxLayout({style_class: 'tp-dots', y_align: Clutter.ActorAlign.CENTER});
        for (let i = 0; i < limit; i++)
            box.add_child(new St.Widget({style_class: `tp-dot ${i < count ? colorOf(i) : 'pending'}`}));
        return box;
    }

    _buildLoops(ticket) {
        const box = this._section('LOOPS');
        const review = ticket.review ?? {};
        const maxRounds = int(review.max_rounds) || 3;
        const rounds = (Array.isArray(review.rounds) ? review.rounds : [])
            .filter(r => r.pass === review.pass);
        const last = rounds[rounds.length - 1];

        const reviewRow = new St.BoxLayout({style_class: 'tp-loop', x_expand: true});
        reviewRow.add_child(label('Review', 'tp-loop-name'));
        reviewRow.add_child(this._dots(rounds.length, maxRounds, i => {
            const blocking = int(rounds[i].blocking_open);
            if (!blocking)
                return 'done';
            return i + 1 >= maxRounds ? 'blocked' : 'waiting';
        }));
        let reviewText = 'not started';
        if (last) {
            reviewText = `${int(review.pass) > 1 ? `pass ${int(review.pass)} · ` : ''}` +
                `round ${rounds.length}/${maxRounds} · ${int(last.blocking_open)} blocking open`;
        }
        reviewRow.add_child(label(reviewText, 'tp-loop-text'));
        box.add_child(reviewRow);

        if (last) {
            const sum = key => rounds.reduce((n, r) => n + int(r[key]), 0);
            box.add_child(label(
                `verifier: ${sum('confirmed')} confirmed · ${sum('rejected')} rejected · ` +
                `${sum('unsure')} unsure · ${sum('fixed')} fixed`, 'tp-loop-detail'));
        }

        const ci = ticket.ci ?? {};
        const maxPushes = int(ci.max_fix_pushes) || 3;
        const pushes = int(ci.fix_pushes);
        const ciRow = new St.BoxLayout({style_class: 'tp-loop', x_expand: true});
        ciRow.add_child(label('CI fixes', 'tp-loop-name'));
        ciRow.add_child(this._dots(pushes, maxPushes, i => (i + 1 >= maxPushes ? 'blocked' : 'waiting')));
        const ciStatus = str(ci.status);
        ciRow.add_child(label(`${pushes}/${maxPushes}${ciStatus ? ` · pipeline ${ciStatus}` : ' · no pipeline yet'}`,
            `tp-loop-text ${ciStatus}`));
        box.add_child(ciRow);

        if (Array.isArray(ci.flaky) && ci.flaky.length)
            box.add_child(label(`⚠ flaky: ${ci.flaky.map(str).join(', ')}`, 'tp-loop-detail warn', true));
        return box;
    }

    _buildCriteria(criteria) {
        const done = criteria.filter(c => c.status === 'done').length;
        const box = this._section(`ACCEPTANCE CRITERIA  ${done}/${criteria.length}`);
        for (const c of criteria) {
            const status = CRITERION_GLYPH[c.status] ? c.status : 'open';
            const row = new St.BoxLayout({style_class: 'tp-criterion', x_expand: true});
            row.add_child(label(CRITERION_GLYPH[status], `tp-glyph ${status}`));
            const text = new St.BoxLayout({vertical: true, x_expand: true});
            text.add_child(label(`${int(c.n)}. ${str(c.text)}`, 'tp-criterion-text', true));
            if (c.where)
                text.add_child(label(c.where, 'tp-where'));
            row.add_child(text);
            box.add_child(row);
        }
        return box;
    }

    _buildLog(log) {
        const box = this._section('ACTIVITY');
        for (const entry of log.slice(-LOG_ROWS).reverse()) {
            const row = new St.BoxLayout({style_class: 'tp-log-row', x_expand: true});
            row.add_child(label(ago(entry.at), 'tp-log-time'));
            const text = label(entry.text, `tp-log-text ${str(entry.level)}`, true);
            text.x_expand = true;
            row.add_child(text);
            box.add_child(row);
        }
        return box;
    }

    _buildFooter(ticket) {
        const row = new St.BoxLayout({style_class: 'tp-footer', x_expand: true});
        const started = ticket.created ? GLib.DateTime.new_from_unix_local(Math.floor(ticket.created)) : null;
        row.add_child(label(
            `${started ? `started ${started.format('%b %d %H:%M')} · ` : ''}updated ${ago(ticket.updated)}`,
            'tp-dim'));
        row.add_child(new St.Widget({x_expand: true}));
        const remove = new St.Button({style_class: 'tp-remove', label: 'Remove from panel', can_focus: true});
        remove.connect('clicked', () => {
            if (this._selectedId === ticket.id)
                this._selectedId = null;
            this._actions.remove(ticket.id);
        });
        row.add_child(remove);
        return row;
    }

    destroy() {
        if (this._settingsId) {
            this._settings.disconnect(this._settingsId);
            this._settingsId = 0;
        }
        super.destroy();
    }
});
