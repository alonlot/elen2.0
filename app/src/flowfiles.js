// The flows folder: one Markdown file for each stage and each profile.
// The MCP server (mcp/ticket_progress_mcp.py) reads and writes the same files with the
// same rules. Keep the two in agreement.
//
//   <folder>/settings.json             {"default_profile": "...", "skill_dirs": [...]}
//   <folder>/stages/<id>.md            front matter + the instructions
//   <folder>/profiles/<id>.md          front matter (stages: list of IDs) + notes
//
// The front matter is a small part of YAML: "key: value", quoted text, true/false,
// [a, b] lists, "- item" lists, ">" and "|" text blocks, and {JSON} for "source",
// for each output of a stage and for each route of a profile.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

export const ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const STAGE_KEYS = ['name', 'icon', 'description', 'skill', 'skill_path', 'gate', 'outputs', 'source'];
export const PROFILE_KEYS = ['name', 'description', 'stages', 'routes', 'source'];

export const MAX_OUTPUTS = 8;
export const DEFAULT_ROUTE_MAX = 3;
export const MAX_ROUTE_MAX = 20;
const VERIFY_STAGE = 'verify-tests';   // the server test run: a route cannot skip it

const isObject = x => !!x && typeof x === 'object' && !Array.isArray(x);
const cut = (x, limit) => (typeof x === 'string' ? x.trim().slice(0, limit) : '');

// The valid outputs of a stage: [{id, name, description}]. An output is a result that needs
// another way than "go on", for example "Needs development".
export function cleanOutputs(list) {
    const out = [];
    for (const o of Array.isArray(list) ? list : []) {
        if (!isObject(o) || typeof o.id !== 'string' || !ID_RE.test(o.id))
            continue;
        const name = cut(o.name, 60);
        if (name && o.id !== 'next' && !out.some(x => x.id === o.id))
            out.push({id: o.id, name, description: cut(o.description, 300)});
    }
    return out.slice(0, MAX_OUTPUTS);
}

// The valid routes of a profile: [{from, output, to, max}]. to: a stage ID, "next" or "human".
export function cleanRoutes(list, order, stages) {
    const out = [];
    for (const x of Array.isArray(list) ? list : []) {
        if (!isObject(x) || !order.includes(x.from) ||
            !cleanOutputs(stages[x.from].outputs).some(o => o.id === x.output) ||
            !(x.to === 'next' || x.to === 'human' || order.includes(x.to)) ||
            out.some(y => y.from === x.from && y.output === x.output))
            continue;
        const good = Number.isInteger(x.max) && x.max >= 1 && x.max <= MAX_ROUTE_MAX;
        out.push({from: x.from, output: x.output, to: x.to, max: good ? x.max : DEFAULT_ROUTE_MAX});
    }
    return out;
}

// What a route does for the stage at `index` (from 0): {kind, n, over}.
//   kind  next | human | back (also the same stage again) | skip      n: the step number (from 1)
// A route cannot skip a human gate or the server test run: it stops for the human, and
// `over` is the ID of that stage.
export function routeTarget(order, stages, index, to) {
    if (!order.includes(to) || to === 'next' || to === 'human')
        return {kind: to === 'human' ? 'human' : 'next', n: null, over: ''};
    const before = order.lastIndexOf(to, index);
    if (before >= 0)
        return {kind: 'back', n: before + 1, over: ''};
    const target = order.indexOf(to);
    if (target === index + 1)
        return {kind: 'next', n: null, over: ''};
    const over = order.slice(index + 1, target).find(s => stages[s].gate === true || s === VERIFY_STAGE);
    return over ? {kind: 'human', n: null, over} : {kind: 'skip', n: target + 1, over: ''};
}

export function routeProblems(list, order, stages) {
    if (list === undefined || list === null)
        return [];
    if (!Array.isArray(list))
        return ["'routes' must be a list"];
    const out = [];
    const good = cleanRoutes(list, order, stages);
    for (const x of list) {
        if (!isObject(x) || !['from', 'output', 'to'].every(k => typeof x[k] === 'string')) {
            out.push('each route must be {"from": stage ID, "output": output ID, "to": stage ID, "next" or "human"}');
            continue;
        }
        const name = `route ${x.from} / ${x.output} -> ${x.to}`;
        const kept = good.find(y => y.from === x.from && y.output === x.output);
        if (kept?.to !== x.to) {
            out.push(`${name}: the stage or the output is not in this flow, or the route is there two times (it is ignored)`);
            continue;
        }
        if ('max' in x && x.max !== kept.max)
            out.push(`${name}: 'max' must be from 1 to ${MAX_ROUTE_MAX} (it is ${DEFAULT_ROUTE_MAX} now)`);
        const over = order.map((s, i) => (s === x.from ? routeTarget(order, stages, i, x.to).over : '')).find(Boolean);
        if (over)
            out.push(`${name}: it skips the stage ${over}, which must not be skipped (it stops for the human)`);
    }
    return out;
}

const PLAIN_RE = /^[A-Za-z_/~][A-Za-z0-9 _./~()+,;'!?&=-]*$/;
const SPECIAL = new Set(['true', 'false', 'yes', 'no', 'null', '~', 'on', 'off']);
const decoder = new TextDecoder();

// JSON with sorted keys and ", " / ": ", as Python's json.dumps(sort_keys=True).
function pyJson(value) {
    if (value && typeof value === 'object' && !Array.isArray(value))
        return `{${Object.keys(value).sort().map(k => `${JSON.stringify(k)}: ${pyJson(value[k])}`).join(', ')}}`;
    if (Array.isArray(value))
        return `[${value.map(pyJson).join(', ')}]`;
    return JSON.stringify(value);
}

function scalar(value) {
    if (typeof value === 'boolean')
        return value ? 'true' : 'false';
    if (typeof value === 'number')
        return JSON.stringify(value);
    if (value && typeof value === 'object')
        return pyJson(value);
    const t = String(value ?? '');
    if (PLAIN_RE.test(t) && !t.endsWith(' ') && !SPECIAL.has(t.toLowerCase()))
        return t;
    return JSON.stringify(t);
}

// front: [[key, value], ...]. A value that is an array becomes a "- item" list.
export function fmWrite(front, body = '') {
    const lines = ['---'];
    for (const [key, value] of front) {
        if (Array.isArray(value) && !value.length) {
            lines.push(`${key}: []`);
        } else if (Array.isArray(value)) {
            lines.push(`${key}:`);
            for (const v of value)
                lines.push(`  - ${scalar(v)}`);
        } else {
            lines.push(`${key}: ${scalar(value)}`);
        }
    }
    lines.push('---');
    let out = `${lines.join('\n')}\n`;
    if (body.trim())
        out += `\n${body.trim()}\n`;
    return out;
}

function value(raw, where) {
    const v = raw.trim();
    if (v.startsWith('"')) {
        try {
            return JSON.parse(v);
        } catch {
            throw new Error(`${where}: the quoted text is not closed or has a bad escape`);
        }
    }
    if (v.length >= 2 && v.startsWith("'") && v.endsWith("'"))
        return v.slice(1, -1).replaceAll("''", "'");
    if (v.startsWith('{')) {
        try {
            return JSON.parse(v);
        } catch {
            throw new Error(`${where}: the {...} value is not valid JSON`);
        }
    }
    if (v.startsWith('[') && v.endsWith(']'))
        return v.slice(1, -1).split(',').filter(x => x.trim()).map(x => value(x, where));
    const low = v.toLowerCase();
    if (['true', 'yes', 'on'].includes(low))
        return true;
    if (['false', 'no', 'off'].includes(low))
        return false;
    if (['null', '~', ''].includes(low))
        return null;
    return v;
}

// Returns {front, body}. Throws an Error with a line number for a bad file.
export function fmRead(textIn) {
    const lines = textIn.replace(/^﻿/, '').replaceAll('\r\n', '\n').split('\n');
    if (lines[0].trim() !== '---')
        throw new Error("line 1: the file must start with a '---' line (front matter)");
    const end = lines.findIndex((l, i) => i > 0 && l.trim() === '---');
    if (end < 0)
        throw new Error("the front matter has no closing '---' line");
    const front = {};
    let key = null, block = null;
    for (let n = 1; n < end; n++) {
        const line = lines[n];
        const where = `line ${n + 1}`;
        if (!line.trim() || line.trimStart().startsWith('#')) {
            if (block === '|' && key)
                front[key] += '\n';
            continue;
        }
        const m = /^([A-Za-z0-9_-]+):(?:\s+(.*)|\s*)$/.exec(line);
        if (m && !/^\s/.test(line)) {
            key = m[1];
            const v = (m[2] ?? '').trim();
            block = null;
            if (['>', '|', '>-', '|-', '>+', '|+'].includes(v)) {
                front[key] = '';
                block = v[0];
            } else if (v === '') {
                front[key] = null;
                block = 'open';
            } else {
                front[key] = value(v, where);
            }
            continue;
        }
        const item = line.trim();
        if (key && (item === '-' || item.startsWith('- ')) && ['open', 'list'].includes(block)) {
            if (front[key] === null)
                front[key] = [];
            front[key].push(value(item.slice(1), where));
            block = 'list';
            continue;
        }
        if (key && /^\s/.test(line) && ['>', '|', 'open'].includes(block)) {
            if (front[key] === null) {
                front[key] = '';
                block = '>';
            }
            const sep = block === '|' ? '\n' : ' ';
            front[key] = front[key] ? front[key] + sep + item : item;
            continue;
        }
        throw new Error(`${where}: cannot read ${JSON.stringify(item.slice(0, 60))}. Use 'key: value'.`);
    }
    return {front, body: lines.slice(end + 1).join('\n').trim()};
}

export function stageFileText(st) {
    const front = [['name', st.name], ['icon', st.icon || 'sparkle'], ['description', st.description ?? '']];
    if (st.skill)
        front.push(['skill', st.skill]);
    if (st.skill_path)
        front.push(['skill_path', st.skill_path]);
    front.push(['gate', st.gate === true]);
    if (st.outputs?.length)
        front.push(['outputs', st.outputs]);
    if (st.source)
        front.push(['source', st.source]);
    return fmWrite(front, st.instructions ?? '');
}

export function profileFileText(pr) {
    const front = [['name', pr.name], ['description', pr.description ?? ''], ['stages', [...pr.stages]]];
    if (pr.routes?.length)
        front.push(['routes', pr.routes]);
    if (pr.source)
        front.push(['source', pr.source]);
    return fmWrite(front, pr.notes ?? '');
}

export function settingsText(defaultProfile, skillDirs) {
    const dirs = skillDirs.length ? `[\n  ${skillDirs.map(d => JSON.stringify(d)).join(',\n  ')}\n ]` : '[]';
    return `{\n "default_profile": ${JSON.stringify(defaultProfile)},\n "skill_dirs": ${dirs}\n}\n`;
}

// All the files of the flow data, as a Map of "stages/x.md" -> text.
export function renderFiles(data) {
    const files = new Map();
    for (const [id, st] of Object.entries(data.stages))
        files.set(`stages/${id}.md`, stageFileText(st));
    for (const [id, pr] of Object.entries(data.profiles))
        files.set(`profiles/${id}.md`, profileFileText(pr));
    files.set('settings.json', settingsText(data.default_profile, data.skill_dirs));
    return files;
}

export function readText(path) {
    try {
        const [, bytes] = GLib.file_get_contents(path);
        return decoder.decode(bytes);
    } catch {
        return null;
    }
}

function mdFiles(dir) {
    const out = [];
    try {
        const en = Gio.File.new_for_path(dir).enumerate_children('standard::name,standard::type', 0, null);
        let info;
        while ((info = en.next_file(null))) {
            const name = info.get_name();
            if (name.endsWith('.md') && !name.startsWith('.') && info.get_file_type() === Gio.FileType.REGULAR)
                out.push(name);
        }
        en.close(null);
    } catch {
        // no folder
    }
    return out.sort();
}

// The text of all files in the folder: Map of "stages/x.md" -> text. To see a change.
export function snapshot(folder) {
    const files = new Map();
    const settings = readText(GLib.build_filenamev([folder, 'settings.json']));
    if (settings !== null)
        files.set('settings.json', settings);
    for (const kind of ['stages', 'profiles']) {
        for (const name of mdFiles(GLib.build_filenamev([folder, kind])))
            files.set(`${kind}/${name}`, readText(GLib.build_filenamev([folder, kind, name])) ?? '');
    }
    return files;
}

// Read the folder. Returns {raw, problems, disk}. A bad file is a problem, not an error.
// isIcon(name): true for a known icon.
export function readFolder(folder, isIcon = () => true) {
    const disk = snapshot(folder);
    const problems = [];
    const raw = {stages: {}, profiles: {}, default_profile: '', skill_dirs: []};
    if (disk.has('settings.json')) {
        try {
            const s = JSON.parse(disk.get('settings.json'));
            raw.default_profile = s.default_profile || '';
            raw.skill_dirs = s.skill_dirs || [];
        } catch (e) {
            problems.push(`settings.json: ${e.message}`);
        }
    }
    for (const [rel, textIn] of disk) {
        const [kind, file] = rel.split('/');
        if (!file)
            continue;
        const id = file.slice(0, -3);
        if (!ID_RE.test(id)) {
            problems.push(`${rel}: the file name must be an ID (a-z, 0-9, _ and -, then .md)`);
            continue;
        }
        let front, body;
        try {
            ({front, body} = fmRead(textIn));
        } catch (e) {
            problems.push(`${rel}: ${e.message}`);
            continue;
        }
        const keys = kind === 'stages' ? STAGE_KEYS : PROFILE_KEYS;
        const unknown = Object.keys(front).filter(k => !keys.includes(k)).sort();
        if (unknown.length)
            problems.push(`${rel}: unknown keys ${unknown.join(', ')} (they are ignored)`);
        if (typeof front.name !== 'string' || !front.name.trim()) {
            problems.push(`${rel}: 'name' is missing`);
            continue;
        }
        if (kind === 'stages') {
            if ('gate' in front && typeof front.gate !== 'boolean')
                problems.push(`${rel}: 'gate' must be true or false`);
            if (front.icon && !isIcon(front.icon))
                problems.push(`${rel}: unknown icon ${JSON.stringify(front.icon)} (the app shows 'sparkle')`);
            const outs = front.outputs ?? null;
            if (outs !== null && (!Array.isArray(outs) || cleanOutputs(outs).length !== outs.length))
                problems.push(`${rel}: each of the 'outputs' (max ${MAX_OUTPUTS}) must be ` +
                    '{"id": an ID, "name": text}, with different IDs (a bad one is ignored)');
            raw.stages[id] = {...front, instructions: body};
        } else {
            let order = front.stages;
            if (!Array.isArray(order)) {
                problems.push(`${rel}: 'stages' must be a list of stage IDs`);
                order = [];
            }
            raw.profiles[id] = {...front, stages: order.map(String), notes: body};
        }
    }
    for (const [id, pr] of Object.entries(raw.profiles)) {
        const missing = pr.stages.filter(s => !Object.hasOwn(raw.stages, s));
        if (missing.length)
            problems.push(`profiles/${id}.md: no stage file for ${missing.join(', ')}`);
        const order = pr.stages.filter(s => Object.hasOwn(raw.stages, s));
        problems.push(...routeProblems(pr.routes, order, raw.stages).map(p => `profiles/${id}.md: ${p}`));
    }
    if (raw.default_profile && !Object.hasOwn(raw.profiles, raw.default_profile))
        problems.push(`settings.json: there is no profile ${JSON.stringify(raw.default_profile)}`);
    return {raw, problems, disk};
}

// Write a text file (a temp file, then a rename).
export function writeFile(folder, rel, textIn) {
    const path = GLib.build_filenamev([folder, ...rel.split('/')]);
    GLib.mkdir_with_parents(GLib.path_get_dirname(path), 0o755);
    GLib.file_set_contents(path, textIn);
}

export function deleteFile(folder, rel) {
    try {
        Gio.File.new_for_path(GLib.build_filenamev([folder, ...rel.split('/')])).delete(null);
    } catch (e) {
        if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            throw e;
    }
}

// Make the folder with all the files in one step: a temp folder, then a rename.
// If another program made the folder first, nothing is written (returns false).
export function createFolder(folder, files) {
    const parent = GLib.path_get_dirname(folder);
    GLib.mkdir_with_parents(parent, 0o700);
    const tmp = GLib.build_filenamev([parent, `.${GLib.path_get_basename(folder)}.${GLib.uuid_string_random().slice(0, 8)}`]);
    for (const [rel, textIn] of files)
        writeFile(tmp, rel, textIn);
    try {
        Gio.File.new_for_path(tmp).move(Gio.File.new_for_path(folder), Gio.FileCopyFlags.NONE, null, null);
        return true;
    } catch (e) {
        const t = Gio.File.new_for_path(tmp);
        for (const [rel] of files)
            deleteFile(tmp, rel);
        for (const sub of ['stages', 'profiles', ''])
            try {
                (sub ? t.get_child(sub) : t).delete(null);
            } catch {
                // not empty or gone
            }
        if (GLib.file_test(folder, GLib.FileTest.IS_DIR))
            return false;
        throw e;
    }
}
