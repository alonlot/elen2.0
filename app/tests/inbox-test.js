// Questions and messages: the app (inbox.js) and the MCP server (Python) together.
// Run: gjs -m app/tests/inbox-test.js
import GLib from 'gi://GLib';
import System from 'system';

const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const repo = GLib.path_get_dirname(GLib.path_get_dirname(here));
const tmp = GLib.dir_make_tmp('tp-inbox-XXXXXX');
const state = GLib.build_filenamev([tmp, 'state']);
const flows = GLib.build_filenamev([tmp, 'flows']);
GLib.mkdir_with_parents(state, 0o700);

const {inboxDir, openQuestion, pendingCount, removeInbox, sendToAgent} = await import('../src/inbox.js');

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

// Calls one MCP tool in a new Python process. Returns the text of the result.
function tool(name, args) {
    const code = 'import json,sys\n' +
        `sys.path.insert(0, ${JSON.stringify(GLib.build_filenamev([repo, 'mcp']))})\n` +
        'import ticket_progress_mcp as m\n' +
        'name, args = json.loads(sys.argv[1])\n' +
        'text, err = m.call_tool(name, args)\n' +
        'print(json.dumps({"text": text, "error": err}))\n';
    const argv = ['python3', '-I', '-c', code, JSON.stringify([name, args])];
    const env = GLib.environ_setenv(GLib.environ_setenv(GLib.get_environ(),
        'TICKET_PROGRESS_DIR', state, true), 'TICKET_PROGRESS_FLOWS_DIR', flows, true);
    const [, out, err, status] = GLib.spawn_sync(null, argv, env, GLib.SpawnFlags.SEARCH_PATH, null);
    const decoder = new TextDecoder();
    if (status !== 0)
        throw new Error(`python failed: ${decoder.decode(err)}`);
    return JSON.parse(decoder.decode(out));
}

function ticket() {
    const [, data] = GLib.file_get_contents(GLib.build_filenamev([state, 'FW-1.json']));
    return JSON.parse(new TextDecoder().decode(data));
}

ok(!tool('ticket_start', {ticket_id: 'FW-1', title: 'Test'}).error, 'ticket_start');
ok(openQuestion(ticket()) === null, 'no open question at the start');

// A question with choices, and an answer from the app.
let r = tool('ticket_ask', {ticket_id: 'FW-1', question: 'Which UART?', wait_seconds: 0,
    choices: [{label: 'UART1', description: 'debug port'}, {label: 'UART2'}], recommended: 'UART1'});
ok(!r.error, `ticket_ask: ${r.text}`);
let q = openQuestion(ticket());
ok(q && q.text === 'Which UART?' && q.choices.length === 2 && q.recommended === 'UART1', 'the app sees the question');
ok(ticket().status === 'waiting', 'the ticket waits for the human');

sendToAgent(state, 'FW-1', {kind: 'answer', question: q.id, choices: ['UART2'], text: 'at 115200'});
ok(pendingCount(state, 'FW-1') === 1, 'one item not read');
ok(openQuestion(ticket()) !== null, 'the question stays open until the server reads the answer');

r = tool('ticket_wait_answer', {ticket_id: 'FW-1', question_id: q.id, wait_seconds: 0});
ok(!r.error && r.text.includes('UART2') && r.text.includes('115200'), `the agent gets the answer: ${r.text}`);
ok(pendingCount(state, 'FW-1') === 0, 'the server deletes the inbox file');
ok(openQuestion(ticket()) === null, 'no open question after the answer');
ok(!ticket().attention, 'the attention is cleared');

// A message for the current stage comes with the next tool result.
tool('ticket_step', {ticket_id: 'FW-1', step: 1, status: 'active'});
sendToAgent(state, 'FW-1', {kind: 'message', text: 'Use the HAL, not registers', stage: 1});
r = tool('ticket_log', {ticket_id: 'FW-1', text: 'working'});
ok(r.text.includes('MESSAGES FROM THE HUMAN') && r.text.includes('Use the HAL'), `message delivered: ${r.text}`);
const msgs = ticket().messages ?? [];
ok(msgs.length === 1 && msgs[0].stage === 1 && msgs[0].delivered, 'the message is in the ticket');
r = tool('ticket_log', {ticket_id: 'FW-1', text: 'again'});
ok(!r.text.includes('Use the HAL'), 'a message comes only one time');

// Bad input does not break the server.
const dir = inboxDir(state, 'FW-1');
GLib.file_set_contents(GLib.build_filenamev([dir, '1-bad.json']), '{not json');
r = tool('ticket_log', {ticket_id: 'FW-1', text: 'x'});
ok(!r.error && pendingCount(state, 'FW-1') === 0, 'a bad file is ignored and deleted');
let threw = false;
try {
    sendToAgent(state, '../etc', {kind: 'message', text: 'x'});
} catch {
    threw = true;
}
ok(threw, 'a bad ticket ID is refused');

removeInbox(state, 'FW-1');
ok(!GLib.file_test(dir, GLib.FileTest.EXISTS), 'removeInbox deletes the folder');

GLib.spawn_command_line_sync(`rm -rf ${GLib.shell_quote(tmp)}`);
print(`${passed} passed, ${failed} failed`);
System.exit(failed ? 1 : 0);
