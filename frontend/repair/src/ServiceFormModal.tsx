import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, X} from 'lucide-react'
import {loadServiceCreateToken, saveRepairService, ServiceValidationError, type RepairService, type ServiceFields} from './api'

type Props = {
  mode: 'create' | 'edit'; apiUrl: string; tokenUrl?: string; csrfToken: string
  initial?: ServiceFields; onClose: () => void; onSaved: (service: RepairService) => void
}
const blank: ServiceFields = {name: '', default_price: '0.00', description: '', is_active: true, sort_order: '0'}

export default function ServiceFormModal({mode, apiUrl, tokenUrl, csrfToken, initial, onClose, onSaved}: Props) {
  const original = useRef<ServiceFields>(initial || blank)
  const [fields, setFields] = useState<ServiceFields>(original.current)
  const [token, setToken] = useState('')
  const [tokenError, setTokenError] = useState('')
  const [tokenRetry, setTokenRetry] = useState(0)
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
    dialog.current?.querySelector<HTMLButtonElement>('.repair-service-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = overflow
      window.requestAnimationFrame(() => opener?.focus())
    }
  }, [])

  useEffect(() => {
    if (mode !== 'create' || !tokenUrl) return
    const controller = new AbortController()
    setTokenError('')
    loadServiceCreateToken(tokenUrl, controller.signal).then(setToken).catch(reason => {
      if (!controller.signal.aborted) setTokenError(reason instanceof Error ? reason.message : 'Не удалось открыть форму.')
    })
    return () => controller.abort()
  }, [mode, tokenUrl, tokenRetry])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), textarea:not([disabled])') ?? [])]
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
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённые изменения будут потеряны.')) return
    dirty.current = false
    onClose()
  }

  function change<K extends keyof ServiceFields>(name: K, value: ServiceFields[K]) {
    setFields(current => {
      const next = {...current, [name]: value}
      dirty.current = JSON.stringify(next) !== JSON.stringify(original.current)
      return next
    })
    setErrors(current => ({...current, [name]: []}))
    setSubmitError('')
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current || (mode === 'create' && !token)) return
    locked.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    try {
      const result = await saveRepairService(apiUrl, fields, csrfToken, mode === 'create' ? token : undefined)
      dirty.current = false
      onSaved(result.service)
    } catch (reason) {
      if (reason instanceof ServiceValidationError) setErrors(reason.fields)
      else setSubmitError(reason instanceof Error ? reason.message : 'Не удалось сохранить услугу.')
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  const fieldError = (name: string) => errors[name]?.length ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null
  return createPortal(<div className="repair-intake-overlay repair-service-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog repair-service-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-service-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · УСЛУГИ</span><h1 id="repair-service-title">{mode === 'create' ? 'Добавить услугу' : 'Редактировать услугу'}</h1><p>Справочник работ мастерской</p></div><button className="repair-intake-close repair-service-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-service-body">
          {tokenError && <div className="repair-action-feedback is-error" role="alert">{tokenError} <button type="button" onClick={() => setTokenRetry(value => value + 1)}>Повторить</button></div>}
          <div className="repair-client-fields repair-service-fields">
            <label className={`repair-client-field is-important${errors.name?.length ? ' is-invalid' : ''}`}><span>Название <em>Обязательно</em></span><input name="name" value={fields.name} maxLength={180} onChange={event => change('name', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.name?.length)}/>{fieldError('name')}</label>
            <label className={`repair-client-field is-important${errors.default_price?.length ? ' is-invalid' : ''}`}><span>Цена по умолчанию, BYN <em>Обязательно</em></span><input name="default_price" value={fields.default_price} inputMode="decimal" onChange={event => change('default_price', event.target.value)} disabled={pending} aria-required="true" aria-invalid={Boolean(errors.default_price?.length)}/>{fieldError('default_price')}</label>
            <label className={`repair-client-field${errors.description?.length ? ' is-invalid' : ''}`}><span>Описание</span><textarea name="description" rows={3} value={fields.description} onChange={event => change('description', event.target.value)} disabled={pending} aria-invalid={Boolean(errors.description?.length)}/>{fieldError('description')}</label>
            <label className={`repair-client-field${errors.sort_order?.length ? ' is-invalid' : ''}`}><span>Порядок</span><input name="sort_order" value={fields.sort_order} inputMode="numeric" onChange={event => change('sort_order', event.target.value)} disabled={pending} aria-invalid={Boolean(errors.sort_order?.length)}/>{fieldError('sort_order')}</label>
            <label className="repair-service-checkbox"><input name="is_active" type="checkbox" checked={fields.is_active} onChange={event => change('is_active', event.target.checked)} disabled={pending}/><span>Активна для добавления в новые ремонты</span></label>
          </div>
          {fieldError('__all__')}{fieldError('token')}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || (mode === 'create' && !token)}>{pending ? 'Сохраняем…' : 'Сохранить услугу'} <ArrowRight size={16}/></button></div>
      </form>
    </div>
  </div>, document.body)
}
