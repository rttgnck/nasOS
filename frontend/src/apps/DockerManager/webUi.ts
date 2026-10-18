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

/** Open an app's web page: a nasOS window on the local kiosk, a browser tab remotely. */
export function openWebUi(title: string, webUi: string) {
  const url = webUiUrl(webUi)
  if (!url) return
  if (isElectron()) {
    // The kiosk has no browser chrome, so window.open would strand the user
    useWindowStore.getState().openWindow('web-view', title, {
      width: 1000,
      height: 680,
      appMeta: { url },
    })
  } else {
    window.open(url, '_blank', 'noopener')
  }
}
