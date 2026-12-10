import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {X} from 'lucide-react'
import {loadReceiptOptions, type ReceiptOptions} from './api'

type Receipt = {
  id: number; part: string; part_name: string; supplier: string; supplier_id: number
  quantity: number; unit_cost: string; date: string
  warranty_days: number; order_number: string; comment: string; revision: string
}
type Fields = {warranty_days: string; order_number: string; comment: string}
type PurchaseFields = {part_name: string; supplier: string; quantity: string; unit_cost: string; date: string}
type Correction = {allowed: boolean; reason: string; token: string | null}
type Props = {url: string; optionsUrl: string; csrfToken: string; onClose: () => void; onSaved: (part: string) => void}

export default function ReceiptEditModal({url, optionsUrl, csrfToken, onClose, onSaved}: Props) {
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [fields, setFields] = useState<Fields>({warranty_days: '', order_number: '', comment: ''})
  const [purchase, setPurchase] = useState<PurchaseFields>({part_name: '', supplier: '', quantity: '', unit_cost: '', date: ''})
  const [correction, setCorrection] = useState<Correction | null>(null)
  const [supplierOptions, setSupplierOptions] = useState<ReceiptOptions | null>(null)
  const [supplierSearch, setSupplierSearch] = useState('')
  const [error, setError] = useState('')
  const [fieldErrors, setFieldErrors] = useState<Record<string, string[]>>({})
  const [pending, setPending] = useState(false)
  const dialog = useRef<HTMLDivElement>(null)
  const busy = useRef(false)
  const dirty = useRef(false)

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
    fetch(url, {credentials: 'same-origin', signal: controller.signal, headers: {Accept: 'application/json'}})
      .then(async response => {
        if (!response.ok) throw new Error('Не удалось загрузить поступление. Проверьте права и повторите попытку.')
        return response.json() as Promise<{receipt: Receipt; correction: Correction}>
      })
      .then(data => {
        setReceipt(data.receipt)
        setCorrection(data.correction)
        setFields({warranty_days: String(data.receipt.warranty_days), order_number: data.receipt.order_number, comment: data.receipt.comment})
        setPurchase({part_name: data.receipt.part_name, supplier: String(data.receipt.supplier_id),
          quantity: String(data.receipt.quantity), unit_cost: data.receipt.unit_cost, date: data.receipt.date})
      })
      .catch(reason => {if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить поступление.')})
    return () => controller.abort()
  }, [url])

  useEffect(() => {
    if (!correction?.allowed) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      const queryUrl = new URL(optionsUrl, window.location.origin)
      if (supplierSearch) queryUrl.searchParams.set('q', supplierSearch)
      loadReceiptOptions(queryUrl.toString(), controller.signal).then(setSupplierOptions).catch(() => {
        if (!controller.signal.aborted) setError('Не удалось загрузить поставщиков. Повторите поиск.')
      })
    }, supplierSearch ? 200 : 0)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [correction?.allowed, optionsUrl, supplierSearch])

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {if (event.key === 'Escape') {event.preventDefault(); requestClose()}}
    const beforeUnload = (event: BeforeUnloadEvent) => {if (dirty.current) {event.preventDefault(); event.returnValue = ''}}
    document.addEventListener('keydown', closeOnEscape)
    window.addEventListener('beforeunload', beforeUnload)
    return () => {document.removeEventListener('keydown', closeOnEscape); window.removeEventListener('beforeunload', beforeUnload)}
  })

  function requestClose() {
    if (busy.current) return
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённые изменения будут потеряны.')) return
    dirty.current = false
    onClose()
  }

  function change(name: keyof Fields, value: string) {
    dirty.current = true
    setFields(current => ({...current, [name]: value}))
    setFieldErrors(current => ({...current, [name]: []}))
    setError('')
  }

  function changePurchase(name: keyof PurchaseFields, value: string) {
    dirty.current = true
    setPurchase(current => ({...current, [name]: value}))
    setFieldErrors(current => ({...current, [name]: []}))
    setError('')
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!receipt || busy.current) return
    busy.current = true
    setPending(true)
    setError('')
    setFieldErrors({})
    try {
      const purchaseChanged = correction?.allowed && (
        purchase.part_name.trim() !== receipt.part_name || purchase.supplier !== String(receipt.supplier_id)
        || purchase.quantity !== String(receipt.quantity) || purchase.unit_cost !== receipt.unit_cost
        || purchase.date !== receipt.date)
      if (purchaseChanged && !correction?.token) throw new Error('Форма корректировки устарела. Откройте её снова.')
      const endpoint = purchaseChanged ? `${url}correct/` : url
      const body = purchaseChanged
        ? {...purchase, ...fields, token: correction!.token!, revision: receipt.revision}
        : {...fields, revision: receipt.revision}
      const response = await fetch(endpoint, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
        body: new URLSearchParams(body)})
      const data = await response.json().catch(() => null) as {receipt?: Receipt; error?: string; errors?: Record<string, string[]>} | null
      if (response.status === 400 && data?.errors) {setFieldErrors(data.errors); return}
      if (!response.ok || !data?.receipt) throw new Error(data?.error || 'Не удалось сохранить исправление.')
      dirty.current = false
      onSaved(data.receipt.part)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Соединение прервалось. Повторите отправку с теми же данными.')
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  return createPortal(<div className="repair-intake-overlay repair-receipt-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog repair-receipt-dialog repair-receipt-edit-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-receipt-edit-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">СКЛАД · ПОСТУПЛЕНИЕ</span><h1 id="repair-receipt-edit-title">Исправить сведения</h1><p>{receipt ? `${receipt.part} · партия № ${receipt.id}` : 'Загрузка…'}</p></div><button className="repair-intake-close repair-receipt-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-receipt-body">
          {receipt && <>{correction?.allowed ? <div className="repair-client-fields repair-receipt-fields">
              <label className="repair-client-field repair-receipt-wide"><span>Наименование запчасти</span><input name="part_name" maxLength={160} value={purchase.part_name} onChange={event => changePurchase('part_name', event.target.value)} disabled={pending}/>{fieldErrors.part_name?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
              <label className="repair-client-field"><span>Поиск поставщика</span><input type="search" value={supplierSearch} onChange={event => setSupplierSearch(event.target.value)} placeholder="Название поставщика" disabled={pending}/></label>
              <label className="repair-client-field"><span>Поставщик</span><select name="supplier" value={purchase.supplier} onChange={event => changePurchase('supplier', event.target.value)} disabled={pending}><option value="">Выберите поставщика</option>{!supplierOptions?.suppliers.some(item => item.id === receipt.supplier_id) && <option value={receipt.supplier_id}>{receipt.supplier}</option>}{supplierOptions?.suppliers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>{fieldErrors.supplier?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
              <label className="repair-client-field"><span>Количество</span><input name="quantity" type="number" min="1" max="1000" value={purchase.quantity} onChange={event => changePurchase('quantity', event.target.value)} disabled={pending}/>{fieldErrors.quantity?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
              <label className="repair-client-field"><span>Закупочная цена за шт., BYN</span><input name="unit_cost" inputMode="decimal" value={purchase.unit_cost} onChange={event => changePurchase('unit_cost', event.target.value)} disabled={pending}/>{fieldErrors.unit_cost?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
              <label className="repair-client-field"><span>Дата поступления</span><input name="date" type="date" value={purchase.date} onChange={event => changePurchase('date', event.target.value)} disabled={pending}/>{fieldErrors.date?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
            </div> : <><div className="repair-receipt-fixed"><span><b>Поставщик</b>{receipt.supplier}</span><span><b>Цена за шт.</b>{receipt.unit_cost} BYN</span><span><b>Количество</b>{receipt.quantity} шт.</span><span><b>Дата</b>{receipt.date}</span></div><p className="repair-receipt-hint">{correction?.reason || 'Закупочные поля этой партии пока недоступны для корректировки.'}</p></>}
            <div className="repair-client-fields repair-receipt-fields">
              <label className="repair-client-field"><span>Гарантия поставщика, дней</span><input name="warranty_days" type="number" min="0" value={fields.warranty_days} onChange={event => change('warranty_days', event.target.value)} disabled={pending}/>{fieldErrors.warranty_days?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
              <label className="repair-client-field"><span>Номер накладной</span><input name="order_number" maxLength={120} value={fields.order_number} onChange={event => change('order_number', event.target.value)} disabled={pending}/>{fieldErrors.order_number?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
              <label className="repair-client-field repair-receipt-wide"><span>Примечание</span><textarea name="comment" rows={3} value={fields.comment} onChange={event => change('comment', event.target.value)} disabled={pending}/>{fieldErrors.comment?.map(message => <small className="repair-intake-field-error" key={message}>{message}</small>)}</label>
            </div></>}
          {error && <p className="repair-action-feedback is-error" role="alert">{error}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={!receipt || pending}>{pending ? 'Сохраняем…' : 'Сохранить исправление'}</button></div>
      </form>
    </div>
  </div>, document.body)
}
