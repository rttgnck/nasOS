import { useWindowStore } from '../../store/windowStore'

/**
 * Absolute URL of an app's own web page.
 *
 * `webUi` is "<port><path>" (e.g. "8097/") as returned by the backend. The host is
 * taken from the current location because nasOS may be reached by IP, hostname or .local.
 */
export function webUiUrl(webUi: string, hostname = window.location.hostname): string | null {
  const m = /^(\d{1,5})(\/.*)?$/.exec(webUi)
  if (!m) return null
  return `http://${hostname}:${m[1]}${m[2] || '/'}`
}

export function catalogWebUi(web_ui?: { port: number; path?: string }): string | null {
  return web_ui ? `${web_ui.port}${web_ui.path || '/'}` : null
}

function isElectron(): boolean {
  return !!(window as { nasOS?: { isElectron?: boolean } }).nasOS?.isElectron
}

// nasOS theme variable -> key understood by themeable app pages (bg, card, line, ...)
const THEME_KEYS: Record<string, string> = {
  bg: '--color-bg-window',
  card: '--color-bg-surface',
  line: '--color-border',
  text: '--color-text',
  dim: '--color-text-secondary',
  accent: '--color-accent',
  input: '--color-bg-desktop',
}

/** Readable text on the accent color: dark text on light accents, white otherwise. */
function textOn(color: string): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color.trim())
  if (!m) return '#ffffff'
  const n = parseInt(m[1]!, 16)
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255]
  return 0.299 * r + 0.587 * g + 0.114 * b > 160 ? '#0b1020' : '#ffffff'
}

/** The theme colors currently applied to nasOS, for app pages that accept them. */
export function currentThemeColors(): Record<string, string> {
  const css = getComputedStyle(document.documentElement)
  const theme: Record<string, string> = {}
  for (const [key, cssVar] of Object.entries(THEME_KEYS)) {
    const value = css.getPropertyValue(cssVar).trim()
    if (value) theme[key] = value
  }
  if (theme.accent) theme['accent-text'] = textOn(theme.accent)
  return theme
}

export function withTheme(url: string): string {
  return `${url}#theme=${encodeURIComponent(JSON.stringify(currentThemeColors()))}`
}

/** Open an app's web page: a nasOS window on the local kiosk, a browser tab remotely. */
export function openWebUi(title: string, webUi: string, opts: { theme?: boolean } = {}) {
  const url = webUiUrl(webUi)
  if (!url) return
  if (isElectron()) {
    // The kiosk has no browser chrome, so window.open would strand the user
    useWindowStore.getState().openWindow('web-view', title, {
      width: 1000,
      height: 680,
      appMeta: { url, theme: !!opts.theme },
    })
  } else {
    window.open(opts.theme ? withTheme(url) : url, '_blank', 'noopener')
  }
}
