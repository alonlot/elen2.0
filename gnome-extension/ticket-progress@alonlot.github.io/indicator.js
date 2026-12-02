// Panel button (progress ring, live icon, ticket ID) and the popup with the full progress.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {STATUS_HEX} from './icon-data.js';
import {gicon, icon, pulse, spin, statusIconName, stepIconName, stopAnimation} from './icons.js';

const STATUS_TEXT = {
    active: 'IN PROGRESS',
    waiting: 'WAITING FOR YOU',
    blocked: 'STOPPED, NEEDS YOU',
    done: 'HANDED OVER',
};
const CRITERION_ICON = {
    done: ['status-done', 'done'],
    partial: ['status-partial', 'waiting'],
    missing: ['status-failed', 'failed'],
    open: ['status-pending', 'pending'],
};
const LOG_ICON = {info: ['info', 'active'], warn: ['warn', 'waiting'], error: ['status-failed', 'failed']};
const CHIP_TEXT_HEX = '#10131a';
const LOG_ROWS = 6;

function str(value) {
    return value === null || value === undefined ? '' : String(value);
}

function int(value) {
    return Number.isInteger(value) ? value : 0;
}

function rgb(hex) {
    return [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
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

function stepStatus(step) {
    return ['done', 'active', 'failed', 'waiting'].includes(step?.status) ? step.status : 'pending';
}

function attentionKey(ticket) {
    return ticket?.attention?.since ? `${ticket.id}:${ticket.attention.since}` : '';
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

// The icon that tells what the ticket does now.
function liveIcon(ticket) {
    if (!ticket)
        return ['ticket', 'muted'];
    const status = statusOf(ticket);
    if (status === 'blocked')
        return ['status-blocked', 'blocked'];
    if (status === 'waiting')
        return ['status-waiting', 'waiting'];
    if (status === 'done')
        return ['flag', 'done'];
    const current = steps(ticket).find(s => s.n === ticket.current_step);
    return current ? [stepIconName(current.n), stepStatus(current) === 'failed' ? 'failed' : 'active'] : ['ticket', 'active'];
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

function row(styleClass, ...children) {
    const box = new St.BoxLayout({style_class: styleClass, x_expand: true});
    for (const child of children)
        box.add_child(child);
    return box;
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

// Small ring in the panel: one segment per step.
const Ring = GObject.registerClass(
class Ring extends St.DrawingArea {
    _init(size) {
        super._init({width: size, height: size, style_class: 'tp-ring', y_align: Clutter.ActorAlign.CENTER});
        this._steps = [];
    }

    update(stepList) {
        this._steps = stepList.map(stepStatus);
        this.queue_repaint();
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const [w, h] = this.get_surface_size();
        const cx = w / 2, cy = h / 2;
        const r = Math.min(w, h) / 2 - 0.5;
        const n = Math.max(1, this._steps.length);
        const gap = n > 1 ? 0.14 : 0;
        cr.setLineWidth(Math.max(2.5, r * 0.3));
        for (let i = 0; i < n; i++) {
            const state = this._steps[i] ?? 'pending';
            const [red, green, blue] = rgb(STATUS_HEX[state]);
            cr.setSourceRGBA(red, green, blue, state === 'pending' ? 0.35 : 1);
            const start = -Math.PI / 2 + (i * 2 * Math.PI) / n + gap / 2;
            cr.arc(cx, cy, r * 0.84, start, start + (2 * Math.PI) / n - gap);
            cr.stroke();
        }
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
        this._ackKey = '';
        this._pulsing = false;
        this._animated = [];

        // The live icon sits in the middle of the ring.
        const ringBox = this._ringBox = new St.Widget({layout_manager: new Clutter.BinLayout(), y_align: Clutter.ActorAlign.CENTER});
        this._ring = new Ring(24);
        ringBox.add_child(this._ring);
        this._liveIcon = icon('ticket', 'muted', 12, 'tp-live-icon');
        this._liveIcon.x_align = Clutter.ActorAlign.CENTER;
        this._liveIcon.y_align = Clutter.ActorAlign.CENTER;
        ringBox.add_child(this._liveIcon);

        const box = new St.BoxLayout({style_class: 'tp-panel-box'});
        box.add_child(ringBox);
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
            if (open) {
                // Opening the popup is the "I saw it": stop the pulse.
                this._ackKey = attentionKey(pickTicket(this._tickets, null));
                this._syncPanel();
                this._rebuild();
            } else {
                this._stopAnimations();
            }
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
        this._syncPanel();
        if (this.menu.isOpen)
            this._rebuild();
    }

    _syncPanel() {
        // The panel always shows the ticket that needs attention, not the selected one.
        const shown = pickTicket(this._tickets, null);
        const [name, color] = liveIcon(shown);
        this._liveIcon.gicon = gicon(name, color);

        let status = 'none';
        if (!shown) {
            this._ring.update([]);
            this._panelLabel.text = 'No ticket';
        } else {
            const list = steps(shown);
            const done = list.filter(s => s.status === 'done').length;
            status = statusOf(shown);
            this._ring.update(list);
            let text = `${str(shown.id)}  ${done}/${list.length}`;
            if (status === 'waiting')
                text = `${str(shown.id)}  needs approval`;
            else if (status === 'blocked')
                text = `${str(shown.id)}  stopped`;
            const others = this._tickets.length - 1;
            if (others > 0)
                text += `  +${others}`;
            this._panelLabel.text = text;
        }
        for (const s of ['none', 'active', 'waiting', 'blocked', 'done'])
            this._panelLabel.remove_style_class_name(s);
        this._panelLabel.add_style_class_name(status);

        const key = attentionKey(shown);
        const wantPulse = !!key && key !== this._ackKey;
        if (wantPulse && !this._pulsing)
            pulse(this._ringBox);
        else if (!wantPulse && this._pulsing)
            stopAnimation(this._ringBox);
        this._pulsing = wantPulse;
    }

    _animate(actor, how) {
        how(actor);
        this._animated.push(actor);
        return actor;
    }

    _stopAnimations() {
        for (const actor of this._animated)
            stopAnimation(actor);
        this._animated = [];
    }

    _rebuild() {
        const ticket = pickTicket(this._tickets, this._selectedId);
        this._stopAnimations();
        this._content.destroy_all_children();
        if (!ticket) {
            const empty = new St.BoxLayout({vertical: true, style_class: 'tp-empty', x_expand: true});
            const big = icon('ticket', 'muted', 48, 'tp-empty-icon');
            big.x_align = Clutter.ActorAlign.CENTER;
            empty.add_child(big);
            const title = label('No ticket yet', 'tp-empty-title');
            title.x_align = Clutter.ActorAlign.CENTER;
            empty.add_child(title);
            const hint = label('Claude shows a ticket here when it calls ticket_start ' +
                'of the ticket-progress MCP server.', 'tp-dim tp-center', true);
            empty.add_child(hint);
            this._content.add_child(empty);
            return;
        }
        if (this._tickets.length > 1)
            this._content.add_child(this._buildTabs(ticket));
        this._content.add_child(this._buildHeader(ticket));
        if (ticket.attention?.message)
            this._content.add_child(this._buildAttention(ticket.attention));
        if (ticket.status === 'done' && ticket.summary)
            this._content.add_child(this._buildBanner('done', 'flag', 'HANDED OVER', ticket.summary));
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
            const status = statusOf(t);
            const [name, color] = liveIcon(t);
            const button = new St.Button({
                style_class: `tp-tab ${status}${t.id === selected.id ? ' selected' : ''}`,
                can_focus: true,
                child: row('tp-tab-box', icon(name, color, 14), label(t.id, 'tp-tab-label')),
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
        const status = statusOf(ticket);
        const chip = row(`tp-chip ${status}`, icon(statusIconName(status), CHIP_TEXT_HEX, 12),
            label(STATUS_TEXT[status], 'tp-chip-label'));
        chip.x_expand = false;
        chip.y_align = Clutter.ActorAlign.CENTER;
        const top = row('tp-header-top', label(ticket.id, 'tp-ticket-id'), new St.Widget({x_expand: true}), chip);
        box.add_child(top);
        if (ticket.title)
            box.add_child(label(ticket.title, 'tp-title', true));
        if (ticket.branch)
            box.add_child(row('tp-branch-row', icon('branch', 'muted', 14), label(ticket.branch, 'tp-branch')));

        const links = [
            ['Jira', 'ticket', ticket.jira_url],
            ['Merge request', 'merge', ticket.mr_url],
            ['Pipeline', 'pipeline', ticket.pipeline_url],
        ].filter(([, , url]) => /^https?:\/\//.test(str(url)));
        if (links.length) {
            const bar = new St.BoxLayout({style_class: 'tp-links'});
            for (const [name, iconName, url] of links) {
                const button = new St.Button({
                    style_class: 'tp-link',
                    can_focus: true,
                    child: row('tp-link-box', icon(iconName, 'white', 14), label(name, 'tp-link-label'),
                        icon('external', 'muted', 10)),
                });
                button.connect('clicked', () => {
                    this.menu.close();
                    openUrl(url);
                });
                bar.add_child(button);
            }
            box.add_child(bar);
        }
        return box;
    }

    _buildAttention(attention) {
        const blocked = attention.kind === 'blocked';
        return this._buildBanner(blocked ? 'blocked' : 'waiting',
            blocked ? 'status-blocked' : 'status-waiting',
            blocked ? 'CLAUDE STOPPED AND NEEDS YOU' : 'WAITING FOR YOUR APPROVAL',
            `${str(attention.message)}${attention.since ? `\n${ago(attention.since)}` : ''}`);
    }

    _buildBanner(kind, iconName, title, text) {
        const texts = new St.BoxLayout({vertical: true, x_expand: true, style_class: 'tp-banner-texts'});
        texts.add_child(label(title, 'tp-banner-title'));
        texts.add_child(label(text, 'tp-banner-text', true));
        const big = icon(iconName, kind, 30, 'tp-banner-icon');
        big.y_align = Clutter.ActorAlign.START;
        if (kind !== 'done')
            this._animate(big, pulse);
        return row(`tp-banner ${kind}`, big, texts);
    }

    _section(title, iconName) {
        const box = new St.BoxLayout({vertical: true, style_class: 'tp-section'});
        box.add_child(row('tp-section-head', icon(iconName, 'muted', 14), label(title, 'tp-section-title')));
        return box;
    }

    _buildSteps(ticket) {
        const box = this._section('STEPS', 'steps');
        for (const step of steps(ticket)) {
            const status = stepStatus(step);
            const line = row(`tp-step ${status}`,
                icon(stepIconName(int(step.n)), status, 18, 'tp-step-icon'),
                label(`${int(step.n)}. ${str(step.name)}`, 'tp-step-name'));
            if (step.gate)
                line.add_child(label('HUMAN', 'tp-tag'));
            if (int(step.runs) > 1)
                line.add_child(label(`×${int(step.runs)}`, 'tp-tag runs'));
            const note = label(step.note, 'tp-step-note');
            note.x_expand = true;
            note.x_align = Clutter.ActorAlign.END;
            line.add_child(note);
            const badge = icon(statusIconName(status), status, 14, 'tp-badge');
            if (status === 'active')
                this._animate(badge, spin);
            line.add_child(badge);
            box.add_child(line);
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
        const box = this._section('LOOPS', 'loops');
        const review = ticket.review ?? {};
        const maxRounds = int(review.max_rounds) || 3;
        const rounds = (Array.isArray(review.rounds) ? review.rounds : [])
            .filter(r => r.pass === review.pass);
        const last = rounds[rounds.length - 1];
        const roundColor = i => {
            if (!int(rounds[i].blocking_open))
                return 'done';
            return i + 1 >= maxRounds ? 'blocked' : 'waiting';
        };

        let reviewText = 'not started';
        if (last) {
            reviewText = `${int(review.pass) > 1 ? `pass ${int(review.pass)} · ` : ''}` +
                `round ${rounds.length}/${maxRounds} · ${int(last.blocking_open)} blocking open`;
        }
        box.add_child(row('tp-loop',
            icon('review', last ? roundColor(rounds.length - 1) : 'pending', 16),
            label('Review', 'tp-loop-name'),
            this._dots(rounds.length, maxRounds, roundColor),
            label(reviewText, 'tp-loop-text')));

        if (last) {
            const sum = key => rounds.reduce((n, r) => n + int(r[key]), 0);
            box.add_child(label(
                `verifier: ${sum('confirmed')} confirmed · ${sum('rejected')} rejected · ` +
                `${sum('unsure')} unsure · ${sum('fixed')} fixed`, 'tp-loop-detail'));
        }

        const ci = ticket.ci ?? {};
        const maxPushes = int(ci.max_fix_pushes) || 3;
        const pushes = int(ci.fix_pushes);
        const ciStatus = str(ci.status);
        const ciColor = {passed: 'done', failed: 'failed', running: 'active'}[ciStatus] ?? 'pending';
        const ciIcon = icon('pipeline', ciColor, 16);
        if (ciStatus === 'running')
            this._animate(ciIcon, pulse);
        box.add_child(row('tp-loop',
            ciIcon,
            label('CI fixes', 'tp-loop-name'),
            this._dots(pushes, maxPushes, i => (i + 1 >= maxPushes ? 'blocked' : 'waiting')),
            label(`${pushes}/${maxPushes}${ciStatus ? ` · pipeline ${ciStatus}` : ' · no pipeline yet'}`,
                `tp-loop-text ${ciStatus}`)));

        if (Array.isArray(ci.flaky) && ci.flaky.length) {
            box.add_child(row('tp-loop-detail', icon('warn', 'waiting', 12),
                label(`flaky: ${ci.flaky.map(str).join(', ')}`, 'tp-flaky', true)));
        }
        return box;
    }

    _buildCriteria(criteria) {
        const done = criteria.filter(c => c.status === 'done').length;
        const box = this._section(`ACCEPTANCE CRITERIA  ${done}/${criteria.length}`, 'target');
        for (const c of criteria) {
            const [iconName, color] = CRITERION_ICON[c.status] ?? CRITERION_ICON.open;
            const text = new St.BoxLayout({vertical: true, x_expand: true});
            text.add_child(label(`${int(c.n)}. ${str(c.text)}`, 'tp-criterion-text', true));
            if (c.where)
                text.add_child(label(c.where, 'tp-where'));
            const mark = icon(iconName, color, 16);
            mark.y_align = Clutter.ActorAlign.START;
            box.add_child(row('tp-criterion', mark, text));
        }
        return box;
    }

    _buildLog(log) {
        const box = this._section('ACTIVITY', 'activity');
        for (const entry of log.slice(-LOG_ROWS).reverse()) {
            const [iconName, color] = LOG_ICON[entry.level] ?? LOG_ICON.info;
            const mark = icon(iconName, color, 12);
            mark.y_align = Clutter.ActorAlign.START;
            const text = label(entry.text, `tp-log-text ${str(entry.level)}`, true);
            text.x_expand = true;
            const time = label(ago(entry.at), 'tp-log-time');
            time.y_align = Clutter.ActorAlign.START;
            box.add_child(row('tp-log-row', mark, time, text));
        }
        return box;
    }

    _buildFooter(ticket) {
        const started = ticket.created ? GLib.DateTime.new_from_unix_local(Math.floor(ticket.created)) : null;
        const remove = new St.Button({
            style_class: 'tp-remove',
            can_focus: true,
            child: row('tp-remove-box', icon('trash', 'muted', 14), label('Remove from panel', 'tp-remove-label')),
        });
        remove.connect('clicked', () => {
            if (this._selectedId === ticket.id)
                this._selectedId = null;
            this._actions.remove(ticket.id);
        });
        return row('tp-footer',
            icon('clock', 'muted', 14),
            label(`${started ? `started ${started.format('%b %d %H:%M')} · ` : ''}updated ${ago(ticket.updated)}`,
                'tp-dim'),
            new St.Widget({x_expand: true}),
            remove);
    }

    destroy() {
        this._stopAnimations();
        if (this._settingsId) {
            this._settings.disconnect(this._settingsId);
            this._settingsId = 0;
        }
        super.destroy();
    }
});
