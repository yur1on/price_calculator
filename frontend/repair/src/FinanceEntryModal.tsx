import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, X} from 'lucide-react'
import {FinanceEntryNetworkError, FinanceEntryValidationError, loadFinanceEntry, loadFinanceEntryOptions,
  saveFinanceEntry, type FinanceCategory, type FinanceEntryFields, type FinanceEntryKind} from './api'

type Props = {kind: FinanceEntryKind; entryId?: number; apiUrl: string; csrfToken: string; onClose: () => void; onSaved: () => void}
const blank: FinanceEntryFields = {date: '', category: '', description: '', amount: '', comment: ''}
const title = (kind: FinanceEntryKind, editing: boolean) => `${editing ? 'Редактировать' : 'Добавить'} ${kind === 'expense' ? 'расход' : 'доход'}`

export default function FinanceEntryModal({kind, entryId, apiUrl, csrfToken, onClose, onSaved}: Props) {
  const editing = entryId !== undefined
  const endpoint = `${apiUrl}entries/${kind}/${editing ? `${entryId}/` : ''}`
  const [fields, setFields] = useState<FinanceEntryFields>(blank)
  const original = useRef<FinanceEntryFields>(blank)
  const [categories, setCategories] = useState<FinanceCategory[]>([])
  const [token, setToken] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [retry, setRetry] = useState(0)
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const [retrySnapshot, setRetrySnapshot] = useState<FinanceEntryFields | null>(null)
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
    dialog.current?.querySelector<HTMLButtonElement>('.repair-finance-entry-close')?.focus()
    return () => {if (root) root.inert = wasInert; document.body.style.overflow = overflow; window.requestAnimationFrame(() => opener?.focus())}
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setLoadError('')
    const url = editing ? endpoint : `${endpoint}options/`
    const load = editing ? loadFinanceEntry(url, controller.signal) : loadFinanceEntryOptions(url, controller.signal)
    load.then(result => {
      setCategories(result.categories)
      if ('entry' in result) {
        const entry = result.entry
        const next = {date: entry.date, category: String(entry.category || ''), description: entry.description, amount: entry.amount, comment: entry.comment}
        original.current = next; setFields(next)
      } else {setToken(result.token); const next = {...blank, date: result.today}; original.current = next; setFields(next)}
      setLoading(false)
    }).catch(reason => {if (!controller.signal.aborted) {setLoadError(reason instanceof Error ? reason.message : 'Не удалось открыть форму.'); setLoading(false)}})
    return () => controller.abort()
  }, [endpoint, editing, retry])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const items = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])') ?? [])].filter(item => item.getClientRects().length > 0)
      if (!items.length) {event.preventDefault(); dialog.current?.focus(); return}
      if (event.shiftKey && document.activeElement === items[0]) {event.preventDefault(); items[items.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {event.preventDefault(); items[0].focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  useEffect(() => {
    const onUnload = (event: BeforeUnloadEvent) => {if (dirty.current) {event.preventDefault(); event.returnValue = ''}}
    window.addEventListener('beforeunload', onUnload)
    return () => window.removeEventListener('beforeunload', onUnload)
  }, [])

  function requestClose() {
    if (locked.current) return
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённые изменения будут потеряны.')) return
    dirty.current = false; onClose()
  }
  function change(name: keyof FinanceEntryFields, value: string) {
    setFields(current => {const next = {...current, [name]: value}; dirty.current = JSON.stringify(next) !== JSON.stringify(original.current); return next})
    setErrors(current => ({...current, [name]: []})); setSubmitError('')
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current || loading || (!editing && !token)) return
    locked.current = true; setPending(true); setErrors({}); setSubmitError('')
    const submitted = retrySnapshot || fields
    try {
      await saveFinanceEntry(endpoint, submitted, csrfToken, editing ? undefined : token)
      dirty.current = false; setRetrySnapshot(null); onSaved()
    } catch (reason) {
      if (reason instanceof FinanceEntryNetworkError && !editing) setRetrySnapshot({...submitted})
      if (reason instanceof FinanceEntryValidationError) {setErrors(reason.fields); setRetrySnapshot(null)}
      else setSubmitError(reason instanceof Error ? reason.message : 'Не удалось сохранить запись.')
    } finally {locked.current = false; setPending(false)}
  }
  const errorFor = (name: string) => errors[name]?.length ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null
  const disabled = pending || Boolean(retrySnapshot)
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-finance-dialog repair-finance-entry-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="finance-entry-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · ФИНАНСЫ</span><h2 id="finance-entry-title">{title(kind, editing)}</h2><p>Запись финансового журнала мастерской</p></div><button className="repair-intake-close repair-finance-entry-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-finance-form" onSubmit={submit} noValidate>
        {loading && <p role="status">Загружаем форму…</p>}
        {loadError && <p role="alert">{loadError} <button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p>}
        {!loading && !loadError && <>
          <label>Дата <input type="date" name="date" required value={fields.date} onChange={event => change('date', event.target.value)} disabled={disabled}/>{errorFor('date')}</label>
          {kind === 'expense' && <label>Категория <select name="category" required value={fields.category} onChange={event => change('category', event.target.value)} disabled={disabled}><option value="">Выберите категорию</option>{categories.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select>{errorFor('category')}</label>}
          <label>Описание <input name="description" maxLength={255} required value={fields.description} onChange={event => change('description', event.target.value)} disabled={disabled}/>{errorFor('description')}</label>
          <label>Сумма, BYN <input type="number" name="amount" min="0.01" step="0.01" required value={fields.amount} onChange={event => change('amount', event.target.value)} disabled={disabled}/>{errorFor('amount')}</label>
          <label>Комментарий <textarea name="comment" value={fields.comment} onChange={event => change('comment', event.target.value)} disabled={disabled}/>{errorFor('comment')}</label>
          {errorFor('__all__')}{errorFor('token')}
          {retrySnapshot && <p role="status">Ответ не получен. Для безопасного повтора данные и ключ сохранены.</p>}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
          <div className="repair-finance-footer"><button type="button" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || (!editing && !token)}>{pending ? 'Сохраняем…' : retrySnapshot ? 'Повторить отправку' : 'Сохранить'} <ArrowRight size={15}/></button></div>
        </>}
      </form>
    </div>
  </div>, document.body)
}
