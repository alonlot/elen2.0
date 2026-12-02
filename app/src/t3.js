// Link between a ticket and the T3 Code thread that runs it. (first draft)
import Gtk from 'gi://Gtk?version=4.0';

export function threadOf(ticket) {
    const t3 = ticket?.t3;
    return t3 && typeof t3.thread_id === 'string' && t3.thread_id ? t3 : null;
}

export function openThread(window, thread) {
    if (!thread)
        return 'This ticket has no T3 Code thread.';
    if (!/^https?:\/\//.test(thread.url ?? ''))
        return 'No link for this thread.';
    new Gtk.UriLauncher({uri: thread.url}).launch(window, null, null);
    return null;
}
