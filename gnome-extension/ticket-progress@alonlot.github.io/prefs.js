// Ticket Progress settings window.
import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class TicketProgressPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        const page = new Adw.PreferencesPage({title: 'General', icon_name: 'preferences-system-symbolic'});
        window.add(page);

        const panel = new Adw.PreferencesGroup({title: 'Panel'});
        page.add(panel);
        const notify = new Adw.SwitchRow({
            title: 'Notifications',
            subtitle: 'When Claude waits for your approval, stops, or hands over a ticket',
        });
        settings.bind('notify', notify, 'active', Gio.SettingsBindFlags.DEFAULT);
        panel.add(notify);
        const hide = new Adw.SwitchRow({title: 'Hide when there is no ticket'});
        settings.bind('hide-when-empty', hide, 'active', Gio.SettingsBindFlags.DEFAULT);
        panel.add(hide);

        const files = new Adw.PreferencesGroup({
            title: 'State folder',
            description: 'The MCP server writes one JSON file for each ticket into this folder. ' +
                'Empty = the default. If you change it, set TICKET_PROGRESS_DIR for the MCP server ' +
                'to the same folder.',
        });
        page.add(files);
        const dir = new Adw.EntryRow({title: `Folder (default: ${GLib.get_user_state_dir()}/ticket-progress)`});
        dir.text = settings.get_string('state-dir');
        dir.show_apply_button = true;
        dir.connect('apply', () => settings.set_string('state-dir', dir.text.trim()));
        files.add(dir);
    }
}
