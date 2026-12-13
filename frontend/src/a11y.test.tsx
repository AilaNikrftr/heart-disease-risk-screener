// Automated accessibility checks (axe-core, WCAG 2.1 A/AA rules) on each state
// of the app: the empty form, a result with history, and an error message.
// jsdom has no layout engine, so colour contrast can't be measured here and
// that rule is turned off; it needs a real browser.
import { render, screen, waitFor } from '@testing-library/react'
import axe from 'axe-core'
import { describe, expect, it } from 'vitest'
import App from './App'
import { fillForm, json, mockApi, result } from './test/fixtures'

async function violations(root: Element) {
  const results = await axe.run(root, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
    rules: { 'color-contrast': { enabled: false } },
  })
  // Print id + offending nodes so a failure says exactly what to fix.
  return results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`)
}

describe('accessibility (axe-core)', () => {
  it('the empty form has no WCAG A/AA violations', async () => {
    mockApi(() => json(result, 201))
    const { container } = render(<App />)
    await screen.findByText(/recall 76%/)
    expect(await violations(container)).toEqual([])
  })

  it('the result card and history have no violations', async () => {
    mockApi(() => json(result, 201))
    const { container } = render(<App />)
    await fillForm()
    await screen.findByRole('heading', { name: 'Recent screenings' })
    expect(await violations(container)).toEqual([])
  })

  it('the error state has no violations', async () => {
    mockApi(() => json({ detail: 'Model not trained yet.' }, 503))
    const { container } = render(<App />)
    await fillForm()
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument())
    expect(await violations(container)).toEqual([])
  })

  it('the check itself catches a missing label', async () => {
    // Guards against a config change that silently turns every rule off.
    const { container } = render(<input type="number" name="age" />)
    expect((await violations(container)).some((v) => v.startsWith('label:'))).toBe(true)
  })
})
