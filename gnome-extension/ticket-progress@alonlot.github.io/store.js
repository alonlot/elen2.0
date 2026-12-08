// Reads the ticket state files that the MCP server writes, and watches the
// folder for changes. One JSON file for each ticket.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

Gio._promisify(Gio.File.prototype, 'enumerate_children_async', 'enumerate_children_finish');
Gio._promisify(Gio.FileEnumerator.prototype, 'next_files_async', 'next_files_finish');
Gio._promisify(Gio.File.prototype, 'load_contents_async', 'load_contents_finish');
Gio._promisify(Gio.File.prototype, 'delete_async', 'delete_finish');

const TICKET_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const decoder = new TextDecoder();

// Same default as the MCP server: $XDG_STATE_HOME/ticket-progress
export function defaultStateDir() {
    return GLib.build_filenamev([GLib.get_user_state_dir(), 'ticket-progress']);
}

export class TicketStore {
    constructor(path, onChange) {
        this._path = path;
        this._onChange = onChange;
        this._timer = 0;
        this._generation = 0;
        this._cancellable = new Gio.Cancellable();
        this._dir = Gio.File.new_for_path(path);

        GLib.mkdir_with_parents(path, 0o700);
        try {
            this._monitor = this._dir.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
            this._monitor.connect('changed', () => this._queueReload());
        } catch (e) {
            console.error(`Ticket Progress: cannot watch ${path}: ${e.message}`);
        }
        this._queueReload(0);
    }

    get path() {
        return this._path;
    }

    // The server writes a temp file and renames it. Wait a short time, so
    // that a burst of changes gives one reload.
    _queueReload(delay = 120) {
        if (this._timer)
            return;
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delay, () => {
            this._timer = 0;
            this._reload().catch(e => {
                if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    console.error(`Ticket Progress: reload failed: ${e.message}`);
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    async _reload() {
        const generation = ++this._generation;
        const tickets = [];
        let enumerator;
        try {
            enumerator = await this._dir.enumerate_children_async('standard::name',
                Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, this._cancellable);
        } catch (e) {
            if (e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND)) {
                this._emit(generation, []);
                return;
            }
            throw e;
        }
        const names = [];
        for (;;) {
            // eslint-disable-next-line no-await-in-loop
            const infos = await enumerator.next_files_async(50, GLib.PRIORITY_DEFAULT, this._cancellable);
            if (!infos.length)
                break;
            for (const info of infos) {
                const name = info.get_name();
                if (name.endsWith('.json') && !name.startsWith('.'))
                    names.push(name);
            }
        }
        enumerator.close(null);

        await Promise.all(names.map(async name => {
            try {
                const [bytes] = await this._dir.get_child(name)
                    .load_contents_async(this._cancellable);
                const ticket = JSON.parse(decoder.decode(bytes));
                if (ticket && typeof ticket === 'object' && TICKET_ID_RE.test(ticket.id ?? '') &&
                    `${ticket.id}.json` === name)
                    tickets.push(ticket);
            } catch (e) {
                if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    throw e;
                // A file can be removed between the list and the read. Skip it.
                if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                    console.warn(`Ticket Progress: skip ${name}: ${e.message}`);
            }
        }));
        this._emit(generation, tickets);
    }

    _emit(generation, tickets) {
        // An older reload that ends late must not overwrite a newer result.
        if (generation !== this._generation || this._cancellable.is_cancelled())
            return;
        tickets.sort((a, b) => (b.updated ?? 0) - (a.updated ?? 0));
        this._onChange(tickets);
    }

    // Remove a ticket from the panel (deletes its state file).
    async remove(id) {
        if (!TICKET_ID_RE.test(id ?? ''))
            return;
        for (const name of [`${id}.json`, `.${id}.lock`]) {
            try {
                // eslint-disable-next-line no-await-in-loop
                await this._dir.get_child(name).delete_async(GLib.PRIORITY_DEFAULT, this._cancellable);
            } catch (e) {
                if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                    console.error(`Ticket Progress: cannot remove ${name}: ${e.message}`);
            }
        }
        // The answers and messages that the agent did not read (see app/src/inbox.js).
        const inbox = this._dir.get_child(`.${id}.inbox`);
        try {
            const en = inbox.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
            let info;
            while ((info = en.next_file(null)))
                inbox.get_child(info.get_name()).delete(null);
            en.close(null);
            inbox.delete(null);
        } catch {
            // no inbox
        }
    }

    destroy() {
        this._cancellable.cancel();
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = 0;
        }
        this._monitor?.cancel();
        this._monitor = null;
        this._onChange = () => {};
    }
}
