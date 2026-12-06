import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { useSystemStore } from '../store/systemStore'
import { useWindowStore } from '../store/windowStore'

let updates: { checked_at: string | null; apps: Record<string, object> } = { checked_at: '2026-10-18T06:00:00+00:00', apps: {} }
vi.mock('../hooks/useApi', () => ({ api: vi.fn(async () => updates) }))

const { useAppUpdateCheck } = await import('../hooks/useAppUpdateCheck')

async function runCheck() {
  const hook = renderHook(() => useAppUpdateCheck())
  await act(async () => { await vi.advanceTimersByTimeAsync(9000) })
  hook.unmount()
}

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
  useSystemStore.setState({ notifications: [] })
  useWindowStore.setState({ windows: [], focusedWindowId: null, nextZIndex: 1 })
  updates = { checked_at: '2026-10-18T06:00:00+00:00', apps: {
    samedia: { name: 'Samedia Media Server', update_available: true },
    jellyfin: { name: 'Jellyfin', update_available: false },
  } }
})
afterEach(() => vi.useRealTimers())

describe('useAppUpdateCheck', () => {
  it('notifies once per set of pending updates, with a button to the App Store', async () => {
    await runCheck()
    const notes = useSystemStore.getState().notifications
    expect(notes).toHaveLength(1)
    expect(notes[0]!.message).toContain('Samedia Media Server')
    expect(notes[0]!.message).not.toContain('Jellyfin')

    act(() => notes[0]!.action!.onClick())
    expect(useWindowStore.getState().windows[0]).toMatchObject({ appId: 'docker-manager', appMeta: { tab: 'catalog' } })

    await runCheck() // same pending set -> no repeat
    expect(useSystemStore.getState().notifications).toHaveLength(1)
  })

  it('stays quiet when nothing is pending', async () => {
    updates = { checked_at: null, apps: {} }
    await runCheck()
    expect(useSystemStore.getState().notifications).toHaveLength(0)
  })
})
