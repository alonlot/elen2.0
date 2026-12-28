// The flow profiles: read, change and save the flows folder. No GTK code here.
//
// The flows folder (flowfiles.js has the file format; the MCP server and agents use the
// same files). In memory, the data is:
//   default_profile  the profile that do-ticket uses when the human names none
//   skill_dirs       more folders to look for skills in
//   stages           {id: {name, icon, description, skill, skill_path, gate, instructions, outputs, source}}
//   profiles         {id: {name, description, stages: [stage id, ...], routes, notes, source}}   (the order of the flow)
//   outputs          of a stage: [{id, name, description}], for example "Needs development"
//   routes           of a profile: [{from, output, to, max}], where each output goes in this flow
//   source           only for items from a marketplace: {server, type, name, version, stage}
//
// Before the folder exists, the app reads the old flows.json, else the default flows.
// The first change makes the folder and renames flows.json to flows.json.migrated.
//
// A stage is in the library once. Many profiles can use it. A change to a stage
// changes it in all profiles.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {hasIcon} from './icon-data.js';
import * as Files from './flowfiles.js';

export const ID_RE = Files.ID_RE;
export const MAX_STAGES = 30;

export function flowsDir() {
    const custom = GLib.getenv('TICKET_PROGRESS_FLOWS_DIR');
    return custom || GLib.build_filenamev([GLib.get_user_config_dir(), 'ticket-progress', 'flows']);
}

// The old single file. Read only, until the first change makes the folder.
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
            outputs: Files.cleanOutputs(st.outputs),
        }, st.source);
    }
    const profiles = {};
    for (const [id, pr] of Object.entries(raw.profiles ?? {})) {
        if (!ID_RE.test(id) || !pr || typeof pr !== 'object')
            continue;
        const order = (Array.isArray(pr.stages) ? pr.stages : []).filter(s => Object.hasOwn(stages, s)).slice(0, MAX_STAGES);
        profiles[id] = withSource({
            name: text(pr.name, 80) || id,
            description: text(pr.description, 300),
            stages: order,
            routes: Files.cleanRoutes(pr.routes, order, stages),
            notes: text(pr.notes, 8000),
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

// Where an output goes, as text. name(n): the name of step n.
export function goesText(o, name) {
    if (o.kind === 'back')
        return `back to ${o.n}. ${name(o.n)}, max ${o.max} times`;
    if (o.kind === 'skip')
        return `skip to ${o.n}. ${name(o.n)}`;
    return o.kind === 'human' ? 'stop for you' : 'next stage';
}

export class FlowStore {
    // onChange(store) is called after each change, and when another program (an agent,
    // the MCP server, an editor) changes the files.
    constructor(onChange) {
        this._onChange = onChange;
        this._dir = flowsDir();
        this._legacy = flowsPath();
        this._monitors = [];
        this._deleted = new Set();
        this.problem = '';
        this.problems = [];
        this.load();
        this._watch();
    }

    // The flows folder (it can not exist yet).
    get path() {
        return this._dir;
    }

    get folderExists() {
        return GLib.file_test(this._dir, GLib.FileTest.IS_DIR);
    }

    destroy() {
        for (const m of this._monitors)
            m.cancel();
        this._monitors = [];
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
        this._onChange = null;
    }

    // Watch the config folder (the folder and flows.json are made there) and the folder
    // and its stages/ and profiles/ folders. A change is read after a short wait, and
    // only when the text of the files changed (not after the app's own writes).
    _watch() {
        for (const m of this._monitors)
            m.cancel();
        this._monitors = [];
        const dirs = [GLib.path_get_dirname(this._dir)];
        if (this.folderExists)
            dirs.push(this._dir, ...['stages', 'profiles'].map(k => GLib.build_filenamev([this._dir, k])));
        for (const dir of dirs) {
            if (!GLib.file_test(dir, GLib.FileTest.IS_DIR))
                continue;
            try {
                const m = Gio.File.new_for_path(dir).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
                m.connect('changed', () => this._changedOnDisk());
                this._monitors.push(m);
            } catch (e) {
                console.error(`Ticket Progress: cannot watch ${dir}: ${e.message}`);
            }
        }
        this._watching = this.folderExists;
    }

    _changedOnDisk() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 150, () => {
            this._timer = 0;
            const now = this.folderExists ? Files.snapshot(this._dir) : Files.readText(this._legacy);
            const before = this.folderExists ? this._disk : this._legacyText;
            if (this.folderExists !== this._watching || !sameDisk(now, before)) {
                this.load();
                if (this.folderExists !== this._watching)
                    this._watch();
                this._onChange?.(this);
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    // The folder, else the old flows.json, else the default flows.
    // `fromDefault` = there are no user files yet.
    load() {
        this.problems = [];
        this._deleted.clear();
        this._disk = new Map();
        this._legacyText = null;
        if (this.folderExists) {
            const {raw, problems, disk} = Files.readFolder(this._dir, hasIcon);
            this._disk = disk;
            this.problems = problems;
            this.data = normalize(raw);
            this.fromDefault = false;
            if (!this.profileIds().length) {
                this.problems.push('There is no profile that can be read. The default flows are shown. ' +
                    'A change in the app writes them to the folder.');
                this.data = this._defaults();
                this._rendered = new Map();   // write all files at the next change
            } else {
                this._rendered = Files.renderFiles(this.data);
            }
        } else {
            const own = Files.readText(this._legacy);
            this._legacyText = own;
            let data = null;
            if (own !== null) {
                try {
                    data = normalize(JSON.parse(own));
                } catch (e) {
                    this.problems.push(`${this._legacy} cannot be read (${e.message}). The default flows are shown.`);
                }
            }
            this.data = data ?? this._defaults();
            this.fromDefault = !data;
            this._rendered = null;
        }
        this.problem = this.problems.length
            ? `${this.problems.length === 1 ? 'A flow file has a problem' : `${this.problems.length} flow file problems`}: ` +
              `${this.problems.slice(0, 3).join('; ')}${this.problems.length > 3 ? '; ...' : ''}`
            : '';
    }

    _defaults() {
        try {
            return normalize(JSON.parse(Files.readText(defaultFlowsPath()) ?? '{}'));
        } catch {
            return normalize({});
        }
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

    // Write only the files that the app changed. Files that the app did not read (an agent
    // made them a moment ago, or they have a problem) stay as they are.
    save() {
        if (this._batch) {
            this._dirty = true;
            return;
        }
        // A route goes away with its stage, its output or its target.
        for (const p of Object.values(this.data.profiles))
            p.routes = Files.cleanRoutes(p.routes, p.stages, this.data.stages);
        const files = Files.renderFiles(this.data);
        if (!this.folderExists) {
            Files.createFolder(this._dir, files);
            this._disk = new Map(files);
            if (GLib.file_test(this._legacy, GLib.FileTest.EXISTS)) {
                try {
                    Gio.File.new_for_path(this._legacy).move(Gio.File.new_for_path(`${this._legacy}.migrated`),
                        Gio.FileCopyFlags.OVERWRITE, null, null);
                } catch (e) {
                    console.error(`Ticket Progress: cannot rename ${this._legacy}: ${e.message}`);
                }
            }
            this._watch();
        } else {
            // Remember only what the app wrote: a file that another program changed a moment
            // ago must still look changed, so that the app reads it.
            for (const [rel, textIn] of files) {
                if (this._rendered?.get(rel) !== textIn) {
                    Files.writeFile(this._dir, rel, textIn);
                    this._disk.set(rel, textIn);
                }
            }
            for (const rel of this._deleted) {
                if (!files.has(rel)) {
                    Files.deleteFile(this._dir, rel);
                    this._disk.delete(rel);
                }
            }
        }
        this._deleted.clear();
        this._rendered = files;
        this.fromDefault = false;
        this.problems = this.problems.filter(p => !/default flows are shown/.test(p));
        this.problem = this.problems.length ? this.problem : '';
        this._onChange?.(this);
    }

    // The path of the file of a stage or a profile (for "Open the file").
    fileOf(kind, id) {
        return GLib.build_filenamev([this._dir, kind === 'stage' ? 'stages' : 'profiles', `${id}.md`]);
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

    // extra: {description, routes, source, id (the wanted ID; another ID when it is taken)}
    addProfile(name = 'New flow', stages = [], extra = {}) {
        const taken = new Set(this.profileIds());
        const id = extra.id && ID_RE.test(extra.id) && !taken.has(extra.id) ? extra.id : makeId(extra.id || name, taken);
        this.data.profiles[id] = withSource({name: text(name, 80) || id, description: text(extra.description, 300),
            stages: stages.filter(s => this.stage(s)).slice(0, MAX_STAGES), routes: extra.routes ?? [], notes: ''}, extra.source);
        if (!this.data.default_profile)
            this.data.default_profile = id;
        this.save();
        return id;
    }

    duplicateProfile(id) {
        const p = this.profile(id);
        return p ? this.addProfile(`${p.name} copy`, [...p.stages], {routes: p.routes.map(r => ({...r}))}) : null;
    }

    deleteProfile(id) {
        if (!this.profile(id) || this.profileIds().length <= 1)
            return false;
        delete this.data.profiles[id];
        this._deleted.add(`profiles/${id}.md`);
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
        if (Array.isArray(fields.routes))
            p.routes = fields.routes;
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

    // ---- routes: where the outputs of a stage go in one profile ----
    // The outputs of the stage at `index`: [{id, name, description, to, max, kind, n, over}]
    // (kind, n and over: see routeTarget in flowfiles.js). hasRoute = false: not selected yet.
    outputsAt(profileId, index) {
        const p = this.profile(profileId);
        const sid = p.stages[index];
        return this.stage(sid).outputs.map(o => {
            const r = p.routes.find(x => x.from === sid && x.output === o.id);
            const to = r?.to ?? 'next';
            return {...o, to, max: r?.max ?? Files.DEFAULT_ROUTE_MAX, hasRoute: !!r,
                ...Files.routeTarget(p.stages, this.data.stages, index, to)};
        });
    }

    // The targets that an output of the stage at `index` can have: [{to, label}].
    // index = the number of stages: for a stage that is not in the profile yet.
    // `current` is always in the list. A route that skips a human gate is not.
    routeChoices(profileId, index, current = 'next') {
        const {stages} = this.profile(profileId);
        const out = [{to: 'next', label: '→ Next stage'}, {to: 'human', label: '■ Stop for me'}];
        for (const to of new Set(stages)) {
            const t = Files.routeTarget(stages, this.data.stages, index, to);
            const name = this.stage(to).name;
            if (t.kind === 'back')
                out.push({to, label: t.n === index + 1 ? `↻ ${t.n}. ${name}, again` : `↩ ${t.n}. ${name}`});
            else if (t.kind === 'skip')
                out.push({to, label: `↪ ${t.n}. ${name}`});
            else if (to === current)
                out.push({to, label: `→ ${stages.indexOf(to) + 1}. ${name}`});
        }
        return out;
    }

    // fields: {to, max}
    setRoute(profileId, stageId, output, fields) {
        const p = this.profile(profileId);
        if (!p)
            return;
        const old = p.routes.find(x => x.from === stageId && x.output === output);
        if (old)
            Object.assign(old, fields);
        else
            p.routes.push({from: stageId, output, to: 'next', max: Files.DEFAULT_ROUTE_MAX, ...fields});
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
    // stage (another ID when it is taken). A change keeps the source and the outputs when
    // fields has none.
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
            outputs: Files.cleanOutputs(fields.outputs ?? this.data.stages[id]?.outputs),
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
        this._deleted.add(`stages/${id}.md`);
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

function sameDisk(a, b) {
    if (a instanceof Map && b instanceof Map)
        return a.size === b.size && [...a].every(([k, v]) => b.get(k) === v);
    return a === b;
}
