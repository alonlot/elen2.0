// The inbox of a ticket: answers of the human that the Claude Code hook saved (the human
// answers in T3 Code or Orca, never in this app). The MCP server reads them, puts them in the
// ticket and deletes them (mcp/ticket_progress_mcp.py, consume_inbox). The app only reads
// the open question, and deletes the inbox with the ticket.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const TICKET_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export function inboxDir(stateDir, ticketId) {
    if (!TICKET_ID_RE.test(String(ticketId)))
        throw new Error(`Not a ticket ID: ${ticketId}`);
    return GLib.build_filenamev([stateDir, `.${ticketId}.inbox`]);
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
