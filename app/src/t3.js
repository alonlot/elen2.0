// Open the T3 Code thread that runs a ticket. The links come from t3Thread() in model.js.
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk?version=4.0';

export {t3Thread as threadOf} from './model.js';

// Returns null when the thread opens, else a message for the user.
export function openThread(window, thread) {
    if (!thread)
        return 'This ticket has no T3 Code thread.';
    let uri = '';
    if (thread.deepLink && Gio.AppInfo.get_default_for_uri_scheme(thread.scheme))
        uri = thread.deepLink;
    else if (thread.webUrl)
        uri = thread.webUrl;
    if (!uri)
        return 'The T3 Code desktop app is not installed and the web address is not known.';
    new Gtk.UriLauncher({uri}).launch(window, null, null);
    return null;
}
