import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, X} from 'lucide-react'
import {createSupplierPayment, loadSupplierPaymentOptions, SupplierPaymentNetworkError,
  SupplierPaymentValidationError, type RepairSupplierDetail, type SupplierPaymentFields,
  type SupplierPaymentOptions} from './api'

type Props = {
  supplier: RepairSupplierDetail; optionsUrl: string; createUrl: string; csrfToken: string
  onClose: () => void; onPaid: (created: boolean) => void
}

export default function SupplierPaymentModal({supplier, optionsUrl, createUrl, csrfToken, onClose, onPaid}: Props) {
  const [options, setOptions] = useState<SupplierPaymentOptions | null>(null)
  const [fields, setFields] = useState<SupplierPaymentFields>({date: '', amount: '', payment_method: '', comment: ''})
  const [loadError, setLoadError] = useState('')
  const [loadRetry, setLoadRetry] = useState(0)
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const locked = useRef(false)
  const dirty = useRef(false)
  const dialog = useRef<HTMLDivElement>(null)
  const submitted = useRef<SupplierPaymentFields | null>(null)

  useEffect(() => {
    const root = document.getElementById('root')
    const wasInert = root?.inert ?? false
    const overflow = document.body.style.overflow
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLButtonElement>('.repair-supplier-payment-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = overflow
      window.requestAnimationFrame(() => opener?.focus())
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    setLoadError('')
    loadSupplierPaymentOptions(optionsUrl, controller.signal).then(data => {
      setOptions(data)
      setFields({date: data.date, amount: '', payment_method: data.payment_method, comment: ''})
    }).catch(reason => {
      if (!controller.signal.aborted) setLoadError(reason instanceof Error ? reason.message : 'Не удалось открыть форму оплаты.')
    })
    return () => controller.abort()
  }, [optionsUrl, loadRetry])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])') ?? [])]
        .filter(item => item.getClientRects().length > 0)
      if (!items.length) {event.preventDefault(); dialog.current?.focus(); return}
      if (event.shiftKey && document.activeElement === items[0]) {event.preventDefault(); items[items.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {event.preventDefault(); items[0].focus()}
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  })

  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!dirty.current && !uncertain) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [uncertain])

  function requestClose() {
    if (locked.current) return
    if (uncertain) {
      setSubmitError('Результат оплаты неизвестен. Повторите ту же отправку, прежде чем закрывать форму.')
      return
    }
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённые данные оплаты будут потеряны.')) return
    dirty.current = false
    onClose()
  }

  function change(name: keyof SupplierPaymentFields, value: string) {
    if (uncertain) return
    setFields(current => ({...current, [name]: value}))
    dirty.current = true
    setErrors(current => ({...current, [name]: []}))
    setSubmitError('')
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current || !options) return
    locked.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    const payload = uncertain && submitted.current ? submitted.current : {...fields}
    submitted.current = payload
    try {
      const result = await createSupplierPayment(createUrl, payload, options.token, csrfToken)
      dirty.current = false
      setUncertain(false)
      onPaid(result.created)
    } catch (reason) {
      if (reason instanceof SupplierPaymentValidationError) {
        setUncertain(false)
        submitted.current = null
        setErrors(reason.fields)
      } else {
        if (reason instanceof SupplierPaymentNetworkError) setUncertain(true)
        setSubmitError(reason instanceof Error ? reason.message : 'Не удалось подтвердить оплату.')
      }
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  const fieldError = (name: string) => errors[name]?.length ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null
  const balance = supplier.balance
  const balanceLabel = balance.kind === 'debt' ? 'Долг поставщику' : balance.kind === 'advance' ? 'Аванс поставщику' : 'Расчёты закрыты'
  return createPortal(<div className="repair-intake-overlay repair-service-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog repair-supplier-payment-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-supplier-payment-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · ПОСТАВЩИКИ</span><h1 id="repair-supplier-payment-title">Оплата поставщику</h1><p>{supplier.supplier.name}</p></div><button className="repair-intake-close repair-supplier-payment-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-service-body">
          <div className="repair-supplier-payment-balance"><span>{balanceLabel}</span><strong>{balance.amount} BYN</strong><small>После оплаты сальдо рассчитает Django.</small></div>
          {loadError && <p className="repair-action-feedback is-error" role="alert">{loadError} <button type="button" onClick={() => setLoadRetry(value => value + 1)}>Повторить</button></p>}
          {!options && !loadError && <p role="status">Загружаем форму оплаты…</p>}
          <div className="repair-client-fields repair-supplier-payment-fields">
            <label className={`repair-client-field is-important${errors.date?.length ? ' is-invalid' : ''}`}><span>Дата <em>Обязательно</em></span><input name="date" type="date" value={fields.date} onChange={event => change('date', event.target.value)} disabled={pending || uncertain || !options} aria-required="true" aria-invalid={Boolean(errors.date?.length)}/>{fieldError('date')}</label>
            <label className={`repair-client-field is-important${errors.amount?.length ? ' is-invalid' : ''}`}><span>Сумма, BYN <em>Обязательно</em></span><input name="amount" type="text" inputMode="decimal" value={fields.amount} onChange={event => change('amount', event.target.value)} disabled={pending || uncertain || !options} aria-required="true" aria-invalid={Boolean(errors.amount?.length)}/>{fieldError('amount')}</label>
            <label className={`repair-client-field${errors.payment_method?.length ? ' is-invalid' : ''}`}><span>Способ оплаты <em>Обязательно</em></span><select name="payment_method" value={fields.payment_method} onChange={event => change('payment_method', event.target.value)} disabled={pending || uncertain || !options} aria-required="true" aria-invalid={Boolean(errors.payment_method?.length)}>{options?.methods.map(method => <option key={method.value} value={method.value}>{method.label}</option>)}</select>{fieldError('payment_method')}</label>
            <label className={`repair-client-field repair-supplier-comment${errors.comment?.length ? ' is-invalid' : ''}`}><span>Комментарий</span><textarea name="comment" rows={3} value={fields.comment} onChange={event => change('comment', event.target.value)} disabled={pending || uncertain || !options} aria-invalid={Boolean(errors.comment?.length)}/>{fieldError('comment')}</label>
          </div>
          {fieldError('__all__')}{fieldError('token')}
          {uncertain && <p className="repair-action-feedback is-error" role="alert">Ответ сервера не подтверждён. Поля и ключ сохранены. Повторная отправка безопасна.</p>}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || !options}>{pending ? 'Проверяем оплату…' : uncertain ? 'Повторить ту же оплату' : 'Провести оплату'} <ArrowRight size={16}/></button></div>
      </form>
    </div>
  </div>, document.body)
}
