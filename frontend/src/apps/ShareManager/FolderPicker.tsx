import { useCallback, useEffect, useState } from 'react'
import { ChevronLeft, ChevronRight, Folder, HardDrive, Server } from 'lucide-react'
import { api } from '../../hooks/useApi'

export interface ShareLocation {
  name: string
  path: string
  kind: 'system' | 'disk'
  device: string | null
}

export interface PathStatus {
  path: string
  exists: boolean
  location: ShareLocation | null
  item_count: number | null
  error: string | null
  warning: string | null
}

interface Root extends ShareLocation {
  size_bytes: number | null
}

interface Listing {
  path: string | null
  parent: string | null
  roots: Root[]
  dirs: { name: string; path: string; item_count: number | null }[]
  item_count?: number | null
  location?: ShareLocation | null
}

export function formatItems(n: number | null | undefined): string {
  if (n === null || n === undefined) return ''
  if (n === 0) return 'empty'
  return n > 1000 ? '1000+ items' : `${n} item${n === 1 ? '' : 's'}`
}

function formatSize(bytes: number | null): string {
  if (!bytes) return ''
  const tb = bytes / 1e12
  return tb >= 1 ? `${tb.toFixed(1)} TB` : `${Math.round(bytes / 1e9)} GB`
}

export function locationLabel(loc: ShareLocation | null): string {
  if (!loc) return ''
  if (loc.kind === 'system') return 'nasOS storage'
  return loc.device && loc.device !== loc.name ? `${loc.name} (${loc.device})` : loc.name
}

/** Browse nasOS storage and mounted disks, and pick a folder to share. */
export function FolderPicker({
  initialPath,
  onSelect,
  onCancel,
}: {
  initialPath?: string
  onSelect: (path: string) => void
  onCancel: () => void
}) {
  const [listing, setListing] = useState<Listing | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const open = useCallback(async (path: string | null) => {
    setLoading(true)
    setError('')
    try {
      const q = path ? `?path=${encodeURIComponent(path)}` : ''
      setListing(await api<Listing>(`/api/shares/folders${q}`))
    } catch (e) {
      if (path) {
        // Fall back to the top level when a typed path can't be opened
        setError(e instanceof Error ? e.message : 'Could not open that folder')
        try { setListing(await api<Listing>('/api/shares/folders')) } catch { /* ignore */ }
      } else {
        setError(e instanceof Error ? e.message : 'Could not list folders')
      }
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { open(initialPath || null) }, [open, initialPath])

  const atTop = !listing?.path

  return (
    <div className="shr-picker">
      <div className="shr-picker-bar">
        <button
          className="shr-btn shr-picker-up"
          disabled={atTop || loading}
          onClick={() => open(listing?.parent ?? null)}
          title={listing?.parent ? 'Up one folder' : 'All locations'}
        >
          <ChevronLeft size={14} />
        </button>
        {atTop ? (
          <div className="shr-picker-title">Choose a location</div>
        ) : (
          // rtl + <bdi> truncates long paths from the left while keeping them readable
          <div className="shr-picker-path" title={listing?.path || ''}><bdi>{listing?.path}</bdi></div>
        )}
      </div>

      {error && <div className="shr-picker-error">{error}</div>}

      <div className="shr-picker-list">
        {atTop
          ? listing?.roots.map((r) => (
              <button key={r.path} className="shr-picker-row" onClick={() => open(r.path)}>
                {r.kind === 'disk' ? <HardDrive size={16} /> : <Server size={16} />}
                <span className="shr-picker-name">
                  {r.kind === 'disk' ? locationLabel(r) : 'nasOS storage'}
                  <span className="shr-picker-sub">{r.path}</span>
                </span>
                <span className="shr-picker-count">{formatSize(r.size_bytes)}</span>
                <ChevronRight size={14} />
              </button>
            ))
          : listing?.dirs.length === 0
            ? <div className="shr-picker-empty">No folders inside — you can share this folder itself.</div>
            : listing?.dirs.map((d) => (
                <button key={d.path} className="shr-picker-row" onClick={() => open(d.path)}>
                  <Folder size={16} />
                  <span className="shr-picker-name">{d.name}</span>
                  <span className={`shr-picker-count ${d.item_count === 0 ? 'shr-picker-count-empty' : ''}`}>
                    {formatItems(d.item_count)}
                  </span>
                  <ChevronRight size={14} />
                </button>
              ))}
        {atTop && listing?.roots.length === 1 && (
          <div className="shr-picker-empty">No external disks are mounted. Check the Storage app.</div>
        )}
      </div>

      <div className="shr-picker-footer">
        <span className="shr-picker-info">
          {!atTop && `${locationLabel(listing?.location ?? null)} · ${formatItems(listing?.item_count) || '—'}`}
        </span>
        <button className="shr-btn" onClick={onCancel}>Cancel</button>
        <button
          className="shr-btn shr-btn-primary"
          disabled={atTop || loading}
          onClick={() => listing?.path && onSelect(listing.path)}
        >
          Use this folder
        </button>
      </div>
    </div>
  )
}
