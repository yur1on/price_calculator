import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {type RepairOrderDetail} from './api'

type Entry = RepairOrderDetail['work_log'][number]

export default function OrderWorkLogPanel({order, csrfToken, onChanged}: {
  order: RepairOrderDetail; csrfToken: string; onChanged: () => void
}) {
  const [items, setItems] = useState<Entry[]>(order.work_log.filter(item => !item.price_item_id && !item.task_id))
  const [open, setOpen] = useState(false)
  const [description, setDescription] = useState('')
  const [attempt, setAttempt] = useState<{key: string; description: string} | null>(null)
  const [uncertain, setUncertain] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const busy = useRef(false)
  useEffect(() => setItems(order.work_log.filter(item => !item.price_item_id && !item.task_id)), [order.work_log])
  useEffect(() => {
    if (!open || !description.trim()) return
    const warn = (event: BeforeUnloadEvent) => {event.preventDefault(); event.returnValue = ''}
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [open, description])

  function close() {
    if (busy.current) return
    if (description.trim() && !window.confirm('Закрыть форму? Несохранённый текст будет потерян.')) return
    setOpen(false); setDescription(''); setAttempt(null); setUncertain(false); setError('')
  }

  async function submit() {
    if (!order.actions.work_log.url || busy.current) return
    const checked = description.trim()
    if (!checked || checked.length > 2000) {setError('Введите описание работы до 2000 символов.'); return}
    const current = attempt || {key: crypto.randomUUID(), description: checked}
    setAttempt(current)
    busy.current = true; setSaving(true); setError('')
    let response: Response
    try {
      response = await fetch(order.actions.work_log.url, {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken},
        body: new URLSearchParams({description: current.description, operation_key: current.key}),
      })
    } catch {
      setUncertain(true)
      setError('Ответ сервера не получен. Повторите отправку: текст и ключ операции сохранены.')
      busy.current = false; setSaving(false)
      return
    }
    const data = await response.json().catch(() => null) as {item?: Entry; error?: string} | null
    if (!response.ok || !data?.item) {
      setError(data?.error || 'Не удалось сохранить запись.')
      if (response.status !== 503) {setAttempt(null); setUncertain(false)}
    } else {
      setItems(current => current.some(item => item.id === data.item!.id) ? current : [...current, data.item!])
      setOpen(false); setDescription(''); setAttempt(null); setUncertain(false)
      onChanged()
    }
    busy.current = false; setSaving(false)
  }

  return <div className="repair-work-log-panel repair-work-subsection">
    <div className="repair-work-subhead"><h3>Выполненные работы</h3>
      {order.actions.work_log.can_add && <button type="button" className="repair-work-add-button" onClick={() => setOpen(true)}>+ Добавить запись</button>}
    </div>
    {items.length ? <ol className="repair-work-log-list">{items.map(item => <li key={item.id}><p>{item.description}</p><small>{item.author} · {new Intl.DateTimeFormat('ru-RU', {timeZone: order.timezone, day: '2-digit', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit'}).format(new Date(item.created_at))}</small></li>)}</ol> : <p className="repair-detail-empty">Записей пока нет.</p>}
    {open && createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) close()}}>
      <div className="repair-finance-dialog repair-work-log-modal" role="dialog" aria-modal="true" aria-label="Добавить выполненную работу">
        <div className="repair-intake-modal-header"><div><span className="repair-panel-kicker">ЖУРНАЛ РЕМОНТА</span><h2>Добавить выполненную работу</h2></div><button type="button" className="repair-intake-close" onClick={close} aria-label="Закрыть">×</button></div>
        <form className="repair-finance-form" onSubmit={event => {event.preventDefault(); void submit()}}><label>Описание выполненной работы<textarea autoFocus value={description} maxLength={2000} rows={5} disabled={saving || uncertain} onChange={event => {setDescription(event.target.value); setAttempt(null); setError('')}}/></label>
          {uncertain && <p role="status">Текст заблокирован до повторной отправки, чтобы сохранить исходный запрос.</p>}
          {error && <p className="repair-work-log-error" role="alert">{error}</p>}
          <div className="repair-work-form-actions"><button type="button" onClick={close} disabled={saving}>Отмена</button><button type="submit" disabled={saving}>{saving ? 'Сохраняем…' : uncertain ? 'Повторить отправку' : 'Сохранить запись'}</button></div>
        </form>
      </div>
    </div>, document.body)}
  </div>
}
