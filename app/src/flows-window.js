// The flow editor: profiles (flows) on the left, the stages of one profile on the right.
// A second tab is the marketplace (market-view.js).
// Drag a stage to change the order. A stage has an icon, a name, a description, a skill
// that tells Claude how to do the stage, instructions, "human gate", and outputs: the results
// that need another way than "go on". Each profile selects where an output goes.
import Adw from 'gi://Adw?version=1';
import Gdk from 'gi://Gdk?version=4.0';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gtk from 'gi://Gtk?version=4.0';

import {STAGE_ICONS} from './icon-data.js';
import {MAX_OUTPUTS, MAX_ROUTE_MAX, DEFAULT_ROUTE_MAX} from './flowfiles.js';
import {FlowStore, MAX_STAGES, guessIcon, makeId} from './flows.js';
import {MARKET_CSS, MarketView} from './market-view.js';
import {findSkills, shortDescription, titleFromSkill} from './skills.js';
import {withRouteLines} from './route-lines.js';
import {gicon, hbox, img, lbl} from './ui.js';

const esc = s => GLib.markup_escape_text(String(s ?? ''), -1);
const tilde = p => (p.startsWith(`${GLib.get_home_dir()}/`) ? `~${p.slice(GLib.get_home_dir().length)}` : p);

export const CSS = `
.tp-stage-row { padding-top: 4px; padding-bottom: 4px; }
.tp-stage-num { font-weight: bold; font-feature-settings: "tnum"; min-width: 22px; opacity: 0.7; }
.tp-output-row { background: alpha(currentColor, 0.03); }
.tp-output-row .title { font-size: 0.93em; }
.tp-grip { opacity: 0.45; }
.tp-stage-row:hover .tp-grip { opacity: 0.9; }
.tp-drop-above { box-shadow: inset 0 3px 0 0 @accent_color; }
.tp-drop-below { box-shadow: inset 0 -3px 0 0 @accent_color; }
.tp-dragging { opacity: 0.35; }
.tp-stage-preview { border-radius: 18px; padding: 14px; background: alpha(@accent_color, 0.12); }
.tp-icon-choice { padding: 6px; border-radius: 10px; }
.tp-icon-choice.selected { background: alpha(@accent_color, 0.25); }
.tp-use { font-family: monospace; }
.tp-warn-text { color: @warning_color; }
.tp-default-star { color: @accent_color; }
.tp-tag { font-size: 0.7em; font-weight: bold; border-radius: 4px; padding: 1px 6px;
  color: @warning_color; border: 1px solid alpha(@warning_color, 0.6); }
`;

function tag(text, classes = ['tp-tag']) {
    const t = lbl(text, classes);
    t.valign = Gtk.Align.CENTER;
    return t;
}

function iconButton(iconName, tooltip, onClick, classes = ['flat']) {
    const b = new Gtk.Button({icon_name: iconName, tooltip_text: tooltip, css_classes: classes,
        valign: Gtk.Align.CENTER});
    b.connect('clicked', onClick);
    return b;
}

// A drop-down for a route: where an output goes. onPick(to) is called after a change.
function targetDropDown(choices, current, onPick) {
    const drop = Gtk.DropDown.new_from_strings(choices.map(c => c.label));
    drop.valign = Gtk.Align.CENTER;
    drop.tooltip_text = 'Where this flow goes when this happens';
    drop.selected = Math.max(0, choices.findIndex(c => c.to === current));
    drop.connect('notify::selected', () => onPick(choices[drop.selected].to));
    return drop;
}

// How many times one ticket can go back this way.
function maxDropDown(current, onPick) {
    const drop = Gtk.DropDown.new_from_strings(Array.from({length: MAX_ROUTE_MAX}, (_x, i) => `max ${i + 1}×`));
    drop.valign = Gtk.Align.CENTER;
    drop.tooltip_text = 'How many times one ticket can go back this way. Then Claude stops and asks you.';
    drop.selected = current - 1;
    drop.connect('notify::selected', () => onPick(drop.selected + 1));
    return drop;
}

// ---------------------------------------------------------------------------
// Skill picker
// ---------------------------------------------------------------------------
const SkillPicker = GObject.registerClass(
class SkillPicker extends Adw.Dialog {
    _init(store, projectDirs, onPick) {
        super._init({title: 'Choose a skill', content_width: 560, content_height: 640});
        this._store = store;
        this._projectDirs = projectDirs;
        this._onPick = onPick;

        const view = new Adw.ToolbarView();
        const header = new Adw.HeaderBar();
        const addFolder = new Gtk.Button({child: hbox(6, new Gtk.Image({icon_name: 'folder-new-symbolic'}), lbl('Add folder')),
            tooltip_text: 'Look for skills in a project or skills folder'});
        addFolder.connect('clicked', () => this._addFolder());
        header.pack_start(addFolder);
        view.add_top_bar(header);

        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 12,
            margin_top: 12, margin_bottom: 12, margin_start: 12, margin_end: 12});
        this._search = new Gtk.SearchEntry({placeholder_text: 'Search skills'});
        this._search.connect('search-changed', () => this._list.invalidate_filter());
        box.append(this._search);
        this._list = new Gtk.ListBox({css_classes: ['boxed-list'], selection_mode: Gtk.SelectionMode.NONE});
        this._list.set_filter_func(row => {
            const q = this._search.text.trim().toLowerCase();
            return !q || row._haystack.includes(q);
        });
        this._list.connect('row-activated', (_l, row) => {
            this.close();
            this._onPick(row._skill);
        });
        this._stack = new Gtk.Stack({vexpand: true});
        this._stack.add_named(new Gtk.ScrolledWindow({child: this._list, vexpand: true,
            hscrollbar_policy: Gtk.PolicyType.NEVER}), 'list');
        this._emptyPage = new Adw.StatusPage({icon_name: 'system-search-symbolic', title: 'No skills found'});
        this._stack.add_named(this._emptyPage, 'empty');
        box.append(this._stack);
        view.set_content(box);
        this.set_child(view);
        this._fill();
    }

    _dirs() {
        return [...this._projectDirs(), ...this._store.skillDirs];
    }

    _fill() {
        this._list.remove_all();
        const skills = findSkills(this._dirs());
        for (const s of skills) {
            const row = new Adw.ActionRow({
                title: esc(s.name),
                subtitle: esc(`${shortDescription(s.description) || 'No description'}\n${s.source} · ${tilde(s.path)}`),
                subtitle_lines: 3, activatable: true,
            });
            row.add_prefix(img(guessIcon(s.name, s.description), 'active', 28));
            if (s.userInvoked) {
                const t = tag('USER-INVOKED');
                t.tooltip_text = 'Only a person can start this skill. Claude reads its SKILL.md file instead.';
                row.add_suffix(t);
            }
            row.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
            row._skill = s;
            row._haystack = `${s.name} ${s.description} ${s.source}`.toLowerCase();
            this._list.append(row);
        }
        this._emptyPage.description = 'The app looks in ~/.claude/skills, the plugin skills, the ' +
            '.claude/skills folder of each project that has a ticket, and the folders that you add.' +
            (this._store.skillDirs.length ? `\n\nAdded folders: ${this._store.skillDirs.join(', ')}` : '');
        this._stack.visible_child_name = skills.length ? 'list' : 'empty';
    }

    _addFolder() {
        const dialog = new Gtk.FileDialog({title: 'Folder with skills (a project or a skills folder)'});
        dialog.select_folder(this.get_root(), null, (d, res) => {
            try {
                const path = d.select_folder_finish(res)?.get_path();
                if (path) {
                    this._store.addSkillDir(path);
                    this._fill();
                }
            } catch {
                // cancelled
            }
        });
    }
});

// ---------------------------------------------------------------------------
// Stage editor
// ---------------------------------------------------------------------------
const StageDialog = GObject.registerClass(
class StageDialog extends Adw.Dialog {
    // stageId = null: a new stage. preset: fields for a new stage (from a skill).
    // flow: {profileId, index}: the profile where the human edits the stage (index = the place
    // of the stage, or the number of stages for a new one). null in the stage library.
    // newOutput: start with a new empty output.
    _init(store, stageId, preset, projectDirs, onSaved, flow = null, newOutput = false) {
        const st = stageId ? store.stage(stageId) : null;
        super._init({title: st ? 'Edit stage' : 'New stage', content_width: 600, content_height: 760});
        this._store = store;
        this._stageId = stageId;
        this._projectDirs = projectDirs;
        this._onSaved = onSaved;
        this._flow = flow;
        const v = {name: '', icon: 'sparkle', description: '', skill: '', skill_path: '', gate: false,
            instructions: '', ...(st ?? {}), ...(preset ?? {})};
        this._icon = v.icon;
        this._skillPath = v.skill_path;
        this._userInvoked = !!preset?.userInvoked;

        const view = new Adw.ToolbarView();
        const header = new Adw.HeaderBar({show_end_title_buttons: false, show_start_title_buttons: false});
        const cancel = new Gtk.Button({label: 'Cancel'});
        cancel.connect('clicked', () => this.close());
        const save = new Gtk.Button({label: st ? 'Save' : 'Add', css_classes: ['suggested-action']});
        save.connect('clicked', () => this._save());
        header.pack_start(cancel);
        header.pack_end(save);
        view.add_top_bar(header);
        this._toasts = new Adw.ToastOverlay();

        const page = new Adw.PreferencesPage();

        // Preview: the icon and the name, as the panel shows them.
        const previewGroup = new Adw.PreferencesGroup();
        this._previewIcon = img(this._icon, 'active', 56);
        const previewBox = new Gtk.Box({css_classes: ['tp-stage-preview'], halign: Gtk.Align.CENTER});
        previewBox.append(this._previewIcon);
        previewGroup.add(previewBox);
        page.add(previewGroup);

        const main = new Adw.PreferencesGroup({title: 'Stage'});
        this._name = new Adw.EntryRow({title: 'Name', text: v.name});
        this._name.connect('changed', () => this._name.remove_css_class('error'));
        this._desc = new Adw.EntryRow({title: 'Short description', text: v.description});
        main.add(this._name);
        main.add(this._desc);

        const iconRow = new Adw.ActionRow({title: 'Icon', subtitle: 'Shown in the panel ring and in the app'});
        this._iconButton = new Gtk.MenuButton({child: img(this._icon, 'active', 24), valign: Gtk.Align.CENTER,
            tooltip_text: 'Choose an icon'});
        this._iconButton.set_popover(this._iconPopover());
        iconRow.add_suffix(this._iconButton);
        iconRow.activatable_widget = this._iconButton;
        main.add(iconRow);

        this._gate = new Adw.SwitchRow({title: 'Human gate',
            subtitle: 'Claude stops at this stage and waits for your approval', active: v.gate});
        main.add(this._gate);
        page.add(main);

        const skillGroup = new Adw.PreferencesGroup({title: 'Skill',
            description: 'The skill that holds how Claude does this stage. Claude starts it with the ' +
                'Skill tool. If it cannot, Claude reads the SKILL.md file.'});
        this._skill = new Adw.EntryRow({title: 'Skill name', text: v.skill});
        this._skill.connect('changed', () => {
            if (this._skill.text.trim() !== this._pickedName) {
                this._skillPath = '';
                this._userInvoked = false;
                this._syncSkill();
            }
        });
        this._pickedName = v.skill;
        const choose = new Gtk.Button({label: 'Choose…', valign: Gtk.Align.CENTER, css_classes: ['flat']});
        choose.connect('clicked', () => new SkillPicker(this._store, this._projectDirs, s => this._takeSkill(s)).present(this));
        this._skill.add_suffix(choose);
        skillGroup.add(this._skill);
        this._skillFile = new Adw.ActionRow({title: 'SKILL.md file', subtitle_selectable: true});
        this._skillFile.add_prefix(new Gtk.Image({icon_name: 'text-x-generic-symbolic'}));
        skillGroup.add(this._skillFile);
        page.add(skillGroup);

        const instGroup = new Adw.PreferencesGroup({title: 'Instructions',
            description: 'What Claude does in this stage, in addition to the skill. Write them when there is ' +
                'no skill, or to add the rules of this flow. To go to another stage, add a route below.'});
        this._instructions = new Gtk.TextView({wrap_mode: Gtk.WrapMode.WORD_CHAR, top_margin: 10, bottom_margin: 10,
            left_margin: 12, right_margin: 12, accepts_tab: false});
        this._instructions.buffer.text = v.instructions;
        const frame = new Gtk.Frame({child: new Gtk.ScrolledWindow({child: this._instructions, min_content_height: 170,
            hscrollbar_policy: Gtk.PolicyType.NEVER})});
        frame.add_css_class('view');
        instGroup.add(frame);
        page.add(instGroup);

        const flowName = flow ? store.profile(flow.profileId).name : '';
        this._outputGroup = new Adw.PreferencesGroup({title: 'Routing',
            description: 'What can happen in this stage that needs another way than the next stage, for example ' +
                '"Needs development" in a code review. ' + (flow
                ? `"Go to" is for the flow "${esc(flowName)}" only: each flow has its own.`
                : 'Open the stage in a flow to select where each case goes.')});
        const addLabel = lbl('Add route');
        addLabel.ellipsize = 0;   // the long description must not cut it
        const addOutput = new Gtk.Button({child: hbox(6, img('plus', 'active', 16), addLabel),
            css_classes: ['flat'], valign: Gtk.Align.CENTER});
        addOutput.connect('clicked', () => this._addOutput());
        this._addOutputButton = addOutput;
        this._outputGroup.set_header_suffix(addOutput);
        page.add(this._outputGroup);
        this._outputs = [];
        const routed = st && flow ? store.outputsAt(flow.profileId, flow.index) : st?.outputs ?? [];
        for (const o of routed)
            this._outputRow({...o});

        if (st) {
            const used = store.usage(stageId).map(p => store.profile(p).name);
            const info = new Adw.PreferencesGroup({description: used.length
                ? `This stage is in: ${used.join(', ')}. A change here changes it in all of them.`
                : 'No profile uses this stage.'});
            page.add(info);
        }

        this._toasts.set_child(page);
        view.set_content(this._toasts);
        this.set_child(view);
        this._syncSkill();
        this.set_focus(this._name);
        if (newOutput)
            this._addOutput();
    }

    _addOutput() {
        const out = this._outputRow({id: '', name: '', description: '', to: 'next', max: DEFAULT_ROUTE_MAX});
        out.row.expanded = true;
        // After the dialog is drawn, so that it scrolls to the new row.
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 300, () => {
            out.name.grab_focus();
            return GLib.SOURCE_REMOVE;
        });
    }

    // One output: its name, when it happens and where it goes in this flow.
    _outputRow(o) {
        const row = new Adw.ExpanderRow();
        const name = new Adw.EntryRow({title: 'If this happens, for example Needs development', text: o.name});
        const desc = new Adw.EntryRow({title: 'How does Claude know? (optional)', text: o.description});
        const out = {o, row, name, desc};
        const sync = () => {
            row.title = esc(name.text.trim() || 'New route');
            row.subtitle = esc(desc.text.trim());
        };
        name.connect('changed', () => {
            name.remove_css_class('error');
            sync();
        });
        desc.connect('changed', sync);
        sync();
        row.add_row(name);
        row.add_row(desc);
        if (this._flow) {
            const goes = new Adw.ActionRow({title: 'Go to', subtitle: esc(`In the flow "${
                this._store.profile(this._flow.profileId).name}"`)});
            const choices = this._store.routeChoices(this._flow.profileId, this._flow.index, o.to);
            const max = maxDropDown(o.max, n => (o.max = n));
            const isBack = () => /^[↩↻]/.test(choices.find(c => c.to === o.to)?.label ?? '');
            max.visible = isBack();
            goes.add_suffix(max);
            goes.add_suffix(targetDropDown(choices, o.to, to => {
                o.to = to;
                max.visible = isBack();
            }));
            row.add_row(goes);
        }
        row.add_suffix(iconButton('user-trash-symbolic', 'Delete this route', () => {
            this._outputs = this._outputs.filter(x => x !== out);
            this._outputGroup.remove(row);
            this._addOutputButton.sensitive = true;
        }));
        this._outputGroup.add(row);
        this._outputs.push(out);
        this._addOutputButton.sensitive = this._outputs.length < MAX_OUTPUTS;
        return out;
    }

    _iconPopover() {
        const flow = new Gtk.FlowBox({max_children_per_line: 7, min_children_per_line: 7,
            selection_mode: Gtk.SelectionMode.NONE, column_spacing: 4, row_spacing: 4,
            margin_top: 6, margin_bottom: 6, margin_start: 6, margin_end: 6});
        const popover = new Gtk.Popover({child: flow});
        this._iconChoices = [];
        for (const name of STAGE_ICONS) {
            const b = new Gtk.Button({child: img(name, 'active', 26), css_classes: ['flat', 'tp-icon-choice'],
                tooltip_text: name});
            if (name === this._icon)
                b.add_css_class('selected');
            b.connect('clicked', () => {
                this._setIcon(name);
                popover.popdown();
            });
            this._iconChoices.push([name, b]);
            flow.append(b);
        }
        return popover;
    }

    _setIcon(name) {
        this._icon = name;
        this._previewIcon.gicon = gicon(name, 'active');
        this._iconButton.set_child(img(name, 'active', 24));
        for (const [n, b] of this._iconChoices) {
            if (n === name)
                b.add_css_class('selected');
            else
                b.remove_css_class('selected');
        }
    }

    _takeSkill(s) {
        this._pickedName = s.name;
        this._skill.text = s.name;
        this._skillPath = s.path;
        this._userInvoked = s.userInvoked;
        if (!this._name.text.trim())
            this._name.text = titleFromSkill(s.name);
        if (!this._desc.text.trim())
            this._desc.text = shortDescription(s.description);
        if (this._icon === 'sparkle')
            this._setIcon(guessIcon(s.name, s.description));
        this._syncSkill();
    }

    _syncSkill() {
        const hasSkill = !!this._skill.text.trim();
        this._skillFile.visible = hasSkill;
        let sub = this._skillPath ? tilde(this._skillPath) : 'Not known. Claude finds the skill by its name.';
        if (this._userInvoked)
            sub += '\nThis skill is user-invoked: Claude cannot start it with the Skill tool, so Claude reads this file.';
        this._skillFile.subtitle = esc(sub);
    }

    _save() {
        const name = this._name.text.trim();
        if (!name) {
            this._name.add_css_class('error');
            this._toasts.add_toast(new Adw.Toast({title: 'Give the stage a name.'}));
            return;
        }
        const unnamed = this._outputs.find(x => !x.name.text.trim());
        if (unnamed) {
            unnamed.row.expanded = true;
            unnamed.name.add_css_class('error');
            this._toasts.add_toast(new Adw.Toast({title: 'Give each route a name, or delete it.'}));
            return;
        }
        // An output keeps its ID when its name changes: the routes of all flows use the ID.
        const taken = new Set(['next', ...this._outputs.map(x => x.o.id)]);
        for (const x of this._outputs) {
            x.o.id ||= makeId(x.name.text, taken);
            taken.add(x.o.id);
        }
        let id;
        try {
            id = this._store.batch(() => this._write(name));
        } catch (e) {
            this._toasts.add_toast(new Adw.Toast({title: `Cannot save: ${e.message}`}));
            return;
        }
        this.close();
        this._onSaved?.(id);
    }

    // Save the stage, add a new one to the flow, and save the routes of the flow.
    _write(name) {
        const id = this._store.saveStage(this._stageId, {
            name, icon: this._icon, description: this._desc.text, gate: this._gate.active,
            skill: this._skill.text, skill_path: this._skillPath,
            instructions: this._instructions.buffer.text,
            outputs: this._outputs.map(x => ({id: x.o.id, name: x.name.text, description: x.desc.text})),
        });
        if (this._flow) {
            if (!this._stageId)
                this._store.addStageToProfile(this._flow.profileId, id);
            for (const {o} of this._outputs)
                this._store.setRoute(this._flow.profileId, id, o.id, {to: o.to, max: o.max});
        }
        return id;
    }
});

// ---------------------------------------------------------------------------
// The flows window
// ---------------------------------------------------------------------------
export const FlowsWindow = GObject.registerClass(
class FlowsWindow extends Adw.Window {
    // projectDirs(): the folders of the projects of the tickets (to find project skills).
    _init(app, projectDirs = () => []) {
        super._init({application: app, title: 'Flows', default_width: 1080, default_height: 800});
        this._projectDirs = projectDirs;
        this._selected = null;   // profile ID, or '' for the stage library
        this._store = new FlowStore(() => this._refresh());

        const provider = new Gtk.CssProvider();
        provider.load_from_string(CSS + MARKET_CSS);
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION);

        this._toasts = new Adw.ToastOverlay();
        this._split = new Adw.NavigationSplitView({min_sidebar_width: 290, max_sidebar_width: 340});
        // Two tabs: the flows and the marketplace. Each sidebar has the tab switcher at the top.
        this._stack = new Adw.ViewStack();
        this._toasts.set_child(this._stack);
        this.set_content(this._toasts);
        const switcher = () => new Adw.ViewSwitcher({stack: this._stack, policy: Adw.ViewSwitcherPolicy.WIDE});

        // ---- sidebar: profiles, then the stage library ----
        const side = new Adw.ToolbarView();
        const sideHeader = new Adw.HeaderBar({title_widget: switcher()});
        const newProfile = new Gtk.Button({icon_name: 'list-add-symbolic', tooltip_text: 'New profile'});
        newProfile.connect('clicked', () => this._newProfile());
        sideHeader.pack_start(newProfile);
        side.add_top_bar(sideHeader);
        const sideBox = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL});
        sideBox.append(lbl('PROFILES', ['caption-heading', 'dim-label'], {}));
        sideBox.get_last_child().margin_start = 18;
        sideBox.get_last_child().margin_top = 12;
        this._profileList = new Gtk.ListBox({css_classes: ['navigation-sidebar']});
        this._profileList.connect('row-selected', (_l, row) => {
            if (row && !this._building) {
                this._libraryList.unselect_all();
                this._select(row._profileId);
            }
        });
        sideBox.append(this._profileList);
        sideBox.append(lbl('LIBRARY', ['caption-heading', 'dim-label']));
        sideBox.get_last_child().margin_start = 18;
        sideBox.get_last_child().margin_top = 12;
        this._libraryList = new Gtk.ListBox({css_classes: ['navigation-sidebar']});
        this._libraryRow = new Gtk.ListBoxRow();
        this._libraryList.append(this._libraryRow);
        this._libraryList.connect('row-selected', (_l, row) => {
            if (row && !this._building) {
                this._profileList.unselect_all();
                this._select('');
            }
        });
        sideBox.append(this._libraryList);
        side.set_content(new Gtk.ScrolledWindow({child: sideBox, vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER}));
        this._split.set_sidebar(new Adw.NavigationPage({title: 'Flows', child: side}));

        // ---- content ----
        const content = new Adw.ToolbarView();
        this._contentHeader = new Adw.HeaderBar();
        this._profileMenu = new Gtk.MenuButton({icon_name: 'view-more-symbolic', tooltip_text: 'Profile actions'});
        const menu = new Gio.Menu();
        menu.append('Use as default', 'flows.default');
        menu.append('Duplicate', 'flows.duplicate');
        menu.append('Delete', 'flows.delete');
        const shareMenu = new Gio.Menu();
        shareMenu.append('Share to marketplace…', 'flows.share');
        menu.append_section(null, shareMenu);
        const fileMenu = new Gio.Menu();
        fileMenu.append('Open the file', 'flows.open-file');
        fileMenu.append('Open the flows folder', 'flows.open-folder');
        menu.append_section(null, fileMenu);
        this._profileMenu.menu_model = menu;
        this._contentHeader.pack_end(this._profileMenu);
        content.add_top_bar(this._contentHeader);
        this._body = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 24,
            margin_top: 24, margin_bottom: 32, margin_start: 12, margin_end: 12});
        this._scroll = new Gtk.ScrolledWindow({child: new Adw.Clamp({maximum_size: 880, child: this._body}),
            vexpand: true, hscrollbar_policy: Gtk.PolicyType.NEVER});
        content.set_content(this._scroll);
        this._contentPage = new Adw.NavigationPage({title: 'Profile', child: content});
        this._split.set_content(this._contentPage);

        this._market = new MarketView({
            window: this,
            store: this._store,
            switcher,
            projectDirs: () => this._projectDirs(),
            toast: (text, action) => this._toast(text, action),
            openProfile: id => {
                this._stack.visible_child_name = 'flows';
                this.showProfile(id);
            },
            showMarket: category => this.showMarket(category),
            pickSkill: onPick => new SkillPicker(this._store, this._projectDirs, onPick).present(this),
        });
        this._stack.add_titled_with_icon(this._split, 'flows', 'Flows', 'view-list-bullet-symbolic');
        this._stack.add_titled_with_icon(this._market, 'market', 'Marketplace', 'system-software-install-symbolic');

        const group = new Gio.SimpleActionGroup();
        for (const [name, fn] of [
            ['default', () => this._store.setDefault(this._selected)],
            ['duplicate', () => this._select(this._store.duplicateProfile(this._selected))],
            ['delete', () => this._confirmDeleteProfile(this._selected)],
            ['new-stage', () => this._editStage(null, null)],
            ['stage-from-skill', () => this._stageFromSkill()],
            ['share', () => this._market.shareProfile(this._selected)],
            ['open-file', () => this._openPath(this._store.fileOf('profile', this._selected))],
            ['open-folder', () => this._openPath(this._store.path)],
        ]) {
            const a = new Gio.SimpleAction({name});
            a.connect('activate', fn);
            group.add_action(a);
        }
        this.insert_action_group('flows', group);
        this._actions = group;

        this.connect('close-request', () => {
            this._store.destroy();
            return false;
        });
        this._refresh();
    }

    // Show a profile ('' = the stage library).
    _select(id) {
        if (id === null || id === undefined)
            return;
        this._selected = id;
        this._refresh();
        this._split.show_content = true;
    }

    // action: [label, function] for a button in the toast.
    _toast(text, action = null) {
        const toast = new Adw.Toast({title: GLib.markup_escape_text(text, -1), timeout: action ? 6 : 4});
        if (action) {
            toast.button_label = action[0];
            toast.connect('button-clicked', action[1]);
        }
        this._toasts.add_toast(toast);
    }

    _refresh() {
        this._building = true;
        try {
            this._rebuild();
        } finally {
            this._building = false;
        }
    }

    _rebuild() {
        const store = this._store;
        if (this._selected === null || (this._selected && !store.profile(this._selected)))
            this._selected = store.defaultProfile || '';

        // Sidebar
        this._profileList.remove_all();
        for (const id of store.profileIds()) {
            const p = store.profile(id);
            const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2, hexpand: true});
            texts.append(lbl(p.name, ['heading']));
            texts.append(lbl(`${p.stages.length} stages${id === store.defaultProfile ? ' · default' : ''}`,
                ['caption', 'dim-label']));
            const box = hbox(12, img('steps', id === store.defaultProfile ? 'active' : 'muted', 24), texts);
            if (id === store.defaultProfile) {
                const star = new Gtk.Image({icon_name: 'starred-symbolic', css_classes: ['tp-default-star'],
                    tooltip_text: 'Default profile'});
                box.append(star);
            }
            box.margin_top = box.margin_bottom = 6;
            const row = new Gtk.ListBoxRow({child: box});
            row._profileId = id;
            this._profileList.append(row);
            if (id === this._selected)
                this._profileList.select_row(row);
        }
        const libTexts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2, hexpand: true});
        libTexts.append(lbl('Stages', ['heading']));
        libTexts.append(lbl(`${store.stageIds().length} stages`, ['caption', 'dim-label']));
        const libBox = hbox(12, img('sparkle', 'muted', 24), libTexts);
        libBox.margin_top = libBox.margin_bottom = 6;
        this._libraryRow.set_child(libBox);
        if (this._selected === '')
            this._libraryList.select_row(this._libraryRow);
        else
            this._libraryList.unselect_all();

        // Content
        const scroll = this._scroll.vadjustment.value;
        let child;
        while ((child = this._body.get_first_child()))
            this._body.remove(child);
        if (store.problem) {
            const banner = new Adw.Banner({title: store.problem, revealed: true});
            this._body.append(banner);
        }
        const isProfile = !!this._selected;
        this._profileMenu.visible = isProfile;
        for (const name of ['default', 'duplicate', 'delete', 'share'])
            this._actions.lookup_action(name).enabled = isProfile;
        if (isProfile) {
            this._actions.lookup_action('default').enabled = this._selected !== store.defaultProfile;
            this._actions.lookup_action('delete').enabled = store.profileIds().length > 1;
            this._contentPage.title = store.profile(this._selected).name;
            this._buildProfile(this._selected);
        } else {
            this._contentPage.title = 'Stage library';
            this._buildLibrary();
        }
        GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._scroll.vadjustment.value = scroll;
            return GLib.SOURCE_REMOVE;
        });
    }

    _buildProfile(id) {
        const store = this._store;
        const p = store.profile(id);

        const info = new Adw.PreferencesGroup({title: 'Profile'});
        const name = new Adw.EntryRow({title: 'Name', text: p.name, show_apply_button: true});
        name.connect('apply', () => store.updateProfile(id, {name: name.text}));
        const desc = new Adw.EntryRow({title: 'Description', text: p.description, show_apply_button: true});
        desc.connect('apply', () => store.updateProfile(id, {description: desc.text}));
        info.add(name);
        info.add(desc);
        const def = new Adw.SwitchRow({title: 'Default profile',
            subtitle: 'do-ticket uses this profile when you do not name a profile',
            active: id === store.defaultProfile});
        def.connect('notify::active', () => {
            if (def.active && id !== store.defaultProfile) {
                store.setDefault(id);
            } else if (!def.active && id === store.defaultProfile) {
                def.active = true;
                this._toast('Make another profile the default, then this one is not the default.');
            }
        });
        info.add(def);
        const command = `/do-ticket PROJ-123 profile ${id}`;
        const use = new Adw.ActionRow({title: 'Use it in Claude', subtitle: esc(command), subtitle_selectable: true});
        use.add_css_class('property');
        use.add_suffix(iconButton('edit-copy-symbolic', 'Copy', () => {
            this.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(command));
            this._toast('Copied');
        }));
        info.add(use);
        this._body.append(info);

        const stages = new Adw.PreferencesGroup({title: `Stages  ${p.stages.length}`,
            description: 'Claude does the stages from top to bottom. Drag a stage to change the order. ' +
                'Routing: below a stage, select where the flow goes when something happens.'});
        const add = new Gtk.MenuButton({child: hbox(6, img('plus', 'active', 16), lbl('Add stage')),
            css_classes: ['flat'], valign: Gtk.Align.CENTER});
        add.set_popover(this._addStagePopover(id));
        add.sensitive = p.stages.length < MAX_STAGES;
        stages.set_header_suffix(add);
        if (!p.stages.length) {
            const empty = new Adw.ActionRow({title: 'No stages yet',
                subtitle: 'Add a stage from the library, make a new stage, or make one from a skill.'});
            empty.add_prefix(img('sparkle', 'muted', 26));
            stages.add(empty);
        }
        const rows = [];
        const edges = [];
        p.stages.forEach((sid, index) => {
            rows.push(this._stageRow(id, sid, index, p.stages.length));
            stages.add(rows[index]);
            for (const o of store.outputsAt(id, index)) {
                const from = this._outputRow(id, sid, index, o);
                stages.add(from);
                if (o.kind !== 'next')
                    edges.push({from, index, o});
            }
        });
        this._body.append(withRouteLines(stages, edges.map(({from, index, o}) => (
            {from, to: o.n ? rows[o.n - 1] : null, a: index, b: o.n - 1, kind: o.kind}))));
    }

    // Below a stage: one output, and where it goes in this profile.
    _outputRow(profileId, sid, index, o) {
        const [icon, color] = {back: ['loops', 'waiting'], skip: ['external', 'active'],
            human: ['status-blocked', 'blocked']}[o.kind] ?? ['status-pending', 'muted'];
        const warning = o.over
            ? `Cannot skip "${this._store.stage(o.over).name}": Claude stops and asks you. Select another stage.` : '';
        const row = new Adw.ActionRow({title: esc(`If: ${o.name}`), subtitle: esc(warning || o.description),
            subtitle_lines: 2, css_classes: ['tp-output-row']});
        if (warning)
            row.add_css_class('tp-warn-text');
        const prefix = img(icon, color, 18);
        prefix.margin_start = 62;
        row.add_prefix(prefix);
        // Defer the save: it rebuilds the rows, and the drop-down must close first.
        const save = fields => GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._store.setRoute(profileId, sid, o.id, fields);
            return GLib.SOURCE_REMOVE;
        });
        if (o.kind === 'back')
            row.add_suffix(maxDropDown(o.max, max => save({max})));
        row.add_suffix(targetDropDown(this._store.routeChoices(profileId, index, o.to), o.to, to => save({to})));
        return row;
    }

    _stageText(st) {
        const parts = [st.description];
        if (st.skill)
            parts.push(`skill: ${st.skill}`);
        else if (st.instructions)
            parts.push('instructions only');
        if (st.source)
            parts[parts.length - 1] += ` · marketplace, version ${st.source.version}`;
        return parts.filter(Boolean).join('\n');
    }

    _stageRow(profileId, sid, index, count) {
        const st = this._store.stage(sid);
        const row = new Adw.ActionRow({title: esc(st.name), subtitle: esc(this._stageText(st)),
            subtitle_lines: 2, activatable: true, css_classes: ['tp-stage-row']});
        const grip = img('grip', 'muted', 20);
        grip.add_css_class('tp-grip');
        grip.tooltip_text = 'Drag to change the order';
        grip.set_cursor(Gdk.Cursor.new_from_name('grab', null));
        // add_prefix() puts each new widget first: the grip ends at the left edge.
        row.add_prefix(img(st.icon, 'active', 30));
        row.add_prefix(lbl(`${index + 1}`, ['tp-stage-num']));
        row.add_prefix(grip);
        if (st.gate)
            row.add_suffix(tag('HUMAN'));
        row.connect('activated', () => this._editStage(sid, null, profileId, index));

        // Row menu: the same moves as drag and drop, also for the keyboard.
        const actions = new Gio.SimpleActionGroup();
        const act = (name, fn, enabled = true) => {
            const a = new Gio.SimpleAction({name, enabled});
            a.connect('activate', fn);
            actions.add_action(a);
        };
        act('edit', () => this._editStage(sid, null, profileId, index));
        act('output', () => this._editStage(sid, null, profileId, index, true), st.outputs.length < MAX_OUTPUTS);
        act('up', () => this._store.moveStage(profileId, index, index - 1), index > 0);
        act('down', () => this._store.moveStage(profileId, index, index + 1), index < count - 1);
        act('top', () => this._store.moveStage(profileId, index, 0), index > 0);
        act('remove', () => this._store.removeStageAt(profileId, index));
        act('share', () => this._market.shareStage(sid));
        row.insert_action_group('stage', actions);
        const menu = new Gio.Menu();
        menu.append('Edit stage', 'stage.edit');
        menu.append('Add route…', 'stage.output');
        const move = new Gio.Menu();
        move.append('Move up', 'stage.up');
        move.append('Move down', 'stage.down');
        move.append('Move to top', 'stage.top');
        menu.append_section(null, move);
        const rm = new Gio.Menu();
        rm.append('Share to marketplace…', 'stage.share');
        rm.append('Remove from profile', 'stage.remove');
        menu.append_section(null, rm);
        row.add_suffix(new Gtk.MenuButton({icon_name: 'view-more-symbolic', menu_model: menu,
            css_classes: ['flat'], valign: Gtk.Align.CENTER, tooltip_text: 'Stage actions'}));

        // Drag and drop to change the order.
        const source = new Gtk.DragSource({actions: Gdk.DragAction.MOVE});
        source.connect('prepare', () => Gdk.ContentProvider.new_for_value(`${profileId}#${index}`));
        source.connect('drag-begin', (src, _drag) => {
            src.set_icon(Gtk.WidgetPaintable.new(row), row.get_width() / 2, row.get_height() / 2);
            row.add_css_class('tp-dragging');
        });
        source.connect('drag-end', () => row.remove_css_class('tp-dragging'));
        row.add_controller(source);

        const target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE);
        const above = y => y < row.get_height() / 2;
        const mark = y => {
            row.remove_css_class(above(y) ? 'tp-drop-below' : 'tp-drop-above');
            row.add_css_class(above(y) ? 'tp-drop-above' : 'tp-drop-below');
            return Gdk.DragAction.MOVE;
        };
        target.connect('enter', (_t, _x, y) => mark(y));
        target.connect('motion', (_t, _x, y) => mark(y));
        target.connect('leave', () => {
            row.remove_css_class('tp-drop-above');
            row.remove_css_class('tp-drop-below');
        });
        target.connect('drop', (_t, value, _x, y) => this._drop(profileId, value, index, above(y)));
        row.add_controller(target);
        row._drop = (value, before) => this._drop(profileId, value, index, before);
        return row;
    }

    // value "<profile>#<index>" dropped on the row at `index`, before or after it.
    _drop(profileId, value, index, before) {
        const m = /^(.*)#(\d+)$/.exec(String(value));
        if (!m || m[1] !== profileId)
            return false;
        const from = Number(m[2]);
        let to = before ? index : index + 1;
        if (from < to)
            to -= 1;
        // Defer: the drop handler must return before the rows are rebuilt.
        GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._store.moveStage(profileId, from, to);
            return GLib.SOURCE_REMOVE;
        });
        return true;
    }

    _addStagePopover(profileId) {
        const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2,
            margin_top: 6, margin_bottom: 6, margin_start: 6, margin_end: 6});
        const popover = new Gtk.Popover({child: box});
        const item = (iconName, color, title, subtitle, fn) => {
            const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, hexpand: true});
            texts.append(lbl(title, ['heading']));
            if (subtitle)
                texts.append(lbl(subtitle, ['caption', 'dim-label']));
            const b = new Gtk.Button({child: hbox(10, img(iconName, color, 22), texts), css_classes: ['flat']});
            b.connect('clicked', () => {
                popover.popdown();
                fn();
            });
            box.append(b);
        };
        item('plus', 'active', 'New stage…', 'Icon, name, description, skill', () =>
            this._editStage(null, null, profileId));
        item('sparkle', 'active', 'New stage from a skill…', 'Choose a skill, then change the details', () =>
            this._stageFromSkill(profileId));
        const ids = this._store.stageIds();
        if (ids.length) {
            box.append(new Gtk.Separator({margin_top: 4, margin_bottom: 4}));
            box.append(lbl('FROM THE LIBRARY', ['caption-heading', 'dim-label']));
            const list = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 2});
            const scroll = new Gtk.ScrolledWindow({child: list, propagate_natural_height: true,
                max_content_height: 380, hscrollbar_policy: Gtk.PolicyType.NEVER, min_content_width: 320});
            box.append(scroll);
            for (const sid of ids) {
                const st = this._store.stage(sid);
                const texts = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, hexpand: true});
                texts.append(lbl(st.name));
                if (st.description)
                    texts.append(lbl(st.description, ['caption', 'dim-label']));
                const b = new Gtk.Button({child: hbox(10, img(st.icon, 'muted', 22), texts), css_classes: ['flat']});
                b.connect('clicked', () => {
                    popover.popdown();
                    this._store.addStageToProfile(profileId, sid);
                });
                list.append(b);
            }
        }
        return popover;
    }

    _buildLibrary() {
        const store = this._store;
        const group = new Adw.PreferencesGroup({title: 'Stages',
            description: 'A stage can be in many profiles. A change to a stage changes it in all of them.'});
        const buttons = hbox(6);
        const n = new Gtk.Button({child: hbox(6, img('plus', 'active', 16), lbl('New stage')), css_classes: ['flat']});
        n.connect('clicked', () => this._editStage(null, null));
        const f = new Gtk.Button({child: hbox(6, img('sparkle', 'active', 16), lbl('From skill')), css_classes: ['flat']});
        f.connect('clicked', () => this._stageFromSkill());
        buttons.append(n);
        buttons.append(f);
        group.set_header_suffix(buttons);
        for (const sid of store.stageIds()) {
            const st = store.stage(sid);
            const used = store.usage(sid).map(p => store.profile(p).name);
            const row = new Adw.ActionRow({title: esc(st.name),
                subtitle: esc([this._stageText(st),
                    st.outputs.length ? `routing: ${st.outputs.map(o => o.name).join(', ')}` : '', used.length ? `in: ${used.join(', ')}` : 'not in a profile']
                    .filter(Boolean).join('\n')),
                subtitle_lines: 4, activatable: true});
            row.add_prefix(img(st.icon, used.length ? 'active' : 'muted', 30));
            if (st.gate)
                row.add_suffix(tag('HUMAN'));
            row.add_suffix(iconButton('send-to-symbolic', 'Share to marketplace', () => this._market.shareStage(sid)));
            row.add_suffix(iconButton('user-trash-symbolic', 'Delete stage', () => this._confirmDeleteStage(sid)));
            row.connect('activated', () => this._editStage(sid, null));
            group.add(row);
        }
        this._body.append(group);
    }

    // Open the stage editor. profileId, index: the stage in this profile (its outputs get
    // their targets there). A new stage goes to the end of the profile.
    _editStage(stageId, preset, profileId = null, index = null, newOutput = false) {
        const flow = profileId ? {profileId, index: index ?? this._store.profile(profileId).stages.length} : null;
        new StageDialog(this._store, stageId, preset, this._projectDirs, id => {
            this._toast(stageId ? 'Stage saved' : `Stage "${this._store.stage(id).name}" added`);
        }, flow, newOutput).present(this);
    }

    _stageFromSkill(addTo = null) {
        new SkillPicker(this._store, this._projectDirs, s => this._editStage(null, {
            name: titleFromSkill(s.name),
            description: shortDescription(s.description),
            icon: guessIcon(s.name, s.description),
            skill: s.name,
            skill_path: s.path,
            userInvoked: s.userInvoked,
        }, addTo)).present(this);
    }

    _newProfile() {
        this._select(this._store.addProfile('New flow'));
        this._toast('Profile added. Give it a name and add stages.');
    }

    // Open a flow file or the flows folder in the default app. Before the first change
    // there is no folder: make it from the flows that the app shows.
    _openPath(path) {
        if (!this._store.folderExists)
            this._store.save();
        try {
            new Gtk.FileLauncher({file: Gio.File.new_for_path(path)}).launch(this, null, null);
        } catch (e) {
            this._toast(`Cannot open ${path}: ${e.message}`);
        }
    }

    _confirmDeleteProfile(id) {
        const p = this._store.profile(id);
        if (!p)
            return;
        const dialog = new Adw.AlertDialog({heading: `Delete "${p.name}"?`,
            body: 'The stages stay in the library. Tickets that run with this profile keep their steps.'});
        dialog.add_response('cancel', 'Cancel');
        dialog.add_response('delete', 'Delete');
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE);
        dialog.connect('response', (_d, r) => {
            if (r === 'delete' && this._store.deleteProfile(id))
                this._selected = null;
            this._refresh();
        });
        dialog.present(this);
    }

    _confirmDeleteStage(sid) {
        const st = this._store.stage(sid);
        const used = this._store.usage(sid).map(p => this._store.profile(p).name);
        const dialog = new Adw.AlertDialog({heading: `Delete "${st.name}"?`,
            body: used.length ? `It is also removed from: ${used.join(', ')}.` : 'No profile uses it.'});
        dialog.add_response('cancel', 'Cancel');
        dialog.add_response('delete', 'Delete');
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE);
        dialog.connect('response', (_d, r) => {
            if (r === 'delete')
                this._store.deleteStage(sid);
        });
        dialog.present(this);
    }

    // The marketplace tab: flow, stage, skill, mine or account.
    showMarket(category = null) {
        this._stack.visible_child_name = 'market';
        if (category)
            this._market.show(category);
    }

    get market() {
        return this._market;
    }

    // For tests and for "ticket-progress --flows <profile>".
    showProfile(id) {
        this._stack.visible_child_name = 'flows';
        if (id === '' || this._store.profile(id))
            this._select(id);
    }
});
