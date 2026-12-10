function hundredths(value: string): bigint | null {
  const match = /^(\d{1,12})(?:[.,](\d{1,2}))?$/.exec(value)
  if (!match) return null
  return BigInt(match[1]) * 100n + BigInt((match[2] || '').padEnd(2, '0'))
}

export function workTotal(savedTotal: string, drafts: {quantity: string; unit_price: string}[]): string | null {
  let total = hundredths(savedTotal)
  if (total === null) return null
  for (const draft of drafts) {
    const quantity = hundredths(draft.quantity)
    const price = hundredths(draft.unit_price)
    if (quantity === null || quantity <= 0n || price === null) return null

    // Match CRMWorkItem.total: round each line to cents, with ties to even.
    const product = quantity * price
    const cents = product / 100n
    const fraction = product % 100n
    total += fraction > 50n || (fraction === 50n && cents % 2n === 1n) ? cents + 1n : cents
  }
  return `${total / 100n}.${String(total % 100n).padStart(2, '0')}`
}
