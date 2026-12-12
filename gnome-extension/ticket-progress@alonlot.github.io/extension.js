// Flow: shows the progress of a Claude Code do-flow run in the panel.
// Claude writes the progress with the flow MCP server into JSON files.
// This extension only reads those files (and deletes one when you remove a ticket).
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {clearIconCache} from './icons.js';
import {TicketIndicator} from './indicator.js';
import {TicketStore, defaultStateDir} from './store.js';

export default class TicketProgressExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._seen = new Map();
        this._loaded = false;
        this._indicator = new TicketIndicator(this._settings, {
            remove: id => this._store?.remove(id),
            openApp: id => this._openApp(id),
            openT3: thread => this._openT3(thread),
        });
        Main.panel.addToStatusArea(this.uuid, this._indicator);
        this._dirId = this._settings.connect('changed::state-dir', () => this._startStore());
        this._startStore();
    }

    disable() {
        if (this._dirId) {
            this._settings.disconnect(this._dirId);
            this._dirId = 0;
        }
        this._store?.destroy();
        this._store = null;
        this._indicator?.destroy();
        this._indicator = null;
        this._seen = null;
        this._settings = null;
        clearIconCache();
    }

    // Start the Flow app on one ticket. A running app shows that ticket.
    _openApp(id) {
        // install.sh puts the launcher in ~/.local/bin, the .deb package in /usr/bin.
        const launcher = [GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'flow']), '/usr/bin/flow']
            .find(p => GLib.file_test(p, GLib.FileTest.IS_EXECUTABLE));
        if (!launcher) {
            Main.notify('Flow', 'The app is not installed. Install the flow package or run install.sh.');
            return;
        }
        try {
            Gio.Subprocess.new([launcher, '--ticket', id], Gio.SubprocessFlags.NONE);
        } catch (e) {
            Main.notify('Flow', `Cannot start the app: ${e.message}`);
        }
    }

    // Open the T3 Code thread: the desktop app if it is installed, else the web app.
    _openT3(thread) {
        let uri = '';
        if (thread.deepLink && Gio.AppInfo.get_default_for_uri_scheme(thread.scheme))
            uri = thread.deepLink;
        else if (thread.webUrl)
            uri = thread.webUrl;
        if (!uri) {
            Main.notify('Flow', 'Cannot open the T3 Code thread: the T3 Code desktop app ' +
                `is not installed and the web address is not known.\nThread: ${thread.threadId}`);
            return;
        }
        try {
            Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
        } catch (e) {
            Main.notify('Flow', `Cannot open the T3 Code thread: ${e.message}`);
        }
    }

    _startStore() {
        this._store?.destroy();
        this._loaded = false;
        this._seen.clear();
        const custom = this._settings.get_string('state-dir').trim();
        this._store = new TicketStore(custom || defaultStateDir(), tickets => this._onTickets(tickets));
    }

    _onTickets(tickets) {
        this._notifyChanges(tickets);
        this._indicator?.setTickets(tickets);
    }

    // One notification for each new "waiting", "stopped" or "handed over" state.
    // No notifications for the states that exist when the extension starts.
    _notifyChanges(tickets) {
        const notify = this._loaded && this._settings.get_boolean('notify');
        const seen = new Map();
        for (const t of tickets) {
            let key = '';
            let title = '';
            let body = '';
            if (t.attention?.since) {
                key = `${t.attention.kind}:${t.attention.since}`;
                title = t.attention.kind === 'blocked' ? `${t.id}: Claude stopped and needs you`
                    : t.attention.kind === 'question' ? `${t.id}: Claude asks you`
                        : `${t.id}: waiting for your approval`;
                body = String(t.attention.message ?? '');
            } else if (t.status === 'done' && t.finished) {
                key = `done:${t.finished}`;
                title = `${t.id}: handed over`;
                body = String(t.summary ?? '');
            }
            seen.set(t.id, key);
            if (notify && key && this._seen.get(t.id) !== key)
                Main.notify(title, body);
        }
        this._seen = seen;
        this._loaded = true;
    }
}
