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

import {FlowsWindow} from './flows-window.js';
import {TicketWindow} from './window.js';

export const APP_ID = 'io.github.alonlot.TicketProgress';

const TicketApp = GObject.registerClass(
class TicketApp extends Adw.Application {
    _init() {
        super._init({application_id: APP_ID, flags: Gio.ApplicationFlags.HANDLES_COMMAND_LINE});
        this.add_main_option('ticket', 't'.charCodeAt(0), GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
            'Show this ticket', 'ID');
        this.add_main_option('flows', 'f'.charCodeAt(0), GLib.OptionFlags.OPTIONAL_ARG, GLib.OptionArg.STRING,
            'Open the flow editor (on this profile, or "stages" for the stage library)', 'PROFILE');
        this.add_main_option('market', 'm'.charCodeAt(0), GLib.OptionFlags.OPTIONAL_ARG, GLib.OptionArg.STRING,
            'Open the marketplace (flow, stage, skill, mine or account)', 'PAGE');
        GLib.set_application_name('Ticket Progress');

        const quit = new Gio.SimpleAction({name: 'quit'});
        quit.connect('activate', () => this.quit());
        this.add_action(quit);
        const flows = new Gio.SimpleAction({name: 'flows'});
        flows.connect('activate', () => this.openFlows());
        this.add_action(flows);
        const market = new Gio.SimpleAction({name: 'market'});
        market.connect('activate', () => this.openMarket());
        this.add_action(market);
        this.set_accels_for_action('app.market', ['<Control>m']);
        this.set_accels_for_action('app.flows', ['<Control>l']);
        this.set_accels_for_action('app.quit', ['<Control>q']);
        this.set_accels_for_action('win.refresh', ['F5', '<Control>r']);
        this.set_accels_for_action('win.open-t3', ['<Control>t']);
    }

    vfunc_startup() {
        super.vfunc_startup();
        Gtk.Window.set_default_icon_name(APP_ID);
    }

    openFlows(profile = null) {
        if (!this._flows) {
            this._flows = new FlowsWindow(this, () => this._window?.projectDirs() ?? []);
            this._flows.connect('close-request', () => {
                this._flows = null;
                return false;
            });
        }
        if (profile !== null)
            this._flows.showProfile(profile === 'stages' ? '' : profile);
        this._flows.present();
    }

    openMarket(category = null) {
        this.openFlows();
        this._flows.showMarket(category);
    }

    // Called in the first instance, also when a second "ticket-progress --ticket X" starts.
    vfunc_command_line(commandLine) {
        const options = commandLine.get_options_dict();
        const ticket = options.lookup_value('ticket', null)?.unpack() ?? null;
        const flows = options.lookup_value('flows', null);
        const market = options.lookup_value('market', null);
        if (market !== null) {
            this._window ??= new TicketWindow(this);
            this._window.present();
            this.openMarket(market.unpack() || null);
            return 0;
        }
        if (flows !== null) {
            const profile = flows.unpack();
            if (!this._window) {
                this._window = new TicketWindow(this);
                this._window.present();
            }
            this.openFlows(profile || null);
            return 0;
        }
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
