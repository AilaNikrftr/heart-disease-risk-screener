// Shared test data and helpers for the App and accessibility tests.
import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'
import type { Screening } from '../api'

export const result: Screening = {
  id: 1,
  created_at: '2026-11-02T12:00:00Z',
  answers: {
    age: 74,
    sex: 'male',
    bmi: 33,
    systolic_bp: 165,
    diastolic_bp: 92,
    total_cholesterol: 250,
    hdl_cholesterol: 35,
    current_smoker: true,
    diabetes: true,
  },
  score: 0.91,
  band: 'high',
  flagged: true,
  top_factors: [
    { feature: 'age', label: 'Age', contribution: 1.4 },
    { feature: 'diabetes', label: 'Diabetes', contribution: 0.6 },
  ],
  disclaimer: 'Educational screening tool, not a diagnosis.',
}

export function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

export function mockApi(postResponse: () => Promise<Response>) {
  let history: Screening[] = []
  return vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
    const url = String(input)
    if (url === '/api/health') {
      return json({
        status: 'ok',
        model_loaded: true,
        metrics: { rows: 5000, logistic_regression: { roc_auc: 0.8, recall: 0.76, precision: 0.2 } },
      })
    }
    if (url.startsWith('/api/screenings') && init?.method === 'POST') {
      return postResponse().then((r) => {
        if (r.ok) history = [result]
        return r
      })
    }
    return json(history)
  })
}

export async function fillForm() {
  const user = userEvent.setup()
  const values: Record<string, string> = {
    age: '74',
    bmi: '33',
    systolic_bp: '165',
    diastolic_bp: '92',
    total_cholesterol: '250',
    hdl_cholesterol: '35',
  }
  for (const [name, value] of Object.entries(values)) {
    await user.type(document.querySelector(`input[name="${name}"]`)!, value)
  }
  await user.selectOptions(screen.getByRole('combobox'), 'male')
  await user.click(screen.getByLabelText('I currently smoke'))
  await user.click(screen.getByLabelText(/diabetes/))
  await user.click(screen.getByRole('button', { name: 'Check my risk' }))
}
