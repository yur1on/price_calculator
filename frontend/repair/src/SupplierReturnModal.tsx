import {useEffect, useRef, useState, type FormEvent} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, Search, X} from 'lucide-react'
import {createPhysicalSupplierReturn, loadSupplierReturnAvailable, loadSupplierReturnOptions,
  SupplierReturnNetworkError, SupplierReturnValidationError,
  type SupplierReturnAvailable, type SupplierReturnOptions} from './api'

type ReturnItem = SupplierReturnAvailable['items'][number]
type Props = {
  availableUrl: string; csrfToken: string
  onClose: () => void; onSaved: (part: string, code: string) => void
}

export default function SupplierReturnModal({availableUrl, csrfToken, onClose, onSaved}: Props) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<ReturnItem[]>([])
  const [hasNext, setHasNext] = useState(false)
  const [listError, setListError] = useState('')
  const [listRetry, setListRetry] = useState(0)
  const [selected, setSelected] = useState<ReturnItem | null>(null)
  const [options, setOptions] = useState<SupplierReturnOptions | null>(null)
  const [optionsError, setOptionsError] = useState('')
  const [date, setDate] = useState('')
  const [reason, setReason] = useState('')
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const [networkUncertain, setNetworkUncertain] = useState(false)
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
    dialog.current?.querySelector<HTMLButtonElement>('.repair-return-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = overflow
      window.requestAnimationFrame(() => opener?.focus())
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      const url = new URL(availableUrl, window.location.origin)
      if (search) url.searchParams.set('q', search)
      url.searchParams.set('page', String(page))
      loadSupplierReturnAvailable(url.toString(), controller.signal).then(result => {
        setItems(current => page === 1 ? result.items : [...current, ...result.items])
        setHasNext(result.pagination.has_next)
        setListError('')
      }).catch(error => {
        if (!controller.signal.aborted) setListError(error instanceof Error ? error.message : 'Не удалось найти детали.')
      })
    }, search ? 200 : 0)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [availableUrl, search, page, listRetry])

  useEffect(() => {
    if (!selected) return
    const controller = new AbortController()
    setOptions(null)
    setOptionsError('')
    loadSupplierReturnOptions(selected.api_url, controller.signal).then(result => {
      setOptions(result)
      setDate(result.date)
    }).catch(error => {
      if (!controller.signal.aborted) setOptionsError(error instanceof Error ? error.message : 'Деталь недоступна для возврата.')
    })
    return () => controller.abort()
  }, [selected])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); requestClose(); return}
      if (event.key !== 'Tab') return
      const focusable = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])') ?? [])]
        .filter(item => item.getClientRects().length > 0)
      if (!focusable.length) {event.preventDefault(); dialog.current?.focus(); return}
      if (event.shiftKey && document.activeElement === focusable[0]) {event.preventDefault(); focusable[focusable.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === focusable[focusable.length - 1]) {event.preventDefault(); focusable[0].focus()}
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
    if (dirty.current && !window.confirm('Закрыть форму? Несохранённый возврат будет потерян.')) return
    dirty.current = false
    onClose()
  }

  function choose(item: ReturnItem | null) {
    if (networkUncertain) return
    if (dirty.current && !window.confirm('Сменить деталь? Введённые данные будут потеряны.')) return
    dirty.current = Boolean(item)
    setSelected(item)
    setOptions(null)
    setDate('')
    setReason('')
    setErrors({})
    setSubmitError('')
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (locked.current || !options || !selected) return
    locked.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    try {
      await createPhysicalSupplierReturn(selected.api_url, {date, reason}, options.item.supplier_id, options.token, csrfToken)
      dirty.current = false
      onSaved(options.item.part, options.item.code)
    } catch (error) {
      if (error instanceof SupplierReturnValidationError) setErrors(error.fields)
      else {
        if (error instanceof SupplierReturnNetworkError) setNetworkUncertain(true)
        setSubmitError(error instanceof Error ? error.message : 'Не удалось сохранить возврат.')
      }
    } finally {
      locked.current = false
      setPending(false)
    }
  }

  const fieldError = (name: string) => errors[name]?.length
    ? <small className="repair-intake-field-error" role="alert">{errors[name].join(' ')}</small> : null

  return createPortal(<div className="repair-intake-overlay repair-receipt-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-client-dialog repair-receipt-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="repair-return-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">CRM РЕМОНТА ТЕХНИКИ · СКЛАД</span><h1 id="repair-return-title">Вернуть поставщику</h1><p>Физический возврат детали без денежного зачёта</p></div><button className="repair-intake-close repair-return-close" type="button" aria-label="Закрыть" onClick={requestClose}><X size={19}/></button></div>
      <form className="repair-intake-form" onSubmit={submit} noValidate>
        <div className="repair-intake-body repair-receipt-body">
          {listError && <p className="repair-action-feedback is-error" role="alert">{listError} <button type="button" onClick={() => setListRetry(value => value + 1)}>Повторить</button></p>}
          <div className="repair-client-fields repair-receipt-fields">
            <label className="repair-client-field"><span>Поиск доступной детали</span><span className="repair-search-control"><Search size={16}/><input type="search" value={search} maxLength={120} placeholder="Название, поставщик или код" disabled={pending || networkUncertain || Boolean(selected)} onChange={event => {setSearch(event.target.value); setPage(1); setItems([])}}/></span></label>
            <label className={`repair-client-field is-important${errors.item?.length ? ' is-invalid' : ''}`}><span>Экземпляр детали <em>Обязательно</em></span><select value={selected?.id || ''} disabled={pending || networkUncertain} aria-required="true" onChange={event => choose(items.find(item => item.id === Number(event.target.value)) || null)}><option value="">Выберите экземпляр</option>{items.map(item => <option key={item.id} value={item.id}>{item.part} · {item.code} · {item.supplier}</option>)}</select>{hasNext && <button type="button" className="repair-return-more" onClick={() => setPage(value => value + 1)} disabled={pending || networkUncertain}>Показать ещё</button>}{!items.length && !listError && <small>Доступных деталей пока нет или уточните поиск.</small>}{fieldError('item')}</label>
            {optionsError && <p className="repair-action-feedback is-error" role="alert">{optionsError}</p>}
            {options && <><div className="repair-client-field repair-return-fixed"><span>Поставщик из поступления</span><strong>{options.item.supplier}</strong><small>Поставщика нельзя изменить для этого экземпляра.</small><button type="button" onClick={() => choose(null)} disabled={pending || networkUncertain}>Выбрать другую деталь</button></div>
              <label className={`repair-client-field is-important${errors.date?.length ? ' is-invalid' : ''}`}><span>Дата возврата <em>Обязательно</em></span><input type="date" value={date} disabled={pending || networkUncertain} aria-required="true" aria-invalid={Boolean(errors.date?.length)} onChange={event => {setDate(event.target.value); dirty.current = true; setErrors(current => ({...current, date: []}))}}/>{fieldError('date')}</label>
              <label className={`repair-client-field is-important${errors.reason?.length ? ' is-invalid' : ''}`}><span>Причина возврата <em>Обязательно</em></span><textarea value={reason} rows={3} maxLength={200} disabled={pending || networkUncertain} aria-required="true" aria-invalid={Boolean(errors.reason?.length)} onChange={event => {setReason(event.target.value); dirty.current = true; setErrors(current => ({...current, reason: []}))}}/>{fieldError('reason')}</label></>}
          </div>
          {fieldError('__all__')}{fieldError('token')}
          {submitError && <p className="repair-action-feedback is-error" role="alert">{submitError}</p>}
        </div>
        <div className="repair-intake-footer repair-client-footer"><button type="button" className="repair-client-cancel" onClick={requestClose} disabled={pending}>Отмена</button><button type="submit" disabled={pending || !options || !reason.trim() || !date}>{pending ? 'Сохраняем…' : networkUncertain ? 'Повторить отправку' : 'Подтвердить возврат'} <ArrowRight size={16}/></button></div>
      </form>
    </div>
  </div>, document.body)
}
