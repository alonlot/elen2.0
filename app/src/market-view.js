// The "Marketplace" tab of the Flows window. The marketplace is a GitLab repository: this
// view shows its README and its flows, stages and skills, installs them, and publishes local
// items (a branch, a merge request, a merge into the branch). The work is done by
// mcp/flow_market.py through market.js.
import Adw from 'gi://Adw?version=1';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gtk from 'gi://Gtk?version=4.0';

import {hasIcon} from './icon-data.js';
import * as M from './market.js';
import {hbox, img, lbl} from './ui.js';

const esc = s => GLib.markup_escape_text(String(s ?? ''), -1);

export const MARKET_CSS = `
.tp-tag-ok { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: @success_color; border: 1px solid alpha(@success_color, 0.6); }
.tp-tag-new { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: @accent_color; border: 1px solid alpha(@accent_color, 0.6); }
.tp-tag-dim { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: @warning_color; border: 1px solid alpha(@warning_color, 0.6); }
.tp-code { font-size: 0.9em; }
`;

const TYPE_ICON = {flow: 'steps', stage: 'sparkle', skill: 'skill'};
const CATEGORIES = [
    {id: 'flow', title: 'Flows', icon: 'steps'},
    {id: 'stage', title: 'Stages', icon: 'sparkle'},
    {id: 'skill', title: 'Skills', icon: 'skill'},
    {id: 'readme', title: 'README', icon: 'doc'},
    {id: 'settings', title: 'Settings', icon: 'key'},
];
const STATE = {
    new: ['NOT INSTALLED', 'tp-tag-new', 'Install'],
    installed: ['INSTALLED', 'tp-tag-ok', 'Installed'],
    different: ['CHANGED HERE', 'tp-tag-dim', 'Update'],
};

function tag(text, cls) {
    const t = lbl(text, [cls]);
    t.valign = Gtk.Align.CENTER;
    return t;
}

function button(iconName, label, onClick, classes = ['flat']) {
    const b = new Gtk.Button({child: hbox(6, img(iconName, classes.includes('suggested-action') ? 'white' : 'active', 16),
        lbl(label)), css_classes: classes, valign: Gtk.Align.CENTER});
    b.connect('clicked', onClick);
    return b;
}

function noteRow(title, subtitle, icon = 'warn', color = 'waiting') {
    const row = new Adw.ActionRow({title: esc(title), subtitle: esc(subtitle), subtitle_lines: 4});
    row.add_prefix(img(icon, color, 24));
    return row;
}

function page(title) {
    const body = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 22,
        margin_top: 20, margin_bottom: 32, margin_start: 12, margin_end: 12});
    const view = new Adw.ToolbarView();
    const header = new Adw.HeaderBar();
    view.add_top_bar(header);
    view.set_content(new Gtk.ScrolledWindow({child: new Adw.Clamp({maximum_size: 820, child: body}),
        vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
    return {page: new Adw.NavigationPage({title, child: view}), body, header};
}

export const MarketView = GObject.registerClass({
    Signals: {loaded: {}},
}, class MarketView extends Adw.Bin {
    // opts: {window, store, switcher(), toast(text, action), openProfile(id), ...}
    _init(opts) {
        super._init();
        this._opts = opts;
        this._store = opts.store;
        this._cfg = null;
        this._data = null;
        this._error = '';
        this._split = new Adw.NavigationSplitView({min_sidebar_width: 290, max_sidebar_width: 340});
        this.set_child(this._split);

        const side = new Adw.ToolbarView();
        side.add_top_bar(new Adw.HeaderBar({title_widget: opts.switcher()}));
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL});
        this._rows = new Map();
        const list = new Gtk.ListBox({css_classes: ['navigation-sidebar']});
        for (const cat of CATEGORIES) {
            const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2, hexpand: true});
            texts.append(lbl(cat.title, ['heading']));
            const sub = lbl('', ['caption', 'dim-label']);
            texts.append(sub);
            const row = new Gtk.ListBoxRow({child: hbox(12, img(cat.icon, 'active', 24), texts)});
            row.get_child().margin_top = row.get_child().margin_bottom = 6;
            row._id = cat.id;
            row._sub = sub;
            list.append(row);
            this._rows.set(cat.id, row);
        }
        list.connect('row-selected', (_l, row) => {
            if (row && !this._building)
                this.show(row._id);
        });
        this._list = list;
        box.append(list);
        this._repoLabel = lbl('', ['caption', 'dim-label'], {wrap: true, selectable: true});
        this._repoLabel.margin_start = this._repoLabel.margin_end = 18;
        this._repoLabel.margin_top = 18;
        box.append(this._repoLabel);
        side.set_content(new Gtk.ScrolledWindow({child: box, vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
        this._split.set_sidebar(new Adw.NavigationPage({title: 'Marketplace', child: side}));
        this._nav = new Adw.NavigationView();
        this._split.set_content(new Adw.NavigationPage({title: 'Marketplace', child: this._nav}));
        this._category = 'flow';
        this.show('flow');
        this.reload();
    }

    toast(text, action = null) {
        this._opts.toast(text, action);
    }

    // The last dialog is kept for the UI tests.
    _present(dialog, parent = null) {
        this.lastDialog = dialog;
        dialog.present(parent ?? this._opts.window);
    }

    // Read the settings and the repository, then show the page again.
    async reload() {
        this._error = '';
        try {
            this._cfg = await M.config();
            this._data = this._cfg.project ? await M.list() : null;
            if (!this._cfg.project)
                this._error = 'Set the GitLab project of the marketplace in Settings.';
        } catch (e) {
            this._data = null;
            this._error = e.message;
        }
        const items = this._data?.items ?? [];
        for (const [id, row] of this._rows) {
            if (M.TYPES.includes(id))
                row._sub.label = this._data ? `${items.filter(i => i.type === id).length} in the repository` : 'Not loaded';
            else if (id === 'settings')
                row._sub.label = this._cfg?.has_token ? 'Token saved' : 'No token: you cannot publish';
            else
                row._sub.label = this._data?.readme ? 'About this repository' : '';
        }
        const head = this._data?.repo?.head;
        this._repoLabel.label = this._data
            ? `${this._data.repo.url}\nBranch ${this._data.repo.branch}` +
              (head?.short_id ? `\nLast change: ${head.title} (${head.short_id})` : '')
            : this._error;
        this.show(this._category, true);
        this.emit('loaded');
    }

    // Show a category: flow, stage, skill, readme or settings ("account" is settings).
    show(id, keep = false) {
        id = id === 'account' || id === 'mine' ? 'settings' : id;
        if (!CATEGORIES.some(c => c.id === id))
            id = 'flow';
        if (keep && this._nav.get_visible_page() !== this._nav.get_navigation_stack().get_item(0)) {
            this._category = id;
            return;
        }
        this._category = id;
        this._building = true;
        this._list.select_row(this._rows.get(id));
        this._building = false;
        const p = id === 'settings' ? this._settingsPage() : id === 'readme' ? this._readmePage() : this._browsePage(id);
        this._nav.replace([p]);
        this._split.show_content = true;
    }

    _reloadButton(header) {
        const reload = new Gtk.Button({icon_name: 'view-refresh-symbolic', tooltip_text: 'Read the repository again'});
        reload.connect('clicked', () => this.reload());
        header.pack_start(reload);
    }

    _notLoaded(body) {
        const status = new Adw.StatusPage({icon_name: 'network-offline-symbolic', title: 'Not loaded',
            description: esc(this._error || 'Loading…')});
        status.set_child(button('key', 'Settings', () => this.show('settings'), ['pill']));
        body.append(status);
    }

    _browsePage(type) {
        const cat = CATEGORIES.find(c => c.id === type);
        const {page: p, body, header} = page(cat.title);
        this._reloadButton(header);
        if (!this._data) {
            this._notLoaded(body);
            return p;
        }
        const items = this._data.items.filter(i => i.type === type);
        const group = new Adw.PreferencesGroup({title: cat.title,
            description: esc(`From ${this._data.repo.project} on ${this._data.repo.branch}.`)});
        if (!items.length)
            group.add(noteRow('Nothing here yet', 'Publish one from the Flows tab.', 'info', 'muted'));
        for (const it of items)
            group.add(this._itemRow(it));
        body.append(group);
        if (this._data.problems?.length) {
            const pg = new Adw.PreferencesGroup({title: 'Files that cannot be read'});
            for (const prob of this._data.problems.slice(0, 20))
                pg.add(noteRow(prob, '', 'warn', 'failed'));
            body.append(pg);
        }
        return p;
    }

    _itemRow(it) {
        const [stateText, stateCls, action] = STATE[it.state] ?? STATE.new;
        const row = new Adw.ExpanderRow({title: esc(it.name), subtitle: esc(it.description || it.id), subtitle_lines: 2});
        row.add_prefix(img(it.type === 'stage' && hasIcon(it.icon) ? it.icon : TYPE_ICON[it.type], 'active', 28));
        row.add_suffix(tag(stateText, stateCls));
        if (it.state !== 'installed') {
            const b = button('download', action, () => this.install(it),
                it.state === 'new' ? ['suggested-action'] : ['flat']);
            b.name = `install-${it.type}-${it.id}`;
            row.add_suffix(b);
        }
        const facts = [];
        if (it.type === 'flow') {
            facts.push(['Start it', `/do-flow ${M.flowWord(it.name)} <TICKET>`]);
            facts.push(['Stages', it.stages.join(', ')]);
            if (it.skills?.length)
                facts.push(['Skills', it.skills.join(', ')]);
        } else if (it.type === 'stage') {
            facts.push(['Skill', it.skill || 'none']);
            facts.push(['Human gate', it.gate ? 'yes' : 'no']);
        } else {
            facts.push(['Files', (it.files ?? []).join(', ')]);
        }
        facts.push(['ID', it.id]);
        for (const [k, v] of facts) {
            const r = new Adw.ActionRow({title: esc(k), subtitle: esc(v), subtitle_selectable: true});
            r.add_css_class('property');
            row.add_row(r);
        }
        return row;
    }

    async install(it, replace = false) {
        this.toast(`Installing ${it.type} ${it.id}…`);
        try {
            const r = await M.install(it.type, it.id, replace);
            if (!r.ok && r.conflicts) {
                const d = new Adw.AlertDialog({heading: 'Overwrite your changes?', body: r.error});
                d.add_response('cancel', 'Cancel');
                d.add_response('replace', 'Overwrite');
                d.set_response_appearance('replace', Adw.ResponseAppearance.DESTRUCTIVE);
                d.connect('response', (_d, resp) => {
                    if (resp === 'replace')
                        this.install(it, true);
                });
                this._present(d);
                return;
            }
            this.toast(r.text);
        } catch (e) {
            this.toast(e.message);
        }
        this.reload();
    }

    _readmePage() {
        const {page: p, body, header} = page('README');
        this._reloadButton(header);
        if (!this._data) {
            this._notLoaded(body);
            return p;
        }
        const tv = new Gtk.TextView({editable: false, cursor_visible: false, wrap_mode: Gtk.WrapMode.WORD_CHAR,
            top_margin: 14, bottom_margin: 14, left_margin: 16, right_margin: 16, css_classes: ['tp-code', 'card']});
        tv.buffer.text = this._data.readme || 'This repository has no README.md.';
        body.append(tv);
        body.append(button('external', 'Open the repository in the browser', () =>
            new Gtk.UriLauncher({uri: this._data.repo.url}).launch(this._opts.window, null, null)));
        return p;
    }

    // ---- settings ----
    _settingsPage() {
        const {page: p, body} = page('Settings');
        const cfg = this._cfg ?? {gitlab_url: 'https://gitlab.com', project: '', branch: 'master', has_token: false};
        const repo = new Adw.PreferencesGroup({title: 'GitLab repository',
            description: 'The marketplace is a GitLab repository with the folders profiles/, stages/ and skills/. ' +
                'Publish pushes a branch, opens a merge request and merges it into the branch.'});
        const save = async values => {
            try {
                this._cfg = await M.setConfig(values);
                this.toast('Saved');
            } catch (e) {
                this.toast(e.message);
                return;
            }
            this.reload();
        };
        for (const [key, title] of [['gitlab_url', 'GitLab address'], ['project', 'Project (group/name)'],
            ['branch', 'Branch']]) {
            const row = new Adw.EntryRow({title, text: cfg[key] ?? '', show_apply_button: true});
            row.name = `market-${key}`;
            row.connect('apply', () => save({[key]: row.text}));
            repo.add(row);
        }
        body.append(repo);
        const tok = new Adw.PreferencesGroup({title: 'Access token',
            description: 'A GitLab personal access token with the "api" scope, from a user with Developer ' +
                'access to the project. It is saved in your settings file, which only you can read.'});
        const token = new Adw.PasswordEntryRow({title: cfg.has_token ? 'New token (a token is saved)' : 'Token',
            show_apply_button: true});
        token.name = 'market-token';
        token.connect('apply', () => {
            if (token.text.trim())
                save({token: token.text.trim()});
            token.text = '';
        });
        tok.add(token);
        if (cfg.has_token) {
            const rm = new Adw.ActionRow({title: 'Remove the saved token'});
            rm.add_suffix(button('trash', 'Remove', () => save({token: ''})));
            tok.add(rm);
        }
        body.append(tok);
        return p;
    }

    // ---- publish ----
    _publish(type, id, title) {
        if (!this._cfg?.has_token) {
            this.toast('Add your GitLab token in Marketplace > Settings first.');
            this._opts.showMarket?.('settings');
            return;
        }
        const entry = new Gtk.Entry({placeholder_text: 'What changed (the commit message)', activates_default: true});
        const d = new Adw.AlertDialog({heading: `Publish ${title}?`, extra_child: entry,
            body: `This pushes the ${type} to ${this._cfg.project} on ${this._cfg.branch} (a merge request that is ` +
                'merged at once).' + (type === 'flow' ? ' Its stages and their skills go with it.' : '')});
        d.add_response('cancel', 'Cancel');
        d.add_response('publish', 'Publish');
        d.set_response_appearance('publish', Adw.ResponseAppearance.SUGGESTED);
        d.set_default_response('publish');
        d.connect('response', async (_d, resp) => {
            if (resp !== 'publish')
                return;
            this.toast(`Publishing ${title}…`);
            try {
                const r = await M.publish(type, id, entry.text);
                this.toast(r.text);
            } catch (e) {
                this.toast(e.message);
            }
            this.reload();
        });
        this._present(d);
    }

    shareProfile(id) {
        const p = this._store.profile(id);
        if (p)
            this._publish('flow', id, `the flow "${p.name}"`);
    }

    shareStage(id) {
        const st = this._store.stage(id);
        if (st)
            this._publish('stage', id, `the stage "${st.name}"`);
    }

    shareSkill(skillMdPath) {
        const name = GLib.path_get_basename(GLib.path_get_dirname(skillMdPath));
        this._publish('skill', name, `the skill ${name}`);
    }
});
