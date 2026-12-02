// Ticket Progress app: a full window for the tickets that Claude Code reports with
// the ticket-progress MCP server. Same state files as the GNOME Shell extension.
//
// Run: gjs -m main.js [--ticket ID]
import Adw from 'gi://Adw?version=1';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gtk from 'gi://Gtk?version=4.0';
import System from 'system';

import {TicketWindow} from './window.js';

export const APP_ID = 'io.github.alonlot.TicketProgress';

const TicketApp = GObject.registerClass(
class TicketApp extends Adw.Application {
    _init() {
        super._init({application_id: APP_ID, flags: Gio.ApplicationFlags.HANDLES_COMMAND_LINE});
        this.add_main_option('ticket', 't'.charCodeAt(0), GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
            'Show this ticket', 'ID');
        GLib.set_application_name('Ticket Progress');

        const quit = new Gio.SimpleAction({name: 'quit'});
        quit.connect('activate', () => this.quit());
        this.add_action(quit);
        this.set_accels_for_action('app.quit', ['<Control>q']);
        this.set_accels_for_action('win.refresh', ['F5', '<Control>r']);
        this.set_accels_for_action('win.open-t3', ['<Control>t']);
    }

    vfunc_startup() {
        super.vfunc_startup();
        Gtk.Window.set_default_icon_name(APP_ID);
    }

    // Called in the first instance, also when a second "ticket-progress --ticket X" starts.
    vfunc_command_line(commandLine) {
        const ticket = commandLine.get_options_dict().lookup_value('ticket', null)?.unpack() ?? null;
        this._window ??= new TicketWindow(this);
        this._window.present();
        if (ticket)
            this._window.selectTicket(ticket);
        return 0;
    }

    vfunc_activate() {
        this._window ??= new TicketWindow(this);
        this._window.present();
    }
});

new TicketApp().runAsync([System.programInvocationName, ...ARGV]);
