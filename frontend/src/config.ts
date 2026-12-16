import { desktopBridge, desktopSession } from './desktop'
const developmentApi = import.meta.env.MODE === 'development' && !desktopBridge && typeof window !== 'undefined'
    ? `${window.location.protocol}//${window.location.hostname}:8010` : '';
const configuredApiBase = (import.meta.env.VITE_API_BASE_URL ?? developmentApi).trim().replace(/\/+$/, '');

export const API_BASE_URL = desktopBridge ? '' : configuredApiBase;
export const THUMBNAIL_URL = `${API_BASE_URL}/thumbnails`;
export const STREAM_URL = `${API_BASE_URL}/stream`;
export const AUTH_TOKEN_STORAGE_KEY = 'he_manager_token';

export function authUrl(url: string): string {
    if (desktopBridge) {
        const parsed = new URL(url, 'he://app/');
        parsed.searchParams.delete('token');
        if (parsed.protocol === 'he:' && parsed.host === 'app') parsed.searchParams.set('he_session', desktopSession.generation);
        return parsed.toString();
    }
    const token = localStorage.getItem(AUTH_TOKEN_STORAGE_KEY) || '';
    if (!token) return url;
    const parsed = new URL(url, window.location.href);
    parsed.searchParams.set('token', token);
    return parsed.toString();
}

/** Resolve a Media.cover_path (relative, possibly null) to a full thumbnail URL.
 *  Returns an empty string for missing / null paths so <img :src=""> renders nothing
 *  instead of a broken-image icon. Pattern matches MediaCard.vue's getThumb. */
export function thumbnailUrl(path: string | null | undefined, cacheBust = false): string {
    if (!path) return '';
    const base = authUrl(`${THUMBNAIL_URL}/${path}`);
    if (!cacheBust) return base;
    const sep = base.includes('?') ? '&' : '?';
    return `${base}${sep}retry=1`;
}
