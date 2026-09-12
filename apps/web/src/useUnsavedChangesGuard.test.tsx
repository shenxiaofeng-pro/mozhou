import { useEffect } from 'react'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useUnsavedChangesGuard, type NavigationGuard } from './useUnsavedChangesGuard'

function Harness({
  label = '选题', dirty = true, busy = false, onResult, onGuard,
}: {
  label?: string; dirty?: boolean; busy?: boolean; onResult: (allowed: boolean) => void
  onGuard?: (guard: NavigationGuard) => void
}) {
  const guard = useUnsavedChangesGuard({ dirty, busy, label })
  useEffect(() => { onGuard?.(guard) }, [guard, onGuard])
  return <div><input aria-label={`${label}输入`} defaultValue="尚未保存的作者文字" />
    <button type="button" onClick={() => { void guard().then(onResult) }}>离开{label}</button>
  </div>
}

afterEach(async () => { cleanup(); await act(async () => undefined); vi.restoreAllMocks() })

describe('useUnsavedChangesGuard application confirmation', () => {
  it('defaults to continuing, traps focus, handles Escape and requires an explicit discard', async () => {
    const user = userEvent.setup()
    const result = vi.fn()
    render(<Harness onResult={result} />)
    const trigger = screen.getByRole('button', { name: '离开选题' })
    await user.click(trigger)
    expect(await screen.findByRole('alertdialog', { name: '是否放弃未保存的修改？' })).toBeVisible()
    expect(screen.getByRole('button', { name: '继续编辑' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(screen.getByRole('button', { name: '丢弃并离开' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: '继续编辑' })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(result).toHaveBeenLastCalledWith(false))
    expect(trigger).toHaveFocus()
    expect(screen.getByRole('textbox')).toHaveValue('尚未保存的作者文字')
    expect(document.querySelectorAll('[inert]')).toHaveLength(0)
    await user.click(trigger)
    await user.click(await screen.findByRole('button', { name: '丢弃并离开' }))
    await waitFor(() => expect(result).toHaveBeenLastCalledWith(true))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('never allows leaving while saving and cancels an open confirmation when saving begins', async () => {
    const user = userEvent.setup()
    const result = vi.fn()
    const view = render(<Harness onResult={result} busy />)
    await user.click(screen.getByRole('button', { name: '离开选题' }))
    expect(result).toHaveBeenLastCalledWith(false)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    view.rerender(<Harness onResult={result} />)
    await user.click(screen.getByRole('button', { name: '离开选题' }))
    await screen.findByRole('alertdialog')
    view.rerender(<Harness onResult={result} busy />)
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    expect(result).toHaveBeenLastCalledWith(false)
  })

  it('isolates simultaneous pages and resolves a pending request as cancelled on cleanup', async () => {
    let first!: NavigationGuard
    let second!: NavigationGuard
    const firstResult = vi.fn()
    const secondResult = vi.fn()
    const view = render(<>
      <Harness label="选题" onResult={firstResult} onGuard={(value) => { first = value }} />
      <Harness label="配方" onResult={secondResult} onGuard={(value) => { second = value }} />
    </>)
    await act(async () => { void first().then(firstResult) })
    await screen.findByRole('alertdialog')
    await act(async () => { void second().then(secondResult) })
    expect(screen.getAllByRole('alertdialog')).toHaveLength(1)
    expect(secondResult).toHaveBeenCalledWith(false)
    view.unmount()
    await waitFor(() => expect(firstResult).toHaveBeenCalledWith(false))
    expect(document.querySelector('[data-unsaved-confirmation-root]')).toBeNull()
    expect(document.querySelectorAll('[inert]')).toHaveLength(0)
  })
})
