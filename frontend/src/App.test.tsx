import { render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import App from './App'
import { errorMessage } from './api'
import { fillForm, json, mockApi, result } from './test/fixtures'

describe('App', () => {
  it('shows model metrics from the API', async () => {
    mockApi(() => json(result, 201))
    render(<App />)
    expect(await screen.findByText(/recall 76%/)).toBeInTheDocument()
  })

  it('submits the form and shows the result and history', async () => {
    const fetchMock = mockApi(() => json(result, 201))
    render(<App />)
    await fillForm()

    const heading = await screen.findByRole('heading', { name: 'Higher risk' })
    const card = within(heading.closest('section')!)
    expect(card.getByText('91')).toBeInTheDocument()
    expect(card.getByText('Diabetes')).toBeInTheDocument()
    expect(card.getByRole('link', { name: /Export as FHIR/ })).toHaveAttribute(
      'href',
      '/api/screenings/1/fhir',
    )
    expect(await screen.findByRole('heading', { name: 'Recent screenings' })).toBeInTheDocument()

    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(JSON.parse(post[1]!.body as string)).toEqual(result.answers)
  })

  it('shows validation errors from the API', async () => {
    mockApi(() =>
      json(
        {
          detail: [
            { loc: ['body'], msg: 'Value error, diastolic blood pressure must be lower than systolic' },
          ],
        },
        422,
      ),
    )
    render(<App />)
    await fillForm()
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'diastolic blood pressure must be lower than systolic',
      ),
    )
  })
})

describe('errorMessage', () => {
  it('uses a plain string detail', () => {
    expect(errorMessage(503, { detail: 'Model not trained yet.' })).toBe('Model not trained yet.')
  })

  it('names the field for field errors', () => {
    const body = { detail: [{ loc: ['body', 'bmi'], msg: 'Input should be less than or equal to 80' }] }
    expect(errorMessage(422, body)).toBe('bmi: Input should be less than or equal to 80')
  })

  it('falls back to the status code', () => {
    expect(errorMessage(500, null)).toBe('Request failed (500)')
  })
})
