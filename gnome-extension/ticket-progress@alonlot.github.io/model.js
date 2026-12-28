// Pure helpers about the ticket state. No GNOME imports: the extension and the app use them.
import {STEP_ICONS, hasIcon} from './icon-data.js';

// The icon of a step: the icon of its flow stage, else (old tickets) by its number.
export function stepIconName(step) {
    if (hasIcon(step?.icon))
        return step.icon;
    return STEP_ICONS[int(step?.n) - 1] ?? 'info';
}

export function statusIconName(status) {
    return {
        done: 'status-done', active: 'status-active', waiting: 'status-waiting',
        blocked: 'status-blocked', failed: 'status-failed',
        skipped: 'status-skipped',
    }[status] ?? 'status-pending';
}

export const STATUS_TEXT = {
    active: 'IN PROGRESS',
    waiting: 'WAITING FOR YOU',
    blocked: 'STOPPED, NEEDS YOU',
    done: 'HANDED OVER',
};
export const CRITERION_ICON = {
    done: ['status-done', 'done'],
    partial: ['status-partial', 'waiting'],
    missing: ['status-failed', 'failed'],
    open: ['status-pending', 'pending'],
};
export const LOG_ICON = {info: ['info', 'active'], warn: ['warn', 'waiting'], error: ['status-failed', 'failed']};

export function str(value) {
    return value === null || value === undefined ? '' : String(value);
}

export function int(value) {
    return Number.isInteger(value) ? value : 0;
}

export function ago(seconds) {
    if (!seconds)
        return '';
    const s = Math.max(0, Math.round(Date.now() / 1000 - seconds));
    if (s < 60)
        return 'now';
    if (s < 3600)
        return `${Math.floor(s / 60)} min ago`;
    if (s < 86400)
        return `${Math.floor(s / 3600)} h ago`;
    return `${Math.floor(s / 86400)} d ago`;
}

export function statusOf(ticket) {
    return STATUS_TEXT[ticket?.status] ? ticket.status : 'active';
}

export function steps(ticket) {
    return Array.isArray(ticket?.steps) ? ticket.steps : [];
}

export function stepStatus(step) {
    return ['done', 'active', 'failed', 'waiting', 'skipped'].includes(step?.status) ? step.status : 'pending';
}

// The steps that need no more work: done, or skipped by a stage output.
export function settledCount(ticket) {
    return steps(ticket).filter(s => ['done', 'skipped'].includes(s?.status)).length;
}

// The outputs of a step with their route:
// [{id, name, description, kind, n, max, count, taken, text}]
//   kind   back | skip | human | next      n: the step where it goes (back, skip)
//   count  how many times the ticket went this way      taken: it was the last output
export function stepOutputs(ticket, step) {
    const list = steps(ticket);
    return (Array.isArray(step?.outputs) ? step.outputs : []).filter(o => typeof o?.name === 'string').map(o => {
        const target = ['back', 'skip'].includes(o.kind) ? list.find(s => s.n === o.n) : null;
        const kind = target ? o.kind : o.kind === 'human' ? 'human' : 'next';
        const count = int(o.count);
        const where = target ? `${target.n}. ${str(target.name)}` : kind === 'human' ? 'stop for you' : 'next stage';
        const times = kind === 'back' ? ` (${count}/${int(o.max)})` : count ? ` (${count})` : '';
        return {id: str(o.id), name: o.name, description: str(o.description), kind, n: target?.n ?? null, max: int(o.max),
            count, taken: count > 0 && step.output === o.id,
            text: `${kind === 'back' ? '↩' : kind === 'skip' ? '↪' : kind === 'human' ? '■' : '→'} ${o.name} → ${where}${times}`};
    });
}

export function attentionKey(ticket) {
    return ticket?.attention?.since ? `${ticket.id}:${ticket.attention.since}` : '';
}

// The ticket that needs the human first, then the newest one that is not done.
export function pickTicket(tickets, wantedId) {
    if (!tickets.length)
        return null;
    const wanted = tickets.find(t => t.id === wantedId);
    if (wanted)
        return wanted;
    return tickets.find(t => t.status === 'blocked') ??
        tickets.find(t => t.status === 'waiting') ??
        tickets.find(t => t.status !== 'done') ??
        tickets[0];
}

// The icon that tells what the ticket does now.
export function liveIcon(ticket) {
    if (!ticket)
        return ['ticket', 'muted'];
    const status = statusOf(ticket);
    if (status === 'blocked')
        return ['status-blocked', 'blocked'];
    if (status === 'waiting')
        return ['status-waiting', 'waiting'];
    if (status === 'done')
        return ['flag', 'done'];
    const current = steps(ticket).find(s => s.n === ticket.current_step);
    return current ? [stepIconName(current), stepStatus(current) === 'failed' ? 'failed' : 'active'] : ['ticket', 'active'];
}

// The T3 Code thread that runs the ticket, with the links to open it, or null.
// The links are built here from the IDs, not read from the file, so a changed
// state file cannot make the panel open some other link.
//   deepLink: opens the thread in the T3 Code desktop app (t3code://threads/<env>/<thread>)
//   webUrl:   the same thread in the T3 Code web app (needs a browser that is paired)
export function t3Thread(ticket) {
    const t3 = ticket?.t3;
    if (!t3 || typeof t3.thread_id !== 'string' || !t3.thread_id || /[\x00-\x1f\x7f]/.test(t3.thread_id))
        return null;
    const env = typeof t3.environment_id === 'string' && !/[\x00-\x1f\x7f]/.test(t3.environment_id)
        ? t3.environment_id : '';
    const scheme = /^t3code(-dev)?$/.test(t3.scheme ?? '') ? t3.scheme : 't3code';
    const origin = /^https?:\/\/[^/\s]+$/.test(t3.web_origin ?? '') ? t3.web_origin : '';
    const path = env ? `${encodeURIComponent(env)}/${encodeURIComponent(t3.thread_id)}` : '';
    return {
        threadId: t3.thread_id,
        environmentId: env,
        scheme,
        deepLink: path ? `${scheme}://threads/${path}` : '',
        webUrl: path && origin ? `${origin}/${path}` : '',
        previous: Array.isArray(t3.previous) ? t3.previous.filter(p => typeof p === 'string') : [],
    };
}

// Short form of a thread ID for buttons: "thread:project:p1:6b1e9c..." -> "6b1e9c..."
export function shortThreadId(id) {
    const last = str(id).split(':').pop();
    return last.length > 10 ? `${last.slice(0, 8)}…` : last;
}
