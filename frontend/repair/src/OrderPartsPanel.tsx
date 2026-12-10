import {useEffect, useRef, useState} from 'react'
import {Boxes, X} from 'lucide-react'
import {loadAvailableParts, loadOrderParts, postPartAction, type AvailablePart, type OrderParts} from './api'

type Props = {apiUrl: string; csrfToken: string; onChanged: () => void}

export default function OrderPartsPanel({apiUrl, csrfToken, onChanged}: Props) {
  const [data, setData] = useState<OrderParts | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [retry, setRetry] = useState(0)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [available, setAvailable] = useState<AvailablePart[]>([])
  const [searchError, setSearchError] = useState('')
  const [searching, setSearching] = useState(false)
  const [selected, setSelected] = useState<number | null>(null)
  const [returnId, setReturnId] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const dialog = useRef<HTMLDivElement>(null)
  const opener = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    loadOrderParts(apiUrl, controller.signal).then(setData).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить детали.')
    })
    return () => controller.abort()
  }, [apiUrl, retry])

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setSearching(true)
      setSearchError('')
      const url = new URL('available/', new URL(apiUrl, window.location.origin))
      url.searchParams.set('q', query)
      loadAvailableParts(url.toString(), controller.signal).then(result => setAvailable(result.items)).catch(reason => {
        if (!controller.signal.aborted) setSearchError(reason instanceof Error ? reason.message : 'Не удалось найти детали.')
      }).finally(() => {if (!controller.signal.aborted) setSearching(false)})
    }, 200)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [apiUrl, open, query])

  useEffect(() => {
    if (!open) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    dialog.current?.querySelector<HTMLInputElement>('input[type="search"]')?.focus()
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {event.preventDefault(); setOpen(false); return}
      if (event.key !== 'Tab' || !dialog.current) return
      const nodes = [...dialog.current.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled)')]
      if (!nodes.length) return
      const first = nodes[0], last = nodes[nodes.length - 1]
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus()}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => {document.body.style.overflow = previous; document.removeEventListener('keydown', onKey); opener.current?.focus()}
  }, [open])

  async function install() {
    if (selected === null || lock.current) return
    lock.current = true; setBusy(true); setError(''); setNotice('')
    try {
      await postPartAction(new URL('install/', new URL(apiUrl, window.location.origin)).toString(), csrfToken, selected)
      setOpen(false); setSelected(null); setNotice('Запчасть установлена.')
      setRetry(value => value + 1); onChanged()
    } catch (reason) {setSearchError(reason instanceof Error ? reason.message : 'Установка не выполнена.')}
    finally {lock.current = false; setBusy(false)}
  }

  async function returnPart(id: number) {
    if (lock.current) return
    lock.current = true; setBusy(true); setError(''); setNotice('')
    try {
      await postPartAction(new URL(`${id}/return/`, new URL(apiUrl, window.location.origin)).toString(), csrfToken)
      setReturnId(null); setNotice('Запчасть возвращена на склад.')
      setRetry(value => value + 1); onChanged()
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Возврат не выполнен.')}
    finally {lock.current = false; setBusy(false)}
  }

  return <section className="repair-panel repair-parts-panel">
    <div className="repair-work-heading"><div><span className="repair-panel-kicker">КОМПЛЕКТУЮЩИЕ</span><h2>Запчасти</h2></div>{data?.can_manage && <button ref={opener} type="button" className="repair-work-add-button" onClick={() => {setSearchError(''); setQuery(''); setSelected(null); setOpen(true)}}>+ Установить запчасть</button>}</div>
    {!data && !error && <p role="status">Загружаем запчасти…</p>}
    {error && <p className="repair-action-feedback is-error" role="alert">{error} <button type="button" onClick={() => {setError(''); setRetry(value => value + 1)}}>Повторить</button></p>}
    {notice && <p className="repair-action-feedback" role="status">{notice}</p>}
    {data?.blocked_reason && <p className="repair-work-blocked">{data.blocked_reason}</p>}
    {data && (data.items.length ? <ul className="repair-parts-list">{data.items.map(item => <li key={item.id}><div><strong>{item.name}</strong><span>1 шт. · #{item.code} · {item.status === 'installed' ? 'Установлена' : 'Возвращена'} · {new Date(item.installed_at).toLocaleDateString('ru-RU')}</span></div>{item.status === 'installed' && data.can_manage && <button type="button" disabled={busy} onClick={() => setReturnId(item.id)}>Вернуть на склад</button>}{returnId === item.id && <div className="repair-parts-confirm" role="alertdialog" aria-label="Подтвердите возврат запчасти"><p>Вернуть «{item.name}» на склад?</p><button type="button" disabled={busy} onClick={() => setReturnId(null)}>Отмена</button><button type="button" disabled={busy} onClick={() => void returnPart(item.id)}>{busy ? 'Возвращаем…' : 'Подтвердить возврат'}</button></div>}</li>)}</ul> : <div className="repair-detail-empty"><Boxes size={19}/><p>Установленных запчастей пока нет.</p></div>)}
    {data?.finance && <dl className="repair-parts-finance"><div><dt>Выручка в учёте</dt><dd>{data.finance.revenue} BYN</dd></div><div><dt>Себестоимость деталей</dt><dd>{data.finance.part_cost} BYN</dd></div><div><dt>Маржа до зарплаты</dt><dd>{data.finance.repair_margin} BYN</dd></div></dl>}
    {open && <div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget && !busy) setOpen(false)}}><div ref={dialog} className="repair-intake-dialog repair-parts-dialog" role="dialog" aria-modal="true" aria-label="Установить запчасть"><div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">СКЛАД</span><h1>Установить запчасть</h1></div><button type="button" className="repair-intake-close" aria-label="Закрыть" disabled={busy} onClick={() => setOpen(false)}><X size={18}/></button></div><div className="repair-intake-body"><label className="repair-intake-field">Поиск доступной детали<input type="search" value={query} maxLength={120} onChange={event => {setQuery(event.target.value); setSelected(null)}} placeholder="Название или инвентарный код"/></label>{searching && <p role="status">Ищем детали…</p>}{searchError && <p className="repair-action-feedback is-error" role="alert">{searchError}</p>}{!searching && !available.length && !searchError && <p>Доступных деталей не найдено.</p>}<div className="repair-parts-options">{available.map(item => <label key={item.id}><input type="radio" name="repair-part-item" checked={selected === item.id} onChange={() => setSelected(item.id)}/><span><strong>{item.name}</strong><small>#{item.code}{item.brand || item.device_model ? ` · ${[item.brand, item.device_model].filter(Boolean).join(' ')}` : ''}</small></span></label>)}</div></div><div className="repair-parts-dialog-footer"><button type="button" disabled={busy} onClick={() => setOpen(false)}>Отмена</button><button type="button" disabled={busy || selected === null} onClick={() => void install()}>{busy ? 'Устанавливаем…' : 'Установить'}</button></div></div></div>}
  </section>
}
