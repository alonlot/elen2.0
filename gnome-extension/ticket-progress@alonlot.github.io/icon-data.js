// The icon set of Ticket Progress. 24x24 line icons with a 2 px stroke and round caps.
// Class "d" = soft duotone fill (25 % of the color). Class "f" = solid fill.
// No GNOME imports here, so the icons can also be drawn outside the shell (preview script).

export const STATUS_HEX = {
    done: '#57d478',
    active: '#4a9eff',
    waiting: '#ffb840',
    blocked: '#ff545c',
    failed: '#ff545c',
    pending: '#8c949e',
    skipped: '#8c949e',
    muted: '#c3c9d1',
    white: '#ffffff',
};

export const ICONS = {
    // ---- the 10 do-ticket steps ----
    // 1. Requirements: speech bubble with a question mark (grill-me)
    requirements: '<path class="d" d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/>' +
        '<path d="M9.6 8.4a2.4 2.4 0 1 1 3.3 2.2c-.6.3-.9.7-.9 1.3v.3"/><path d="M12 14.6v.01"/>',
    // 2. Ticket: ticket stub with a tear line
    ticket: '<path class="d" d="M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2.2a2.8 2.8 0 0 0 0 5.6V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-2.2a2.8 2.8 0 0 0 0-5.6z"/>' +
        '<path d="M15 5v1.6M15 11.2v1.6M15 17.4V19"/>',
    // 3. Plan: folded map
    plan: '<path class="d" d="M3 6.5l6-3 6 3 6-3v14l-6 3-6-3-6 3z"/><path d="M9 3.5v14M15 6.5v14"/>',
    // 4. Implement: code brackets
    implement: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/><path d="M13.5 4.5l-3 15"/>',
    // 5. Cheap checks: lightning bolt (fast tools first)
    checks: '<path class="d" d="M13.5 2.5L4.5 14h7l-1 7.5 9-11.5h-7z"/>',
    // 6. Review loop: magnifier with a check mark (the verifier confirms findings)
    review: '<circle class="d" cx="10.5" cy="10.5" r="7"/><path d="M15.6 15.6L21 21"/><path d="M7.6 10.7l2 2 3.6-3.8"/>',
    // 7. Final checks: shield with a check mark
    final: '<path class="d" d="M12 2.8l8 3.2v6c0 4.9-3.4 8.1-8 9.2-4.6-1.1-8-4.3-8-9.2V6z"/><path d="M8.5 12.2l2.4 2.4 4.6-4.8"/>',
    // 8. Draft MR and CI: git merge
    merge: '<circle cx="6" cy="5" r="2.3"/><circle cx="6" cy="19" r="2.3"/><circle class="d" cx="18" cy="13" r="2.3"/>' +
        '<path d="M6 7.3v9.4M6 7.5c0 3.8 3.4 5.5 9.7 5.5"/>',
    // 9. Hardware test: microcontroller chip
    chip: '<rect class="d" x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/>' +
        '<path d="M9.5 2.5V6M14.5 2.5V6M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
    // 10. Hand over: finish flag
    flag: '<path class="d" d="M5 4h13.5l-2.7 4.5 2.7 4.5H5z"/><path d="M5 21.5V3"/>',

    // ---- status ----
    'status-done': '<circle class="d" cx="12" cy="12" r="9"/><path d="M8 12.4l2.8 2.8L16.2 9.8"/>',
    'status-active': '<circle cx="12" cy="12" r="9" stroke-opacity=".25"/><path d="M12 3a9 9 0 0 1 9 9"/>',
    'status-waiting': '<path class="d" d="M7 3h10v3.6L12 12l5 5.4V21H7v-3.6L12 12 7 6.6z"/><path d="M5 3h14M5 21h14"/>',
    'status-blocked': '<path class="d" d="M8.2 2.5h7.6l5.7 5.7v7.6l-5.7 5.7H8.2l-5.7-5.7V8.2z"/><path d="M12 7.5v5.2M12 16.4v.01"/>',
    'status-failed': '<circle class="d" cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    'status-pending': '<circle cx="12" cy="12" r="8.5" stroke-dasharray="2.6 3.07"/>',
    'status-skipped': '<circle cx="12" cy="12" r="9" stroke-opacity=".45"/><path d="M8 8.5l3.5 3.5L8 15.5M13 8.5l3.5 3.5-3.5 3.5"/>',
    'status-partial': '<circle cx="12" cy="12" r="9"/><path class="f" d="M12 3a9 9 0 0 1 0 18z"/>',

    // ---- sections, links, actions ----
    steps: '<path d="M3 6.5l1.6 1.6L7.5 5M3 12.5l1.6 1.6L7.5 11M3 18.5l1.6 1.6L7.5 17M11 6.5h10M11 12.5h10M11 18.5h10"/>',
    loops: '<path d="M20.5 11A8.5 8.5 0 0 0 5 6.6L3 9M3 4v5h5"/><path d="M3.5 13A8.5 8.5 0 0 0 19 17.4l2-2.4M21 20v-5h-5"/>',
    target: '<circle cx="12" cy="12" r="9"/><circle class="d" cx="12" cy="12" r="5"/><circle class="f" cx="12" cy="12" r="1.5"/>',
    activity: '<path d="M2.5 12h4l3-7.5 5 15 3-7.5h4"/>',
    pipeline: '<circle cx="4.5" cy="12" r="2.3"/><circle class="d" cx="12" cy="12" r="2.3"/><circle cx="19.5" cy="12" r="2.3"/>' +
        '<path d="M6.8 12h2.9M14.3 12h2.9"/>',
    branch: '<circle cx="6" cy="18.5" r="2.3"/><circle cx="6" cy="5.5" r="2.3"/><circle class="d" cx="18" cy="6.5" r="2.3"/>' +
        '<path d="M6 7.8v8.4M18 8.8c0 4.5-5 5.2-10.5 8.2"/>',
    external: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6"/><path class="d" d="M6 7l1 12.5a1.5 1.5 0 0 0 1.5 1.5h7a1.5 1.5 0 0 0 1.5-1.5L18 7"/><path d="M9 7V4.5h6V7"/>',
    warn: '<path class="d" d="M10.3 4.2a2 2 0 0 1 3.4 0l7.8 13.3a2 2 0 0 1-1.7 3H4.2a2 2 0 0 1-1.7-3z"/><path d="M12 9.5v4.2M12 17v.01"/>',
    info: '<circle class="f" cx="12" cy="12" r="3"/>',
    clock: '<circle class="d" cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    // App window
    window: '<rect class="d" x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 9h18M6.5 6.5h.01M9.5 6.5h.01"/>',
    // T3 Code thread: two speech bubbles
    thread: '<path class="d" d="M4 3.5h11a1.5 1.5 0 0 1 1.5 1.5v6.5A1.5 1.5 0 0 1 15 13H9l-4 3v-3H4a1.5 1.5 0 0 1-1.5-1.5V5A1.5 1.5 0 0 1 4 3.5z"/>' +
        '<path d="M16.5 8H20a1.5 1.5 0 0 1 1.5 1.5V16a1.5 1.5 0 0 1-1.5 1.5h-1v3l-4-3h-4.5A1.5 1.5 0 0 1 9 16v-.5"/>',
    // ---- more stage icons for the flow editor ----
    test: '<path d="M8.5 3h7"/><path class="d" d="M10 3v6l-5.5 9.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3"/>' +
        '<path d="M7.3 15h9.4"/>',
    bug: '<path class="d" d="M8 10a4 4 0 0 1 8 0v4a4 4 0 0 1-8 0z"/>' +
        '<path d="M12 10v8M9.5 6.5L8 4.5M14.5 6.5L16 4.5M8 12H4M20 12h-4M8.4 16.4L5 18.5M15.6 16.4l3.4 2.1"/>',
    doc: '<path class="d" d="M6 2.5h8l4.5 4.5v13a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 20V4A1.5 1.5 0 0 1 6 2.5z"/>' +
        '<path d="M14 2.5V7h4.5M8 12h8M8 16h6"/>',
    lock: '<rect class="d" x="4.5" y="10.5" width="15" height="10.5" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3M12 14.5v2.5"/>',
    rocket: '<path class="d" d="M12 2.5c3.5 2.2 5 5.8 5 9.5l-2 4H9l-2-4c0-3.7 1.5-7.3 5-9.5z"/>' +
        '<circle cx="12" cy="10" r="1.8"/><path d="M9 16l-2.5 2.5M15 16l2.5 2.5M12 18v3.5"/>',
    package: '<path class="d" d="M12 2.5l8.5 4.5v10L12 21.5 3.5 17V7z"/><path d="M3.5 7L12 11.5 20.5 7M12 11.5v10"/>',
    person: '<circle class="d" cx="12" cy="8" r="4"/><path d="M4.5 21c.8-4 3.8-6.5 7.5-6.5s6.7 2.5 7.5 6.5"/>',
    wrench: '<path class="d" d="M14.7 3.3a5 5 0 0 0-6 6.6L3.5 15.1a2.1 2.1 0 0 0 3 3l5.2-5.2a5 5 0 0 0 6.6-6l-3 3-2.7-.6-.6-2.7z"/>',
    eye: '<path class="d" d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    // Flow editor: drag handle and "add"
    grip: '<path d="M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01" stroke-width="3"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    sparkle: '<path class="d" d="M12 2.5l2.3 6.2 6.2 2.3-6.2 2.3L12 19.5l-2.3-6.2L3.5 11l6.2-2.3z"/><path d="M19 17v4M17 19h4"/>',
    // ---- marketplace ----
    store: '<path d="M3.5 9.5L5 4h14l1.5 5.5"/><path class="d" d="M3.5 9.5a2.8 2.8 0 0 0 5.7 0 2.8 2.8 0 0 0 5.6 0 2.8 2.8 0 0 0 5.7 0z"/>' +
        '<path d="M5 12.5V20h14v-7.5M10 20v-4.5h4V20"/>',
    download: '<path d="M12 3.5v11M7.5 10l4.5 4.5 4.5-4.5"/><path class="d" d="M4 15.5V19a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-3.5"/>',
    upload: '<path d="M12 14.5v-11M7.5 8L12 3.5 16.5 8"/><path class="d" d="M4 15.5V19a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-3.5"/>',
    skill: '<path class="d" d="M12 6.5C10 5 7 4.5 3.5 5v13.5c3.5-.5 6.5 0 8.5 1.5 2-1.5 5-2 8.5-1.5V5C17 4.5 14 5 12 6.5z"/><path d="M12 6.5V20"/>',
    check: '<circle class="d" cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16.5 9.5"/>',
    copy: '<rect class="d" x="8.5" y="8.5" width="12" height="12" rx="2"/><path d="M15.5 8.5V5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v9A1.5 1.5 0 0 0 5 15.5h3.5"/>',
    key: '<circle class="d" cx="8" cy="15" r="4.5"/><path d="M11.2 11.8L20 3M16.5 6.5l2.5 2.5M14 9l2 2"/>',
};

// Step number (1 to 10) to icon name. Unknown steps get a plain dot.
export const STEP_ICONS = [
    'requirements', 'ticket', 'plan', 'implement', 'checks',
    'review', 'final', 'merge', 'chip', 'flag',
];

// The icons that a flow stage can have, in the order of the icon picker.
export const STAGE_ICONS = [
    'requirements', 'ticket', 'plan', 'implement', 'test', 'checks', 'review', 'final',
    'merge', 'pipeline', 'chip', 'flag', 'bug', 'doc', 'lock', 'rocket', 'package',
    'person', 'wrench', 'eye', 'thread', 'target', 'branch', 'sparkle', 'clock', 'warn',
    'skill', 'store', 'key',
];

export function hasIcon(name) {
    return typeof name === 'string' && Object.hasOwn(ICONS, name);
}

export function svg(name, hex) {
    const body = ICONS[name] ?? ICONS.info;
    return '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" ' +
        `fill="none" stroke="${hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">` +
        `<style>.d{fill:${hex};fill-opacity:.25}.f{fill:${hex};stroke:none}</style>${body}</svg>`;
}
