// JSON Schema for a screening request. The ranges mirror backend/app/schemas.py
// so a bad request is rejected here, before it costs a round trip to the model.

export interface ScreeningInput {
  age: number
  sex: 'male' | 'female'
  bmi: number
  systolic_bp: number
  diastolic_bp: number
  total_cholesterol: number
  hdl_cholesterol: number
  current_smoker: boolean
  diabetes: boolean
}

export const screeningInputSchema = {
  type: 'object',
  additionalProperties: false,
  required: [
    'age',
    'sex',
    'bmi',
    'systolic_bp',
    'diastolic_bp',
    'total_cholesterol',
    'hdl_cholesterol',
    'current_smoker',
    'diabetes',
  ],
  properties: {
    age: { type: 'integer', minimum: 20, maximum: 100 },
    sex: { type: 'string', enum: ['male', 'female'] },
    bmi: { type: 'number', minimum: 12, maximum: 80 },
    systolic_bp: { type: 'number', minimum: 70, maximum: 260 },
    diastolic_bp: { type: 'number', minimum: 30, maximum: 160 },
    total_cholesterol: { type: 'number', minimum: 70, maximum: 500 },
    hdl_cholesterol: { type: 'number', minimum: 10, maximum: 200 },
    current_smoker: { type: 'boolean' },
    diabetes: { type: 'boolean' },
  },
} as const

/** Checks JSON Schema can't express: one field compared with another. */
export function crossFieldErrors(body: ScreeningInput): string[] {
  const errors: string[] = []
  if (body.diastolic_bp >= body.systolic_bp) {
    errors.push('diastolic blood pressure must be lower than systolic')
  }
  if (body.hdl_cholesterol >= body.total_cholesterol) {
    errors.push('HDL cholesterol must be lower than total cholesterol')
  }
  return errors
}

export const screeningIdParams = {
  type: 'object',
  required: ['id'],
  properties: { id: { type: 'integer', minimum: 1 } },
} as const

export const listQuery = {
  type: 'object',
  properties: { limit: { type: 'integer', minimum: 1, maximum: 100, default: 20 } },
} as const
