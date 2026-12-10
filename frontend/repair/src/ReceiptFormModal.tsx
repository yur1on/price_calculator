import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, X} from 'lucide-react'
import {createStockReceipt, loadReceiptOptions, ReceiptValidationError,
  type ReceiptFields, type ReceiptOptions} from './api'

type Props = {
  optionsUrl: string; createUrl: string; csrfToken: string
  onClose: () => void; onSaved: (part: string, quantity: number) => void
}
const blank: ReceiptFields = {supplier: '', part_name: '', quantity: '1', unit_cost: '', date: '', order_number: '', warranty_days: '', comment: ''}

export default function ReceiptFormModal({optionsUrl, createUrl, csrfToken, onClose, onSaved}: Props) {
  const [fields, setFields] = useState<ReceiptFields>(blank)
  const [options, setOptions] = useState<ReceiptOptions | null>(null)
  const [token, setToken] = useState('')
  const [supplierSearch, setSupplierSearch] = useState('')
  const [optionsError, setOptionsError] = useState('')
  const [optionsRetry, setOptionsRetry] = useState(0)
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const locked = useRef(false)
  const dirty = useRef(false)
  const dialog = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const root = document.getElementById('root')
    const wasInert = root?.inert ?? false
    const overflow = document.body.style.overflow
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLButtonElement>('.repair-receipt-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = overflow
      window.requestAnimationFrame(() => opener?.focus())
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      const url = new URL(optionsUrl, window.location.origin)
      if (supplierSearch) url.searchParams.set('q', supplierSearch)
      loadReceiptOptions(url.toString(), controller.signal).then(result => {
        setOptions(result)
        setOptionsError('')
        setToken(current => current || result.token)
        setFields(current => current.date ? current : {...current, date: result.date})
      }).catch(reason => {
        if (!controller.signal.aborted) setOptionsError(reason instanceof Error ? reason.message : 'Не удалось загрузить поставщиков.')
      })
    }, supplierSearch ? 200 : 0)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [optionsUrl, supplierSearch, optionsRetry])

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
      if (!dirty.current) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [])

  function requestClose() {
    if (locked.current) return
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённое поступление будет потеряно.')) return
    dirty.current = false
    onClose()
  }

  function change(name: keyof ReceiptFields, value: string) {
    setFields(current => ({...current, [name]: value}))
    dirty.current = true
    setErrors(current => ({...current, [name]: []}))
    setSubmitError('')
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current || !token) return
    locked.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    try {
      const result = await createStockReceipt(createUrl, fields, token, csrfToken)
      dirty.current = false
      onSaved(result.receipt.part, result.receipt.quantity)
    } catch (reason) {
      if (reason instanceof ReceiptValidationError) setErrors(reason.fields)
      else setSubmitError(reason instanceof Error ? reason.message : 'Не удалось сохранить поступление.')
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  const fieldError = (name: string) => errors[name]?.length
    ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null
  return createPortal(<div className="repair-intake-overlay repair-receipt-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog repair-receipt-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-receipt-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · СКЛАД</span><h1 id="repair-receipt-title">Новое поступление</h1><p>Одна позиция · количество экземпляров</p></div><button className="repair-intake-close repair-receipt-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-receipt-body">
          {optionsError && <div className="repair-action-feedback is-error" role="alert">{optionsError} <button type="button" onClick={() => setOptionsRetry(value => value + 1)}>Повторить</button></div>}
          <div className="repair-client-fields repair-receipt-fields">
            <div className="repair-receipt-group-heading"><span>01</span><strong>Поставщик</strong></div>
            <label className="repair-client-field"><span>Поиск поставщика</span><input type="search" value={supplierSearch} maxLength={120} onChange={event => {setSupplierSearch(event.target.value); change('supplier', '')}} placeholder="Название поставщика" disabled={pending}/></label>
            <label className={`repair-client-field is-important${errors.supplier?.length ? ' is-invalid' : ''}`}><span>Поставщик <em>Обязательно</em></span><select name="supplier" value={fields.supplier} onChange={event => change('supplier', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.supplier?.length)}><option value="">Выберите поставщика</option>{options?.suppliers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>{options?.has_more && <small className="repair-receipt-hint">Уточните поиск, чтобы найти остальных поставщиков.</small>}{fieldError('supplier')}</label>
            <div className="repair-receipt-group-heading"><span>02</span><strong>Деталь и поступление</strong></div>
            <label className={`repair-client-field repair-receipt-wide is-important${errors.part_name?.length ? ' is-invalid' : ''}`}><span>Наименование запчасти <em>Обязательно</em></span><input name="part_name" value={fields.part_name} maxLength={160} onChange={event => change('part_name', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.part_name?.length)}/>{fieldError('part_name')}</label>
            <label className={`repair-client-field is-important${errors.quantity?.length ? ' is-invalid' : ''}`}><span>Количество <em>Обязательно</em></span><input name="quantity" type="number" min="1" max="1000" value={fields.quantity} onChange={event => change('quantity', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.quantity?.length)}/>{fieldError('quantity')}</label>
            <label className={`repair-client-field is-important${errors.unit_cost?.length ? ' is-invalid' : ''}`}><span>Закупочная цена за единицу, BYN <em>Обязательно</em></span><input name="unit_cost" inputMode="decimal" value={fields.unit_cost} onChange={event => change('unit_cost', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.unit_cost?.length)}/>{fieldError('unit_cost')}</label>
            <label className={`repair-client-field is-important${errors.date?.length ? ' is-invalid' : ''}`}><span>Дата поступления <em>Обязательно</em></span><input name="date" type="date" value={fields.date} onChange={event => change('date', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.date?.length)}/>{fieldError('date')}</label>
            <label className={`repair-client-field${errors.order_number?.length ? ' is-invalid' : ''}`}><span>Номер накладной <em>Необязательно</em></span><input name="order_number" maxLength={120} value={fields.order_number} onChange={event => change('order_number', event.target.value)} disabled={pending} aria-invalid={Boolean(errors.order_number?.length)}/>{fieldError('order_number')}</label>
            <label className={`repair-client-field${errors.warranty_days?.length ? ' is-invalid' : ''}`}><span>Гарантия поставщика, дней <em>Необязательно</em></span><input name="warranty_days" type="number" min="0" value={fields.warranty_days} onChange={event => change('warranty_days', event.target.value)} disabled={pending} placeholder="Если нет — оставьте пустым" aria-invalid={Boolean(errors.warranty_days?.length)}/>{fieldError('warranty_days')}</label>
            <label className={`repair-client-field${errors.comment?.length ? ' is-invalid' : ''}`}><span>Примечание</span><textarea name="comment" rows={3} value={fields.comment} onChange={event => change('comment', event.target.value)} disabled={pending} aria-invalid={Boolean(errors.comment?.length)}/>{fieldError('comment')}</label>
          </div>
          {fieldError('__all__')}{fieldError('token')}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || !token}>{pending ? 'Сохраняем…' : 'Сохранить поступление'} <ArrowRight size={16}/></button></div>
      </form>
    </div>
  </div>, document.body)
}
