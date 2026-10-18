import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, act, cleanup } from '@testing-library/react'
import { ToastContainer } from '../desktop/ToastContainer'
import { useSystemStore } from '../store/systemStore'

beforeEach(() => {
  useSystemStore.setState({ notifications: [] })
})

afterEach(() => cleanup())

describe('ToastContainer', () => {
  it('keeps showing toasts past the tenth notification', () => {
    render(<ToastContainer />)
    const notify = useSystemStore.getState().addNotification
    for (let i = 1; i <= 12; i++) {
      act(() => notify(`Title ${i}`, `Message ${i}`, 'info'))
    }
    expect(screen.getByText('Title 12')).toBeInTheDocument()
    expect(screen.getByText('Title 10')).toBeInTheDocument()
  })

  it('renders an action button', () => {
    render(<ToastContainer />)
    let clicked = false
    act(() => useSystemStore.getState().addNotification('Done', 'msg', 'success', {
      label: 'Open it', onClick: () => { clicked = true },
    }))
    act(() => screen.getByRole('button', { name: 'Open it' }).click())
    expect(clicked).toBe(true)
  })
})
