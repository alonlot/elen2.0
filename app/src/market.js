// The marketplace client: the HTTP calls, the account file, and the install and upload of
// skills, stages and flows. No GTK code here. The server is marketplace/marketplace_server.py.
//
// Install:
//   skill  ->  <CLAUDE_CONFIG_DIR or ~/.claude>/skills/<name>/  (with .marketplace.json)
//   stage  ->  the stage library in the flows folder, with "source"
//   flow   ->  a profile and its stages in the flows folder, with "source"
// A stage or a flow installs the skill versions that the server pinned at upload time.
// The app does not trust the server: it checks the SHA-256 and the file paths again.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';

import {cleanOutputs} from './flowfiles.js';
import {MAX_STAGES} from './flows.js';
import {frontMatter} from './skills.js';

Gio._promisify(Soup.Session.prototype, 'send_and_read_async', 'send_and_read_finish');

export const DEFAULT_URL = 'http://127.0.0.1:8787';
export const TYPES = ['flow', 'stage', 'skill'];
export const NAME_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
const PATH_PART_RE = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/;
const MAX_SKILL_FILES = 50;
const MAX_SKILL_FILE = 512 * 1024;
const MAX_SKILL_TOTAL = 2 * 1024 * 1024;
const MAX_DEPTH = 6;
const MARKER = '.marketplace.json';

const encoder = new TextEncoder();
const decoder = new TextDecoder();
const strictDecoder = new TextDecoder('utf-8', {fatal: true});

export class MarketError extends Error {
    constructor(status, message) {
        super(message);
        this.status = status;
    }
}

// ---------------------------------------------------------------------------
// Account file: {url, user}. There is no password or token: the user is only a name.
// ---------------------------------------------------------------------------
export function configPath() {
    return GLib.getenv('TICKET_PROGRESS_MARKET_CONFIG') ||
        GLib.build_filenamev([GLib.get_user_config_dir(), 'ticket-progress', 'marketplace.json']);
}

export function loadConfig() {
    let raw = {};
    try {
        raw = JSON.parse(decoder.decode(GLib.file_get_contents(configPath())[1]));
    } catch {
        // no file yet
    }
    return {
        url: typeof raw.url === 'string' && raw.url ? raw.url : DEFAULT_URL,
        user: typeof raw.user === 'string' ? raw.user : '',
    };
}

export function saveConfig(cfg) {
    const path = configPath();
    GLib.mkdir_with_parents(GLib.path_get_dirname(path), 0o700);
    const json = `${JSON.stringify({url: cfg.url, user: cfg.user}, null, 1)}\n`;
    GLib.file_set_contents_full(path, encoder.encode(json), GLib.FileSetContentsFlags.CONSISTENT, 0o644);
}

// "HTTP://Host:8787/" -> "http://host:8787". Throws for an address that is not http(s).
export function normalizeUrl(url) {
    const u = String(url ?? '').trim().replace(/\/+$/, '');
    let parsed;
    try {
        parsed = GLib.Uri.parse(u, GLib.UriFlags.NONE);
    } catch {
        throw new MarketError(0, `"${u}" is not a web address. Example: ${DEFAULT_URL}`);
    }
    const scheme = parsed.get_scheme().toLowerCase();
    if (!['http', 'https'].includes(scheme) || !parsed.get_host())
        throw new MarketError(0, `"${u}" is not an http or https address. Example: ${DEFAULT_URL}`);
    const port = parsed.get_port() > 0 ? `:${parsed.get_port()}` : '';
    const path = parsed.get_path().replace(/\/+$/, '');
    return `${scheme}://${parsed.get_host().toLowerCase()}${port}${path}`;
}

// http to a host that is not this computer: no encryption.
export function isInsecure(url) {
    try {
        const parsed = GLib.Uri.parse(url, GLib.UriFlags.NONE);
        const host = parsed.get_host();
        return parsed.get_scheme() === 'http' && !['127.0.0.1', 'localhost', '::1', '[::1]'].includes(host);
    } catch {
        return false;
    }
}

// A user name: 1 to 64 characters, a-z, 0-9 and '-'. "" when it is not valid.
export const USER_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
export function cleanUser(name) {
    const n = String(name ?? '').trim().toLowerCase();
    return USER_RE.test(n) ? n : '';
}

export function sha256(textIn) {
    return GLib.compute_checksum_for_string(GLib.ChecksumType.SHA256, textIn, -1);
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------
export class MarketClient {
    constructor(cfg) {
        this.url = normalizeUrl(cfg.url);
        this.user = cleanUser(cfg.user);
        this._session = new Soup.Session({timeout: 30, user_agent: 'TicketProgress-app/1'});
    }

    async _call(method, path, {body = null, auth = false} = {}) {
        const msg = Soup.Message.new(method, `${this.url}/api/v1${path}`);
        if (!msg)
            throw new MarketError(0, `The server address is not valid: ${this.url}`);
        if (auth) {
            if (!this.user)
                throw new MarketError(401, 'Set your name first (Marketplace, Account).');
            msg.get_request_headers().append('X-User', this.user);
        }
        if (body !== null)
            msg.set_request_body_from_bytes('application/json', new GLib.Bytes(encoder.encode(JSON.stringify(body))));
        let bytes;
        try {
            bytes = await this._session.send_and_read_async(msg, GLib.PRIORITY_DEFAULT, null);
        } catch (e) {
            throw new MarketError(0, `Cannot connect to ${this.url}: ${e.message}`);
        }
        const status = msg.get_status();
        let data = null;
        try {
            data = JSON.parse(decoder.decode(bytes.get_data() ?? new Uint8Array()));
        } catch {
            // not JSON
        }
        if (status < 200 || status >= 300)
            throw new MarketError(status, typeof data?.error === 'string' ? data.error : `The server answered ${status}.`);
        if (!data || typeof data !== 'object')
            throw new MarketError(status, `${this.url} is not a Ticket Progress marketplace (the answer is not JSON).`);
        return data;
    }

    info() {
        return this._call('GET', '/info');
    }

    list({type = '', q = '', sort = 'popular', owner = '', limit = 100, offset = 0} = {}) {
        const params = Object.entries({type, q, sort, owner, limit, offset})
            .filter(([, v]) => v !== '' && v !== null)
            .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join('&');
        return this._call('GET', `/items?${params}`);
    }

    item(type, name) {
        checkTypeName(type, name);
        return this._call('GET', `/items/${type}/${name}`);
    }

    // One version, checked: the SHA-256 of content_json, the expected SHA-256 (a pin), and
    // the content rules. download = true counts an install on the server.
    async version(type, name, version, {download = false, expectSha = ''} = {}) {
        checkTypeName(type, name);
        const v = await this._call('GET', `/items/${type}/${name}/versions/${Number(version)}${download ? '?download=1' : ''}`);
        return verifyVersion(v, type, name, expectSha);
    }

    me() {
        return this._call('GET', '/me', {auth: true});
    }

    upload(type, name, content, notes = '', dryRun = false) {
        checkTypeName(type, name);
        return this._call('PUT', `/items/${type}/${name}${dryRun ? '?dry_run=1' : ''}`,
            {body: {content, notes}, auth: true});
    }

    remove(type, name) {
        checkTypeName(type, name);
        return this._call('DELETE', `/items/${type}/${name}`, {auth: true});
    }
}

function checkTypeName(type, name) {
    if (!TYPES.includes(type) || !NAME_RE.test(name))
        throw new MarketError(0, `Not a marketplace item: ${type} ${name}`);
}

export function verifyVersion(v, type, name, expectSha = '') {
    if (typeof v?.content_json !== 'string')
        throw new MarketError(0, 'The server sent no content.');
    const sum = sha256(v.content_json);
    if (sum !== v.sha256)
        throw new MarketError(0, `The content of ${type} ${name} does not agree with its SHA-256. Do not install it.`);
    if (expectSha && sum !== expectSha)
        throw new MarketError(0, `${type} ${name} version ${v.version} is not the version that was pinned ` +
            '(the SHA-256 is different). Do not install it.');
    const content = JSON.parse(v.content_json);
    checkContent(type, name, content);
    return {...v, content};
}

// ---------------------------------------------------------------------------
// Content checks (the same rules as the server)
// ---------------------------------------------------------------------------
function checkPath(path) {
    if (typeof path !== 'string' || !path || path.length > 300)
        return false;
    const parts = path.split('/');
    return parts.length <= MAX_DEPTH && parts.every(p => PATH_PART_RE.test(p));
}

// -> [{path, bytes: Uint8Array}]. Throws if one rule is broken.
export function skillFiles(content, name) {
    const files = content?.files;
    if (!Array.isArray(files) || !files.length || files.length > MAX_SKILL_FILES)
        throw new MarketError(0, `Skill ${name}: the file list is not valid.`);
    const seen = new Set();
    let total = 0;
    let md = null;
    const out = files.map(f => {
        if (!checkPath(f?.path) || seen.has(f.path.toLowerCase()))
            throw new MarketError(0, `Skill ${name}: the file path ${JSON.stringify(f?.path)} is not permitted.`);
        seen.add(f.path.toLowerCase());
        let bytes;
        if (typeof f.text === 'string')
            bytes = encoder.encode(f.text);
        else if (typeof f.base64 === 'string')
            bytes = GLib.base64_decode(f.base64);
        else
            throw new MarketError(0, `Skill ${name}: ${f.path} has no content.`);
        if (bytes.length > MAX_SKILL_FILE || (total += bytes.length) > MAX_SKILL_TOTAL)
            throw new MarketError(0, `Skill ${name} is too large.`);
        if (f.path === 'SKILL.md')
            md = f.text;
        return {path: f.path, bytes};
    });
    if (typeof md !== 'string' || (frontMatter(md).name ?? '').trim() !== name)
        throw new MarketError(0, `Skill ${name}: SKILL.md is missing, or its name is not "${name}".`);
    return out;
}

function checkStage(st, where) {
    if (!st || typeof st !== 'object' || typeof st.name !== 'string' || !st.name.trim())
        throw new MarketError(0, `${where}: the stage has no name.`);
}

export function checkContent(type, name, content) {
    if (!content || typeof content !== 'object')
        throw new MarketError(0, `${type} ${name}: no content.`);
    if (type === 'skill') {
        skillFiles(content, name);
    } else if (type === 'stage') {
        checkStage(content.stage, `stage ${name}`);
    } else {
        if (!content.profile || typeof content.profile.name !== 'string' || !Array.isArray(content.stages) ||
            !content.stages.length || content.stages.length > MAX_STAGES)
            throw new MarketError(0, `flow ${name}: the flow is not valid.`);
        content.stages.forEach((s, i) => checkStage(s, `flow ${name}, stage ${i + 1}`));
    }
}

// ---------------------------------------------------------------------------
// Skill folders
// ---------------------------------------------------------------------------
export function claudeDir() {
    return GLib.getenv('CLAUDE_CONFIG_DIR') || GLib.build_filenamev([GLib.get_home_dir(), '.claude']);
}

export function skillsDir() {
    return GLib.build_filenamev([claudeDir(), 'skills']);
}

function backupsDir() {
    return GLib.build_filenamev([GLib.get_user_data_dir(), 'ticket-progress', 'skill-backups']);
}

// {path, exists, marker}: marker = the .marketplace.json of an installed skill, else null.
export function skillState(name) {
    const path = GLib.build_filenamev([skillsDir(), name]);
    const exists = GLib.file_test(path, GLib.FileTest.EXISTS);
    let marker = null;
    if (exists) {
        try {
            marker = JSON.parse(decoder.decode(GLib.file_get_contents(GLib.build_filenamev([path, MARKER]))[1]));
        } catch {
            marker = null;
        }
    }
    return {path, skillMd: GLib.build_filenamev([path, 'SKILL.md']), exists, marker};
}

function children(dir) {
    const out = [];
    const en = Gio.File.new_for_path(dir).enumerate_children('standard::name,standard::type,standard::size',
        Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
    let info;
    while ((info = en.next_file(null)))
        out.push(info);
    en.close(null);
    return out;
}

function deleteTree(path) {
    const file = Gio.File.new_for_path(path);
    const type = file.query_file_type(Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
    if (type === Gio.FileType.DIRECTORY) {
        for (const info of children(path))
            deleteTree(GLib.build_filenamev([path, info.get_name()]));
    }
    if (type !== Gio.FileType.UNKNOWN)
        file.delete(null);
}

function copyTree(from, to) {
    const src = Gio.File.new_for_path(from);
    if (src.query_file_type(Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null) === Gio.FileType.DIRECTORY) {
        GLib.mkdir_with_parents(to, 0o755);
        for (const info of children(from))
            copyTree(GLib.build_filenamev([from, info.get_name()]), GLib.build_filenamev([to, info.get_name()]));
    } else {
        src.copy(Gio.File.new_for_path(to), Gio.FileCopyFlags.NOFOLLOW_SYMLINKS, null, null);
    }
}

function moveTree(from, to) {
    GLib.mkdir_with_parents(GLib.path_get_dirname(to), 0o700);
    try {
        Gio.File.new_for_path(from).move(Gio.File.new_for_path(to), Gio.FileCopyFlags.NOFOLLOW_SYMLINKS, null, null);
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.WOULD_RECURSE) &&
            !e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_SUPPORTED))
            throw e;
        copyTree(from, to);     // another file system: copy, then delete
        deleteTree(from);
    }
}

function freePath(base) {
    let path = base;
    for (let i = 2; GLib.file_test(path, GLib.FileTest.EXISTS); i++)
        path = `${base}-${i}`;
    return path;
}

function stamp() {
    return GLib.DateTime.new_now_local().format('%Y%m%d-%H%M%S');
}

// Write the files of a skill version to skills/<name>. An old folder goes to the backups
// first. Returns the path of SKILL.md. The caller asks the human before it replaces a
// skill that is not from this marketplace (replace = true).
export function installSkill(server, v, {replace = false} = {}) {
    const name = v.name;
    const files = skillFiles(v.content, name);
    const state = skillState(name);
    const ours = state.marker?.server === server && state.marker?.name === name;
    if (state.exists && !ours && !replace)
        throw new MarketError(409, `${state.path} exists and is not from this marketplace.`);
    GLib.mkdir_with_parents(skillsDir(), 0o755);
    const tmp = GLib.build_filenamev([skillsDir(), `.${name}.installing-${GLib.random_int()}`]);
    GLib.mkdir_with_parents(tmp, 0o755);
    try {
        for (const f of files) {
            const path = GLib.build_filenamev([tmp, ...f.path.split('/')]);
            GLib.mkdir_with_parents(GLib.path_get_dirname(path), 0o755);
            GLib.file_set_contents_full(path, f.bytes, GLib.FileSetContentsFlags.NONE, 0o644);
        }
        const marker = {server, type: 'skill', name, version: v.version, sha256: v.sha256, owner: v.owner,
            installed: GLib.DateTime.new_now_utc().format_iso8601()};
        GLib.file_set_contents_full(GLib.build_filenamev([tmp, MARKER]),
            encoder.encode(`${JSON.stringify(marker, null, 1)}\n`), GLib.FileSetContentsFlags.NONE, 0o644);
        if (state.exists)
            moveTree(state.path, freePath(GLib.build_filenamev([backupsDir(), `${name}-${stamp()}`])));
        Gio.File.new_for_path(tmp).move(Gio.File.new_for_path(state.path), Gio.FileCopyFlags.NONE, null, null);
    } catch (e) {
        try {
            deleteTree(tmp);
        } catch {
            // nothing more to do
        }
        throw e;
    }
    return state.skillMd;
}

// ---------------------------------------------------------------------------
// Stages and flows in the flows folder
// ---------------------------------------------------------------------------
function sameSource(src, server, type, name, stage = undefined) {
    return !!src && src.server === server && src.type === type && src.name === name &&
        (stage === undefined || src.stage === stage);
}

export function stageFields(st) {
    const out = {name: st.name, icon: st.icon, description: st.description ?? '', skill: st.skill ?? '',
        gate: st.gate === true, instructions: st.instructions ?? ''};
    // Only when there are some: an old server does not know them.
    if (st.outputs?.length)
        out.outputs = cleanOutputs(st.outputs);
    return out;
}

// The version of an item that is installed here, else null.
export function installedVersion(store, server, type, name) {
    if (type === 'skill') {
        const m = skillState(name).marker;
        return m?.server === server && m?.name === name ? m.version : null;
    }
    if (type === 'stage') {
        const id = store.stageIds().find(s => sameSource(store.stage(s).source, server, 'stage', name));
        return id ? store.stage(id).source.version : null;
    }
    const id = store.profileIds().find(p => sameSource(store.profile(p).source, server, 'flow', name));
    return id ? store.profile(id).source.version : null;
}

// What an install does, before it does it. Gets and checks all versions.
//   main      the item version (content checked)
//   skills    [{name, version, sha256, owner, v, state, path}]
//             state: new | update | same | conflict (a skill that is not from this marketplace)
//   external  skill names that are not on the marketplace
//   profile   for a flow: the profile that is updated, else null
export async function planInstall(client, store, type, name, version) {
    const main = await client.version(type, name, version);
    const server = client.url;
    const skills = [];
    const pins = type === 'skill'
        ? [{name, version: main.version, sha256: main.sha256, owner: main.owner, v: main}]
        : main.requires?.skills ?? [];
    for (const pin of pins) {
        const v = pin.v ?? await client.version('skill', pin.name, pin.version, {expectSha: pin.sha256});
        const st = skillState(pin.name);
        let state = 'new';
        if (st.exists) {
            if (st.marker?.server === server && st.marker?.name === pin.name)
                state = st.marker.sha256 === v.sha256 ? 'same' : 'update';
            else
                state = 'conflict';
        }
        skills.push({name: pin.name, version: v.version, sha256: v.sha256, owner: v.owner, v, state, path: st.path});
    }
    const plan = {server, type, name, main, skills, external: main.requires?.external ?? []};
    if (type === 'flow')
        plan.profile = store.profileIds().find(p => sameSource(store.profile(p).source, server, 'flow', name)) ?? null;
    if (type === 'stage')
        plan.stage = store.stageIds().find(s => sameSource(store.stage(s).source, server, 'stage', name)) ?? null;
    return plan;
}

// The routes of a flow with the IDs that its stages got here.
function localRoutes(content, ids) {
    const local = new Map(content.stages.map((s, i) => [s.id, ids[i]]));
    return (Array.isArray(content.profile.routes) ? content.profile.routes : [])
        .map(r => ({...r, from: local.get(r?.from), to: local.get(r?.to) ?? r?.to}));
}

// Do the plan. replaceConflicts: also replace skills that are not from this marketplace
// (the old folder goes to the backups). Returns {profile, stage, skillPaths, kept}.
export async function runInstall(client, store, plan, {replaceConflicts = false} = {}) {
    // Get the main version again with download=1 (counts the install). It must be the same.
    await client.version(plan.type, plan.name, plan.main.version, {download: true, expectSha: plan.main.sha256});
    const skillPaths = new Map();
    const kept = [];
    for (const s of plan.skills) {
        if (s.state === 'same' || (s.state === 'conflict' && !replaceConflicts)) {
            skillPaths.set(s.name, GLib.build_filenamev([s.path, 'SKILL.md']));
            if (s.state === 'conflict')
                kept.push(s.name);
            continue;
        }
        skillPaths.set(s.name, installSkill(plan.server, s.v, {replace: s.state === 'conflict'}));
    }
    const out = {skillPaths, kept, profile: null, stage: null};
    const src = {server: plan.server, type: plan.type, name: plan.name, version: plan.main.version};
    const content = plan.main.content;
    // Look for the installed copy again: the flows can have changed after the plan.
    if (plan.type === 'stage') {
        const fields = {outputs: [], ...stageFields(content.stage), skill_path: skillPaths.get(content.stage.skill) ?? '', source: src};
        const existing = store.stageIds().find(s => sameSource(store.stage(s).source, plan.server, 'stage', plan.name));
        out.stage = store.saveStage(existing ?? null, fields, plan.name);
    } else if (plan.type === 'flow') {
        store.batch(() => {
            const ids = content.stages.map(s => {
                const existing = store.stageIds().find(id =>
                    sameSource(store.stage(id).source, plan.server, 'flow', plan.name, s.id));
                return store.saveStage(existing ?? null, {outputs: [], ...stageFields(s),
                    skill_path: skillPaths.get(s.skill) ?? '', source: {...src, stage: s.id}}, s.id);
            });
            const fields = {name: content.profile.name, description: content.profile.description ?? '',
                stages: ids, routes: localRoutes(content, ids), source: src};
            const existing = store.profileIds().find(p => sameSource(store.profile(p).source, plan.server, 'flow', plan.name));
            if (existing) {
                store.updateProfile(existing, fields);
                out.profile = existing;
            } else {
                out.profile = store.addProfile(fields.name, ids, {...fields, id: plan.name});
            }
        });
    }
    return out;
}

// ---------------------------------------------------------------------------
// Upload content
// ---------------------------------------------------------------------------
// A marketplace name from a local ID: "my_flow" -> "my-flow".
export function marketName(id) {
    const n = String(id).toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64);
    return NAME_RE.test(n) ? n : '';
}

export function stageContent(store, stageId) {
    return {stage: stageFields(store.stage(stageId))};
}

export function flowContent(store, profileId) {
    const p = store.profile(profileId);
    return {profile: {name: p.name, description: p.description, ...(p.routes.length ? {routes: p.routes} : {})},
        stages: p.stages.map(id => ({id, ...stageFields(store.stage(id))}))};
}

// The files of a local skill folder, for an upload. Hidden files and links are not sent.
// -> {name, content: {files}, files: [path], skipped: [{path, why}], error}
export function readSkillFolder(skillMdPath) {
    const root = GLib.path_get_dirname(skillMdPath);
    const files = [];
    const skipped = [];
    let total = 0;
    let error = '';
    const walk = (dir, rel, depth) => {
        for (const info of children(dir)) {
            const name = info.get_name();
            const path = rel ? `${rel}/${name}` : name;
            const full = GLib.build_filenamev([dir, name]);
            const type = info.get_file_type();
            if (name.startsWith('.')) {
                if (name !== MARKER)
                    skipped.push({path, why: 'hidden'});
                continue;
            }
            if (type === Gio.FileType.SYMBOLIC_LINK) {
                skipped.push({path, why: 'a link'});
            } else if (type === Gio.FileType.DIRECTORY) {
                if (depth + 1 >= MAX_DEPTH || !PATH_PART_RE.test(name))
                    skipped.push({path, why: 'name or depth not permitted'});
                else
                    walk(full, path, depth + 1);
            } else if (type === Gio.FileType.REGULAR) {
                if (!checkPath(path)) {
                    skipped.push({path, why: 'name not permitted'});
                    continue;
                }
                const size = info.get_size();
                if (size > MAX_SKILL_FILE) {
                    error = `${path} is larger than ${MAX_SKILL_FILE / 1024} KB.`;
                    continue;
                }
                total += size;
                const bytes = GLib.file_get_contents(full)[1];
                let entry;
                try {
                    const t = strictDecoder.decode(bytes);
                    entry = t.includes('\0') ? null : {path, text: t};
                } catch {
                    entry = null;
                }
                files.push(entry ?? {path, base64: GLib.base64_encode(bytes)});
            }
        }
    };
    try {
        walk(root, '', 0);
    } catch (e) {
        error = `Cannot read ${root}: ${e.message}`;
    }
    files.sort((a, b) => (a.path < b.path ? -1 : 1));
    const md = files.find(f => f.path === 'SKILL.md');
    const name = md?.text ? (frontMatter(md.text).name ?? '').trim() : '';
    if (!error && !md)
        error = 'The folder has no SKILL.md.';
    else if (!error && !NAME_RE.test(name))
        error = `The skill name "${name}" in SKILL.md cannot be a marketplace name (use a-z, 0-9 and -).`;
    else if (!error && files.length > MAX_SKILL_FILES)
        error = `The skill has ${files.length} files. The maximum is ${MAX_SKILL_FILES}.`;
    else if (!error && total > MAX_SKILL_TOTAL)
        error = `The skill is larger than ${MAX_SKILL_TOTAL / 1024} KB.`;
    return {name, content: {files}, files: files.map(f => f.path), skipped, error};
}
