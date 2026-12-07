// The "Marketplace" tab of the Flows window: browse, read, install and share flows, stages
// and skills. The HTTP and install code is in market.js.
import Adw from 'gi://Adw?version=1';
import Gdk from 'gi://Gdk?version=4.0';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gtk from 'gi://Gtk?version=4.0';

import {hasIcon} from './icon-data.js';
import * as M from './market.js';
import {findSkills} from './skills.js';
import {hbox, img, lbl} from './ui.js';

const esc = s => GLib.markup_escape_text(String(s ?? ''), -1);
const tilde = p => (String(p).startsWith(`${GLib.get_home_dir()}/`) ? `~${String(p).slice(GLib.get_home_dir().length)}` : String(p));

export const MARKET_CSS = `
.tp-tag-ok { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: @success_color; border: 1px solid alpha(@success_color, 0.6); }
.tp-tag-new { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: @accent_color; border: 1px solid alpha(@accent_color, 0.6); }
.tp-tag-dim { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  opacity: 0.6; border: 1px solid alpha(currentColor, 0.4); }
.tp-code { font-size: 0.9em; }
.tp-hero-icon { border-radius: 22px; padding: 16px; background: alpha(@accent_color, 0.12); }
.tp-sha { font-family: monospace; font-size: 0.85em; }
`;

const TYPE_ICON = {flow: 'steps', stage: 'sparkle', skill: 'skill'};
const TYPE_LABEL = {flow: 'flow', stage: 'stage', skill: 'skill'};
const CATEGORIES = [
    {id: 'flow', title: 'Flows', icon: 'steps'},
    {id: 'stage', title: 'Stages', icon: 'sparkle'},
    {id: 'skill', title: 'Skills', icon: 'skill'},
    {id: 'mine', title: 'My uploads', icon: 'upload'},
    {id: 'account', title: 'Account', icon: 'key'},
];
const SORTS = [['popular', 'Popular'], ['new', 'New'], ['name', 'Name']];

function itemIcon(item) {
    return item.type === 'stage' && hasIcon(item.icon) ? item.icon : TYPE_ICON[item.type];
}

function tag(text, cls) {
    const t = lbl(text, [cls]);
    t.valign = Gtk.Align.CENTER;
    return t;
}

function date(ts) {
    return GLib.DateTime.new_from_unix_local(Math.floor(ts)).format('%e %b %Y').trim();
}

function plural(n, word) {
    return `${n} ${word}${n === 1 ? '' : 's'}`;
}

// "by alice · version 2 · 3 stages · 5 installs"
function facts(item) {
    const parts = [`by ${item.owner}`, `version ${item.version}`];
    if (item.type === 'flow' && item.info?.stages)
        parts.push(plural(item.info.stages, 'stage'));
    if (item.type === 'stage' && item.info?.skill)
        parts.push(`skill ${item.info.skill}`);
    if (item.type === 'skill' && item.info?.files)
        parts.push(plural(item.info.files, 'file'));
    parts.push(plural(item.downloads ?? 0, 'install'));
    return parts.join(' · ');
}

function codeView(textIn, maxHeight = 420) {
    const tv = new Gtk.TextView({editable: false, cursor_visible: false, monospace: true,
        wrap_mode: Gtk.WrapMode.WORD_CHAR, top_margin: 10, bottom_margin: 10, left_margin: 12, right_margin: 12,
        css_classes: ['tp-code']});
    tv.buffer.text = textIn;
    // About 20 px for each line (long lines wrap), plus the margins.
    const lines = textIn.split('\n').reduce((n, l) => n + Math.max(1, Math.ceil(l.length / 90)), 0);
    return new Gtk.ScrolledWindow({child: tv, min_content_height: Math.min(maxHeight, lines * 20 + 24),
        hscrollbar_policy: Gtk.PolicyType.NEVER, css_classes: ['card']});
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

// A page in the content navigation: header bar, scrolled body in a clamp.
function page(title, tagName = '') {
    const body = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 22,
        margin_top: 20, margin_bottom: 32, margin_start: 12, margin_end: 12});
    const view = new Adw.ToolbarView();
    const header = new Adw.HeaderBar();
    view.add_top_bar(header);
    view.set_content(new Gtk.ScrolledWindow({child: new Adw.Clamp({maximum_size: 820, child: body}),
        vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
    return {page: new Adw.NavigationPage({title, tag: tagName || null, child: view}), body, header};
}

// ---------------------------------------------------------------------------
// A list to choose one local item (a profile or a stage) to share
// ---------------------------------------------------------------------------
const ChooseDialog = GObject.registerClass(
class ChooseDialog extends Adw.Dialog {
    _init(title, entries, onPick) {
        super._init({title, content_width: 480, content_height: 560});
        const view = new Adw.ToolbarView();
        view.add_top_bar(new Adw.HeaderBar());
        const list = new Gtk.ListBox({css_classes: ['boxed-list'], selection_mode: Gtk.SelectionMode.NONE,
            margin_top: 12, margin_bottom: 12, margin_start: 12, margin_end: 12, valign: Gtk.Align.START});
        for (const e of entries) {
            const row = new Adw.ActionRow({title: esc(e.title), subtitle: esc(e.subtitle), subtitle_lines: 2,
                activatable: true});
            row.add_prefix(img(e.icon, 'active', 28));
            row.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
            row.connect('activated', () => {
                this.close();
                onPick(e.value);
            });
            list.append(row);
        }
        view.set_content(new Gtk.ScrolledWindow({child: list, vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
        this.set_child(view);
    }
});

// ---------------------------------------------------------------------------
// Share (upload) one item. A dry run checks the name and shows the skill links first.
// spec: {type, title, icon, name, nameFixed, content, files, skipped, error}
// ---------------------------------------------------------------------------
const UploadDialog = GObject.registerClass(
class UploadDialog extends Adw.Dialog {
    _init(market, spec, onDone) {
        super._init({title: `Share a ${TYPE_LABEL[spec.type]}`, content_width: 600, content_height: 720});
        this._market = market;
        this._spec = spec;
        this._onDone = onDone;
        this._result = null;

        const view = new Adw.ToolbarView();
        const header = new Adw.HeaderBar({show_start_title_buttons: false, show_end_title_buttons: false});
        const cancel = new Gtk.Button({label: 'Cancel'});
        cancel.connect('clicked', () => this.close());
        header.pack_start(cancel);
        this._share = new Gtk.Button({label: 'Share', css_classes: ['suggested-action'], sensitive: false});
        this._share.connect('clicked', () => this._upload());
        header.pack_end(this._share);
        view.add_top_bar(header);

        const body = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 20,
            margin_top: 18, margin_bottom: 24, margin_start: 18, margin_end: 18});
        const icon = img(spec.icon, 'active', 48);
        icon.add_css_class('tp-hero-icon');
        icon.halign = Gtk.Align.CENTER;
        body.append(icon);
        const title = lbl(spec.title, ['title-2']);
        title.halign = Gtk.Align.CENTER;
        body.append(title);

        const names = new Adw.PreferencesGroup({title: 'On the marketplace',
            description: `Server: ${esc(market.client?.url ?? '')}`});
        this._name = new Adw.EntryRow({title: 'Name (a-z, 0-9 and -)', text: spec.name, editable: !spec.nameFixed});
        this._name.connect('changed', () => this._later());
        names.add(this._name);
        this._notes = new Adw.EntryRow({title: 'What is new in this version (optional)'});
        names.add(this._notes);
        body.append(names);

        this._check = new Adw.PreferencesGroup({title: 'Check'});
        body.append(this._check);

        if (spec.type === 'skill') {
            const files = new Adw.PreferencesGroup({title: `Files  ${spec.files?.length ?? 0}`,
                description: 'All people who can reach the marketplace can read these files. ' +
                    'Make sure that they contain no secrets.'});
            for (const f of spec.files ?? [])
                files.add(new Adw.ActionRow({title: esc(f)}));
            for (const s of spec.skipped ?? [])
                files.add(noteRow(s.path, `Not shared: ${s.why}`, 'lock', 'muted'));
            body.append(files);
        }
        view.set_content(new Gtk.ScrolledWindow({child: body, vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
        this.set_child(view);
        this.connect('closed', () => {
            if (this._timer)
                GLib.source_remove(this._timer);
            this._timer = 0;
        });
        this._dryRun();
    }

    _later() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._share.sensitive = false;
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 400, () => {
            this._timer = 0;
            this._dryRun();
            return GLib.SOURCE_REMOVE;
        });
    }

    _clearCheck() {
        for (const row of this._checkRows ?? [])
            this._check.remove(row);
        this._checkRows = [];
    }

    _addCheck(row) {
        this._check.add(row);
        this._checkRows.push(row);
    }

    async _dryRun() {
        const gen = this._gen = (this._gen ?? 0) + 1;
        const spec = this._spec;
        const name = this._name.text.trim();
        this._share.sensitive = false;
        this._clearCheck();
        if (spec.error) {
            this._addCheck(noteRow('This cannot be shared', spec.error, 'warn', 'failed'));
            return;
        }
        if (!M.NAME_RE.test(name)) {
            this._addCheck(noteRow('Choose a name', 'Use 1 to 64 characters: a-z, 0-9 and "-".', 'info', 'muted'));
            return;
        }
        let res;
        try {
            res = await this._market.client.upload(spec.type, name, spec.content, '', true);
        } catch (e) {
            if (gen === this._gen)
                this._addCheck(noteRow('The server does not accept it', e.message, 'warn', 'failed'));
            return;
        }
        if (gen !== this._gen)
            return;
        this._result = res;
        if (res.unchanged) {
            this._addCheck(noteRow('No change', `Version ${res.version} on the marketplace has the same content.`,
                'check', 'done'));
        } else {
            this._addCheck(noteRow(res.new_item ? `New ${spec.type}: ${name}` : `New version ${res.version} of your ${spec.type}`,
                res.new_item ? 'The name is free. You own it after the upload.' : 'People who installed it see an update.',
                'check', 'done'));
        }
        for (const s of res.requires?.skills ?? []) {
            this._addCheck(noteRow(`Skill ${s.name}: version ${s.version} by ${s.owner}`,
                `It installs with this ${spec.type}. This version is pinned: a later change to the skill does not change it.`,
                'skill', 'active'));
        }
        const local = res.requires?.external?.length ? findSkills(this._market.projectDirs()) : [];
        for (const ext of res.requires?.external ?? []) {
            const mine = !ext.includes(':') && local.find(s => s.name === ext);
            const row = noteRow(`Skill ${ext} is not on the marketplace`, mine
                ? 'Share it first, so that it installs with this item.'
                : 'People must install it themselves. Without it, Claude uses only the stage instructions.',
            'warn', 'waiting');
            if (mine) {
                row.add_suffix(button('upload', 'Share it first', () => this._market.shareSkill(mine.path, () => this._dryRun(), this)));
            }
            this._addCheck(row);
        }
        this._share.sensitive = !res.unchanged;
    }

    async _upload() {
        const spec = this._spec;
        const name = this._name.text.trim();
        this._share.sensitive = false;
        try {
            const res = await this._market.client.upload(spec.type, name, spec.content, this._notes.text.trim());
            this._market.toast(`Shared: ${spec.type} ${name}, version ${res.version}`);
            this.close();
            this._onDone?.(res);
        } catch (e) {
            this._clearCheck();
            this._addCheck(noteRow('The upload failed', e.message, 'warn', 'failed'));
            this._share.sensitive = true;
        }
    }
});

// ---------------------------------------------------------------------------
// The tab
// ---------------------------------------------------------------------------
export const MarketView = GObject.registerClass(
class MarketView extends Adw.Bin {
    // opts: {window, store, switcher(), projectDirs(), toast(text, action), openProfile(id), pickSkill(onPick)}
    _init(opts) {
        super._init();
        this._opts = opts;
        this._store = opts.store;
        this._cfg = M.loadConfig();
        this._info = null;
        this._infoError = '';
        this._makeClient();

        this._split = new Adw.NavigationSplitView({min_sidebar_width: 290, max_sidebar_width: 340});
        this.set_child(this._split);

        const side = new Adw.ToolbarView();
        side.add_top_bar(new Adw.HeaderBar({title_widget: opts.switcher()}));
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL});
        this._rows = new Map();
        this._lists = [];
        const section = (title, ids) => {
            const l = lbl(title, ['caption-heading', 'dim-label']);
            l.margin_start = 18;
            l.margin_top = 12;
            box.append(l);
            const list = new Gtk.ListBox({css_classes: ['navigation-sidebar']});
            for (const id of ids) {
                const cat = CATEGORIES.find(c => c.id === id);
                const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2, hexpand: true});
                texts.append(lbl(cat.title, ['heading']));
                const sub = lbl('', ['caption', 'dim-label']);
                texts.append(sub);
                const row = new Gtk.ListBoxRow({child: hbox(12, img(cat.icon, 'active', 24), texts)});
                row.get_child().margin_top = row.get_child().margin_bottom = 6;
                row._id = id;
                row._sub = sub;
                list.append(row);
                this._rows.set(id, row);
            }
            list.connect('row-selected', (_l, row) => {
                if (!row || this._building)
                    return;
                for (const other of this._lists) {
                    if (other !== list)
                        other.unselect_all();
                }
                this.show(row._id);
            });
            this._lists.push(list);
            box.append(list);
        };
        section('BROWSE', ['flow', 'stage', 'skill']);
        section('YOU', ['mine', 'account']);
        this._serverLabel = lbl('', ['caption', 'dim-label'], {wrap: true});
        this._serverLabel.margin_start = this._serverLabel.margin_end = 18;
        this._serverLabel.margin_top = 18;
        box.append(this._serverLabel);
        side.set_content(new Gtk.ScrolledWindow({child: box, vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
        this._split.set_sidebar(new Adw.NavigationPage({title: 'Marketplace', child: side}));

        this._nav = new Adw.NavigationView();
        this._split.set_content(new Adw.NavigationPage({title: 'Marketplace', child: this._nav}));
        this._category = null;
        this.show('flow');
        this.reload();
    }

    get client() {
        return this._client;
    }

    projectDirs() {
        return this._opts.projectDirs();
    }

    toast(text, action = null) {
        this._opts.toast(text, action);
    }

    // The last dialog is kept for the UI tests.
    _present(dialog, parent = null) {
        this.lastDialog = dialog;
        dialog.present(parent ?? this._opts.window);
    }

    _makeClient() {
        try {
            this._client = new M.MarketClient(this._cfg);
            this._clientError = '';
        } catch (e) {
            this._client = null;
            this._clientError = e.message;
        }
    }

    _select(id) {
        this._building = true;
        try {
            for (const list of this._lists) {
                const row = [...this._rows.values()].find(r => r._id === id && r.get_parent() === list);
                if (row)
                    list.select_row(row);
                else
                    list.unselect_all();
            }
        } finally {
            this._building = false;
        }
    }

    // Server info for the sidebar, then the page again.
    async reload() {
        this._info = null;
        this._infoError = this._clientError;
        if (this._client) {
            try {
                this._info = await this._client.info();
            } catch (e) {
                this._infoError = e.message;
            }
        }
        const counts = this._info?.counts ?? {};
        for (const [id, row] of this._rows) {
            if (counts[id] !== undefined)
                row._sub.label = plural(counts[id], id);
            else if (id === 'mine')
                row._sub.label = this._cfg.token ? 'What you shared' : 'Share your flows';
            else if (id === 'account')
                row._sub.label = this._cfg.token ? `Signed in: ${this._cfg.user || 'yes'}` : 'Not signed in';
            else
                row._sub.label = this._info ? '' : 'Not connected';
        }
        this._serverLabel.label = this._info
            ? `${this._info.name}\n${this._client.url}`
            : `Not connected: ${this._infoError}`;
        this.show(this._category ?? 'flow', true);
    }

    // Show a category: flow, stage, skill, mine or account.
    show(id, keepStack = false) {
        if (keepStack && this._nav.get_visible_page() !== this._nav.get_navigation_stack().get_item(0)) {
            this._category = id;
            return;
        }
        this._category = id;
        this._select(id);
        let p;
        if (id === 'account')
            p = this._accountPage();
        else if (id === 'mine')
            p = this._minePage();
        else
            p = this._browsePage(id);
        this._nav.replace([p]);
        this._split.show_content = true;
    }

    _notConnected(body) {
        const status = new Adw.StatusPage({icon_name: 'network-offline-symbolic', title: 'Not connected',
            description: esc(this._infoError || 'Set the server address in Account.')});
        status.set_child(button('key', 'Account', () => this.show('account'), ['pill']));
        body.append(status);
    }

    // ---- browse ----
    _reloadButton(header) {
        const reload = new Gtk.Button({icon_name: 'view-refresh-symbolic', tooltip_text: 'Load again'});
        reload.connect('clicked', () => this.reload());
        header.pack_start(reload);
    }

    _browsePage(type) {
        const cat = CATEGORIES.find(c => c.id === type);
        const {page: p, body, header} = page(cat.title);
        this._reloadButton(header);
        if (!this._client || (!this._info && this._infoError)) {
            this._notConnected(body);
            return p;
        }
        const search = new Gtk.SearchEntry({placeholder_text: `Search ${cat.title.toLowerCase()}`, hexpand: true,
            text: this._query ?? ''});
        const sort = Gtk.DropDown.new_from_strings(SORTS.map(s => s[1]));
        sort.selected = Math.max(0, SORTS.findIndex(s => s[0] === (this._sort ?? 'popular')));
        sort.tooltip_text = 'Sort';
        body.append(hbox(8, search, sort));
        const list = new Gtk.ListBox({css_classes: ['boxed-list'], selection_mode: Gtk.SelectionMode.NONE});
        const placeholder = lbl('Loading…', ['dim-label'], {wrap: true});
        placeholder.margin_top = placeholder.margin_bottom = 24;
        placeholder.halign = Gtk.Align.CENTER;
        list.set_placeholder(placeholder);
        body.append(list);
        const load = async () => {
            const gen = this._loadGen = (this._loadGen ?? 0) + 1;
            this._query = search.text;
            this._sort = SORTS[sort.selected][0];
            placeholder.label = 'Loading…';
            let data;
            try {
                data = await this._client.list({type, q: this._query, sort: this._sort});
            } catch (e) {
                if (gen === this._loadGen) {
                    list.remove_all();
                    placeholder.label = `Cannot load: ${e.message}`;
                }
                return;
            }
            if (gen !== this._loadGen)
                return;
            list.remove_all();
            placeholder.label = this._query ? 'Nothing found.' : `No ${cat.title.toLowerCase()} yet. Share one in "My uploads".`;
            for (const item of data.items)
                list.append(this._itemRow(item));
        };
        search.connect('search-changed', load);
        sort.connect('notify::selected', load);
        load();
        return p;
    }

    _itemRow(item, {mine = false} = {}) {
        const row = new Adw.ActionRow({title: esc(item.title || item.name),
            subtitle: esc([item.description, mine ? `${item.type} ${item.name} · version ${item.version} · ` +
                `${plural(item.downloads, 'install')}` : facts(item)].filter(Boolean).join('\n')),
            subtitle_lines: 3, activatable: !item.removed});
        row.add_prefix(img(itemIcon(item), item.removed ? 'muted' : 'active', 32));
        const have = M.installedVersion(this._store, this._client.url, item.type, item.name);
        if (item.removed)
            row.add_suffix(tag('HIDDEN', 'tp-tag-dim'));
        else if (have === item.version)
            row.add_suffix(tag('INSTALLED', 'tp-tag-ok'));
        else if (have)
            row.add_suffix(tag('UPDATE', 'tp-tag-new'));
        if (item.type === 'flow' && item.info?.gates)
            row.add_suffix(tag(`HUMAN ×${item.info.gates}`, 'tp-tag'));
        if (item.type === 'stage' && item.info?.gate)
            row.add_suffix(tag('HUMAN', 'tp-tag'));
        if (item.type === 'skill' && item.info?.user_invoked)
            row.add_suffix(tag('USER-INVOKED', 'tp-tag'));
        if (!item.removed) {
            row.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
            row.connect('activated', () => this.openItem(item.type, item.name));
        }
        return row;
    }

    // ---- one item ----
    // version: a fixed version (a pinned skill), else the latest version.
    async openItem(type, name, version = null) {
        const {page: p, body} = page(name, `item-${type}-${name}`);
        const spinner = Adw.Spinner ? new Adw.Spinner() : new Gtk.Spinner({spinning: true});
        spinner.set_size_request(32, 32);
        spinner.halign = Gtk.Align.CENTER;
        body.append(spinner);
        if (version === null && this._nav.find_page(`item-${type}-${name}`))
            this._nav.pop_to_tag(`item-${type}-${name}`);
        else
            this._nav.push(p);
        let item;
        let v;
        try {
            item = await this._client.item(type, name);
            v = version === null || version === item.version
                ? M.verifyVersion(item.latest, type, name)
                : await this._client.version(type, name, version);
        } catch (e) {
            body.remove(spinner);
            body.append(new Adw.StatusPage({icon_name: 'dialog-warning-symbolic', title: 'Cannot show this item',
                description: esc(e.message)}));
            return;
        }
        body.remove(spinner);
        p.title = v.title || name;
        this._fillItem(body, item, v, () => {
            let child;
            while ((child = body.get_first_child()))
                body.remove(child);
            this._fillItem(body, item, v, null);
        });
    }

    _fillItem(body, item, v, refresh) {
        const type = item.type;
        const have = M.installedVersion(this._store, this._client.url, type, item.name);
        const latest = v.version === item.version;

        // Head: icon, title, facts, the install button
        const icon = img(itemIcon(v), 'active', 56);
        icon.add_css_class('tp-hero-icon');
        const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 4, hexpand: true, valign: Gtk.Align.CENTER});
        texts.append(lbl(v.title || item.name, ['title-1'], {wrap: true}));
        texts.append(lbl(`${type[0].toUpperCase()}${type.slice(1)} ${item.name} · ${facts({...item, version: v.version, info: v.info})}`,
            ['dim-label'], {wrap: true}));
        texts.append(lbl(`Updated ${date(item.updated)}${latest ? '' : `  ·  this is version ${v.version}, the latest is ${item.version}`}`,
            ['caption', 'dim-label'], {wrap: true}));
        const head = hbox(18, icon, texts);
        let label = 'Install';
        if (have === v.version)
            label = 'Install again';
        else if (have)
            label = `Update to version ${v.version}`;
        const install = button('download', label, () => this._install(type, item.name, v.version, refresh),
            have === v.version ? ['pill'] : ['pill', 'suggested-action']);
        head.append(install);
        body.append(head);
        if (have)
            body.append(lbl(`Installed: version ${have}`, ['caption', 'dim-label']));

        if (v.description) {
            const about = new Adw.PreferencesGroup({title: 'About'});
            const text = lbl(v.description, [], {wrap: true, selectable: true});
            text.margin_top = text.margin_bottom = 12;
            text.margin_start = text.margin_end = 14;
            const card = new Gtk.Box({css_classes: ['card']});
            card.append(text);
            about.add(card);
            body.append(about);
        }
        const warn = new Adw.PreferencesGroup();
        warn.add(noteRow('Read it before you install it',
            'Claude follows skills and stage instructions with your permissions. A bad text can make Claude do bad things.',
            'eye', 'waiting'));
        body.append(warn);

        const content = v.content;
        if (type === 'flow') {
            const g = new Adw.PreferencesGroup({title: `Stages  ${content.stages.length}`,
                description: 'Claude does them from top to bottom. Click a stage to read its instructions.'});
            content.stages.forEach((s, i) => {
                const row = new Adw.ExpanderRow({title: esc(s.name),
                    subtitle: esc([s.description, s.skill ? `skill: ${s.skill}` : ''].filter(Boolean).join('\n'))});
                row.add_prefix(img(hasIcon(s.icon) ? s.icon : 'sparkle', 'active', 28));
                row.add_prefix(lbl(`${i + 1}`, ['tp-stage-num']));
                if (s.gate)
                    row.add_suffix(tag('HUMAN', 'tp-tag'));
                const inner = lbl(s.instructions || 'No instructions.', s.instructions ? [] : ['dim-label'],
                    {wrap: true, selectable: true});
                inner.margin_top = inner.margin_bottom = 10;
                inner.margin_start = inner.margin_end = 14;
                row.add_row(new Gtk.ListBoxRow({child: inner, activatable: false}));
                g.add(row);
            });
            body.append(g);
        } else if (type === 'stage') {
            const s = content.stage;
            const g = new Adw.PreferencesGroup({title: 'Stage'});
            const skillRow = new Adw.ActionRow({title: 'Skill', subtitle: esc(s.skill || 'none (instructions only)'),
                css_classes: ['property']});
            g.add(skillRow);
            g.add(new Adw.ActionRow({title: 'Human gate', css_classes: ['property'],
                subtitle: s.gate ? 'yes: Claude stops and waits for your approval' : 'no'}));
            body.append(g);
            const ig = new Adw.PreferencesGroup({title: 'Instructions'});
            ig.add(codeView(s.instructions || '(none)', 320));
            body.append(ig);
        } else {
            const files = content.files;
            const g = new Adw.PreferencesGroup({title: `Files  ${files.length}`});
            for (const f of files) {
                const size = f.text !== undefined ? new TextEncoder().encode(f.text).length : GLib.base64_decode(f.base64).length;
                g.add(new Adw.ActionRow({title: esc(f.path),
                    subtitle: `${f.text !== undefined ? 'text' : 'binary'}, ${size} bytes`}));
            }
            body.append(g);
            const md = new Adw.PreferencesGroup({title: 'SKILL.md'});
            md.add(codeView(files.find(f => f.path === 'SKILL.md')?.text ?? ''));
            body.append(md);
            const others = files.filter(f => f.path !== 'SKILL.md' && f.text !== undefined);
            for (const f of others.slice(0, 10)) {
                const og = new Adw.PreferencesGroup({title: esc(f.path)});
                og.add(codeView(f.text, 260));
                body.append(og);
            }
            if (v.info?.user_invoked) {
                const ui = new Adw.PreferencesGroup();
                ui.add(noteRow('User-invoked skill', 'The Skill tool cannot start it. A stage that uses it gives Claude ' +
                    'the path of SKILL.md, and Claude reads the file.', 'info', 'active'));
                body.append(ui);
            }
        }

        const req = v.requires ?? {skills: [], external: []};
        if (req.skills.length || req.external.length) {
            const g = new Adw.PreferencesGroup({title: 'Skills that it needs'});
            for (const s of req.skills) {
                const row = new Adw.ActionRow({title: esc(s.name), activatable: true,
                    subtitle: esc(`version ${s.version} by ${s.owner}. It installs with this ${type}. Click to read it.`)});
                row.add_prefix(img('skill', 'active', 26));
                row.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
                row.connect('activated', () => this.openItem('skill', s.name, s.version));
                g.add(row);
            }
            for (const e of req.external) {
                g.add(noteRow(e, 'Not on this marketplace. Install it yourself, or Claude uses only the stage instructions.',
                    'warn', 'waiting'));
            }
            body.append(g);
        }

        const vg = new Adw.PreferencesGroup({title: 'Versions'});
        for (const x of item.versions.slice(0, 10)) {
            const row = new Adw.ActionRow({title: `Version ${x.version}${x.version === v.version ? '  (shown)' : ''}`,
                subtitle: esc([date(x.created), x.notes].filter(Boolean).join(' · ')), activatable: x.version !== v.version});
            if (x.version !== v.version)
                row.connect('activated', () => this.openItem(type, item.name, x.version));
            vg.add(row);
        }
        body.append(vg);

        const check = new Adw.PreferencesGroup({title: 'Check',
            description: 'The app checks this SHA-256 before it installs. It shows that the content did not change ' +
                'after the upload. It does not show that the content is safe.'});
        const sha = new Adw.ActionRow({title: 'SHA-256', subtitle: v.sha256, subtitle_selectable: true});
        sha.add_css_class('property');
        check.add(sha);
        body.append(check);

        if (this._cfg.user && item.owner === this._cfg.user) {
            const own = new Adw.PreferencesGroup({title: 'Your item'});
            const rm = new Adw.ActionRow({title: 'Remove from the marketplace',
                subtitle: 'It is hidden. Flows that pin a version of it can still install that version.'});
            rm.add_suffix(button('trash', 'Remove', () => this._confirmRemove(item), ['destructive-action']));
            own.add(rm);
            body.append(own);
        }
    }

    async _install(type, name, version, refresh) {
        let plan;
        try {
            plan = await M.planInstall(this._client, this._store, type, name, version);
        } catch (e) {
            this.toast(`Cannot install: ${e.message}`);
            return;
        }
        const c = plan.main.content;
        const lines = [];
        if (type === 'flow') {
            lines.push(plan.profile
                ? `Updates your profile "${this._store.profile(plan.profile)?.name}" and its ${c.stages.length} stages.`
                : `Adds the profile "${c.profile.name}" with ${c.stages.length} stages.`);
        } else if (type === 'stage') {
            lines.push(plan.stage ? `Updates the stage "${c.stage.name}" in your library.` : `Adds the stage "${c.stage.name}" to your library.`);
        }
        const conflicts = plan.skills.filter(s => s.state === 'conflict');
        for (const s of plan.skills) {
            const where = tilde(s.path);
            lines.push({
                new: `Skill ${s.name} version ${s.version} by ${s.owner}: new, in ${where}.`,
                update: `Skill ${s.name}: update to version ${s.version} (the old files go to the backups).`,
                same: `Skill ${s.name} version ${s.version}: already installed.`,
                conflict: `Skill ${s.name}: ${where} is your own skill. "Install" keeps it. ` +
                    `"Replace" puts version ${s.version} by ${s.owner} there and moves your folder to the backups.`,
            }[s.state]);
        }
        if (plan.external.length)
            lines.push(`Not on the marketplace (install them yourself): ${plan.external.join(', ')}.`);
        const dialog = new Adw.AlertDialog({heading: `Install ${TYPE_LABEL[type]} "${plan.main.title || name}"?`,
            body: lines.join('\n\n')});
        dialog.add_response('cancel', 'Cancel');
        if (conflicts.length) {
            dialog.add_response('replace', 'Replace');
            dialog.set_response_appearance('replace', Adw.ResponseAppearance.DESTRUCTIVE);
        }
        dialog.add_response('install', 'Install');
        dialog.set_response_appearance('install', Adw.ResponseAppearance.SUGGESTED);
        dialog.set_default_response('install');
        dialog.set_close_response('cancel');
        dialog.connect('response', async (_d, r) => {
            if (!['install', 'replace'].includes(r) || this._installing)
                return;
            this._installing = true;
            try {
                const res = await M.runInstall(this._client, this._store, plan, {replaceConflicts: r === 'replace'});
                if (type === 'flow')
                    this.toast(`Installed the flow "${c.profile.name}"`, ['Open', () => this._opts.openProfile(res.profile)]);
                else if (type === 'stage')
                    this.toast(`Installed the stage "${c.stage.name}" in your library`, ['Open', () => this._opts.openProfile('')]);
                else
                    this.toast(`Installed the skill ${name} in ${tilde(res.skillPaths.get(name) ?? '')}`);
                refresh?.();
            } catch (e) {
                this.toast(`The install failed: ${e.message}`);
            } finally {
                this._installing = false;
            }
        });
        this._present(dialog);
    }

    _confirmRemove(item) {
        const dialog = new Adw.AlertDialog({heading: `Remove ${item.type} "${item.name}"?`,
            body: 'People cannot find it any more. Flows that pin a version of it can still install that version. ' +
                'You keep the name: upload it again to show it again.'});
        dialog.add_response('cancel', 'Cancel');
        dialog.add_response('remove', 'Remove');
        dialog.set_response_appearance('remove', Adw.ResponseAppearance.DESTRUCTIVE);
        dialog.connect('response', async (_d, r) => {
            if (r !== 'remove')
                return;
            try {
                await this._client.remove(item.type, item.name);
                this.toast(`Removed ${item.type} ${item.name}`);
                this.reload();
                this.show(this._category);
            } catch (e) {
                this.toast(`Cannot remove: ${e.message}`);
            }
        });
        this._present(dialog);
    }

    // ---- my uploads ----
    _minePage() {
        const {page: p, body, header} = page('My uploads');
        this._reloadButton(header);
        if (!this._cfg.token) {
            const status = new Adw.StatusPage({icon_name: 'system-users-symbolic', title: 'Share your flows',
                description: 'Make an account on the marketplace. Then you can share flows, stages and skills.'});
            status.set_child(button('key', 'Account', () => this.show('account'), ['pill', 'suggested-action']));
            body.append(status);
            return p;
        }
        const g = new Adw.PreferencesGroup({title: 'Share',
            description: 'Share a flow profile, a stage of your library, or a skill. A new upload with the same name is a new version.'});
        const buttons = new Gtk.Box({spacing: 8, homogeneous: true});
        for (const b of [button('steps', 'A flow…', () => this.chooseProfile()),
            button('sparkle', 'A stage…', () => this.chooseStage()),
            button('skill', 'A skill…', () => this.chooseSkill())]) {
            b.add_css_class('card');
            b.get_child().halign = Gtk.Align.CENTER;
            b.set_size_request(-1, 52);
            buttons.append(b);
        }
        body.append(g);
        body.append(buttons);

        const list = new Gtk.ListBox({css_classes: ['boxed-list'], selection_mode: Gtk.SelectionMode.NONE});
        const ph = lbl('Loading…', ['dim-label']);
        ph.margin_top = ph.margin_bottom = 24;
        ph.halign = Gtk.Align.CENTER;
        list.set_placeholder(ph);
        const mine = new Adw.PreferencesGroup({title: 'What you shared'});
        body.append(mine);
        body.append(list);
        (async () => {
            try {
                const me = await this._client.me();
                ph.label = 'Nothing yet.';
                for (const item of me.items)
                    list.append(this._itemRow(item, {mine: true}));
            } catch (e) {
                ph.label = `Cannot load: ${e.message}`;
            }
        })();
        return p;
    }

    // ---- share ----
    chooseProfile() {
        const s = this._store;
        this._present(new ChooseDialog('Share a flow', s.profileIds().map(id => ({
            icon: 'steps', title: s.profile(id).name, value: id,
            subtitle: `${plural(s.profile(id).stages.length, 'stage')} · ${s.profile(id).description}`,
        })), id => this.shareProfile(id)));
    }

    chooseStage() {
        const s = this._store;
        this._present(new ChooseDialog('Share a stage', s.stageIds().map(id => ({
            icon: s.stage(id).icon, title: s.stage(id).name, value: id,
            subtitle: [s.stage(id).description, s.stage(id).skill ? `skill: ${s.stage(id).skill}` : ''].filter(Boolean).join(' · '),
        })), id => this.shareStage(id)));
    }

    chooseSkill() {
        this._opts.pickSkill(skill => this.shareSkill(skill.path));
    }

    _canShare(parent) {
        if (this._client && this._cfg.token)
            return true;
        const d = new Adw.AlertDialog({heading: 'Make an account first',
            body: 'To share, you need an account on the marketplace (Marketplace tab, Account).'});
        d.add_response('cancel', 'Cancel');
        d.add_response('account', 'Account');
        d.set_response_appearance('account', Adw.ResponseAppearance.SUGGESTED);
        d.connect('response', (_d, r) => {
            if (r === 'account')
                this._opts.showMarket('account');
        });
        this._present(d, parent);
        return false;
    }

    shareProfile(id, parent = null) {
        const p = this._store.profile(id);
        if (!p || !this._canShare(parent))
            return;
        this._present(new UploadDialog(this, {type: 'flow', title: p.name, icon: 'steps',
            name: p.source?.server === this._client.url ? p.source.name : M.marketName(id),
            content: M.flowContent(this._store, id),
            error: p.stages.length ? '' : 'The profile has no stages.'}, () => this.reload())
            , parent);
    }

    shareStage(id, parent = null) {
        const st = this._store.stage(id);
        if (!st || !this._canShare(parent))
            return;
        this._present(new UploadDialog(this, {type: 'stage', title: st.name, icon: st.icon,
            name: st.source?.type === 'stage' && st.source.server === this._client.url ? st.source.name : M.marketName(id),
            content: M.stageContent(this._store, id)}, () => this.reload())
            , parent);
    }

    shareSkill(skillMdPath, onDone = null, parent = null) {
        if (!this._canShare(parent))
            return;
        const r = M.readSkillFolder(skillMdPath);
        this._present(new UploadDialog(this, {type: 'skill', title: r.name || tilde(skillMdPath), icon: 'skill', name: r.name,
            nameFixed: true, content: r.content, files: r.files, skipped: r.skipped, error: r.error},
        res => {
            onDone?.(res);
            this.reload();
        }), parent);
    }

    // ---- account ----
    _accountPage() {
        const {page: p, body} = page('Account');
        const server = new Adw.PreferencesGroup({title: 'Server',
            description: 'The address of the marketplace server. Ask your team for it. ' +
                'Start your own with: python3 marketplace/marketplace_server.py serve'});
        const address = new Adw.EntryRow({title: 'Address', text: this._cfg.url, show_apply_button: true});
        address.connect('apply', () => {
            let url;
            try {
                url = M.normalizeUrl(address.text);
            } catch (e) {
                this.toast(e.message);
                return;
            }
            if (url !== this._cfg.url) {
                const signedIn = !!this._cfg.token;
                this._cfg = {url, user: '', token: ''};
                M.saveConfig(this._cfg);
                this._makeClient();
                if (signedIn)
                    this.toast('New server: you are signed out. Sign in on this server.');
            }
            this.reload();
        });
        server.add(address);
        if (this._info) {
            const mode = {open: 'anyone can make an account', invite: 'an invite code is necessary',
                closed: 'only the admin makes accounts'}[this._info.registration] ?? this._info.registration;
            const st = new Adw.ActionRow({title: esc(this._info.name),
                subtitle: esc(`Connected · version ${this._info.server_version} · accounts: ${mode}`)});
            st.add_prefix(img('check', 'done', 24));
            server.add(st);
        } else {
            server.add(noteRow('Not connected', this._infoError || 'No server address.', 'warn', 'failed'));
        }
        if (this._client && M.isInsecure(this._client.url)) {
            server.add(noteRow('No encryption', 'This address uses http. Your token goes over the network as plain text. ' +
                'For a shared server, use https.', 'lock', 'waiting'));
        }
        body.append(server);

        const acc = new Adw.PreferencesGroup({title: 'Account',
            description: `Your token is saved in ${esc(tilde(M.configPath()))}. Only you can read this file.`});
        if (this._cfg.token) {
            const row = new Adw.ActionRow({title: esc(`Signed in as ${this._cfg.user || '?'}`), subtitle: 'You can share flows, stages and skills.'});
            row.add_prefix(img('person', 'active', 26));
            row.add_suffix(button('copy', 'Copy token', () => {
                this.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(this._cfg.token));
                this.toast('Token copied. Keep it secret.');
            }));
            row.add_suffix(button('external', 'Sign out', () => this._signOut()));
            acc.add(row);
            body.append(acc);
            return p;
        }
        const reg = this._info?.registration;
        if (reg && reg !== 'closed') {
            const name = new Adw.EntryRow({title: 'User name (a-z, 0-9 and -)'});
            acc.add(name);
            let invite = null;
            if (reg === 'invite') {
                invite = new Adw.PasswordEntryRow({title: 'Invite code'});
                acc.add(invite);
            }
            const make = new Adw.ActionRow({title: 'Make an account', subtitle: 'The server gives you a token. The app saves it.'});
            make.add_suffix(button('plus', 'Make account', async () => {
                try {
                    const res = await this._client.register(name.text.trim().toLowerCase(), invite?.text ?? '');
                    this._cfg = {...this._cfg, user: res.name, token: res.token};
                    M.saveConfig(this._cfg);
                    this._makeClient();
                    this.toast(`Welcome, ${res.name}. You can share now.`);
                    this.reload();
                } catch (e) {
                    this.toast(e.message);
                }
            }, ['suggested-action']));
            acc.add(make);
        }
        const tok = new Adw.PasswordEntryRow({title: 'Or paste a token from the admin', show_apply_button: true});
        tok.connect('apply', async () => {
            const test = new M.MarketClient({url: this._cfg.url, token: tok.text.trim()});
            try {
                const me = await test.me();
                this._cfg = {...this._cfg, user: me.name, token: tok.text.trim()};
                M.saveConfig(this._cfg);
                this._makeClient();
                this.toast(`Signed in as ${me.name}`);
                this.reload();
            } catch (e) {
                this.toast(e.message);
            }
        });
        acc.add(tok);
        body.append(acc);
        return p;
    }

    _signOut() {
        const d = new Adw.AlertDialog({heading: 'Sign out?',
            body: 'The app forgets your token. Copy it first if you want to sign in again. ' +
                'Else the admin can give you a new token (user-token).'});
        d.add_response('cancel', 'Cancel');
        d.add_response('out', 'Sign out');
        d.set_response_appearance('out', Adw.ResponseAppearance.DESTRUCTIVE);
        d.connect('response', (_d, r) => {
            if (r !== 'out')
                return;
            this._cfg = {url: this._cfg.url, user: '', token: ''};
            M.saveConfig(this._cfg);
            this._makeClient();
            this.reload();
        });
        this._present(d);
    }
});
