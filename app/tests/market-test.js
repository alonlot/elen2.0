// Tests for app/src/market.js against a real marketplace server.
// Run: gjs -m app/tests/market-test.js        (exit code 0 = all tests passed)
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import System from 'system';

const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const repo = GLib.path_get_dirname(GLib.path_get_dirname(here));
const tmp = GLib.dir_make_tmp('tp-market-XXXXXX');
const path = (...p) => GLib.build_filenamev([tmp, ...p]);
// Before the imports: GLib reads XDG_DATA_HOME one time.
GLib.setenv('XDG_DATA_HOME', path('data'), true);
GLib.setenv('TICKET_PROGRESS_MARKET_CONFIG', path('market.json'), true);

const {FlowStore} = await import('../src/flows.js');
const M = await import('../src/market.js');

const encoder = new TextEncoder();
const decoder = new TextDecoder();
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

function read(p) {
    return decoder.decode(GLib.file_get_contents(p)[1]);
}

// A store on its own flows folder, and its own ~/.claude.
function useHome(name) {
    GLib.setenv('TICKET_PROGRESS_FLOWS', path(name, 'flows.json'), true);
    GLib.setenv('TICKET_PROGRESS_FLOWS_DIR', path(name, 'flows'), true);
    GLib.setenv('CLAUDE_CONFIG_DIR', path(name, 'claude'), true);
    return new FlowStore(null);
}

// ---- start the server on a free port ----
const proc = Gio.Subprocess.new(['python3', `${repo}/marketplace/marketplace_server.py`, '--db', path('m.db'),
    'serve', '--port', '0', '--quiet'], Gio.SubprocessFlags.STDOUT_PIPE);
const line = await new Promise((resolve, reject) => {
    const s = new Gio.DataInputStream({base_stream: proc.get_stdout_pipe()});
    s.read_line_async(GLib.PRIORITY_DEFAULT, null, (src, res) => {
        try {
            resolve(decoder.decode(src.read_line_finish(res)[0]));
        } catch (e) {
            reject(e);
        }
    });
});
const url = /(http:\/\/[^ ]+)/.exec(line)[1];

try {
    // ---- account ----
    const anon = new M.MarketClient({url});
    const info = await anon.info();
    ok(info.api === 1, 'info');
    const alice = new M.MarketClient({url, user: 'Alice'});
    ok(alice.user === 'alice', 'the name is lower case');
    ok((await alice.me()).name === 'alice', 'me');
    await throws(() => anon.me(), /Set your name/, 'me without a name');
    ok(M.cleanUser('../x') === '' && M.cleanUser(' Bob-2 ') === 'bob-2', 'clean user name');
    M.saveConfig({url, user: 'alice', token: 'old'});
    ok(!read(M.configPath()).includes('token'), 'no token in the config file');
    ok(M.loadConfig().user === 'alice', 'load config');
    ok(M.normalizeUrl('HTTP://Example.COM:8787/') === 'http://example.com:8787', 'normalize url');
    await throws(() => M.normalizeUrl('ftp://x'), /http/, 'only http and https');
    ok(M.isInsecure('http://10.0.0.5:8787') && !M.isInsecure('http://127.0.0.1:8787') &&
        !M.isInsecure('https://x.org'), 'insecure check');

    // ---- alice uploads a skill, a stage and a flow ----
    const a = useHome('alice');
    const skillDir = path('alice', 'claude', 'skills', 'grill-me');
    write(`${skillDir}/SKILL.md`, '---\nname: grill-me\ndescription: Ask until it is clear.\n---\nAsk one question at a time.\n');
    write(`${skillDir}/scripts/run.sh`, 'echo hi\n');
    write(`${skillDir}/.env`, 'SECRET=1\n');
    GLib.file_set_contents(`${skillDir}/logo.bin`, new Uint8Array([0, 1, 2, 255]));
    Gio.File.new_for_path(`${skillDir}/link.md`).make_symbolic_link('/etc/hostname', null);
    const folder = M.readSkillFolder(`${skillDir}/SKILL.md`);
    ok(!folder.error && folder.name === 'grill-me', `read skill folder ${folder.error}`);
    ok(JSON.stringify(folder.files) === JSON.stringify(['SKILL.md', 'logo.bin', 'scripts/run.sh']), `files ${folder.files}`);
    ok(folder.skipped.map(s => s.path).sort().join() === '.env,link.md', 'hidden files and links are not sent');
    const dry = await alice.upload('skill', 'grill-me', folder.content, '', true);
    ok(dry.dry_run && dry.new_item, 'dry run');
    ok((await alice.upload('skill', 'grill-me', folder.content, 'first')).version === 1, 'upload skill');

    const sid = a.saveStage(null, {name: 'Requirements', icon: 'requirements', skill: 'grill-me',
        skill_path: `${skillDir}/SKILL.md`, instructions: 'Grill.',
        outputs: [{id: 'unclear', name: 'Unclear', description: 'Ask again.'}]}, 'requirements');
    const gate = a.saveStage(null, {name: 'Hand over', icon: 'flag', gate: true});
    const pid = a.addProfile('Tiny flow', [sid, gate], {id: 'tiny_flow', description: 'Two stages',
        routes: [{from: sid, output: 'unclear', to: sid, max: 5}]});
    const stageUp = await alice.upload('stage', 'requirements', M.stageContent(a, sid));
    ok(stageUp.requires.skills[0]?.name === 'grill-me', 'stage pins the skill');
    ok(!JSON.stringify(M.stageContent(a, sid)).includes(GLib.get_home_dir()) &&
        !JSON.stringify(M.stageContent(a, sid)).includes('skill_path'), 'no local path in the upload');
    ok(M.marketName(pid) === 'tiny-flow', 'market name');
    ok((await alice.upload('flow', 'tiny-flow', M.flowContent(a, pid))).version === 1, 'upload flow');
    a.destroy();

    // ---- bob installs the flow ----
    const b = useHome('bob');
    const bob = new M.MarketClient({url, user: 'bob'});
    b.saveStage(null, {name: 'Mine'}, sid);   // the ID is taken: the installed stage gets another one
    let plan = await M.planInstall(bob, b, 'flow', 'tiny-flow', 1);
    ok(plan.skills.length === 1 && plan.skills[0].state === 'new', 'plan: new skill');
    let res = await M.runInstall(bob, b, plan);
    const bobSkill = path('bob', 'claude', 'skills', 'grill-me');
    ok(read(`${bobSkill}/SKILL.md`).includes('one question'), 'skill installed');
    ok(GLib.file_get_contents(`${bobSkill}/logo.bin`)[1].join() === '0,1,2,255', 'binary file installed');
    const runMode = Gio.File.new_for_path(`${bobSkill}/scripts/run.sh`).query_info('unix::mode', 0, null)
        .get_attribute_uint32('unix::mode');
    ok((runMode & 0o111) === 0, 'no exec bit');
    ok(!GLib.file_test(`${bobSkill}/.env`, GLib.FileTest.EXISTS), 'no hidden file');
    ok(JSON.parse(read(`${bobSkill}/.marketplace.json`)).version === 1, 'marker');
    const prof = b.profile(res.profile);
    ok(res.profile === 'tiny-flow' && prof.name === 'Tiny flow' && prof.stages.length === 2, 'profile added');
    ok(b.stage(prof.stages[0]).skill_path === `${bobSkill}/SKILL.md`, 'skill path set');
    ok(b.stage(prof.stages[1]).gate === true, 'gate kept');
    ok(b.stage(prof.stages[0]).outputs[0]?.name === 'Unclear', 'outputs kept');
    ok(prof.stages[0] !== sid && prof.routes[0]?.to === prof.stages[0] && prof.routes[0].max === 5,
        `the routes use the local stage IDs ${JSON.stringify(prof.routes)}`);
    ok(M.installedVersion(b, bob.url, 'flow', 'tiny-flow') === 1, 'installed version flow');
    ok(M.installedVersion(b, bob.url, 'skill', 'grill-me') === 1, 'installed version skill');
    ok((await anon.item('flow', 'tiny-flow')).downloads === 1, 'install is counted');

    // The source stays after a reload of the flows folder.
    const b2 = new FlowStore(null);
    ok(b2.profile('tiny-flow').source?.name === 'tiny-flow', 'source saved in the flows folder');
    b2.destroy();

    // ---- update: alice changes the flow and the skill, bob installs again ----
    const a2 = useHome('alice');
    const gateId = a2.profile('tiny_flow').stages[1];
    a2.saveStage(gateId, {...a2.stage(gateId), description: 'Done.'});
    write(`${skillDir}/SKILL.md`, '---\nname: grill-me\ndescription: Ask until it is clear.\n---\nAsk short questions.\n');
    await alice.upload('skill', 'grill-me', M.readSkillFolder(`${skillDir}/SKILL.md`).content);
    ok((await alice.upload('flow', 'tiny-flow', M.flowContent(a2, 'tiny_flow'))).version === 2, 'flow v2');
    a2.destroy();
    GLib.setenv('TICKET_PROGRESS_FLOWS', path('bob', 'flows.json'), true);
    GLib.setenv('TICKET_PROGRESS_FLOWS_DIR', path('bob', 'flows'), true);
    GLib.setenv('CLAUDE_CONFIG_DIR', path('bob', 'claude'), true);
    plan = await M.planInstall(bob, b, 'flow', 'tiny-flow', 2);
    ok(plan.profile === 'tiny-flow' && plan.skills[0].state === 'update' && plan.skills[0].version === 2, 'plan: update');
    res = await M.runInstall(bob, b, plan);
    const defaults = JSON.parse(new TextDecoder().decode(
        GLib.file_get_contents(GLib.build_filenamev([repo, 'mcp', 'default-flows.json']))[1]));
    const nProfiles = Object.keys(defaults.profiles).length, nStages = Object.keys(defaults.stages).length;
    ok(b.profileIds().length === nProfiles + 1 && b.stageIds().length === nStages + 3,
        `no new copies (${b.profileIds().length} profiles, ${b.stageIds().length} stages)`);
    ok(b.stage(b.profile('tiny-flow').stages[1]).description === 'Done.', 'stage updated');
    ok(read(`${bobSkill}/SKILL.md`).includes('short questions'), 'skill updated');
    ok(GLib.file_test(path('data', 'ticket-progress', 'skill-backups'), GLib.FileTest.IS_DIR), 'old skill in the backups');
    b.destroy();

    // ---- conflict with a skill that is not from the marketplace ----
    const c = useHome('carol');
    const own = path('carol', 'claude', 'skills', 'grill-me', 'SKILL.md');
    write(own, '---\nname: grill-me\ndescription: Mine.\n---\nMy own skill.\n');
    plan = await M.planInstall(bob, c, 'stage', 'requirements', 1);
    ok(plan.skills[0].state === 'conflict' && plan.skills[0].version === 1, 'plan: conflict, pinned v1');
    res = await M.runInstall(bob, c, plan);
    ok(read(own).includes('My own skill') && res.kept[0] === 'grill-me', 'own skill kept');
    ok(c.stage(res.stage).skill_path === own, 'stage uses the own skill');
    res = await M.runInstall(bob, c, plan, {replaceConflicts: true});
    ok(read(own).includes('one question'), 'replaced with the pinned version 1');
    c.destroy();

    // ---- the app does not trust the server ----
    const v = await anon.version('skill', 'grill-me', 1);
    await throws(() => M.verifyVersion({...v, content_json: v.content_json.replace('one', 'two')}, 'skill', 'grill-me'),
        /SHA-256/, 'changed content');
    await throws(() => M.verifyVersion(v, 'skill', 'grill-me', 'a'.repeat(64)), /pinned/, 'wrong pin');
    const evil = {files: [{path: 'SKILL.md', text: '---\nname: x\n---\n'}, {path: '../../.bashrc', text: 'rm -rf ~'}]};
    const evilJson = JSON.stringify(evil);
    await throws(() => M.verifyVersion({content_json: evilJson, sha256: M.sha256(evilJson), version: 1}, 'skill', 'x'),
        /not permitted/, 'path traversal');
    await throws(() => M.installSkill(url, {name: 'x', version: 1, content: evil}), /not permitted/, 'install traversal');
    await throws(() => bob.upload('flow', 'tiny-flow', M.flowContent(new FlowStore(null), 'firmware')), /belongs to alice/,
        'name of another user');
    await throws(() => new M.MarketClient({url: 'http://127.0.0.1:1'}).info(), /Cannot connect/, 'no server');
} catch (e) {
    failed++;
    printerr(`ERROR: ${e.message}\n${e.stack}`);
} finally {
    proc.force_exit();
    GLib.spawn_command_line_sync(`rm -rf ${GLib.shell_quote(tmp)}`);
}

print(`${passed} passed, ${failed} failed`);
System.exit(failed ? 1 : 0);
