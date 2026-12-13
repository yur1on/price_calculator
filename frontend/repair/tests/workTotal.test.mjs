import assert from 'node:assert/strict'
import test from 'node:test'
import {workTotal} from '../src/workTotal.ts'

test('work totals preserve server-style per-line rounding', () => {
  assert.equal(workTotal('10.00', [{quantity: '2', unit_price: '3.25'}]), '16.50')
  assert.equal(workTotal('0', [{quantity: '1', unit_price: '0.01'}]), '0.01')
  assert.equal(workTotal('0', [{quantity: '0', unit_price: '5'}]), null)
})
