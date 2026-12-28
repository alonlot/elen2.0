// Tests for the flows folder: app/src/flowfiles.js and the FlowStore, and that the app and
// the MCP server read and write the same files.
// Run: gjs -m app/tests/flows-test.js        (exit code 0 = all tests passed)
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import System from 'system';

const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const repo = GLib.path_get_dirname(GLib.path_get_dirname(here));
const tmp = GLib.dir_make_tmp('tp-flows-XXXXXX');
const path = (...p) => GLib.build_filenamev([tmp, ...p]);

const Files = await import('../src/flowfiles.js');
const {FlowStore} = await import('../src/flows.js');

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

function eq(a, b, what) {
    const ja = JSON.stringify(a), jb = JSON.stringify(b);
    ok(ja === jb, `${what}\n  got:  ${ja}\n  want: ${jb}`);
}

const exists = p => GLib.file_test(p, GLib.FileTest.EXISTS);
const read = p => Files.readText(p);

function write(p, textIn) {
    GLib.mkdir_with_parents(GLib.path_get_dirname(p), 0o755);
    GLib.file_set_contents(p, textIn);
}

// A store on its own folder.
function useHome(name) {
    GLib.setenv('TICKET_PROGRESS_FLOWS', path(name, 'flows.json'), true);
    GLib.setenv('TICKET_PROGRESS_FLOWS_DIR', path(name, 'flows'), true);
    GLib.setenv('CLAUDE_CONFIG_DIR', path(name, 'claude'), true);
    GLib.setenv('CLAUDE_PROJECT_DIR', path(name, 'project'), true);
}

// Run Python code with the MCP server module (the same environment as this test).
function py(code) {
    const proc = Gio.Subprocess.new(['python3', '-c',
        `import sys, json; sys.path.insert(0, ${JSON.stringify(`${repo}/mcp`)}); import ticket_progress_mcp as tp\n${code}`],
    Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
    const [, out, err] = proc.communicate_utf8(null, null);
    if (!proc.get_successful())
        throw new Error(`python failed: ${err}`);
    return out;
}

// Wait for the file monitors and the debounce.
function spin(ms) {
    const loop = new GLib.MainLoop(null, false);
    GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
        loop.quit();
        return GLib.SOURCE_REMOVE;
    });
    loop.run();
}

// ---- front matter ----
{
    const values = [['name', "Plan: the 'hard' part"], ['icon', 'plan'], ['description', 'yes'], ['gate', true],
        ['empty', ''], ['dash', '- not a list'], ['hash', 'a #b'], ['stages', ['a', 'b-2', 'true']], ['none', []],
        ['source', {server: 's', version: 2}], ['unicode', 'Prüfung, 日本'], ['quote', 'say "hi"\nnext line'],
        ['lead', ' x']];
    const {front, body} = Files.fmRead(Files.fmWrite(values, '# Body\n\nText.'));
    eq(front, Object.fromEntries(values), 'front matter round trip');
    eq(body, '# Body\n\nText.', 'body round trip');

    const hand = Files.fmRead('---\nname: Hand made   \n# c\nicon: \'chip\'\ngate: no\nstages: [one, two]\n' +
        'description: >\n  first line\n  second line\nlist:\n  - x\n  - "y z"\n---\nbody\n');
    eq(hand.front, {name: 'Hand made', icon: 'chip', gate: false, stages: ['one', 'two'],
        description: 'first line second line', list: ['x', 'y z']}, 'hand written front matter');
    for (const bad of ['name: x\n---\n', '---\nname: x\n', '---\nname: "open\n---\n', '---\njust text\n---\n']) {
        let threw = false;
        try {
            Files.fmRead(bad);
        } catch {
            threw = true;
        }
        ok(threw, `bad front matter is refused: ${JSON.stringify(bad)}`);
    }

    // The two writers make the same text.
    const stage = {name: 'Bench test: HIL', icon: 'chip', description: 'Run it on the bench.', skill: 'bench',
        skill_path: '/x/bench/SKILL.md', gate: true, instructions: '1. Flash.\n2. Run.',
        outputs: [{id: 'fails', name: 'Fails: "again"', description: 'Prüfung, 日本'}],
        source: {server: 'https://m', type: 'stage', name: 'bench', version: 3}};
    const profile = {name: 'Bench', description: '', stages: ['a', 'b'], notes: 'Why: because.',
        routes: [{from: 'b', output: 'fails', to: 'a', max: 2}],
        source: {server: 'https://m', type: 'flow', name: 'bench', version: 1}};
    const pyOut = JSON.parse(py(`print(json.dumps([tp.stage_file_text(json.loads(${JSON.stringify(JSON.stringify(stage))})),
  tp.profile_file_text(json.loads(${JSON.stringify(JSON.stringify(profile))})),
  tp.settings_text("bench", ["/a", "/b"]), tp.settings_text("x", [])]))`));
    eq(Files.stageFileText(stage), pyOut[0], 'stage file text is the same as Python');
    eq(Files.profileFileText(profile), pyOut[1], 'profile file text is the same as Python');
    eq(Files.settingsText('bench', ['/a', '/b']), pyOut[2], 'settings text is the same as Python');
    eq(Files.settingsText('x', []), pyOut[3], 'empty settings text is the same as Python');
}

// ---- migration from flows.json ----
{
    useHome('mig');
    write(path('mig', 'flows.json'), JSON.stringify({
        default_profile: 'quick',
        stages: {
            grill: {name: 'Grill me', icon: 'requirements', skill: 'grilling', description: 'Ask.'},
            code: {name: 'Code', icon: 'implement', instructions: 'Write it.'},
        },
        profiles: {quick: {name: 'Quick', stages: ['grill', 'code', 'code']}},
    }));
    const store = new FlowStore(null);
    ok(!store.folderExists, 'no folder before the first change');
    ok(!store.fromDefault, 'the old file is read');
    eq(store.profile('quick').stages, ['grill', 'code', 'code'], 'a stage can be two times in a profile');
    store.setDefault('quick');
    ok(store.folderExists, 'the first change makes the folder');
    ok(exists(path('mig', 'flows', 'stages', 'grill.md')), 'stage file written');
    ok(exists(path('mig', 'flows', 'profiles', 'quick.md')), 'profile file written');
    ok(!exists(path('mig', 'flows.json')) && exists(path('mig', 'flows.json.migrated')), 'old file renamed');
    const pyFlows = JSON.parse(py('print(json.dumps(tp.load_flows()))'));
    ok(pyFlows[1] === path('mig', 'flows'), 'the server reads the folder');
    eq(pyFlows[0].profiles.quick.stages, ['grill', 'code', 'code'], 'the server reads the profile');
    eq(pyFlows[0].stages.code.instructions, 'Write it.', 'the server reads the instructions');
    store.destroy();
}

// ---- the server makes the folder, the app reads it the same ----
{
    useHome('srv');
    py('tp.ensure_flows_folder()');
    const pyFlows = JSON.parse(py('print(json.dumps(tp.load_flows()[0]))'));
    const store = new FlowStore(null);
    ok(store.folderExists && !store.fromDefault, 'app reads the folder made by the server');
    eq(store.problems, [], 'no problems in the default files');
    eq(store.profileIds().sort(), Object.keys(pyFlows.profiles).sort(), 'same profiles');
    for (const [id, st] of Object.entries(pyFlows.stages)) {
        const mine = store.stage(id);
        eq([mine.name, mine.icon, mine.gate, mine.instructions, mine.description],
            [st.name, st.icon, st.gate, st.instructions, st.description], `same stage ${id}`);
        eq(mine.outputs, st.outputs, `same outputs ${id}`);
    }
    for (const [id, pr] of Object.entries(pyFlows.profiles))
        eq(store.profile(id).routes, pr.routes, `same routes ${id}`);
    eq(store.defaultProfile, pyFlows.default_profile, 'same default profile');

    // An empty profile (the human is in the middle of an edit) is not a problem.
    const emptyId = store.addProfile('Empty one', []);
    ok(/stages: \[\]/.test(read(path('srv', 'flows', 'profiles', `${emptyId}.md`))), 'empty list written as []');
    const emptyCheck = JSON.parse(py('print(tp.call_tool("flow_check", {})[0])'));
    ok(emptyCheck.ok && emptyCheck.warnings.some(w => w.includes(`${emptyId}.md: no stages`)), 'empty profile is a warning');
    store.deleteProfile(emptyId);

    // An unrelated change does not rewrite other files.
    const planFile = path('srv', 'flows', 'stages', 'plan.md');
    const planBefore = read(planFile);
    const mtime = () => Gio.File.new_for_path(planFile).query_info('time::modified-usec,time::modified', 0, null)
        .get_modification_date_time().to_unix_usec();
    const t0 = mtime();
    store.saveStage('implement', {...store.stage('implement'), description: 'Changed by the app.'});
    ok(read(planFile) === planBefore && mtime() === t0, 'other stage files are not written');
    ok(/Changed by the app/.test(read(path('srv', 'flows', 'stages', 'implement.md'))), 'the changed stage is written');

    // An agent adds a stage and a profile while the app is open.
    py(`print(tp.call_tool("stage_save", {"id": "agent-stage", "name": "From the agent", "description": "x", "instructions": "y", "icon": "sparkle"}))
print(tp.call_tool("profile_save", {"id": "agent-flow", "name": "Agent flow", "stages": ["plan", "agent-stage"]}))`);
    // Before the app sees it, the app saves another change: the agent files stay.
    store.saveStage('plan', {...store.stage('plan'), description: 'Also changed.'});
    ok(exists(path('srv', 'flows', 'stages', 'agent-stage.md')), 'an app save keeps a stage that an agent made');
    let changes = 0;
    store._onChange = () => changes++;
    spin(700);
    ok(changes >= 1, 'the app sees the change on disk');
    ok(store.stage('agent-stage')?.name === 'From the agent', 'the app reads the agent stage');
    eq(store.profile('agent-flow')?.stages, ['plan', 'agent-stage'], 'the app reads the agent profile');

    // The app deletes only what it deleted.
    store.deleteProfile('agent-flow');
    ok(!exists(path('srv', 'flows', 'profiles', 'agent-flow.md')), 'deleted profile file is gone');
    ok(exists(path('srv', 'flows', 'stages', 'agent-stage.md')), 'its stage stays in the library');
    store.deleteStage('agent-stage');
    ok(!exists(path('srv', 'flows', 'stages', 'agent-stage.md')), 'deleted stage file is gone');

    // A bad file is a problem. The app does not change it.
    const bad = path('srv', 'flows', 'stages', 'broken.md');
    write(bad, 'no front matter here');
    write(path('srv', 'flows', 'profiles', 'lost.md'), '---\nname: Lost\nstages:\n  - ghost\n---\n');
    changes = 0;
    spin(700);
    ok(changes >= 1, 'the app sees the bad files');
    ok(store.problems.some(p => p.startsWith('stages/broken.md: line 1')), `problem for the bad file: ${store.problems}`);
    ok(store.problems.some(p => /lost.md: no stage file for ghost/.test(p)), 'problem for a missing stage');
    ok(/flow file problems/.test(store.problem), `banner text: ${store.problem}`);
    store.setDefault('firmware');
    ok(read(bad) === 'no front matter here', 'the app does not write a bad file');
    const check = JSON.parse(py('print(tp.call_tool("flow_check", {})[0])'));
    ok(!check.ok && check.problems.some(p => p.startsWith('stages/broken.md')), 'the server finds the same problem');

    // Its own writes do not make the app read the folder again.
    GLib.unlink(bad);
    GLib.unlink(path('srv', 'flows', 'profiles', 'lost.md'));
    spin(500);
    changes = 0;
    store.saveStage('plan', {...store.stage('plan'), description: 'Third change.'});
    const after = changes;
    spin(500);
    ok(changes === after, 'no reload after the app\'s own write');
    store.destroy();
}

// ---- outputs and routes ----
{
    useHome('routes');
    const store = new FlowStore(null);
    const out = {id: 'needs-development', name: 'Needs development', description: 'More work.'};
    const small = {id: 'trivial', name: 'Trivial', description: ''};
    const pid = store.batch(() => {
        for (const id of ['code', 'cr', 'extra', 'ship'])
            store.saveStage(null, {name: id, instructions: 'x', outputs: id === 'cr' ? [out, small] : []}, id);
        const p = store.addProfile('Routes', ['code', 'cr', 'extra', 'ship'], {id: 'routes'});
        store.setRoute(p, 'cr', out.id, {to: 'code', max: 2});
        store.setRoute(p, 'cr', small.id, {to: 'ship'});
        return p;
    });
    eq(store.outputsAt(pid, 1).map(o => [o.kind, o.n, o.max]), [['back', 1, 2], ['skip', 4, 3]], 'the routes of a stage');
    eq(store.routeChoices(pid, 1).map(c => c.to), ['next', 'human', 'code', 'cr', 'ship'], 'the targets to select');

    // The server reads the same, and both find the same target and the same problems.
    const both = (order, routes, gates = []) => {
        const stages = Object.fromEntries(['code', 'cr', 'extra', 'ship', 'verify-tests'].map(s =>
            [s, {gate: gates.includes(s), outputs: s === 'cr' ? [out, small] : []}]));
        const mine = [Files.cleanRoutes(routes, order, stages), Files.routeProblems(routes, order, stages),
            order.flatMap((_s, i) => [...order, 'next', 'human', 'ghost'].map(to => Files.routeTarget(order, stages, i, to)))];
        const server = JSON.parse(py(`o, r, s = json.loads(${JSON.stringify(JSON.stringify([order, routes, stages]))})
print(json.dumps([tp.clean_routes(r, o, s), tp.route_problems(r, o, s),
  [tp.route_target(o, s, i, to) for i in range(len(o)) for to in [*o, "next", "human", "ghost"]]]))`));
        eq(mine, server, `app and server agree on ${JSON.stringify([order, routes, gates])}`);
        return mine;
    };
    const go = (to, extra = {}) => ({from: 'cr', output: 'trivial', to, ...extra});
    both(['code', 'cr', 'extra', 'ship'], [go('ship'), go('code')]);
    both(['code', 'cr', 'code', 'cr'], [go('code', {max: 0}), go('x'), 'bad', {from: 'code', output: 'no', to: 'cr'}]);
    both(['code', 'cr', 'verify-tests', 'ship'], [go('ship', {max: 5})]);
    both(['code'], 'text');
    const [, problems] = both(['code', 'cr', 'extra', 'ship'], [go('ship')], ['extra']);
    ok(/skips the stage extra/.test(problems[0]), 'a route cannot skip a gate');

    // A gate between: the target is not in the list, and the route stops for the human.
    store.saveStage('extra', {...store.stage('extra'), gate: true});
    eq([store.outputsAt(pid, 1)[1].kind, store.outputsAt(pid, 1)[1].over], ['human', 'extra'], 'stops at the gate');
    ok(!store.routeChoices(pid, 1).some(c => c.to === 'ship'), 'no choice that skips a gate');

    // The order changes: the route follows its stages.
    store.moveStage(pid, 0, 3);
    eq(store.outputsAt(pid, 0)[0].over, 'extra', 'the target is after the stage now');
    store.moveStage(pid, 3, 0);
    // Another name for the output keeps the route; a copy has its own routes.
    store.saveStage('cr', {...store.stage('cr'), outputs: [{...out, name: 'More work'}, small]});
    eq(store.outputsAt(pid, 1)[0].kind, 'back', 'a new name keeps the route');
    const copy = store.duplicateProfile(pid);
    store.setRoute(copy, 'cr', out.id, {to: 'human'});
    eq([store.profile(pid).routes[0].to, store.profile(copy).routes[0].to], ['code', 'human'], 'each flow has its own route');
    const again = new FlowStore(null);
    for (const id of [pid, copy])
        eq(again.profile(id).routes, store.profile(id).routes, `the routes of ${id} are saved`);
    ok(again.problems.length === 2 && again.problems.every(x => /skips the stage extra/.test(x)), `a problem for each flow ${again.problems}`);
    again.destroy();
    // A stage or an output goes away: also its routes.
    store.saveStage('cr', {...store.stage('cr'), outputs: [out]});
    eq(store.profile(pid).routes.length, 1, 'the route of a deleted output is gone');
    store.deleteStage('code');
    eq(store.profile(pid).routes, [], 'the route to a deleted stage is gone');
    store.destroy();

    const {assignLanes} = await import('../src/route-lines.js');
    eq(assignLanes([[8, 5], [6, 5], [10, 7], [1, 2]]), [1, 0, 0, 0], 'arrows that overlap have their own line');
}

// ---- a folder with no usable profile ----
{
    useHome('empty');
    write(path('empty', 'flows', 'settings.json'), '{}');
    const store = new FlowStore(null);
    ok(store.profileIds().length > 0, 'the defaults are shown when no profile can be read');
    ok(/no profile that can be read/.test(store.problem), 'and the banner says so');
    store.setDefault(store.profileIds()[0]);
    ok(exists(path('empty', 'flows', 'profiles', `${store.profileIds()[0]}.md`)), 'a change writes the defaults');
    store.destroy();
}

GLib.spawn_command_line_sync(`rm -rf ${GLib.shell_quote(tmp)}`);
print(`${passed} passed, ${failed} failed`);
System.exit(failed ? 1 : 0);
