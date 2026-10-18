import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'

const roots = [
  { name: 'nasOS storage', path: '/srv/nasos/shares', kind: 'system', device: null, size_bytes: null },
  { name: 'MEDIA-DISK', path: '/mnt/media-disk', kind: 'disk', device: 'sda1', size_bytes: 2e12 },
]
const diskLoc = { name: 'MEDIA-DISK', path: '/mnt/media-disk', kind: 'disk', device: 'sda1' }

let posted: Record<string, unknown>[] = []

vi.mock('../hooks/useApi', () => ({
  api: vi.fn(async (path: string, opts?: RequestInit) => {
    if (path === '/api/shares') {
      if (opts?.method === 'POST') { posted.push(JSON.parse(opts.body as string)); return { id: 1 } }
      return { shares: [] }
    }
    if (path === '/api/shares/folders') return { path: null, parent: null, roots, dirs: [] }
    if (path === '/api/shares/folders?path=%2Fmnt%2Fmedia-disk') {
      return {
        path: '/mnt/media-disk', parent: null, roots, location: diskLoc, item_count: 2,
        dirs: [{ name: 'MEDIA', path: '/mnt/media-disk/MEDIA', item_count: 3 }, { name: 'Empty', path: '/mnt/media-disk/Empty', item_count: 0 }],
      }
    }
    if (path === '/api/shares/folders?path=%2Fmnt%2Fmedia-disk%2FMEDIA') {
      return { path: '/mnt/media-disk/MEDIA', parent: '/mnt/media-disk', roots, location: diskLoc, item_count: 3, dirs: [] }
    }
    if (path.startsWith('/api/shares/check-path')) {
      const p = decodeURIComponent(path.split('path=')[1]!)
      const exists = p === '/mnt/media-disk/MEDIA'
      return { path: p, exists, location: diskLoc, item_count: exists ? 3 : null, error: null,
               warning: exists ? null : "This folder doesn't exist yet." }
    }
    throw new Error(`unexpected ${path}`)
  }),
}))

const { ShareManager } = await import('../apps/ShareManager/ShareManager')

beforeEach(() => { posted = [] })
afterEach(() => cleanup())

describe('ShareManager folder picking', () => {
  it('browses to a folder on a disk and fills path and name', async () => {
    render(<ShareManager />)
    fireEvent.click(await screen.findByRole('button', { name: '+ New Share' }))
    fireEvent.click(screen.getByRole('button', { name: /Browse/ }))

    fireEvent.click(await screen.findByRole('button', { name: /MEDIA-DISK \(sda1\)/ }))
    expect(await screen.findByText('empty')).toBeInTheDocument()  // the Empty folder is flagged
    fireEvent.click(screen.getByRole('button', { name: /^MEDIA/ }))
    await screen.findByText('/mnt/media-disk/MEDIA')
    fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }))

    expect(screen.getByDisplayValue('/mnt/media-disk/MEDIA')).toBeInTheDocument()
    expect(screen.getByDisplayValue('MEDIA')).toBeInTheDocument()
    expect(await screen.findByText(/On MEDIA-DISK \(sda1\) · 3 items/)).toBeInTheDocument()
  })

  it('asks before creating a missing folder instead of creating it silently', async () => {
    render(<ShareManager />)
    fireEvent.click(await screen.findByRole('button', { name: '+ New Share' }))
    const [name] = screen.getAllByRole('textbox')
    fireEvent.change(name!, { target: { value: 'New' } })
    fireEvent.change(screen.getByPlaceholderText(/Browse, or type/), { target: { value: '/mnt/media-disk/New' } })
    await screen.findByText(/doesn't exist yet/)

    fireEvent.click(screen.getByRole('button', { name: 'Create Share' }))
    expect(await screen.findByText(/doesn't exist\. Create it\?/)).toBeInTheDocument()
    expect(posted).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: /Create Folder & Share/ }))
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toMatchObject({ path: '/mnt/media-disk/New', create_folder: true })
  })
})
