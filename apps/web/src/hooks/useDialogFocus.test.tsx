import { useRef, useState } from 'react'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'

import { getDialogFocusable, useDialogFocus } from './useDialogFocus'

function Dialog({ name, onClose, children }: { name: string; onClose: () => void; children?: React.ReactNode }) {
  const ref = useRef<HTMLElement>(null)
  useDialogFocus(ref, onClose)
  return <section ref={ref} role="dialog" aria-label={name} tabIndex={-1}>
    <button type="button" onClick={onClose}>关闭{name}</button>
    {children}
    <button type="button">末项{name}</button>
  </section>
}

function Harness() {
  const [open, setOpen] = useState(false)
  const [nested, setNested] = useState(false)
  return <>
    <div data-testid="background"><button type="button" onClick={() => setOpen(true)}>打开</button><input aria-label="背景正文" /></div>
    {open ? <Dialog name="目录" onClose={() => setOpen(false)}>
      <button type="button" onClick={() => setNested(true)}>检查删除</button>
      {nested ? <Dialog name="删除确认" onClose={() => setNested(false)} /> : null}
    </Dialog> : null}
  </>
}

afterEach(cleanup)

describe('useDialogFocus', () => {
  it('contains focus, makes the background inert, and restores the trigger', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const trigger = screen.getByRole('button', { name: '打开' })
    await user.click(trigger)
    expect(screen.getByRole('button', { name: '关闭目录' })).toHaveFocus()
    expect(screen.getByTestId('background')).toHaveAttribute('inert')
    await user.tab({ shift: true })
    expect(screen.getByRole('button', { name: '末项目录' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: '关闭目录' })).toHaveFocus()
    screen.getByLabelText('背景正文').focus()
    expect(screen.getByRole('button', { name: '关闭目录' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByTestId('background')).not.toHaveAttribute('inert')
    expect(trigger).toHaveFocus()
  })

  it('closes only the topmost dialog and clears inert if the tree unmounts', async () => {
    const user = userEvent.setup()
    const view = render(<Harness />)
    await user.click(screen.getByRole('button', { name: '打开' }))
    await user.click(screen.getByRole('button', { name: '检查删除' }))
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: '删除确认' })).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: '目录' })).toBeVisible()
    expect(screen.getByRole('button', { name: '检查删除' })).toHaveFocus()
    await user.click(screen.getByRole('button', { name: '检查删除' }))
    view.unmount()
    expect(document.querySelectorAll('[inert]')).toHaveLength(0)
  })

  it('keeps focus on the top layer when its launcher unmounts and restores the original trigger', async () => {
    const user = userEvent.setup()
    function Layers({ lower, upper }: { lower?: boolean; upper?: boolean }) {
      return <>
        <button>入口</button>
        {lower ? <Dialog name="下层" onClose={() => undefined} /> : null}
        {upper ? <Dialog name="上层" onClose={() => undefined} /> : null}
      </>
    }
    const view = render(<Layers />)
    const trigger = screen.getByRole('button', { name: '入口' })
    await user.click(trigger)
    view.rerender(<Layers lower />)
    const launcher = screen.getByRole('button', { name: '末项下层' })
    await user.click(launcher)
    view.rerender(<Layers lower upper />)
    const top = screen.getByRole('button', { name: '关闭上层' })
    expect(top).toHaveFocus()
    view.rerender(<Layers upper />)
    expect(top).toHaveFocus()
    expect(trigger).toHaveAttribute('inert')
    view.rerender(<Layers />)
    expect(trigger).toHaveFocus()
    expect(trigger).not.toHaveAttribute('inert')
  })

  it('includes closed details summaries but excludes their hidden descendants', () => {
    render(<Dialog name="导演" onClose={() => undefined}>
      <details><summary>辅助工具</summary><button type="button">隐藏操作</button></details>
      <div style={{ display: 'none' }}><button type="button">隐藏父层</button></div>
    </Dialog>)
    const dialog = screen.getByRole('dialog')
    const labels = getDialogFocusable(dialog).map((element) => element.textContent)
    expect(labels).toContain('辅助工具')
    expect(labels).not.toContain('隐藏操作')
    expect(labels).not.toContain('隐藏父层')
  })
})
