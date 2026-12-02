// Pure helpers about the ticket state. No GNOME imports: the extension and the app use them.
import {STEP_ICONS} from './icon-data.js';

export function stepIconName(n) {
    return STEP_ICONS[n - 1] ?? 'info';
}

export function statusIconName(status) {
    return {
        done: 'status-done', active: 'status-active', waiting: 'status-waiting',
        blocked: 'status-blocked', failed: 'status-failed',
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
    return ['done', 'active', 'failed', 'waiting'].includes(step?.status) ? step.status : 'pending';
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
    return current ? [stepIconName(current.n), stepStatus(current) === 'failed' ? 'failed' : 'active'] : ['ticket', 'active'];
}
