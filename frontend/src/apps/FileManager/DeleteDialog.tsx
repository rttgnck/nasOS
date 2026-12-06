import { useState } from 'react'
import { AlertTriangle, ShieldAlert } from 'lucide-react'
import { api } from '../../hooks/useApi'
import { useSystemStore } from '../../store/systemStore'
import { PasswordInput } from '../../components/PasswordInput'

interface DeleteItem {
  name: string
  path: string
  is_dir?: boolean
}

interface DeleteError {
  path: string
  error: string
  needs_admin?: boolean
}

interface DeleteResult {
  deleted: string[]
  errors: DeleteError[]
}

type Stage = 'confirm' | 'admin' | 'errors'

const nameOf = (path: string) => path.split('/').filter(Boolean).pop() || path

/**
 * Delete with confirmation. Items the nasOS service may not delete (e.g. created by a
 * Docker container as root) can be retried as administrator after re-entering the password.
 */
export function DeleteDialog({ items, onClose }: { items: DeleteItem[]; onClose: (changed: boolean) => void }) {
  const notify = useSystemStore((s) => s.addNotification)
  const [stage, setStage] = useState<Stage>('confirm')
  const [busy, setBusy] = useState(false)
  const [adminPaths, setAdminPaths] = useState<string[]>([])
  const [errors, setErrors] = useState<DeleteError[]>([])
  const [password, setPassword] = useState('')
  const [passwordError, setPasswordError] = useState('')
  const [deletedCount, setDeletedCount] = useState(0)

  const label = items.length === 1 ? `"${items[0]!.name}"` : `${items.length} items`

  const finish = (deleted: number, remaining: DeleteError[]) => {
    const total = deletedCount + deleted
    setDeletedCount(total)
    if (remaining.length) {
      setErrors(remaining)
      setStage('errors')
      return
    }
    notify('Deleted', total === 1 ? `${label} was deleted` : `${total} items were deleted`, 'success')
    onClose(true)
  }

  const handleDelete = async () => {
    setBusy(true)
    try {
      const res = await api<DeleteResult>('/api/files/delete', {
        method: 'POST',
        body: JSON.stringify({ paths: items.map((i) => i.path) }),
      })
      const needAdmin = res.errors.filter((e) => e.needs_admin)
      const other = res.errors.filter((e) => !e.needs_admin)
      setDeletedCount(res.deleted.length)
      if (needAdmin.length) {
        setAdminPaths(needAdmin.map((e) => e.path))
        setErrors(other)
        setStage('admin')
      } else {
        finish(res.deleted.length, other)
      }
    } catch (e) {
      setErrors(items.map((i) => ({ path: i.path, error: e instanceof Error ? e.message : 'Delete failed' })))
      setStage('errors')
    } finally {
      setBusy(false)
    }
  }

  const handleAdminDelete = async () => {
    if (!password) {
      setPasswordError('Enter your password')
      return
    }
    setBusy(true)
    setPasswordError('')
    try {
      const res = await api<DeleteResult>('/api/files/delete-admin', {
        method: 'POST',
        body: JSON.stringify({ paths: adminPaths, password }),
      })
      setPassword('')
      // Keep errors from the first attempt that weren't permission problems
      const deleted = res.deleted.length
      setDeletedCount((n) => n + deleted)
      const remaining = [...errors, ...res.errors]
      if (remaining.length) {
        setErrors(remaining)
        setStage('errors')
      } else {
        const total = deletedCount + deleted
        notify('Deleted', total === 1 ? `${label} was deleted` : `${total} items were deleted`, 'success')
        onClose(true)
      }
    } catch (e) {
      // Wrong password / not an administrator / too many attempts
      setPasswordError(e instanceof Error ? e.message : 'Could not delete')
    } finally {
      setBusy(false)
    }
  }

  const close = () => onClose(deletedCount > 0)

  return (
    <div className="fm-drop-dialog-overlay" onClick={busy ? undefined : close}>
      <div
        className="fm-drop-dialog fm-delete-dialog"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && !busy) close()
          e.stopPropagation()
        }}
      >
        {stage === 'confirm' && (
          <>
            <div className="fm-drop-dialog-title">Delete {label}?</div>
            <div className="fm-drop-dialog-text">
              {items.some((i) => i.is_dir) ? 'Folders are deleted with everything in them. ' : ''}
              This can't be undone.
            </div>
            <div className="fm-drop-dialog-actions">
              <button className="fm-drop-dialog-btn fm-delete-btn" onClick={handleDelete} disabled={busy} autoFocus>
                {busy ? 'Deleting…' : 'Delete'}
              </button>
              <button className="fm-drop-dialog-btn fm-drop-dialog-cancel" onClick={close} disabled={busy}>
                Cancel
              </button>
            </div>
          </>
        )}

        {stage === 'admin' && (
          <form onSubmit={(e) => { e.preventDefault(); handleAdminDelete() }}>
            <div className="fm-drop-dialog-title fm-delete-title">
              <ShieldAlert size={16} /> Administrator rights needed
            </div>
            <div className="fm-drop-dialog-text">
              {adminPaths.length === 1 ? 'This item belongs' : `${adminPaths.length} items belong`} to another
              user (often a Docker app), so nasOS can't delete {adminPaths.length === 1 ? 'it' : 'them'} on its own.
              {deletedCount > 0 && ` ${deletedCount} other item${deletedCount === 1 ? ' was' : 's were'} deleted.`}
            </div>
            <ul className="fm-delete-list">
              {adminPaths.slice(0, 6).map((p) => <li key={p}>{nameOf(p)}</li>)}
              {adminPaths.length > 6 && <li>…and {adminPaths.length - 6} more</li>}
            </ul>
            <label className="fm-delete-label">
              Your password
              <PasswordInput
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoFocus
                autoComplete="current-password"
                placeholder="Password"
              />
            </label>
            {passwordError && <div className="fm-delete-error">{passwordError}</div>}
            <div className="fm-drop-dialog-actions">
              <button type="submit" className="fm-drop-dialog-btn fm-delete-btn" disabled={busy}>
                {busy ? 'Deleting…' : 'Delete as administrator'}
              </button>
              <button type="button" className="fm-drop-dialog-btn fm-drop-dialog-cancel" onClick={close} disabled={busy}>
                Cancel
              </button>
            </div>
          </form>
        )}

        {stage === 'errors' && (
          <>
            <div className="fm-drop-dialog-title fm-delete-title">
              <AlertTriangle size={16} /> {errors.length === 1 ? "Couldn't delete 1 item" : `Couldn't delete ${errors.length} items`}
            </div>
            {deletedCount > 0 && (
              <div className="fm-drop-dialog-text">
                {deletedCount} item{deletedCount === 1 ? ' was' : 's were'} deleted.
              </div>
            )}
            <ul className="fm-delete-list">
              {errors.slice(0, 8).map((e) => (
                <li key={e.path}><b>{nameOf(e.path)}</b> — {e.error}</li>
              ))}
              {errors.length > 8 && <li>…and {errors.length - 8} more</li>}
            </ul>
            <div className="fm-drop-dialog-actions">
              <button className="fm-drop-dialog-btn fm-drop-dialog-cancel" onClick={close} autoFocus>Close</button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
