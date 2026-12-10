// Questions: the app (inbox.js, read-only) and the MCP server (Python) together. The answer
// comes from the Claude Code hook (the human answers in T3 Code or Orca), not from the app.
// Run: gjs -m app/tests/inbox-test.js
import GLib from 'gi://GLib';
import System from 'system';

const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const repo = GLib.path_get_dirname(GLib.path_get_dirname(here));
const tmp = GLib.dir_make_tmp('tp-inbox-XXXXXX');
const state = GLib.build_filenamev([tmp, 'state']);
const flows = GLib.build_filenamev([tmp, 'flows']);
GLib.mkdir_with_parents(state, 0o700);

const {inboxDir, openQuestion, removeInbox} = await import('../src/inbox.js');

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

// Runs Python code with the server module as m, in a new process. arg is JSON for the code.
function py(body, arg) {
    const code = 'import json,sys\n' +
        `sys.path.insert(0, ${JSON.stringify(GLib.build_filenamev([repo, 'mcp']))})\n` +
        'import ticket_progress_mcp as m\n' +
        'arg = json.loads(sys.argv[1])\n' + body;
    const argv = ['python3', '-I', '-c', code, JSON.stringify(arg)];
    const env = GLib.environ_setenv(GLib.environ_setenv(GLib.get_environ(),
        'TICKET_PROGRESS_DIR', state, true), 'TICKET_PROGRESS_FLOWS_DIR', flows, true);
    const [, out, err, status] = GLib.spawn_sync(null, argv, env, GLib.SpawnFlags.SEARCH_PATH, null);
    const decoder = new TextDecoder();
    if (status !== 0)
        throw new Error(`python failed: ${decoder.decode(err)}`);
    return JSON.parse(decoder.decode(out) || 'null');
}

// Calls one MCP tool. Returns the text of the result.
function tool(name, args) {
    return py('text, err = m.call_tool(*arg)\nprint(json.dumps({"text": text, "error": err}))\n', [name, args]);
}

// The PostToolUse hook of AskUserQuestion: the human clicked in T3 Code or Orca.
function humanClicks(question, answer) {
    py('m.remember_session("s-1", "FW-1")\n' +
       'print(json.dumps(m.native_answer("s-1", {"questions": [{"question": arg[0]}], "answers": {arg[0]: arg[1]}}, None)))\n',
    [question, answer]);
}

// The number of answers in the inbox that the server did not read yet.
function pending() {
    let n = 0;
    try {
        const dir = GLib.Dir.open(inboxDir(state, 'FW-1'), 0);
        let name;
        while ((name = dir.read_name()))
            n += name.endsWith('.json') ? 1 : 0;
        dir.close();
    } catch {
        // no inbox
    }
    return n;
}

function ticket() {
    const [, data] = GLib.file_get_contents(GLib.build_filenamev([state, 'FW-1.json']));
    return JSON.parse(new TextDecoder().decode(data));
}

ok(!tool('ticket_start', {ticket_id: 'FW-1', title: 'Test'}).error, 'ticket_start');
ok(openQuestion(ticket()) === null, 'no open question at the start');

// A question with choices, and an answer from the native question UI.
let r = tool('ticket_ask', {ticket_id: 'FW-1', question: 'Which UART?', wait_seconds: 0,
    choices: [{label: 'UART1', description: 'debug port'}, {label: 'UART2'}], recommended: 'UART1'});
ok(!r.error, `ticket_ask: ${r.text}`);
let q = openQuestion(ticket());
ok(q && q.text === 'Which UART?' && q.choices.length === 2 && q.recommended === 'UART1', 'the app sees the question');
ok(ticket().status === 'waiting', 'the ticket waits for the human');

humanClicks('Which UART?', 'UART2');
ok(pending() === 1, 'one item not read');
ok(openQuestion(ticket()) !== null, 'the question stays open until the server reads the answer');

r = tool('ticket_wait_answer', {ticket_id: 'FW-1', question_id: q.id, wait_seconds: 0});
ok(!r.error && r.text.includes('UART2'), `the agent gets the answer: ${r.text}`);
ok(pending() === 0, 'the server deletes the inbox file');
ok(openQuestion(ticket()) === null, 'no open question after the answer');
ok(!ticket().attention, 'the attention is cleared');

// Bad input does not break the server.
const dir = inboxDir(state, 'FW-1');
GLib.file_set_contents(GLib.build_filenamev([dir, '1-bad.json']), '{not json');
r = tool('ticket_log', {ticket_id: 'FW-1', text: 'x'});
ok(!r.error && pending() === 0, 'a bad file is ignored and deleted');
let threw = false;
try {
    inboxDir(state, '../etc');
} catch {
    threw = true;
}
ok(threw, 'a bad ticket ID is refused');

removeInbox(state, 'FW-1');
ok(!GLib.file_test(dir, GLib.FileTest.EXISTS), 'removeInbox deletes the folder');

GLib.spawn_command_line_sync(`rm -rf ${GLib.shell_quote(tmp)}`);
print(`${passed} passed, ${failed} failed`);
System.exit(failed ? 1 : 0);
