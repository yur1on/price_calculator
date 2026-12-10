import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, X} from 'lucide-react'
import {ClientValidationError, loadClientCreateToken, saveRepairClient, type ClientFields} from './api'

type Props = {
  mode: 'create' | 'edit'; apiUrl: string; tokenUrl?: string; csrfToken: string
  initial?: ClientFields; onClose: () => void; onSaved: (result: {id: number; name: string; react_url: string; created?: boolean}) => void
}

const blank: ClientFields = {name: '', phone: '', additional_phone: '', email: '', source: '', city: '', note: ''}
const labels: Array<{name: keyof ClientFields; label: string; type?: string}> = [
  {name: 'name', label: 'Имя клиента'}, {name: 'phone', label: 'Телефон', type: 'tel'},
  {name: 'additional_phone', label: 'Дополнительный телефон', type: 'tel'},
  {name: 'email', label: 'Email', type: 'email'}, {name: 'source', label: 'Откуда узнал'},
  {name: 'city', label: 'Город'}, {name: 'note', label: 'Заметка'},
]

export default function ClientFormModal({mode, apiUrl, tokenUrl, csrfToken, initial, onClose, onSaved}: Props) {
  const original = useRef<ClientFields>(initial || blank)
  const [fields, setFields] = useState<ClientFields>(original.current)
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
    const oldOverflow = document.body.style.overflow
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLButtonElement>('.repair-client-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = oldOverflow
      window.requestAnimationFrame(() => opener?.focus())
    }
  }, [])

  useEffect(() => {
    if (mode !== 'create' || !tokenUrl) return
    const controller = new AbortController()
    setTokenError('')
    loadClientCreateToken(tokenUrl, controller.signal).then(setToken).catch(reason => {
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
      const first = items[0]
      const last = items[items.length - 1]
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus()}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus()}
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

  function change(name: keyof ClientFields, value: string) {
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
      const result = await saveRepairClient(apiUrl, fields, csrfToken, mode === 'create' ? token : undefined)
      dirty.current = false
      onSaved(result)
    } catch (reason) {
      if (reason instanceof ClientValidationError) setErrors(reason.fields)
      else setSubmitError(reason instanceof Error ? reason.message : 'Не удалось сохранить клиента.')
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  return createPortal(<div className="repair-intake-overlay repair-client-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-client-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · КЛИЕНТЫ</span><h1 id="repair-client-title">{mode === 'create' ? 'Добавить клиента' : 'Редактировать клиента'}</h1><p>Контактные данные мастерской</p></div><button className="repair-intake-close repair-client-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-client-body">
          {tokenError && <div className="repair-action-feedback is-error" role="alert">{tokenError} <button type="button" onClick={() => setTokenRetry(value => value + 1)}>Повторить</button></div>}
          <div className="repair-client-fields">{labels.map(({name, label, type}) => {
            const required = name === 'name' || name === 'phone'
            return <label key={name} className={`repair-client-field${required ? ' is-important' : ''}${errors[name]?.length ? ' is-invalid' : ''}`}><span>{label}{required && <em>Обязательно</em>}</span>{name === 'note' ? <textarea name={name} value={fields[name]} onChange={event => change(name, event.target.value)} rows={3} disabled={pending} aria-invalid={Boolean(errors[name]?.length)}/> : <input name={name} type={type || 'text'} value={fields[name]} onChange={event => change(name, event.target.value)} disabled={pending} aria-required={required} aria-invalid={Boolean(errors[name]?.length)}/>}{errors[name]?.length ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null}</label>
          })}</div>
          {errors.token?.length ? <p className="repair-action-feedback is-error" role="alert">{errors.token.join(' ')}</p> : null}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || (mode === 'create' && !token)}>{pending ? 'Сохраняем…' : 'Сохранить клиента'} <ArrowRight size={16}/></button></div>
      </form>
    </div>
  </div>, document.body)
}
