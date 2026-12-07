// The flows folder: one Markdown file for each stage and each profile.
// The MCP server (mcp/ticket_progress_mcp.py) reads and writes the same files with the
// same rules. Keep the two in agreement.
//
//   <folder>/settings.json             {"default_profile": "...", "skill_dirs": [...]}
//   <folder>/stages/<id>.md            front matter + the instructions
//   <folder>/profiles/<id>.md          front matter (stages: list of IDs) + notes
//
// The front matter is a small part of YAML: "key: value", quoted text, true/false,
// [a, b] lists, "- item" lists, ">" and "|" text blocks, and {JSON} for "source".
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

export const ID_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const STAGE_KEYS = ['name', 'icon', 'description', 'skill', 'skill_path', 'gate', 'source'];
export const PROFILE_KEYS = ['name', 'description', 'stages', 'source'];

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
    if (st.source)
        front.push(['source', st.source]);
    return fmWrite(front, st.instructions ?? '');
}

export function profileFileText(pr) {
    const front = [['name', pr.name], ['description', pr.description ?? ''], ['stages', [...pr.stages]]];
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
