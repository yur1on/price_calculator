import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {X} from 'lucide-react'
import type {RepairOrderDetail} from './api'

type Field = {name: string; label: string; value: unknown; hidden: boolean; required: boolean; kind: string; choices: [string, string][]}
type Payload = {number: string; status: string; has_parts: boolean; fields: Field[]; errors: Record<string, {message: string}[]>}
type Props = {order: RepairOrderDetail; csrfToken: string; listUrl: string; onChanged: () => void | Promise<void>}

export default function OrderEditActions({order, csrfToken, listUrl, onChanged}: Props) {
  const [mode, setMode] = useState<'edit' | 'annul' | null>(null)
  const [notice, setNotice] = useState('')
  return <>
    {order.django_url && <button className="repair-action" onClick={() => setMode('edit')}>Редактировать ремонт</button>}
    {order.annul_url && <button className="repair-action repair-action--danger" onClick={() => setMode('annul')}>Удалить заказ</button>}
    {notice && <p role="status">{notice}</p>}
    {mode && <OrderModal mode={mode} url={(mode === 'edit' ? order.django_url : order.annul_url)!} csrfToken={csrfToken}
      onClose={() => setMode(null)} onSaved={async () => {
        setMode(null)
        if (mode === 'annul') {const target=new URL(listUrl,window.location.origin);target.searchParams.set('notice','annulled');window.location.assign(target.pathname+target.search);return}
        setNotice('Изменения заказа сохранены.')
        await onChanged()
      }}/>}
  </>
}

function OrderModal({mode, url, csrfToken, onClose, onSaved}: {mode: 'edit' | 'annul'; url: string; csrfToken: string; onClose: () => void; onSaved: () => Promise<void>}) {
  const [payload, setPayload] = useState<Payload | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, {message: string}[]>>({})
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const locked = useRef(false)
  const dirty = useRef(false)
  const dialog = useRef<HTMLDivElement>(null)
  const close = () => {if (!locked.current && (!dirty.current || window.confirm('Закрыть окно без сохранения изменений?'))) onClose()}
  useEffect(() => {
    const controller = new AbortController()
    fetch(url, {headers: {Accept: 'application/json'}, credentials: 'same-origin', signal: controller.signal})
      .then(async response => {if (!response.ok) throw new Error('Не удалось загрузить форму.'); return response.json() as Promise<Payload>})
      .then(data => {
        setPayload(data)
        setValues(Object.fromEntries(data.fields.map(field => [field.name, field.kind === 'checkbox' ? '' : String(field.value ?? '')])))
      }).catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [url])
  useEffect(() => {
    const root = document.getElementById('root')
    const wasInert = root?.inert ?? false
    const opener = document.activeElement as HTMLElement | null
    const overflow = document.body.style.overflow
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.focus()
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); close()}
      if (event.key === 'Tab') {
        const nodes = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])') || [])]
        if (!nodes.length) return
        if (event.shiftKey && document.activeElement === nodes[0]) {event.preventDefault(); nodes[nodes.length - 1].focus()}
        else if (!event.shiftKey && document.activeElement === nodes[nodes.length - 1]) {event.preventDefault(); nodes[0].focus()}
      }
    }
    document.addEventListener('keydown', keydown)
    return () => {document.removeEventListener('keydown', keydown); if (root) root.inert = wasInert; document.body.style.overflow = overflow; opener?.focus()}
  }, [])
  async function submit() {
    if (locked.current || !payload) return
    locked.current = true; setPending(true); setError(''); setErrors({})
    try {
      const response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {
        Accept: 'application/json', 'X-CSRFToken': csrfToken, 'Content-Type': 'application/x-www-form-urlencoded'}, body: new URLSearchParams(values)})
      const data = await response.json().catch(() => null)
      if (!response.ok) {
        if (data?.errors) setErrors(data.errors)
        else setError(data?.error || 'Не удалось сохранить изменения. Проверьте права и обновите форму при необходимости.')
        return
      }
      if (data?.ok !== true) {setError('Сессия истекла или сервер вернул неожиданный ответ. Введённые данные сохранены.'); return}
      dirty.current = false
      await onSaved()
    } catch {setError('Ошибка соединения. Введённые данные сохранены. Повторите отправку.')}
    finally {locked.current = false; setPending(false)}
  }
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) close()}}>
    <div className="repair-finance-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="order-operation-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><h2 id="order-operation-title">{mode === 'edit' ? 'Редактирование заказа' : 'Удаление заказа'}</h2><button className="repair-intake-close" type="button" aria-label="Закрыть" disabled={pending} onClick={close}><X size={20}/></button></div>
      <form className="repair-finance-form" onSubmit={event => {event.preventDefault(); void submit()}}>
        {payload && <p>Заказ № {payload.number} · {payload.status}</p>}
        {mode === 'annul' && <p>Заказ будет аннулирован. Номер, история и платежи сохранятся. Возврат денег оформляется отдельно.</p>}
        {payload?.fields.some(field => field.name === 'correction_price') && <p>Текущая стоимость: {values.expected_price} BYN. Изменение стоимости приведёт к перерасчёту финансов. Зарегистрированные платежи и выплаты не изменяются.</p>}
        {!payload && !error && <p role="status">Загрузка формы…</p>}
        {error && <p role="alert" className="repair-error">{error}</p>}
        {errors.__all__?.map((row, i) => <p role="alert" className="repair-error" key={i}>{row.message}</p>)}
        {payload?.fields.filter(field => !field.hidden && (field.name !== 'parts' || payload.has_parts)).map(field => {
          const change = (value: string) => {dirty.current = true; setValues(current => ({...current, [field.name]: value}))}
          const required = field.required || (field.name === 'correction_reason' && values.correction_price !== values.expected_price)
          const inputProps = {id: `order-field-${field.name}`, disabled: pending, required, 'aria-invalid': Boolean(errors[field.name]), 'aria-describedby': errors[field.name] ? `order-error-${field.name}` : undefined}
          return <label key={field.name} htmlFor={inputProps.id}>{field.label}
            {field.kind === 'textarea' ? <textarea {...inputProps} value={values[field.name] || ''} onChange={event => change(event.target.value)}/>
              : field.kind === 'select' ? <select {...inputProps} value={values[field.name]} onChange={event => change(event.target.value)}>{field.choices.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
                : field.kind === 'checkbox' ? <input {...inputProps} type="checkbox" checked={Boolean(values[field.name])} onChange={event => change(event.target.checked ? 'on' : '')}/>
                  : <input {...inputProps} value={values[field.name] || ''} onChange={event => change(event.target.value)} inputMode={['correction_price', 'warranty_days', 'estimated_work_minutes_snapshot'].includes(field.name) ? 'decimal' : undefined}/>}
            {errors[field.name] && <span id={`order-error-${field.name}`} role="alert" className="repair-error">{errors[field.name].map(row => row.message).join(' ')}</span>}
          </label>
        })}
        <div className="crm-actions"><button type="button" className="repair-action" disabled={pending} onClick={close}>Отмена</button><button type="submit" className={`repair-action ${mode === 'annul' ? 'repair-action--danger' : ''}`} disabled={pending || !payload}>{pending ? 'Сохранение…' : mode === 'annul' ? 'Удалить заказ' : 'Сохранить изменения'}</button></div>
      </form>
    </div>
  </div>, document.body)
}
