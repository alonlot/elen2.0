// Tests for app/src/market.js (the GitLab marketplace through mcp/flow_market.py) against the
// fake GitLab of mcp/test_flow_market.py. With a display, also the Marketplace view.
// Run: gjs -m app/tests/market-test.js        (exit code 0 = all tests passed)
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import System from 'system';

const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const repo = GLib.path_get_dirname(GLib.path_get_dirname(here));
const tmp = GLib.dir_make_tmp('tp-market-XXXXXX');
const path = (...p) => GLib.build_filenamev([tmp, ...p]);
GLib.setenv('FLOW_MARKET_CONFIG', path('market.json'), true);
GLib.setenv('XDG_CONFIG_HOME', path('config'), true);
GLib.unsetenv('FLOW_GITLAB_TOKEN');

const {FlowStore} = await import('../src/flows.js');
const M = await import('../src/market.js');

const decoder = new TextDecoder();
const TOKEN = 'glpat-test-token-123';
let failed = 0;
let passed = 0;

function ok(cond, what) {
    if (cond) {
        passed++;
    } else {
        failed++;
        printerr(`FAIL: ${what}`);
    }
}

async function throws(fn, re, what) {
    try {
        await fn();
        ok(false, `${what} (no error)`);
    } catch (e) {
        ok(re.test(e.message), `${what}: ${e.message}`);
    }
}

function write(p, textIn) {
    GLib.mkdir_with_parents(GLib.path_get_dirname(p), 0o755);
    GLib.file_set_contents(p, textIn);
}

const exists = p => GLib.file_test(p, GLib.FileTest.EXISTS);

// A store on its own flows folder and its own ~/.claude (another computer).
function useHome(name) {
    GLib.setenv('TICKET_PROGRESS_FLOWS', path(name, 'flows.json'), true);
    GLib.setenv('TICKET_PROGRESS_FLOWS_DIR', path(name, 'flows'), true);
    GLib.setenv('CLAUDE_CONFIG_DIR', path(name, 'claude'), true);
    GLib.setenv('CLAUDE_PROJECT_DIR', path(name, 'project'), true);
    return new FlowStore(null);
}

// ---- start the fake GitLab; it stops when its stdin closes ----
const proc = Gio.Subprocess.new(['python3', '-c',
    'import sys; sys.path.insert(0, sys.argv[1]); from test_flow_market import FakeGitLab; ' +
    'g = FakeGitLab(); print(g.url, flush=True); sys.stdin.read()', `${repo}/mcp`],
Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE);
const url = await new Promise((resolve, reject) => {
    const s = new Gio.DataInputStream({base_stream: proc.get_stdout_pipe()});
    s.read_line_async(GLib.PRIORITY_DEFAULT, null, (src, res) => {
        try {
            resolve(decoder.decode(src.read_line_finish(res)[0]).trim());
        } catch (e) {
            reject(e);
        }
    });
});

try {
    ok(M.scriptPath().endsWith('/mcp/flow_market.py'), 'the script in the repository');
    // ---- settings ----
    let cfg = await M.config();
    ok(cfg.project === '' && !cfg.has_token, 'no settings at first');
    cfg = await M.setConfig({gitlab_url: url, project: 'team/flows', branch: 'master', token: TOKEN});
    ok(cfg.has_token && cfg.project === 'team/flows', 'saved');
    ok(!JSON.stringify(await M.config()).includes(TOKEN), 'the token is not given back');
    const mode = Gio.File.new_for_path(path('market.json')).query_info('unix::mode', 0, null).get_attribute_uint32('unix::mode');
    ok((mode & 0o077) === 0, `only the user can read the settings (${(mode & 0o777).toString(8)})`);
    await throws(() => M.setConfig({project: '../x'}), /project/i, 'a bad project');
    await throws(() => M.setConfig({gitlab_url: 'http://gitlab.example.com'}), /https/i, 'http only for localhost');
    ok((await M.list()).items.length === 0, 'an empty repository');

    // ---- publish from this computer ----
    const a = useHome('a');
    write(path('a', 'claude', 'skills', 'bench-test', 'SKILL.md'), '---\nname: bench-test\ndescription: Bench.\n---\nRun it.\n');
    const hil = a.saveStage(null, {name: 'Bench test', icon: 'chip', skill: 'bench-test', gate: true,
        description: 'Run the HIL bench.'}, 'hil');
    const bench = a.addProfile('Bench flow', ['requirements', hil], {id: 'bench'});
    ok(bench === 'bench' && hil === 'hil', 'local items');
    let r = await M.publish('flow', 'bench', 'Add the bench flow');
    ok(r.ok && r.merged, `published and merged: ${r.text}`);
    let list = await M.list();
    const by = Object.fromEntries(list.items.map(i => [`${i.type}:${i.id}`, i]));
    ok(by['flow:bench']?.state === 'installed', 'the flow is installed here');
    ok(by['stage:hil'] && by['skill:bench-test'], 'the stage and the skill went with it');
    ok(list.repo.branch === 'master' && list.repo.url === `${url}/team/flows`, 'the repo');

    // ---- install on another computer ----
    const b = useHome('b');
    ok(b.profileIds().length > 0, 'the defaults on the other computer');
    list = await M.list();
    ok(list.items.find(i => i.type === 'flow' && i.id === 'bench').state === 'new', 'not installed there');
    r = await M.install('flow', 'bench');
    ok(r.ok && r.text.includes('/do-flow bench-flow'), `installed: ${r.text}`);
    b.load();
    ok(b.profile('bench')?.stages.join() === 'requirements,hil', 'the profile');
    ok(exists(path('b', 'claude', 'skills', 'bench-test', 'SKILL.md')), 'the skill');
    // A local change: a conflict, then replace.
    b.saveStage('hil', {name: 'My bench', icon: 'chip', instructions: 'mine'});
    ok((await M.list()).items.find(i => i.id === 'hil').state === 'different', 'changed here');
    r = await M.install('stage', 'hil');
    ok(!r.ok && r.conflicts?.length === 1, 'a conflict');
    r = await M.install('stage', 'hil', true);
    ok(r.ok, 'replaced');
    b.load();
    ok(b.stage('hil').name === 'Bench test', 'the repository version');
    await throws(() => M.install('flow', 'nothing'), /no flow/i, 'an unknown item');

    // ---- no token: no publish ----
    await M.setConfig({token: ''});
    ok(!(await M.config()).has_token, 'the token is removed');
    await throws(() => M.publish('stage', 'hil'), /token/i, 'publish needs a token');
    await M.setConfig({token: TOKEN});

    // ---- the view (only with a display) ----
    const Gtk = (await import('gi://Gtk?version=4.0')).default;
    if (Gtk.init_check()) {
        const Adw = (await import('gi://Adw?version=1')).default;
        Adw.init();
        const {MarketView} = await import('../src/market-view.js');
        const toasts = [];
        const loaded = () => new Promise(resolve => {
            const id = view.connect('loaded', () => {
                view.disconnect(id);
                resolve();
            });
        });
        const win = new Adw.ApplicationWindow({default_width: 1000, default_height: 700});
        const view = new MarketView({window: win, store: b, switcher: () => new Gtk.Label({label: 'x'}),
            toast: t => toasts.push(t), openProfile: () => {}, showMarket: c => view.show(c)});
        win.set_content(view);
        await loaded();
        const titles = w => {
            const out = [];
            const walk = x => {
                for (let c = x.get_first_child(); c; c = c.get_next_sibling()) {
                    if (c.title !== undefined && typeof c.title === 'string')
                        out.push(c.title);
                    if (c.label !== undefined && typeof c.label === 'string')
                        out.push(c.label);
                    walk(c);
                }
            };
            walk(w);
            return out.join('\n');
        };
        const content = () => view._nav.get_visible_page();
        ok(titles(content()).includes('Bench flow'), 'the flows page shows the repository flow');
        ok(view._rows.get('flow')._sub.label.startsWith('1 '), 'the flow count');
        view.show('settings');
        ok(/GitLab address/.test(titles(content())) && /Remove the saved token/.test(titles(content())), 'settings page');
        view.show('account');
        ok(view._category === 'settings', '"account" is the settings page');
        view.show('readme');
        ok(content().title === 'README', 'the README page');
        // Share with a token: a dialog; "publish" pushes.
        b.saveStage('hil', {name: 'Bench test', icon: 'chip', skill: 'bench-test', gate: true,
            description: 'Run the HIL bench two times.'});
        view.shareStage('hil');
        ok(view.lastDialog?.heading?.includes('Bench test'), 'the publish dialog');
        const done = loaded();
        view.lastDialog.emit('response', 'publish');
        await done;
        ok(toasts.some(t => /merged|Published/i.test(t)), `published from the view: ${toasts.join(' | ')}`);
        win.destroy();
    } else {
        print('No display: the view is not tested.');
    }
} catch (e) {
    failed++;
    printerr(`FAIL: ${e.message}\n${e.stack}`);
} finally {
    proc.force_exit();
}

print(`${passed} passed, ${failed} failed`);
System.exit(failed ? 1 : 0);
