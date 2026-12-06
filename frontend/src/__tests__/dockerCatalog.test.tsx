import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import { currentThemeColors, openWebUi, webUiUrl } from '../apps/DockerManager/webUi'
import { useSystemStore } from '../store/systemStore'
import { useWindowStore } from '../store/windowStore'

const samedia = {
  id: 'samedia',
  name: 'Samedia Media Server',
  category: 'Media',
  description: 'Stream to the Samedia TV app',
  icon: '🍿',
  image: 'ghcr.io/rttgnck/samedia-server:latest',
  ports: { '8097/tcp': 8097 },
  web_ui: { port: 8097, path: '/' },
  post_install: 'Open the Samedia admin page to choose media folders.',
}

let containers: { id: string; name: string; image: string; status: string; state: string; ports: object }[] = []
let installFails = false
let updates: { checked_at: string | null; apps: Record<string, object> } = { checked_at: null, apps: {} }
let updated: string[] = []
const installedSamedia = () => [{ id: 'abc', name: 'samedia', image: samedia.image, status: 'running', state: 'running', ports: {} }]

vi.mock('../hooks/useApi', () => ({
  api: vi.fn(async (path: string, opts?: RequestInit) => {
    if (path === '/api/docker/catalog') return { apps: [samedia] }
    if (path === '/api/docker/containers') return { containers }
    if (path === '/api/docker/updates') return updates
    if (path === '/api/docker/update/samedia' && opts?.method === 'POST') {
      updated.push('samedia')
      updates = { ...updates, apps: { samedia: { ...updates.apps.samedia, update_available: false, image_update: false } } }
      return { ok: true, app: 'samedia', web_ui: '8097/' }
    }
    if (path === '/api/docker/install/samedia' && opts?.method === 'POST') {
      containers = installedSamedia()
      if (installFails) throw new Error('Conflict. The container name "/samedia" is already in use.')
      return { ok: true, app: 'samedia', web_ui: '8097/', post_install: samedia.post_install }
    }
    if (path === '/api/docker/containers/abc' && opts?.method === 'POST') {
      expect(JSON.parse(opts.body as string)).toEqual({ action: 'remove' })
      containers = []
      return { ok: true }
    }
    throw new Error(`unexpected ${path}`)
  }),
}))

const { CatalogView } = await import('../apps/DockerManager/DockerManager')

beforeEach(() => {
  containers = []
  installFails = false
  updates = { checked_at: null, apps: {} }
  updated = []
  useSystemStore.setState({ notifications: [] })
  useWindowStore.setState({ windows: [], focusedWindowId: null, nextZIndex: 1 })
})

afterEach(() => {
  cleanup()
  delete (window as { nasOS?: unknown }).nasOS
})

describe('webUiUrl', () => {
  it('builds the URL from the current host', () => {
    expect(webUiUrl('8097/', 'nas.local')).toBe('http://nas.local:8097/')
    expect(webUiUrl('8097/admin', '192.168.1.5')).toBe('http://192.168.1.5:8097/admin')
    expect(webUiUrl('8097', 'nas')).toBe('http://nas:8097/')
    expect(webUiUrl('javascript:alert(1)', 'nas')).toBeNull()
  })
})

describe('theme hand-off', () => {
  beforeEach(() => {
    const root = document.documentElement.style
    root.setProperty('--color-bg-window', '#16213e')
    root.setProperty('--color-accent', '#4fc3f7')
    root.setProperty('--color-text', 'rgba(255,255,255,0.95)')
  })

  it('maps nasOS theme variables and picks readable accent text', () => {
    const t = currentThemeColors()
    expect(t).toMatchObject({ bg: '#16213e', accent: '#4fc3f7', text: 'rgba(255,255,255,0.95)' })
    expect(t['accent-text']).toBe('#0b1020') // light accent -> dark text
  })

  it('adds the theme to the URL only for apps that accept it', () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    openWebUi('Samedia', '8097/', { theme: true })
    openWebUi('Other', '9000/')
    const themed = open.mock.calls[0]![0] as string
    expect(themed.startsWith(`http://${window.location.hostname}:8097/#theme=`)).toBe(true)
    expect(JSON.parse(decodeURIComponent(themed.split('#theme=')[1]!)).accent).toBe('#4fc3f7')
    expect(open.mock.calls[1]![0]).toBe(`http://${window.location.hostname}:9000/`)
    open.mockRestore()
  })

  it('passes the theme flag to the kiosk WebView window', () => {
    ;(window as { nasOS?: unknown }).nasOS = { isElectron: true }
    openWebUi('Samedia', '8097/', { theme: true })
    expect(useWindowStore.getState().windows[0]!.appMeta).toMatchObject({ theme: true })
  })
})

describe('CatalogView', () => {
  it('switches Install to Open after installing and offers Open in the notification', async () => {
    render(<CatalogView />)
    const install = await screen.findByRole('button', { name: 'Install' })
    fireEvent.click(install)

    expect(await screen.findByRole('button', { name: /Open/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Install' })).toBeNull()
    expect(screen.getByText(samedia.post_install)).toBeInTheDocument()

    const notif = useSystemStore.getState().notifications[0]!
    expect(notif.message).toContain(samedia.post_install)
    expect(notif.action?.label).toBe('Open Samedia Media Server')
  })

  it('shows Open for an already installed app and opens a nasOS window on the kiosk', async () => {
    containers = [{ id: 'abc', name: 'samedia', image: samedia.image, status: 'running', state: 'running', ports: {} }]
    ;(window as { nasOS?: unknown }).nasOS = { isElectron: true }
    render(<CatalogView />)

    fireEvent.click(await screen.findByRole('button', { name: /Open/ }))
    await waitFor(() => expect(useWindowStore.getState().windows).toHaveLength(1))
    const win = useWindowStore.getState().windows[0]!
    expect(win.appId).toBe('web-view')
    expect(win.appMeta?.url).toBe(`http://${window.location.hostname}:8097/`)
  })

  it('uninstalls after confirmation and returns to Install', async () => {
    containers = installedSamedia()
    render(<CatalogView />)

    fireEvent.click(await screen.findByRole('button', { name: 'Uninstall' }))
    expect(screen.getByText('Uninstall? Settings are kept.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Uninstall' }))

    expect(await screen.findByRole('button', { name: 'Install' })).toBeInTheDocument()
    expect(useSystemStore.getState().notifications[0]!.title).toBe('App Uninstalled')
  })

  it('shows the docker error and refreshes installed state when install fails', async () => {
    installFails = true
    render(<CatalogView />)
    fireEvent.click(await screen.findByRole('button', { name: 'Install' }))

    expect(await screen.findByRole('button', { name: /Open/ })).toBeInTheDocument()
    const notif = useSystemStore.getState().notifications[0]!
    expect(notif.title).toBe('Install Failed')
    expect(notif.message).toContain('already in use')
  })

  it('offers Update for an installed app with a new version and applies it', async () => {
    containers = installedSamedia()
    updates = {
      checked_at: '2026-10-18T06:00:00+00:00',
      apps: { samedia: { name: 'Samedia Media Server', image_update: true, config_update: false, update_available: true, error: null } },
    }
    render(<CatalogView />)
    expect(await screen.findByText('New version available')).toBeInTheDocument()
    expect(screen.getByText('1 update available')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Update' }))
    await waitFor(() => expect(updated).toEqual(['samedia']))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Update' })).toBeNull())
    expect(useSystemStore.getState().notifications[0]!.title).toBe('App Updated')
  })

  it('uses window.open in a remote browser', async () => {
    containers = [{ id: 'abc', name: 'samedia', image: samedia.image, status: 'running', state: 'running', ports: {} }]
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    render(<CatalogView />)

    fireEvent.click(await screen.findByRole('button', { name: /Open/ }))
    expect(open).toHaveBeenCalledWith(`http://${window.location.hostname}:8097/`, '_blank', 'noopener')
    expect(useWindowStore.getState().windows).toHaveLength(0)
    open.mockRestore()
  })
})
