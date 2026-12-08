// Answers and messages from the human to the agent. The app adds one file for each item to
// the hidden inbox folder of the ticket. The MCP server reads them, puts them in the ticket
// and deletes them (mcp/ticket_progress_mcp.py, consume_inbox). The app never writes the
// ticket file itself.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const TICKET_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const encoder = new TextEncoder();

export function inboxDir(stateDir, ticketId) {
    if (!TICKET_ID_RE.test(String(ticketId)))
        throw new Error(`Not a ticket ID: ${ticketId}`);
    return GLib.build_filenamev([stateDir, `.${ticketId}.inbox`]);
}

// item: {kind: 'answer', question, choices, text} or {kind: 'message', text, stage}
export function sendToAgent(stateDir, ticketId, item) {
    const dir = inboxDir(stateDir, ticketId);
    GLib.mkdir_with_parents(dir, 0o700);
    const name = `${Date.now()}-${GLib.uuid_string_random().slice(0, 8)}.json`;
    const body = JSON.stringify({...item, at: Date.now() / 1000});
    // A temp file, then a rename: the server never reads half a file.
    GLib.file_set_contents_full(GLib.build_filenamev([dir, name]), encoder.encode(body),
        GLib.FileSetContentsFlags.CONSISTENT, 0o600);
}

// The number of items that the agent did not read yet.
export function pendingCount(stateDir, ticketId) {
    let n = 0;
    try {
        const en = Gio.File.new_for_path(inboxDir(stateDir, ticketId))
            .enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
        let info;
        while ((info = en.next_file(null))) {
            const name = info.get_name();
            if (name.endsWith('.json') && !name.startsWith('.'))
                n++;
        }
        en.close(null);
    } catch {
        // no inbox
    }
    return n;
}

export function removeInbox(stateDir, ticketId) {
    try {
        const dir = Gio.File.new_for_path(inboxDir(stateDir, ticketId));
        const en = dir.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        let info;
        while ((info = en.next_file(null)))
            dir.get_child(info.get_name()).delete(null);
        en.close(null);
        dir.delete(null);
    } catch {
        // gone
    }
}

// The question that waits for the human (the last one with no answer), or null. Not from
// ticket.attention: ticket_needs_human replaces it, but the question stays open.
export function openQuestion(ticket) {
    if (!Array.isArray(ticket?.questions))
        return null;
    const q = ticket.questions.findLast(x => x && !x.answer);
    return q && typeof q.text === 'string' ? q : null;
}
