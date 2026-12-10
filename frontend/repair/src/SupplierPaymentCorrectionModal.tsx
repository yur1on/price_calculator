import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, X} from 'lucide-react'
import {createSupplierPaymentCorrection, loadSupplierPaymentCorrectionOptions,
  SupplierPaymentCorrectionNetworkError, SupplierPaymentCorrectionValidationError,
  type SupplierPaymentCorrectionFields, type SupplierPaymentCorrectionOptions} from './api'

type Props = {
  supplierName: string; optionsUrl: string; createUrl: string; csrfToken: string
  onClose: () => void; onCorrected: (created: boolean) => void
}

function cents(value: string): bigint | null {
  const normalized = value.trim().replace(',', '.')
  const match = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(normalized)
  if (!match) return null
  return BigInt(match[1]) * 100n + BigInt((match[2] || '').padEnd(2, '0'))
}

function signedMoney(value: bigint): string {
  const sign = value < 0n ? '-' : ''
  const absolute = value < 0n ? -value : value
  return `${sign}${absolute / 100n}.${String(absolute % 100n).padStart(2, '0')}`
}

export default function SupplierPaymentCorrectionModal({supplierName, optionsUrl, createUrl, csrfToken, onClose, onCorrected}: Props) {
  const [options, setOptions] = useState<SupplierPaymentCorrectionOptions | null>(null)
  const [amount, setAmount] = useState('')
  const [reason, setReason] = useState('')
  const [loadError, setLoadError] = useState('')
  const [loadRetry, setLoadRetry] = useState(0)
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const locked = useRef(false)
  const dirty = useRef(false)
  const submitted = useRef<SupplierPaymentCorrectionFields | null>(null)
  const dialog = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const root = document.getElementById('root')
    const wasInert = root?.inert ?? false
    const overflow = document.body.style.overflow
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLButtonElement>('.repair-correction-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = overflow
      window.requestAnimationFrame(() => opener?.focus())
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    setLoadError('')
    loadSupplierPaymentCorrectionOptions(optionsUrl, controller.signal).then(data => {
      setOptions(data)
      setAmount(data.effective_amount)
    }).catch(error => {
      if (!controller.signal.aborted) setLoadError(error instanceof Error ? error.message : 'Не удалось открыть исправление.')
    })
    return () => controller.abort()
  }, [optionsUrl, loadRetry])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), textarea:not([disabled])') ?? [])]
        .filter(item => item.getClientRects().length > 0)
      if (!items.length) {event.preventDefault(); dialog.current?.focus(); return}
      if (!dialog.current?.contains(document.activeElement)) {event.preventDefault(); items[0].focus(); return}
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
      setSubmitError('Результат исправления неизвестен. Повторите прежний запрос с тем же ключом перед закрытием.')
      return
    }
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённое исправление будет потеряно.')) return
    dirty.current = false
    onClose()
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current || !options) return
    let payload = submitted.current
    if (!uncertain || !payload) {
      const target = cents(amount)
      const current = cents(options.effective_amount)
      if (target === null || current === null) {
        setErrors({signed_delta: ['Укажите сумму до 10 знаков и с точностью до копейки.']})
        return
      }
      if (target === current) {
        setErrors({signed_delta: ['Правильная сумма должна отличаться от действующей.']})
        return
      }
      payload = {expected_amount: options.effective_amount, signed_delta: signedMoney(target - current), reason: reason.trim()}
      submitted.current = payload
    }
    locked.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    try {
      const result = await createSupplierPaymentCorrection(createUrl, payload, options.token, csrfToken)
      dirty.current = false
      setUncertain(false)
      onCorrected(result.created)
    } catch (error) {
      if (error instanceof SupplierPaymentCorrectionValidationError) {
        submitted.current = null
        setUncertain(false)
        setErrors(error.fields)
      } else {
        if (error instanceof SupplierPaymentCorrectionNetworkError) setUncertain(true)
        setSubmitError(error instanceof Error ? error.message : 'Не удалось подтвердить исправление.')
      }
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  const fieldError = (name: string) => errors[name]?.length ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null
  return createPortal(<div className="repair-intake-overlay repair-service-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog repair-supplier-payment-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-correction-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · ПОСТАВЩИКИ</span><h1 id="repair-correction-title">Исправить учтённую оплату</h1><p>{supplierName}</p></div><button className="repair-intake-close repair-correction-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-service-body">
          {loadError && <p className="repair-action-feedback is-error" role="alert">{loadError} <button type="button" onClick={() => setLoadRetry(value => value + 1)}>Повторить</button></p>}
          {!options && !loadError && <p role="status">Загружаем данные оплаты…</p>}
          {options && <div className="repair-correction-summary">
            <div><span>Исходная оплата</span><strong>{options.original_amount} BYN</strong></div>
            <div><span>Учтено сейчас</span><strong>{options.effective_amount} BYN</strong></div>
            <div><span>Дата исходной оплаты</span><strong>{options.original_date.split('-').reverse().join('.')}</strong></div>
          </div>}
          <p className="repair-supplier-note">Исправление меняет учтённую сумму и сальдо. Оно не создаёт новое движение денежных средств. Дату исправления определит сервер.</p>
          <div className="repair-client-fields repair-supplier-payment-fields">
            <label className={`repair-client-field is-important${errors.signed_delta?.length || errors.expected_amount?.length ? ' is-invalid' : ''}`}><span>Правильная сумма, BYN <em>Обязательно</em></span><input name="correct_amount" type="text" inputMode="decimal" value={amount} onChange={event => {if (uncertain) return; setAmount(event.target.value); dirty.current = true; setErrors({}); setSubmitError('')}} disabled={pending || uncertain || !options} aria-required="true" aria-invalid={Boolean(errors.signed_delta?.length || errors.expected_amount?.length)}/>{fieldError('signed_delta')}{fieldError('expected_amount')}</label>
            <label className={`repair-client-field repair-supplier-comment${errors.reason?.length ? ' is-invalid' : ''}`}><span>Причина исправления <em>Обязательно</em></span><textarea name="reason" rows={4} maxLength={2000} value={reason} onChange={event => {if (uncertain) return; setReason(event.target.value); dirty.current = true; setErrors({}); setSubmitError('')}} disabled={pending || uncertain || !options} aria-required="true" aria-invalid={Boolean(errors.reason?.length)}/>{fieldError('reason')}</label>
          </div>
          {fieldError('__all__')}{fieldError('token')}
          {uncertain && <p className="repair-action-feedback is-error" role="alert">Ответ не подтверждён. Ключ, сумма и причина сохранены для точного повтора.</p>}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || !options}>{pending ? 'Проверяем исправление…' : uncertain ? 'Повторить тот же запрос' : 'Сохранить исправление'} <ArrowRight size={16}/></button></div>
      </form>
    </div>
  </div>, document.body)
}
