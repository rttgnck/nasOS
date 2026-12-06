import { useEffect } from 'react'
import { api } from './useApi'
import { useSystemStore } from '../store/systemStore'
import { useWindowStore } from '../store/windowStore'
import type { AppUpdates } from '../apps/DockerManager/DockerManager'

const SEEN_KEY = 'nasos.appUpdatesNotified'
const RECHECK_MS = 6 * 60 * 60 * 1000 // the backend checks daily; pick that up without a reload

export function openAppStore() {
  useWindowStore.getState().openWindow('docker-manager', 'Docker', { appMeta: { tab: 'catalog' } })
}

/** Notify (once per set of pending updates) when installed App Store apps can be updated. */
export function useAppUpdateCheck() {
  const addNotification = useSystemStore((s) => s.addNotification)

  useEffect(() => {
    let cancelled = false

    async function check() {
      try {
        const data = await api<AppUpdates>('/api/docker/updates')
        const pending = Object.entries(data.apps).filter(([, u]) => u.update_available)
        // Signature of what's pending, so the same updates aren't announced on every load
        const signature = pending.map(([id]) => id).sort().join(',') + '@' + (data.checked_at ?? '')
        let seen = ''
        try { seen = localStorage.getItem(SEEN_KEY) ?? '' } catch { /* ignore */ }
        if (cancelled || !pending.length || signature === seen) return
        try { localStorage.setItem(SEEN_KEY, signature) } catch { /* ignore */ }
        const names = pending.map(([, u]) => u.name).join(', ')
        addNotification(
          pending.length > 1 ? 'App Updates Available' : 'App Update Available',
          `${names} can be updated. Settings and data are kept.`,
          'info',
          { label: 'Open App Store', onClick: openAppStore },
        )
      } catch {
        // silent
      }
    }

    const first = setTimeout(check, 8000)
    const interval = setInterval(check, RECHECK_MS)
    return () => {
      cancelled = true
      clearTimeout(first)
      clearInterval(interval)
    }
  }, [addNotification])
}
