// The flow profiles: read, change and save flows.json. No GTK code here.
//
// flows.json (the MCP server reads the same file):
//   default_profile  the profile that do-ticket uses when the human names none
//   skill_dirs       more folders to look for skills in
//   stages           {id: {name, icon, description, skill, skill_path, gate, instructions}}
//   profiles         {id: {name, description, stages: [stage id, ...]}}   (the order of the flow)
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
        stages[id] = {
            name,
            icon: hasIcon(st.icon) ? st.icon : 'sparkle',
            description: text(st.description, 300),
            skill: text(st.skill, 200),
            skill_path: text(st.skill_path, 1000),
            gate: st.gate === true,
            instructions: text(st.instructions, 8000),
        };
    }
    const profiles = {};
    for (const [id, pr] of Object.entries(raw.profiles ?? {})) {
        if (!ID_RE.test(id) || !pr || typeof pr !== 'object')
            continue;
        profiles[id] = {
            name: text(pr.name, 80) || id,
            description: text(pr.description, 300),
            stages: (Array.isArray(pr.stages) ? pr.stages : []).filter(s => Object.hasOwn(stages, s)).slice(0, MAX_STAGES),
        };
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

    save() {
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

    addProfile(name = 'New flow', stages = []) {
        const id = makeId(name, new Set(this.profileIds()));
        this.data.profiles[id] = {name, description: '', stages: stages.filter(s => this.stage(s))};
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

    // Create (id = null) or change a stage. Returns its ID.
    saveStage(id, fields) {
        const name = text(fields.name, 80);
        if (!name)
            throw new Error('A stage must have a name.');
        if (!id)
            id = makeId(name, new Set(this.stageIds()));
        this.data.stages[id] = {
            name,
            icon: hasIcon(fields.icon) ? fields.icon : 'sparkle',
            description: text(fields.description, 300),
            skill: text(fields.skill, 200),
            skill_path: text(fields.skill_path, 1000),
            gate: fields.gate === true,
            instructions: text(fields.instructions, 8000),
        };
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
