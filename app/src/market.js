// The marketplace client of the GTK app. The marketplace is a GitLab repository; the code
// that reads it, installs from it and publishes to it is mcp/flow_market.py (the Qt app uses
// the same file). This module runs that script and gives back its JSON. No GTK code here.
//
//   config()                     {gitlab_url, project, branch, has_token}
//   setConfig({...})             change the settings ("token": "" removes the token)
//   list()                       {repo, readme, items: [{type, id, name, state, ...}], problems}
//   install(type, id, replace)   {ok, text} or {ok: false, conflicts, error}
//   publish(type, id, message)   {ok, merged, mr_url, text}
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

Gio._promisify(Gio.Subprocess.prototype, 'communicate_utf8_async', 'communicate_utf8_finish');

export const TYPES = ['flow', 'stage', 'skill'];

export class MarketError extends Error {}

// Where flow_market.py is: $FLOW_MCP_DIR, the repository (app/src -> mcp), the folder of
// install.sh, or the folder of the .deb package.
export function scriptPath() {
    const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
    const dirs = [
        GLib.getenv('FLOW_MCP_DIR'),
        GLib.build_filenamev([here, '..', '..', 'mcp']),
        GLib.build_filenamev([GLib.get_user_data_dir(), 'ticket-progress']),
        '/usr/share/flow/mcp',
    ];
    for (const d of dirs) {
        if (!d)
            continue;
        const p = GLib.build_filenamev([d, 'flow_market.py']);
        if (GLib.file_test(p, GLib.FileTest.IS_REGULAR))
            return p;
    }
    throw new MarketError('flow_market.py is not installed. Run install.sh again.');
}

// Runs the script; resolves with its JSON (also with ok: false). Rejects only when the
// script cannot run or does not print JSON.
export async function run(args, input = null) {
    const proc = Gio.Subprocess.new(['python3', scriptPath(), ...args],
        Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
    const [out, err] = await proc.communicate_utf8_async(input, null);
    try {
        return JSON.parse(out);
    } catch {
        throw new MarketError(`The marketplace script failed: ${(err || out || '').trim().split('\n').pop()}`);
    }
}

async function must(args, input = null) {
    const r = await run(args, input);
    if (!r.ok && !r.conflicts)
        throw new MarketError(r.error || 'Error');
    return r;
}

export function config() {
    return must(['config']);
}

export function setConfig(values) {
    return must(['set-config'], JSON.stringify(values));
}

export function list() {
    return must(['list']);
}

export function install(type, id, replace = false) {
    return must(['install', type, id, ...(replace ? ['--replace'] : [])]);
}

export function publish(type, id, message = '') {
    return must(['publish', type, id, ...(message ? ['--message', message] : [])]);
}

// The /do-flow word of a profile name (the same rule as flow_word in the server).
export function flowWord(name) {
    return String(name ?? '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64);
}
