// Main window: ticket list on the left, the full progress of one ticket on the right.
import Adw from 'gi://Adw?version=1';
import Gdk from 'gi://Gdk?version=4.0';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gtk from 'gi://Gtk?version=4.0';

import {STATUS_HEX} from './icon-data.js';
import {
    CRITERION_ICON, LOG_ICON, STATUS_TEXT, ago, int, liveIcon, pickTicket, settledCount, shortThreadId,
    statusIconName, statusOf, stepIconName, stepOutputs, stepStatus, steps, str,
} from './model.js';
import {TicketStore, defaultStateDir} from './store.js';
import {openQuestion, pendingCount, sendToAgent} from './inbox.js';
import {openThread, threadOf} from './t3.js';
import {withRouteLines} from './route-lines.js';
import {gicon, hbox, img, lbl} from './ui.js';

const CSS = `
.tp-chip { border-radius: 99px; padding: 3px 12px 3px 8px; font-weight: bold; font-size: 0.85em; color: #10131a; }
.tp-chip.active { background: ${STATUS_HEX.active}; }
.tp-chip.waiting { background: ${STATUS_HEX.waiting}; }
.tp-chip.blocked { background: ${STATUS_HEX.blocked}; }
.tp-chip.done { background: ${STATUS_HEX.done}; }
.tp-status.active { color: ${STATUS_HEX.active}; }
.tp-status.waiting { color: ${STATUS_HEX.waiting}; }
.tp-status.blocked { color: ${STATUS_HEX.blocked}; }
.tp-status.done { color: ${STATUS_HEX.done}; }
.tp-banner { border-radius: 12px; padding: 14px 16px; border-left: 5px solid; }
.tp-banner.waiting { background: alpha(${STATUS_HEX.waiting}, 0.15); border-color: ${STATUS_HEX.waiting}; }
.tp-banner.blocked { background: alpha(${STATUS_HEX.blocked}, 0.15); border-color: ${STATUS_HEX.blocked}; }
.tp-banner.done { background: alpha(${STATUS_HEX.done}, 0.14); border-color: ${STATUS_HEX.done}; }
.tp-banner-title { font-weight: bold; font-size: 0.85em; }
.tp-banner.waiting .tp-banner-title { color: ${STATUS_HEX.waiting}; }
.tp-banner.blocked .tp-banner-title { color: ${STATUS_HEX.blocked}; }
.tp-banner.done .tp-banner-title { color: ${STATUS_HEX.done}; }
.tp-tag { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: ${STATUS_HEX.waiting}; border: 1px solid alpha(${STATUS_HEX.waiting}, 0.6); }
.tp-tag.runs { color: ${STATUS_HEX.active}; border-color: alpha(${STATUS_HEX.active}, 0.6); }
.tp-dot { min-width: 12px; min-height: 12px; border-radius: 6px; background: alpha(currentColor, 0.15); }
.tp-dot.done { background: ${STATUS_HEX.done}; }
.tp-dot.waiting { background: ${STATUS_HEX.waiting}; }
.tp-dot.blocked { background: ${STATUS_HEX.blocked}; }
.tp-mono { font-family: monospace; }
.tp-step-active { background: alpha(${STATUS_HEX.active}, 0.12); }
.tp-step-skipped { opacity: 0.55; }
.tp-step-waiting { background: alpha(${STATUS_HEX.waiting}, 0.12); }
.tp-step-failed { background: alpha(${STATUS_HEX.failed}, 0.12); }
progressbar.tp-progress trough { min-height: 8px; border-radius: 4px; }
.tp-askbar { border-top: 1px solid alpha(currentColor, 0.12); }
.tp-ask { border-radius: 12px; padding: 12px 14px; background: alpha(${STATUS_HEX.waiting}, 0.13);
  border-left: 5px solid ${STATUS_HEX.waiting}; }
.tp-ask-title { font-weight: bold; font-size: 0.85em; color: ${STATUS_HEX.waiting}; }
.tp-choice { padding: 6px 12px; }
.tp-choice.recommended { box-shadow: inset 0 0 0 2px ${STATUS_HEX.done}; }
.tp-reco { font-size: 0.7em; font-weight: bold; color: ${STATUS_HEX.done}; }
progressbar.tp-progress progress { min-height: 8px; border-radius: 4px; background: ${STATUS_HEX.done}; }
`;

function duration(start, end) {
    if (!start)
        return '';
    const s = Math.max(0, Math.round((end ?? Date.now() / 1000) - start));
    if (s < 60)
        return `${s} s`;
    if (s < 3600)
        return `${Math.floor(s / 60)} min`;
    return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

function clock(seconds) {
    return seconds ? GLib.DateTime.new_from_unix_local(Math.floor(seconds)).format('%b %d %H:%M:%S') : '';
}

function openWebUrl(window, url) {
    if (!/^https?:\/\//.test(str(url)))
        return;
    new Gtk.UriLauncher({uri: url}).launch(window, null, null);
}

export const TicketWindow = GObject.registerClass(
class TicketWindow extends Adw.ApplicationWindow {
    _init(app) {
        super._init({application: app, title: 'Ticket Progress', default_width: 1120, default_height: 860});
        this._tickets = [];
        this._selectedId = null;
        this._rows = new Map();

        const provider = new Gtk.CssProvider();
        provider.load_from_string(CSS);
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION);

        this._toasts = new Adw.ToastOverlay();
        this._split = new Adw.NavigationSplitView({min_sidebar_width: 260, max_sidebar_width: 340});
        this._toasts.set_child(this._split);
        this.set_content(this._toasts);

        // ---- sidebar ----
        const sideView = new Adw.ToolbarView();
        const sideHeader = new Adw.HeaderBar();
        const menu = new Gio.Menu();
        menu.append('Flows', 'app.flows');
        menu.append('Marketplace', 'app.market');
        menu.append('Refresh', 'win.refresh');
        menu.append('Quit', 'app.quit');
        sideHeader.pack_end(new Gtk.MenuButton({icon_name: 'open-menu-symbolic', menu_model: menu,
            tooltip_text: 'Menu'}));
        const flows = new Gtk.Button({child: hbox(6, img('steps', 'muted', 16), lbl('Flows')),
            tooltip_text: 'Edit the flow profiles (Ctrl+L)', action_name: 'app.flows'});
        sideHeader.pack_start(flows);
        sideHeader.pack_start(new Gtk.Button({child: img('store', 'muted', 16), action_name: 'app.market',
            tooltip_text: 'Marketplace: share and install flows, stages and skills (Ctrl+M)'}));
        sideView.add_top_bar(sideHeader);
        this._list = new Gtk.ListBox({css_classes: ['navigation-sidebar']});
        this._list.connect('row-selected', (_l, row) => {
            if (row?._ticketId && row._ticketId !== this._selectedId) {
                this._selectedId = row._ticketId;
                this._showDetail();
            }
            if (row)
                this._split.show_content = true;
        });
        this._empty = new Adw.StatusPage({
            paintable: Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
                .lookup_by_gicon(gicon('ticket', 'muted'), 128, 1, Gtk.TextDirection.NONE, 0),
            title: 'No ticket yet',
            description: 'Claude shows a ticket here when it calls ticket_start of the ticket-progress MCP server.',
        });
        this._sideStack = new Gtk.Stack();
        this._sideStack.add_named(new Gtk.ScrolledWindow({child: this._list, vexpand: true}), 'list');
        this._sideStack.add_named(lbl(''), 'empty');
        sideView.set_content(this._sideStack);
        this._split.set_sidebar(new Adw.NavigationPage({title: 'Tickets', child: sideView}));

        // ---- detail ----
        const detailView = new Adw.ToolbarView();
        this._detailHeader = new Adw.HeaderBar();
        this._t3Button = new Gtk.Button({
            css_classes: ['suggested-action', 'pill'],
            tooltip_text: 'Open the T3 Code thread that runs this ticket',
        });
        this._t3Button.connect('clicked', () => this._openT3());
        this._detailHeader.pack_end(this._t3Button);
        detailView.add_top_bar(this._detailHeader);
        this._detailStack = new Gtk.Stack();
        this._detailBox = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 24,
            margin_top: 24, margin_bottom: 32, margin_start: 12, margin_end: 12});
        this._detailScroll = new Gtk.ScrolledWindow({
            child: new Adw.Clamp({maximum_size: 860, child: this._detailBox}), vexpand: true,
        });
        this._detailStack.add_named(this._detailScroll, 'detail');
        this._detailStack.add_named(this._empty, 'empty');
        detailView.set_content(this._detailStack);
        detailView.add_bottom_bar(this._buildAskBar());
        this._detailPage = new Adw.NavigationPage({title: 'Ticket', child: detailView});
        this._split.set_content(this._detailPage);

        const openT3 = new Gio.SimpleAction({name: 'open-t3'});
        openT3.connect('activate', () => this._openT3());
        this.add_action(openT3);

        const refresh = new Gio.SimpleAction({name: 'refresh'});
        refresh.connect('activate', () => this._startStore());
        this.add_action(refresh);

        Adw.StyleManager.get_default().connect('notify::dark', () => this._onTickets(this._tickets));
        this._startStore();
        // Update the "5 min ago" texts and the running step time.
        this._tick = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 30, () => {
            this._showDetail();
            return GLib.SOURCE_CONTINUE;
        });
        this.connect('close-request', () => {
            if (this._tick)
                GLib.source_remove(this._tick);
            this._tick = 0;
            this._store?.destroy();
            this._store = null;
            return false;
        });
    }

    _startStore() {
        this._store?.destroy();
        const dir = GLib.getenv('TICKET_PROGRESS_DIR') || defaultStateDir();
        this._stateDir = dir;
        this._store = new TicketStore(dir, tickets => this._onTickets(tickets));
    }

    // The project folders of the tickets: the flow editor looks for project skills there.
    projectDirs() {
        return [...new Set(this._tickets.map(t => t.project_dir).filter(d => typeof d === 'string' && d.startsWith('/')))];
    }

    selectTicket(id) {
        this._selectedId = id;
        this._onTickets(this._tickets);
    }

    _onTickets(tickets) {
        this._tickets = tickets;
        this._sideStack.visible_child_name = tickets.length ? 'list' : 'empty';
        this._rebuildList();
        this._showDetail();
    }

    _rebuildList() {
        const selected = pickTicket(this._tickets, this._selectedId);
        this._list.remove_all();
        this._rows.clear();
        for (const t of this._tickets) {
            const [name, color] = liveIcon(t);
            const status = statusOf(t);
            const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2, hexpand: true});
            texts.append(lbl(t.id, ['heading']));
            if (t.title)
                texts.append(lbl(t.title, ['dim-label', 'caption']));
            const done = settledCount(t);
            texts.append(lbl(status === 'active' ? `${done}/${steps(t).length} steps` : STATUS_TEXT[status],
                ['caption', 'tp-status', status]));
            const box = hbox(12, img(name, color, 28), texts);
            box.margin_top = box.margin_bottom = 6;
            if (threadOf(t))
                box.append(img('thread', 'muted', 16));
            const row = new Gtk.ListBoxRow({child: box});
            row._ticketId = t.id;
            this._list.append(row);
            this._rows.set(t.id, row);
        }
        if (selected) {
            this._selectedId = selected.id;
            this._list.select_row(this._rows.get(selected.id));
        }
    }

    _showDetail() {
        const ticket = pickTicket(this._tickets, this._selectedId);
        if (!ticket) {
            this._detailStack.visible_child_name = 'empty';
            this._detailPage.title = 'Ticket';
            this._t3Button.visible = false;
            this._syncAskBar(null);
            return;
        }
        this._detailStack.visible_child_name = 'detail';
        this._detailPage.title = `${ticket.id}${ticket.title ? ` · ${ticket.title}` : ''}`;
        this._syncT3Button(ticket);
        this._syncAskBar(ticket);

        const scroll = this._detailScroll.vadjustment.value;
        let child;
        while ((child = this._detailBox.get_first_child()))
            this._detailBox.remove(child);

        this._detailBox.append(this._buildHero(ticket));
        if (ticket.attention?.message && !openQuestion(ticket)) {
            const blocked = ticket.attention.kind === 'blocked';
            this._detailBox.append(this._buildBanner(blocked ? 'blocked' : 'waiting',
                blocked ? 'status-blocked' : 'status-waiting',
                blocked ? 'CLAUDE STOPPED AND NEEDS YOU' : 'WAITING FOR YOUR APPROVAL',
                `${str(ticket.attention.message)}\n${ago(ticket.attention.since)}`));
        }
        if (ticket.status === 'done' && ticket.summary)
            this._detailBox.append(this._buildBanner('done', 'flag', 'HANDED OVER', ticket.summary));
        this._detailBox.append(this._buildSteps(ticket));
        const talk = this._buildTalk(ticket);
        if (talk)
            this._detailBox.append(talk);
        this._detailBox.append(this._buildLoops(ticket));
        if (Array.isArray(ticket.criteria) && ticket.criteria.length)
            this._detailBox.append(this._buildCriteria(ticket.criteria));
        if (Array.isArray(ticket.log) && ticket.log.length)
            this._detailBox.append(this._buildLog(ticket.log));
        this._detailBox.append(this._buildFooter(ticket));

        GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._detailScroll.vadjustment.value = scroll;
            return GLib.SOURCE_REMOVE;
        });
    }

    _syncT3Button(ticket) {
        const thread = threadOf(ticket);
        this._t3Button.visible = !!thread;
        if (thread) {
            this._t3Button.set_child(hbox(8, img('thread', 'white', 16),
                lbl(`Open in T3 Code · ${shortThreadId(thread.threadId)}`)));
            this._t3Button.tooltip_text = `T3 Code thread ${thread.threadId}` +
                (thread.previous.length ? `\nEarlier threads: ${thread.previous.join(', ')}` : '');
        }
    }

    _openT3() {
        const ticket = pickTicket(this._tickets, this._selectedId);
        const error = openThread(this, threadOf(ticket));
        if (error)
            this._toasts.add_toast(new Adw.Toast({title: error, timeout: 6}));
    }

    _buildHero(ticket) {
        const status = statusOf(ticket);
        const [name, color] = liveIcon(ticket);
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 14});

        const top = hbox(18, img(name, color, 56));
        const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 4, hexpand: true});
        const chip = hbox(6, img(statusIconName(status), '#10131a', 14), lbl(STATUS_TEXT[status]));
        chip.css_classes = ['tp-chip', status];
        chip.halign = Gtk.Align.START;
        texts.append(hbox(12, lbl(ticket.id, ['title-1']), chip));
        if (ticket.title)
            texts.append(lbl(ticket.title, ['title-4'], {wrap: true}));
        const meta = hbox(6);
        if (ticket.branch)
            meta.append(hbox(6, img('branch', 'muted', 14), lbl(ticket.branch, ['tp-mono', 'dim-label'], {selectable: true})));
        if (ticket.profile?.name) {
            const flow = hbox(6, img('steps', 'muted', 14), lbl(`Flow: ${str(ticket.profile.name)}`, ['dim-label']));
            flow.margin_start = ticket.branch ? 12 : 0;
            flow.tooltip_text = `Flow profile "${str(ticket.profile.id)}"`;
            meta.append(flow);
        }
        if (meta.get_first_child())
            texts.append(meta);
        top.append(texts);
        box.append(top);

        const list = steps(ticket);
        const done = settledCount(ticket);
        const progress = new Gtk.ProgressBar({fraction: list.length ? done / list.length : 0,
            css_classes: ['tp-progress'], show_text: false, hexpand: true});
        box.append(hbox(12, progress, lbl(`${done}/${list.length} steps · ${duration(ticket.created,
            ticket.status === 'done' ? ticket.finished : null)}`, ['dim-label', 'caption'])));

        const links = [
            ['Jira', 'ticket', ticket.jira_url],
            ['Merge request', 'merge', ticket.mr_url],
            ['Pipeline', 'pipeline', ticket.pipeline_url],
        ].filter(([, , url]) => /^https?:\/\//.test(str(url)));
        if (links.length) {
            const bar = hbox(8);
            for (const [text, iconName, url] of links) {
                const b = new Gtk.Button({child: hbox(8, img(iconName, 'muted', 16), lbl(text), img('external', 'muted', 12)),
                    tooltip_text: url});
                b.connect('clicked', () => openWebUrl(this, url));
                bar.append(b);
            }
            box.append(bar);
        }
        return box;
    }

    _buildBanner(kind, iconName, title, text) {
        const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 4, hexpand: true});
        texts.append(lbl(title, ['tp-banner-title']));
        texts.append(lbl(text, [], {wrap: true, selectable: true}));
        const icon = img(iconName, kind, 36);
        icon.valign = Gtk.Align.START;
        const box = hbox(14, icon, texts);
        box.css_classes = ['tp-banner', kind];
        return box;
    }

    _group(title, iconName, description = '') {
        const group = new Adw.PreferencesGroup({description});
        group.title = title;
        group.set_header_suffix(img(iconName, 'muted', 16));
        return group;
    }

    _buildSteps(ticket) {
        const group = this._group('Steps', 'steps');
        const rows = new Map();
        const outputs = [];
        for (const step of steps(ticket)) {
            const status = stepStatus(step);
            // The outputs of the stage and where they go. Bold: the ticket went this way.
            const ways = stepOutputs(ticket, step);
            const wayText = ways.map(o => {
                const t = GLib.markup_escape_text(o.text, -1);
                return o.count ? `<b>${t}</b>` : t;
            });
            const row = new Adw.ActionRow({
                title: GLib.markup_escape_text(`${int(step.n)}. ${str(step.name)}`, -1),
                subtitle: [GLib.markup_escape_text(str(step.note), -1), ...wayText].filter(Boolean).join('\n'),
            });
            rows.set(step.n, row);
            ways.forEach((o, i) => outputs.push({step, o, dy: (i - (ways.length - 1) / 2) * 12}));
            if (status !== 'pending')
                row.add_css_class(`tp-step-${status}`);
            row.add_prefix(img(stepIconName(step), status, 26));
            if (step.gate) {
                const tag = lbl('HUMAN', ['tp-tag']);
                tag.valign = Gtk.Align.CENTER;
                row.add_suffix(tag);
            }
            if (int(step.runs) > 1) {
                const tag = lbl(`×${int(step.runs)}`, ['tp-tag', 'runs']);
                tag.valign = Gtk.Align.CENTER;
                row.add_suffix(tag);
            }
            if (step.started && status !== 'pending')
                row.add_suffix(lbl(duration(step.started, status === 'active' ? null : step.finished), ['dim-label', 'caption']));
            if (status === 'active')
                row.add_suffix(new Gtk.Spinner({spinning: true, valign: Gtk.Align.CENTER}));
            else
                row.add_suffix(img(statusIconName(status), status, 18));
            group.add(row);
        }
        return withRouteLines(group, outputs.filter(({o}) => o.kind !== 'next').map(({step, o, dy}) => ({
            from: rows.get(step.n), to: o.n ? rows.get(o.n) : null, a: step.n, b: o.n, kind: o.kind, dim: !o.count, dy,
        })));
    }

    _dots(count, limit, colorOf) {
        const box = hbox(4);
        for (let i = 0; i < limit; i++)
            box.append(new Gtk.Box({css_classes: ['tp-dot', i < count ? colorOf(i) : 'pending'], valign: Gtk.Align.CENTER}));
        return box;
    }

    _buildLoops(ticket) {
        const group = this._group('Loops', 'loops');
        const review = ticket.review ?? {};
        const maxRounds = int(review.max_rounds) || 3;
        const all = Array.isArray(review.rounds) ? review.rounds : [];
        const rounds = all.filter(r => r.pass === review.pass);
        const roundColor = r => {
            if (!int(r.blocking_open))
                return 'done';
            return int(r.round) >= maxRounds ? 'blocked' : 'waiting';
        };
        const reviewRow = new Adw.ExpanderRow({
            title: 'Review loop',
            subtitle: rounds.length
                ? `${int(review.pass) > 1 ? `pass ${int(review.pass)} · ` : ''}round ${rounds.length}/${maxRounds} · ` +
                  `${int(rounds[rounds.length - 1].blocking_open)} blocking open`
                : 'not started',
        });
        reviewRow.add_prefix(img('review', rounds.length ? roundColor(rounds[rounds.length - 1]) : 'pending', 26));
        reviewRow.add_suffix(this._dots(rounds.length, maxRounds, i => roundColor(rounds[i])));
        for (const r of all) {
            const row = new Adw.ActionRow({
                title: `Pass ${int(r.pass)} · round ${int(r.round)}`,
                subtitle: GLib.markup_escape_text(`${int(r.confirmed)} confirmed · ${int(r.rejected)} rejected · ` +
                    `${int(r.unsure)} unsure · ${int(r.fixed)} fixed · ${int(r.blocking_open)} blocking open` +
                    `${r.note ? `\n${str(r.note)}` : ''}`, -1),
            });
            row.add_prefix(img(roundColor(r) === 'done' ? 'status-done' : 'status-blocked', roundColor(r), 18));
            row.add_suffix(lbl(clock(r.at), ['dim-label', 'caption']));
            reviewRow.add_row(row);
        }
        reviewRow.enable_expansion = all.length > 0;
        group.add(reviewRow);

        const ci = ticket.ci ?? {};
        const maxPushes = int(ci.max_fix_pushes) || 3;
        const pushes = int(ci.fix_pushes);
        const ciStatus = str(ci.status);
        const ciColor = {passed: 'done', failed: 'failed', running: 'active'}[ciStatus] ?? 'pending';
        const flaky = Array.isArray(ci.flaky) && ci.flaky.length ? `\nflaky: ${ci.flaky.map(str).join(', ')}` : '';
        const ciRow = new Adw.ActionRow({
            title: 'CI fix pushes',
            subtitle: GLib.markup_escape_text(`${pushes}/${maxPushes} · ${ciStatus ? `pipeline ${ciStatus}` : 'no pipeline yet'}${flaky}`, -1),
        });
        ciRow.add_prefix(img('pipeline', ciColor, 26));
        ciRow.add_suffix(this._dots(pushes, maxPushes, i => (i + 1 >= maxPushes ? 'blocked' : 'waiting')));
        group.add(ciRow);
        return group;
    }

    _buildCriteria(criteria) {
        const done = criteria.filter(c => c.status === 'done').length;
        const group = this._group(`Acceptance criteria  ${done}/${criteria.length}`, 'target');
        for (const c of criteria) {
            const [iconName, color] = CRITERION_ICON[c.status] ?? CRITERION_ICON.open;
            const row = new Adw.ActionRow({
                title: GLib.markup_escape_text(`${int(c.n)}. ${str(c.text)}`, -1),
                subtitle: GLib.markup_escape_text(str(c.where), -1),
                title_lines: 0,
            });
            row.add_prefix(img(iconName, color, 20));
            group.add(row);
        }
        return group;
    }

    _buildLog(log) {
        const group = this._group('Activity', 'activity');
        const expander = new Adw.ExpanderRow({title: `${log.length} events`, subtitle: str(log[log.length - 1]?.text)});
        expander.add_prefix(img('activity', 'muted', 22));
        for (const entry of log.slice().reverse()) {
            const [iconName, color] = LOG_ICON[entry.level] ?? LOG_ICON.info;
            const row = new Adw.ActionRow({
                title: GLib.markup_escape_text(str(entry.text), -1),
                subtitle: `${clock(entry.at)} · ${ago(entry.at)}`,
                title_lines: 0,
            });
            row.add_prefix(img(iconName, color, 14));
            expander.add_row(row);
        }
        expander.expanded = true;
        group.add(expander);
        return group;
    }

    // ---- questions from Claude, and messages to Claude ----
    // The bar is built once and is not rebuilt with the page, so the text that you type stays.
    _buildAskBar() {
        this._askBar = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 10,
            margin_top: 10, margin_bottom: 12, margin_start: 12, margin_end: 12});
        this._askCard = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 8});
        this._askEntry = new Gtk.Entry({hexpand: true});
        this._askEntry.connect('activate', () => this._sendAsk());
        this._askSend = new Gtk.Button({child: hbox(6, img('upload', 'white', 16), lbl('Send')),
            css_classes: ['suggested-action'], tooltip_text: 'Send to Claude (Enter)'});
        this._askSend.connect('clicked', () => this._sendAsk());
        this._askPending = lbl('', ['dim-label', 'caption'], {wrap: true});
        this._askBar.append(this._askCard);
        this._askBar.append(hbox(8, this._askEntry, this._askSend));
        this._askBar.append(this._askPending);
        const clamp = new Adw.Clamp({maximum_size: 860, child: this._askBar, css_classes: ['tp-askbar']});
        this._askClamp = clamp;
        return clamp;
    }

    _syncAskBar(ticket) {
        this._askTicket = ticket;
        const show = !!ticket && ticket.status !== 'done';
        this._askClamp.visible = show;
        if (!show)
            return;
        const q = openQuestion(ticket);
        const key = `${ticket.id}:${q?.id ?? ''}`;
        if (key !== this._askKey) {
            this._askKey = key;
            this._askChosen = new Set();
            this._fillAskCard(q);
            const step = steps(ticket).find(x => x.n === ticket.current_step);
            this._askEntry.placeholder_text = q
                ? (q.choices?.length ? 'Your own answer, or a note to your choice…' : 'Your answer…')
                : `Message to Claude for ${step ? `stage ${int(step.n)}, ${str(step.name)}` : 'this ticket'}…`;
        }
        const n = pendingCount(this._stateDir, ticket.id);
        this._askPending.label = n
            ? `${n} not read by Claude yet. Claude reads them at its next ticket tool call.`
            : (q ? '' : 'Claude gets your message at its next ticket tool call (an answer cannot stop it in the middle).');
    }

    _fillAskCard(q) {
        let child;
        while ((child = this._askCard.get_first_child()))
            this._askCard.remove(child);
        this._askCard.visible = !!q;
        if (!q)
            return;
        const card = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 8, css_classes: ['tp-ask']});
        card.append(hbox(8, img(q.gate ? 'person' : 'sparkle', 'waiting', 16),
            lbl(q.gate ? 'APPROVAL NEEDED' : 'CLAUDE ASKS', ['tp-ask-title'])));
        card.append(lbl(str(q.text), [], {wrap: true, selectable: true}));
        const choices = Array.isArray(q.choices) ? q.choices.filter(c => typeof c?.label === 'string') : [];
        if (choices.length) {
            // Rows of max 3 buttons. (A FlowBox with wrapped labels asks for too much height.)
            const flow = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 8});
            let line = null;
            for (const [i, c] of choices.entries()) {
                if (i % 3 === 0) {
                    line = new Gtk.Box({spacing: 8, homogeneous: true});
                    flow.append(line);
                }
                const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2});
                const title = hbox(6, lbl(c.label, ['heading']));
                if (c.label === q.recommended)
                    title.append(lbl('RECOMMENDED', ['tp-reco']));
                texts.append(title);
                if (c.description)
                    texts.append(lbl(c.description, ['caption', 'dim-label'], {wrap: true}));
                const cls = ['tp-choice', ...(c.label === q.recommended ? ['recommended'] : [])];
                if (q.multi) {
                    const b = new Gtk.ToggleButton({child: texts, css_classes: cls});
                    b.connect('toggled', () => (b.active ? this._askChosen.add(c.label) : this._askChosen.delete(c.label)));
                    line.append(b);
                } else {
                    const b = new Gtk.Button({child: texts, css_classes: cls,
                        tooltip_text: 'Send this answer (with the text in the field, if any)'});
                    b.connect('clicked', () => this._sendAsk([c.label]));
                    line.append(b);
                }
            }
            card.append(flow);
            if (q.multi)
                card.append(lbl('Select one or more, then Send.', ['caption', 'dim-label']));
        }
        this._askCard.append(card);
    }

    _sendAsk(chosen = null) {
        const ticket = this._askTicket;
        if (!ticket)
            return;
        const q = openQuestion(ticket);
        const text = this._askEntry.text.trim();
        const choices = chosen ?? (q?.multi ? [...this._askChosen] : []);
        if (!text && !choices.length)
            return;
        try {
            if (q)
                sendToAgent(this._stateDir, ticket.id, {kind: 'answer', question: q.id, choices, text});
            else
                sendToAgent(this._stateDir, ticket.id, {kind: 'message', text, stage: int(ticket.current_step) || null});
        } catch (e) {
            this._toasts.add_toast(new Adw.Toast({title: `Cannot send: ${e.message}`, timeout: 6}));
            return;
        }
        this._askEntry.text = '';
        this._toasts.add_toast(new Adw.Toast({title: q ? 'Answer sent to Claude' : 'Message sent to Claude', timeout: 3}));
        this._syncAskBar(ticket);
    }

    // The questions of Claude and the messages of the human, newest first.
    _buildTalk(ticket) {
        const items = [];
        for (const q of Array.isArray(ticket.questions) ? ticket.questions : []) {
            if (typeof q?.text === 'string')
                items.push({at: q.asked, q});
        }
        for (const m of Array.isArray(ticket.messages) ? ticket.messages : []) {
            if (typeof m?.text === 'string')
                items.push({at: m.at, m});
        }
        if (!items.length)
            return null;
        items.sort((a, b) => (b.at ?? 0) - (a.at ?? 0));
        const group = this._group('Questions and messages', 'thread');
        for (const it of items.slice(0, 20)) {
            let row;
            if (it.q) {
                const a = it.q.answer;
                const answer = !a ? 'Open: answer below.'
                    : a.skipped ? 'Closed without an answer here.'
                        : `You: ${[...(a.choices ?? []), a.text].filter(Boolean).join(' · ')}`;
                row = new Adw.ActionRow({title: GLib.markup_escape_text(str(it.q.text), -1),
                    subtitle: GLib.markup_escape_text(answer, -1), title_lines: 3});
                row.add_prefix(img(it.q.gate ? 'person' : 'sparkle', a ? 'muted' : 'waiting', 22));
            } else {
                row = new Adw.ActionRow({title: GLib.markup_escape_text(str(it.m.text), -1),
                    subtitle: `You, to stage ${int(it.m.stage) || '?'} · read by Claude ${ago(it.m.delivered)}`, title_lines: 3});
                row.add_prefix(img('person', 'active', 22));
            }
            row.add_suffix(lbl(ago(it.at), ['dim-label', 'caption']));
            group.add(row);
        }
        return group;
    }

    _buildFooter(ticket) {
        const remove = new Gtk.Button({child: hbox(8, img('trash', 'muted', 16), lbl('Remove ticket')),
            css_classes: ['flat'], halign: Gtk.Align.END});
        remove.connect('clicked', () => this._confirmRemove(ticket.id));
        const box = hbox(8, img('clock', 'muted', 16),
            lbl(`started ${clock(ticket.created)} · updated ${ago(ticket.updated)}`, ['dim-label', 'caption'], {hexpand: true}),
            remove);
        return box;
    }

    _confirmRemove(id) {
        const dialog = new Adw.AlertDialog({
            heading: `Remove ${id}?`,
            body: 'This deletes the saved progress of the ticket. If Claude still works on it, its next update fails.',
        });
        dialog.add_response('cancel', 'Cancel');
        dialog.add_response('remove', 'Remove');
        dialog.set_response_appearance('remove', Adw.ResponseAppearance.DESTRUCTIVE);
        dialog.connect('response', (_d, response) => {
            if (response === 'remove') {
                this._store?.remove(id);
                if (this._selectedId === id)
                    this._selectedId = null;
            }
        });
        dialog.present(this);
    }
});
