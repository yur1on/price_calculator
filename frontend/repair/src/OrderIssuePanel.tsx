import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {loadOrderDetail, OrderFinanceValidationError, postOrderFinance, type RepairOrderDetail} from './api'

type Props = {order: RepairOrderDetail; apiUrl: string; csrfToken: string; onChanged: () => void}
type PaymentAttempt = {amount: string; method: string; key: string; url: string}

function money(value: string | null, currency: string) {
  return `${(value || '0.00').replace('.', ',')} ${currency}`
}

export default function OrderIssuePanel({order, apiUrl, csrfToken, onChanged}: Props) {
  const [open, setOpen] = useState(false)
  const [current, setCurrent] = useState(order)
  const [amount, setAmount] = useState(order.actions.issue.remaining || '')
  const [method, setMethod] = useState(order.actions.payment.methods[0]?.value || '')
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [pending, setPending] = useState(false)
  const [loading, setLoading] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [issued, setIssued] = useState(false)
  const dialog = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const posting = useRef(false)
  const closeRef = useRef<() => void>(() => {})
  const paymentAttempt = useRef<PaymentAttempt | null>(null)
  const issueKey = useRef<string | null>(null)

  function close() {
    if (pending || loading) return
    if (!issued && !uncertain && (amount !== (current.actions.issue.remaining || '') || reason || confirmed)
      && !window.confirm('Закрыть окно и потерять несохранённые данные?')) return
    setOpen(false)
  }
  closeRef.current = close

  async function refresh() {
    const fresh = await loadOrderDetail(apiUrl, new AbortController().signal)
    setCurrent(fresh)
    return fresh
  }

  async function openDialog() {
    setCurrent(order)
    setAmount(order.actions.issue.remaining || '')
    setMethod(order.actions.payment.methods[0]?.value || '')
    setReason('')
    setConfirmed(false)
    setUncertain(false)
    setError('')
    setNotice('')
    setIssued(false)
    paymentAttempt.current = null
    issueKey.current = null
    setOpen(true)
    setLoading(true)
    try {
      const fresh = await refresh()
      setAmount(fresh.actions.issue.remaining || '')
      setMethod(fresh.actions.payment.methods[0]?.value || '')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Не удалось проверить заказ. Повторите открытие окна.')
    } finally {setLoading(false)}
  }

  useEffect(() => {
    if (!open) return
    const root = document.getElementById('root')
    const wasInert = root?.inert || false
    const overflow = document.body.style.overflow
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLElement>('button')?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); closeRef.current(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('a, button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)') || [])]
      if (!items.length) return
      const first = items[0], last = items[items.length - 1]
      if (!dialog.current?.contains(document.activeElement)) {event.preventDefault(); first.focus()}
      else if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus()}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => {document.removeEventListener('keydown', onKey); if (root) root.inert = wasInert; document.body.style.overflow = overflow; trigger.current?.focus()}
  }, [open])

  function showIssued(fresh: RepairOrderDetail) {
    setCurrent(previous => ({...fresh, actions: {...fresh.actions, issue: {
      ...fresh.actions.issue,
      due: fresh.actions.issue.due ?? previous.actions.issue.due,
      paid: fresh.actions.issue.paid ?? previous.actions.issue.paid,
      remaining: fresh.actions.issue.remaining ?? previous.actions.issue.remaining,
      final_confirmed: fresh.actions.issue.final_confirmed || previous.actions.issue.final_confirmed,
    }}}))
    setIssued(true)
    setUncertain(false)
    setError('')
    setNotice('Устройство выдано клиенту. Гарантийный документ доступен для печати.')
    onChanged()
  }

  async function submit() {
    if (!confirmed || posting.current || loading || issued) return
    posting.current = true
    setPending(true)
    setError('')
    setNotice('')
    let stage: 'check' | 'payment' | 'issue' = 'check'
    try {
      let fresh = await refresh()
      if (fresh.status === 'issued' && issueKey.current) {showIssued(fresh); return}
      if (fresh.status !== 'ready' || !fresh.actions.issue.can_open) throw new Error('Заказ больше не готов к выдаче. Обновите карточку.')
      if (!fresh.actions.issue.final_confirmed) throw new Error('Сначала подтвердите итоговую стоимость ремонта.')
      if (!fresh.actions.issue.reconciled) throw new Error('Оплата не совпадает с журналом. Требуется сверка.')
      if (!fresh.actions.issue.performer_assigned) throw new Error('Перед выдачей назначьте мастера.')

      const remaining = Number(fresh.actions.issue.remaining || '0')
      if (paymentAttempt.current || remaining > 0) {
        let attempt = paymentAttempt.current
        if (!attempt) {
          const value = amount.trim().replace(',', '.')
          if (!/^\d+(?:\.\d{1,2})?$/.test(value) || Number(value) <= 0 || Number(value) > remaining) {
            throw new Error('Укажите сумму оплаты больше нуля и не выше остатка.')
          }
          if (!fresh.actions.payment.can_accept || !fresh.actions.payment.url || !fresh.actions.payment.token) {
            throw new Error('Приём оплаты недоступен для этого сотрудника или заказа.')
          }
          if (!fresh.actions.payment.methods.some(option => option.value === method)) throw new Error('Выберите действующий способ оплаты.')
          attempt = {amount: value, method, key: fresh.actions.payment.token, url: fresh.actions.payment.url}
          paymentAttempt.current = attempt
        }
        stage = 'payment'
        await postOrderFinance(attempt.url, {
          amount: attempt.amount, payment_method: attempt.method, comment: '', operation_key: attempt.key,
        }, csrfToken)
        fresh = await refresh()
        paymentAttempt.current = null
        setUncertain(false)
        onChanged()
        const left = Number(fresh.actions.issue.remaining || '0')
        setAmount(fresh.actions.issue.remaining || '0.00')
        if (left > 0) {
          setConfirmed(false)
          setNotice(`Частичная оплата сохранена. Остаток к оплате: ${money(fresh.actions.issue.remaining, fresh.pricing.currency)}. Устройство пока не выдано.`)
          return
        }
      }

      stage = 'issue'
      fresh = await refresh()
      if (fresh.status === 'issued' && issueKey.current) {showIssued(fresh); return}
      if (fresh.status !== 'ready' || !fresh.actions.issue.can_issue || !fresh.actions.issue.url) {
        throw new Error('Оплата сохранена, выдача не подтверждена. Проверьте актуальное состояние заказа.')
      }
      if (fresh.actions.issue.due === '0.00' && !reason.trim()) throw new Error('Укажите причину бесплатной выдачи.')
      issueKey.current ||= fresh.actions.issue.token
      if (!issueKey.current) throw new Error('Форма выдачи устарела. Обновите карточку.')
      await postOrderFinance(fresh.actions.issue.url, {
        operation_key: issueKey.current, free_reason: reason.trim(), confirm: '1',
      }, csrfToken)
      fresh = await refresh()
      if (fresh.status !== 'issued') throw new Error('Ответ выдачи не подтверждён. Повторите проверку.')
      showIssued(fresh)
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : 'Не удалось выполнить операцию.'
      if (stage === 'payment' && cause instanceof OrderFinanceValidationError) paymentAttempt.current = null
      else if (stage === 'payment') setUncertain(true)
      if (stage === 'issue') setNotice('Оплата сохранена, выдача не подтверждена. Повторите выдачу после проверки заказа.')
      setError(message)
      try {
        const fresh = await refresh()
        if (fresh.status === 'issued' && issueKey.current) showIssued(fresh)
        else if (fresh.status === 'ready') onChanged()
      } catch { /* Preserve the operation keys until a later server check succeeds. */ }
    } finally {posting.current = false; setPending(false)}
  }

  const data = open ? current : order
  const due = data.status === 'issued' ? data.payment?.due || data.pricing.final_price || data.actions.issue.due : data.actions.issue.due
  const paid = data.status === 'issued' ? data.payment?.paid || data.actions.issue.paid : data.actions.issue.paid
  const remainingValue = data.status === 'issued' ? data.payment?.remaining || data.actions.issue.remaining : data.actions.issue.remaining
  const finalConfirmed = data.pricing.final_price !== null || data.actions.issue.final_confirmed
  const remaining = Number(remainingValue || '0')
  const entered = Number(amount.replace(',', '.'))
  const partial = !uncertain && remaining > 0 && entered > 0 && entered < remaining
  const currency = data.pricing.currency
  const buttonLabel = pending ? 'Сохраняем…' : uncertain ? 'Проверить оплату и продолжить'
    : partial ? 'Принять частичную оплату' : remaining > 0 ? 'Принять оплату и выдать' : 'Выдать устройство'

  return <>
    {order.status === 'ready' && <section className="repair-panel repair-issue-panel">
      <span className="repair-panel-kicker">ВЫДАЧА</span><h2>Ремонт готов к выдаче</h2>
      <p>Оплату и передачу устройства можно оформить в одном окне.</p>
      <button ref={trigger} type="button" onClick={() => void openDialog()}>Выдать устройство</button>
    </section>}
    {open && createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) close()}}>
      <div className="repair-finance-dialog repair-issue-dialog" ref={dialog} role="dialog" aria-modal="true" aria-label="Выдача устройства">
        <div className="repair-intake-modal-header"><h2>Выдать устройство</h2><button type="button" className="repair-intake-close" aria-label="Закрыть" onClick={close} disabled={pending}>×</button></div>
        <div className="repair-finance-form">
          <p>Заказ № {data.number} · {data.client.name || 'Клиент'} · {data.device.name || 'Устройство'}</p>
          {loading && <p role="status">Проверяем стоимость и платежи…</p>}
          <div className="repair-issue-summary"><strong>Выполнено</strong><ul>
            {data.works.map((work, index) => <li key={work.id || index}>{work.name}</li>)}
            {data.completion_result && !data.works.some(work => work.name === data.completion_result?.description) && <li>{data.completion_result.description}</li>}
            {!data.works.length && !data.completion_result && <li>Результат не указан</li>}
          </ul></div>
          <dl className="repair-issue-amounts">
            <div><dt>Итоговая стоимость</dt><dd>{finalConfirmed ? money(due || null, currency) : 'Не подтверждена'}</dd></div>
            <div><dt>Оплачено</dt><dd>{money(paid || null, currency)}</dd></div>
            <div><dt>К доплате</dt><dd>{money(remainingValue || null, currency)}</dd></div>
            <div><dt>Гарантия</dt><dd>{data.warranty_days ? `${data.warranty_days} дн.` : 'Без гарантии'}</dd></div>
          </dl>
          {data.payment?.history && data.payment.history.length > 0 && <div className="repair-issue-payments"><strong>Ранее внесённые платежи</strong><ul>{data.payment.history.map(row => <li key={row.id}><span>{row.method}</span><b>{money(row.amount, currency)}</b></li>)}</ul></div>}
          {!issued && <>
            {!data.actions.issue.final_confirmed && <p className="repair-action-feedback is-error" role="status">Сначала подтвердите итоговую стоимость в разделе «Стоимость и оплата».</p>}
            {!data.actions.issue.reconciled && <p className="repair-action-feedback is-error" role="status">Оплата не совпадает с журналом. Требуется сверка.</p>}
            {!data.actions.issue.performer_assigned && <p className="repair-action-feedback is-error" role="status">Перед выдачей назначьте мастера.</p>}
            {remaining > 0 && <>
              <label>Сумма нового платежа, {currency}<input type="number" min="0.01" max={data.actions.issue.remaining || undefined} step="0.01" required value={amount} onChange={event => {setAmount(event.target.value); setConfirmed(false)}} disabled={pending || loading || uncertain}/></label>
              <label>Способ оплаты<select value={method} onChange={event => {setMethod(event.target.value); setConfirmed(false)}} disabled={pending || loading || uncertain}>{data.actions.payment.methods.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>
              {partial && <p role="status">После оплаты останется долг {money((remaining - entered).toFixed(2), currency)}. Выдача пока не выполняется.</p>}
              {!data.actions.payment.can_accept && <p className="repair-action-feedback is-error" role="status">Приём оплаты недоступен для этого сотрудника или заказа.</p>}
            </>}
            {data.actions.issue.due === '0.00' && <label>Причина бесплатной выдачи<textarea required maxLength={255} value={reason} onChange={event => setReason(event.target.value)} disabled={pending || loading || uncertain}/></label>}
            {uncertain && <p role="status">Ответ оплаты не получен. Сумма и способ заблокированы для безопасного повтора с тем же ключом.</p>}
            <label className="repair-issue-confirm"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} disabled={pending || loading}/> {partial ? 'Подтверждаю приём частичной оплаты; устройство остаётся в мастерской' : 'Подтверждаю фактическую передачу устройства клиенту'}</label>
          </>}
          {notice && <p role="status" className="repair-action-feedback">{notice}</p>}
          {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
          <div className="repair-finance-footer"><button type="button" onClick={close} disabled={pending || loading}>{issued ? 'Закрыть' : 'Отмена'}</button>
            {issued ? data.warranty_url && <a className="repair-issue-print" href={data.warranty_url} target="_blank" rel="noopener noreferrer">Распечатать гарантию</a>
              : <button type="button" disabled={pending || loading || !confirmed || !data.actions.issue.final_confirmed || !data.actions.issue.reconciled || !data.actions.issue.performer_assigned || (remaining > 0 && !data.actions.payment.can_accept)} onClick={() => void submit()}>{buttonLabel}</button>}
          </div>
        </div>
      </div>
    </div>, document.body)}
  </>
}
