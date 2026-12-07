// The flow profiles: read, change and save flows.json. No GTK code here.
//
// flows.json (the MCP server reads the same file):
//   default_profile  the profile that do-ticket uses when the human names none
//   skill_dirs       more folders to look for skills in
//   stages           {id: {name, icon, description, skill, skill_path, gate, instructions, source}}
//   profiles         {id: {name, description, stages: [stage id, ...], source}}   (the order of the flow)
//   source           only for items from a marketplace: {server, type, name, version, stage}
//
// A stage is in the library once. Many profiles can use it. A change to a stage
// changes it in all profiles.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {hasIcon} from './icon-data.js';

export const ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const MAX_STAGES = 30;
const decoder = new TextDecoder();

export function flowsPath() {
    return GLib.getenv('TICKET_PROGRESS_FLOWS') ||
        GLib.build_filenamev([GLib.get_user_config_dir(), 'ticket-progress', 'flows.json']);
}

// default-flows.json is installed next to the app files (a copy of mcp/default-flows.json).
export function defaultFlowsPath() {
    const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
    return GLib.build_filenamev([here, 'default-flows.json']);
}

function text(value, limit) {
    return typeof value === 'string' ? value.trim().slice(0, limit) : '';
}

// Where a stage or a profile came from, when it came from a marketplace. Else null.
export function cleanSource(src) {
    if (!src || typeof src !== 'object' || typeof src.server !== 'string' || typeof src.name !== 'string' ||
        !['flow', 'stage'].includes(src.type) || !Number.isInteger(src.version))
        return null;
    const out = {server: src.server.slice(0, 300), type: src.type, name: src.name.slice(0, 64), version: src.version};
    if (typeof src.stage === 'string')
        out.stage = src.stage.slice(0, 64);
    return out;
}

function withSource(obj, src) {
    const clean = cleanSource(src);
    if (clean)
        obj.source = clean;
    return obj;
}

// Keep the valid parts only. Unlike the server, keep a profile with no stages:
// the human can be in the middle of an edit. The server ignores empty profiles.
export function normalize(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw))
        throw new Error('flows.json is not a JSON object');
    const stages = {};
    for (const [id, st] of Object.entries(raw.stages ?? {})) {
        if (!ID_RE.test(id) || !st || typeof st !== 'object')
            continue;
        const name = text(st.name, 80);
        if (!name)
            continue;
        stages[id] = withSource({
            name,
            icon: hasIcon(st.icon) ? st.icon : 'sparkle',
            description: text(st.description, 300),
            skill: text(st.skill, 200),
            skill_path: text(st.skill_path, 1000),
            gate: st.gate === true,
            instructions: text(st.instructions, 8000),
        }, st.source);
    }
    const profiles = {};
    for (const [id, pr] of Object.entries(raw.profiles ?? {})) {
        if (!ID_RE.test(id) || !pr || typeof pr !== 'object')
            continue;
        profiles[id] = withSource({
            name: text(pr.name, 80) || id,
            description: text(pr.description, 300),
            stages: (Array.isArray(pr.stages) ? pr.stages : []).filter(s => Object.hasOwn(stages, s)).slice(0, MAX_STAGES),
        }, pr.source);
    }
    let def = raw.default_profile;
    if (!Object.hasOwn(profiles, def))
        def = Object.keys(profiles)[0] ?? '';
    const skillDirs = (Array.isArray(raw.skill_dirs) ? raw.skill_dirs : [])
        .filter(d => typeof d === 'string' && GLib.path_is_absolute(d)).slice(0, 50);
    return {version: 1, default_profile: def, skill_dirs: skillDirs, stages, profiles};
}

// A new ID from a name: "Grill me!" -> "grill-me", "grill-me-2" when it is taken.
export function makeId(name, taken) {
    const base = (String(name).toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '').slice(0, 56)) || 'item';
    let id = base;
    for (let i = 2; taken.has(id); i++)
        id = `${base}-${i}`;
    return id;
}

// A good first icon for a new stage, from its name or its skill.
export function guessIcon(...texts) {
    const rules = [
        [/hardware|bench|hil|board|flash|firmware/, 'chip'],
        [/grill|requirement|interview|question|clarif/, 'requirements'],
        [/jira|ticket|issue|triage/, 'ticket'],
        [/plan|spec|design|architect|prd/, 'plan'],
        [/tdd|test|spec-check|qa/, 'test'],
        [/review|critique|verif/, 'review'],
        [/lint|check|build|static|analy|size/, 'checks'],
        [/\bci\b|pipeline/, 'pipeline'],
        [/merge|\bmr\b|\bpr\b|pull request/, 'merge'],
        [/bug|debug|diagnos/, 'bug'],
        [/doc|readme|comment|write/, 'doc'],
        [/secur|safety|misra|guard/, 'lock'],
        [/release|deploy|ship/, 'rocket'],
        [/hand.?over|approve|done|finish/, 'flag'],
        [/implement|code|refactor|fix/, 'implement'],
        [/research|explore|search/, 'eye'],
    ];
    // The name first: a description often names other stages ("after the requirements").
    for (const t of texts.map(x => String(x ?? '').toLowerCase())) {
        const hit = rules.find(([re]) => re.test(t));
        if (hit)
            return hit[1];
    }
    return 'sparkle';
}

export class FlowStore {
    // onChange(store) is called after each change, and when another program changes the file.
    constructor(onChange) {
        this._onChange = onChange;
        this._path = flowsPath();
        this._lastText = null;
        this.problem = '';
        this.load();
        try {
            this._monitor = Gio.File.new_for_path(this._path).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, null);
            this._monitor.connect('changed', () => {
                const before = this._lastText;
                if (this._readText(this._path) !== before) {
                    this.load();
                    this._onChange?.(this);
                }
            });
        } catch (e) {
            console.error(`Ticket Progress: cannot watch ${this._path}: ${e.message}`);
        }
    }

    get path() {
        return this._path;
    }

    destroy() {
        this._monitor?.cancel();
        this._monitor = null;
        this._onChange = null;
    }

    _readText(path) {
        try {
            const [, bytes] = GLib.file_get_contents(path);
            return decoder.decode(bytes);
        } catch {
            return null;
        }
    }

    // The user file, else the default file. `fromDefault` = the user file does not exist yet.
    load() {
        this.problem = '';
        const own = this._readText(this._path);
        this._lastText = own;
        if (own !== null) {
            try {
                this.data = normalize(JSON.parse(own));
                this.fromDefault = false;
                return;
            } catch (e) {
                this.problem = `${this._path} cannot be read (${e.message}). The default flows are shown. ` +
                    'A change in the app replaces the file.';
            }
        }
        const def = this._readText(defaultFlowsPath());
        try {
            this.data = normalize(JSON.parse(def ?? '{}'));
        } catch {
            this.data = normalize({});
        }
        this.fromDefault = true;
    }

    // Many changes, one save (and one onChange) at the end.
    batch(fn) {
        this._batch = (this._batch ?? 0) + 1;
        try {
            return fn();
        } finally {
            this._batch -= 1;
            if (!this._batch && this._dirty) {
                this._dirty = false;
                this.save();
            }
        }
    }

    save() {
        if (this._batch) {
            this._dirty = true;
            return;
        }
        const json = `${JSON.stringify(this.data, null, 1)}\n`;
        GLib.mkdir_with_parents(GLib.path_get_dirname(this._path), 0o700);
        this._lastText = json;
        GLib.file_set_contents(this._path, json);  // writes a temp file, then renames it
        this.fromDefault = false;
        this.problem = '';
        this._onChange?.(this);
    }

    // ---- profiles ----
    get defaultProfile() {
        return this.data.default_profile;
    }

    profileIds() {
        return Object.keys(this.data.profiles);
    }

    profile(id) {
        return this.data.profiles[id] ?? null;
    }

    // extra: {description, source, id (the wanted ID; another ID when it is taken)}
    addProfile(name = 'New flow', stages = [], extra = {}) {
        const taken = new Set(this.profileIds());
        const id = extra.id && ID_RE.test(extra.id) && !taken.has(extra.id) ? extra.id : makeId(extra.id || name, taken);
        this.data.profiles[id] = withSource({name: text(name, 80) || id, description: text(extra.description, 300),
            stages: stages.filter(s => this.stage(s)).slice(0, MAX_STAGES)}, extra.source);
        if (!this.data.default_profile)
            this.data.default_profile = id;
        this.save();
        return id;
    }

    duplicateProfile(id) {
        const p = this.profile(id);
        return p ? this.addProfile(`${p.name} copy`, [...p.stages]) : null;
    }

    deleteProfile(id) {
        if (!this.profile(id) || this.profileIds().length <= 1)
            return false;
        delete this.data.profiles[id];
        if (this.data.default_profile === id)
            this.data.default_profile = this.profileIds()[0];
        this.save();
        return true;
    }

    updateProfile(id, fields) {
        const p = this.profile(id);
        if (!p)
            return;
        if (typeof fields.name === 'string' && fields.name.trim())
            p.name = fields.name.trim().slice(0, 80);
        if (typeof fields.description === 'string')
            p.description = fields.description.trim().slice(0, 300);
        if (Array.isArray(fields.stages))
            p.stages = fields.stages.filter(s => this.stage(s)).slice(0, MAX_STAGES);
        if (fields.source !== undefined) {
            delete p.source;
            withSource(p, fields.source);
        }
        this.save();
    }

    setDefault(id) {
        if (this.profile(id)) {
            this.data.default_profile = id;
            this.save();
        }
    }

    // Move the stage at index `from` so that it is at index `to` (the index after the move).
    moveStage(profileId, from, to) {
        const list = this.profile(profileId)?.stages;
        if (!list || from < 0 || from >= list.length)
            return false;
        to = Math.max(0, Math.min(list.length - 1, to));
        if (from === to)
            return false;
        const [item] = list.splice(from, 1);
        list.splice(to, 0, item);
        this.save();
        return true;
    }

    addStageToProfile(profileId, stageId, index = -1) {
        const list = this.profile(profileId)?.stages;
        if (!list || !this.stage(stageId) || list.length >= MAX_STAGES)
            return false;
        list.splice(index < 0 ? list.length : index, 0, stageId);
        this.save();
        return true;
    }

    removeStageAt(profileId, index) {
        const list = this.profile(profileId)?.stages;
        if (!list || index < 0 || index >= list.length)
            return;
        list.splice(index, 1);
        this.save();
    }

    // ---- stages ----
    stageIds() {
        return Object.keys(this.data.stages);
    }

    stage(id) {
        return this.data.stages[id] ?? null;
    }

    // Create (id = null) or change a stage. Returns its ID. wantedId: the ID for a new
    // stage (another ID when it is taken). A change keeps the source when fields has none.
    saveStage(id, fields, wantedId = '') {
        const name = text(fields.name, 80);
        if (!name)
            throw new Error('A stage must have a name.');
        if (!id) {
            const taken = new Set(this.stageIds());
            id = wantedId && ID_RE.test(wantedId) && !taken.has(wantedId) ? wantedId : makeId(wantedId || name, taken);
        }
        const source = fields.source !== undefined ? fields.source : this.data.stages[id]?.source;
        this.data.stages[id] = withSource({
            name,
            icon: hasIcon(fields.icon) ? fields.icon : 'sparkle',
            description: text(fields.description, 300),
            skill: text(fields.skill, 200),
            skill_path: text(fields.skill_path, 1000),
            gate: fields.gate === true,
            instructions: text(fields.instructions, 8000),
        }, source);
        this.save();
        return id;
    }

    // The profiles that use a stage.
    usage(stageId) {
        return this.profileIds().filter(p => this.profile(p).stages.includes(stageId));
    }

    deleteStage(id) {
        if (!this.stage(id))
            return;
        delete this.data.stages[id];
        for (const p of Object.values(this.data.profiles))
            p.stages = p.stages.filter(s => s !== id);
        this.save();
    }

    // ---- skill folders ----
    get skillDirs() {
        return this.data.skill_dirs;
    }

    addSkillDir(path) {
        if (!GLib.path_is_absolute(path) || this.data.skill_dirs.includes(path))
            return;
        this.data.skill_dirs.push(path);
        this.save();
    }

    removeSkillDir(path) {
        this.data.skill_dirs = this.data.skill_dirs.filter(d => d !== path);
        this.save();
    }
}
