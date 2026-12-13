import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {postOrderFinance, type RepairOrderDetail} from './api'
import {CreditCard, Wallet} from 'lucide-react'

type Kind = 'agreed' | 'final' | 'payment'
type Props = {order: RepairOrderDetail; csrfToken: string; onChanged: () => void; completionOwnsFinal?: boolean}

export default function OrderFinancePanel({order, csrfToken, onChanged, completionOwnsFinal = false}: Props) {
  const [kind, setKind] = useState<Kind | null>(null)
  const [amount, setAmount] = useState('')
  const [reason, setReason] = useState('')
  const [method, setMethod] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [pending, setPending] = useState(false)
  const dialog = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLElement | null>(null)
  const submitting = useRef(false)
  const initial = useRef({amount: '', reason: '', method: ''})
  const closeRef = useRef<() => void>(() => {})

  function open(next: Kind) {
    trigger.current = document.activeElement as HTMLElement
    const initialAmount = next === 'payment' ? order.payment?.remaining || '' : order.pricing.agreed_price || ''
    const initialMethod = order.actions.payment.methods[0]?.value || ''
    initial.current = {amount: initialAmount, reason: '', method: initialMethod}
    setAmount(initialAmount)
    setReason('')
    setMethod(initialMethod)
    setError('')
    setKind(next)
  }
  function close() {
    if (pending) return
    if ((amount !== initial.current.amount || reason !== initial.current.reason || method !== initial.current.method) && !window.confirm('Закрыть форму и потерять несохранённые данные?')) return
    setKind(null)
  }
  closeRef.current = close
  useEffect(() => {
    if (!kind) return
    const previousOverflow = document.body.style.overflow
    const root = document.getElementById('root')
    const previousInert = root?.inert || false
    document.body.style.overflow = 'hidden'
    if (root) root.inert = true
    const first = dialog.current?.querySelector<HTMLElement>('input, select, textarea, button')
    first?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); closeRef.current(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)') || [])]
      if (!items.length) return
      const start = items[0], end = items[items.length - 1]
      if (!dialog.current?.contains(document.activeElement)) {event.preventDefault(); start.focus()}
      else if (event.shiftKey && document.activeElement === start) {event.preventDefault(); end.focus()}
      else if (!event.shiftKey && document.activeElement === end) {event.preventDefault(); start.focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => {document.removeEventListener('keydown', onKey); document.body.style.overflow = previousOverflow; if (root) root.inert = previousInert; trigger.current?.focus()}
  }, [kind])

  async function save() {
    if (!kind || submitting.current) return
    const action = kind === 'agreed' ? order.actions.agreed_price : kind === 'final' ? order.actions.final_price : order.actions.payment
    if (!action.url || !action.token) return
    submitting.current = true
    setPending(true)
    setError('')
    let fields: Record<string, string>
    if (kind === 'agreed') fields = {expected_price: order.actions.agreed_price.expected_price || '', new_price: amount, reason, operation_key: action.token}
    else if (kind === 'final') fields = {expected_agreed: order.actions.final_price.expected_agreed || '', final_price: amount, operation_key: action.token}
    else fields = {amount, payment_method: method, comment: reason, operation_key: action.token}
    try {
      await postOrderFinance(action.url, fields, csrfToken)
      setKind(null)
      setSuccess(kind === 'payment' ? 'Оплата сохранена.' : 'Стоимость сохранена.')
      onChanged()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Не удалось сохранить операцию.')
    } finally {submitting.current = false; setPending(false)}
  }

  const currency = order.pricing.currency
  const format = (value: string) => `${value.replace('.', ',')} ${currency}`
  const actions = order.actions
  const title = kind === 'agreed' ? 'Согласовать стоимость' : kind === 'final' ? 'Подтвердить итоговую цену' : 'Принять оплату'
  return <section className="repair-panel repair-finance-panel" aria-label="Стоимость и оплата ремонта">
    <span className="repair-panel-kicker">РАСЧЁТ С КЛИЕНТОМ</span><h2><span className="repair-heading-icon"><Wallet size={19}/></span>Стоимость и оплата</h2>
    {order.pricing.final_price_visible && <div className="repair-finance-agreed"><span>Стоимость при оформлении</span><strong>{order.pricing.initial_price === null ? 'Не указана' : format(order.pricing.initial_price)}</strong></div>}
    {order.payment ? <div className="repair-finance-facts"><div><span>Итоговая стоимость</span><strong>{order.pricing.final_price === null ? 'Не подтверждена' : format(order.payment.due)}</strong></div><div className={Number(order.payment.paid) > 0 ? 'is-received' : ''}><span>Получено</span><strong>{format(order.payment.paid)}</strong></div><div className={Number(order.payment.remaining) > 0 ? 'is-due' : order.pricing.final_price !== null && order.payment.reconciled ? 'is-paid' : 'is-pending'}><span>К оплате</span><strong>{format(order.payment.remaining)}</strong></div></div> : <p>Сведения об оплате недоступны.</p>}
    {order.pricing.final_price_visible && <p className="repair-finance-note">Закупочная цена установленных деталей учитывается в себестоимости ремонта.</p>}
    <div className="repair-finance-buttons">
      {actions.final_price.can_confirm && !completionOwnsFinal && <button type="button" onClick={() => open('final')}>Подтвердить итоговую цену</button>}
      {actions.payment.can_accept && <button type="button" onClick={() => open('payment')}>Принять оплату</button>}
    </div>
    {success && <p role="status" className="repair-action-feedback">{success}</p>}
    {order.payment?.history && <div className="repair-finance-history"><h3>История оплат</h3>{order.payment.history.length ? <ul>{order.payment.history.map(row => <li key={row.id}><CreditCard size={15} aria-hidden="true"/><span>{new Intl.DateTimeFormat('ru-RU', {timeZone: order.timezone, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'}).format(new Date(row.received_at))}<small>{row.method}{row.comment ? ` · ${row.comment}` : ''}</small></span><strong>{format(row.amount)}</strong></li>)}</ul> : <p>Оплат пока нет.</p>}</div>}
    {order.payment && Number(order.payment.overpayment || 0) > 0 && <p>Переплата клиента: {format(order.payment.overpayment || '0.00')}</p>}
    {kind && createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) close()}}><div className="repair-finance-dialog" ref={dialog} role="dialog" aria-modal="true" aria-label={title}><div className="repair-intake-modal-header"><h2>{title}</h2><button type="button" className="repair-intake-close" aria-label="Закрыть" onClick={close}>×</button></div><form className="repair-finance-form" onSubmit={event => {event.preventDefault(); void save()}}><p>Заказ № {order.number}</p>{kind === 'agreed' && <p>Текущая стоимость: {format(order.actions.agreed_price.expected_price || '0.00')}</p>}{kind === 'payment' && <p>Остаток к оплате: {format(order.payment?.remaining || '0.00')}</p>}<label>{kind === 'payment' ? 'Сумма оплаты' : 'Стоимость'}, {currency}<input type="number" min="0" step="0.01" required value={amount} onChange={event => setAmount(event.target.value)} disabled={pending}/></label>{kind === 'payment' && <label>Способ оплаты<select value={method} onChange={event => setMethod(event.target.value)} disabled={pending}>{actions.payment.methods.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>}{kind !== 'final' && <label>{kind === 'agreed' ? 'Причина изменения' : 'Комментарий'}<textarea value={reason} onChange={event => setReason(event.target.value)} required={kind === 'agreed'} maxLength={kind === 'agreed' ? 500 : 500} disabled={pending}/></label>}{error && <p className="repair-action-feedback is-error" role="alert">{error}</p>}<div className="repair-finance-footer"><button type="button" onClick={close} disabled={pending}>Отмена</button><button type="submit" disabled={pending || !amount || (kind === 'agreed' && !reason.trim())}>{pending ? 'Сохраняем…' : 'Сохранить'}</button></div></form></div></div>, document.body)}
  </section>
}
