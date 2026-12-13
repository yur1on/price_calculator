import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {X} from 'lucide-react'
import type {PayrollPeriod} from './api'

type Preview = {preview_token: string; employees: {employee: string; accrued: string; distributed: string; paid: string; balance: string}[]}
export default function PayrollPeriodModal({period, mode, apiUrl, csrfToken, onClose, onSaved}: {
  period: PayrollPeriod; mode: 'edit' | 'close'; apiUrl: string; csrfToken: string; onClose: () => void; onSaved: () => void
}) {
  const [start, setStart] = useState(period.start_date)
  const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10)
  const [end, setEnd] = useState(mode === 'close' && period.end_date > today ? today : period.end_date)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const key = useRef(crypto.randomUUID())
  const locked = useRef(false)
  const dialog = useRef<HTMLDivElement>(null)
  const dirty = useRef(false)
  const close = () => {if (!locked.current && (!dirty.current || confirm('Закрыть без сохранения изменений?'))) onClose()}
  useEffect(() => {
    const root = document.getElementById('root'), inert = root?.inert || false
    const overflow = document.body.style.overflow, opener = document.activeElement as HTMLElement | null
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'; dialog.current?.focus()
    const handle = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); close()}
      if (event.key === 'Tab') {
        const nodes = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]),input:not([disabled])') || [])]
        if (event.shiftKey && document.activeElement === nodes[0]) {event.preventDefault(); nodes.at(-1)?.focus()}
        else if (!event.shiftKey && document.activeElement === nodes.at(-1)) {event.preventDefault(); nodes[0]?.focus()}
      }
    }
    document.addEventListener('keydown', handle)
    return () => {document.removeEventListener('keydown', handle); if (root) root.inert = inert; document.body.style.overflow = overflow; opener?.focus()}
  }, [])
  async function send(isPreview: boolean) {
    if (locked.current) return
    locked.current = true; setBusy(true); setError('')
    try {
      const body = new URLSearchParams({start_date: start, end_date: end, expected_start: period.start_date,
        expected_end: period.end_date, operation_key: key.current, preview: isPreview ? '1' : '0',
        confirmed: confirmed ? '1' : '0', preview_token: preview?.preview_token || ''})
      const response = await fetch(`${apiUrl}${period.id}/${mode}/`, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken}, body})
      const data = await response.json().catch(() => null)
      if (!response.ok || !data?.ok) throw new Error(data?.error || 'Не удалось сохранить период.')
      if (isPreview) setPreview(data)
      else {dirty.current = false; onSaved()}
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Ошибка соединения.')}
    finally {locked.current = false; setBusy(false)}
  }
  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) close()}}>
    <div className="repair-finance-dialog payroll-period-dialog" ref={dialog} role="dialog" aria-modal="true" aria-labelledby="period-modal-title" tabIndex={-1}>
      <div className="repair-intake-modal-header"><h2 id="period-modal-title">{mode === 'edit' ? 'Редактировать период' : 'Закрыть период'}</h2><button className="repair-intake-close" aria-label="Закрыть" disabled={busy} onClick={close}><X size={20}/></button></div>
      <form className="repair-finance-form" onSubmit={event => {event.preventDefault(); void send(false)}}>
        <p>Период: {period.start_date} — {period.end_date}. Закрытие фиксирует начисления и не выполняет выплату зарплаты.</p>
        <div className="payroll-date-grid"><label>Дата начала<input type="date" required disabled={busy || mode === 'close'} value={start} onChange={event => {dirty.current = true; setStart(event.target.value); setPreview(null); setConfirmed(false)}}/></label>
        <label>{mode === 'close' ? 'Фактическая дата окончания' : 'Дата окончания'}<input type="date" required disabled={busy} min={start} max={mode === 'close' ? (today < period.end_date ? today : period.end_date) : undefined} value={end} onChange={event => {dirty.current = true; setEnd(event.target.value); setPreview(null); setConfirmed(false)}}/></label></div>
        <p className="payroll-information">Даты ремонтов и выплат не изменяются. Операции за новыми границами сохраняются; включите эти даты в следующий расчётный период.</p>
        {error && <p role="alert" className="repair-error">{error}</p>}
        {mode === 'close' && <button className="repair-action" disabled={busy} type="button" onClick={() => void send(true)}>Предварительный расчёт</button>}
        {preview && <><p>Начало: {start}. Плановое окончание: {period.end_date}. Фактическое окончание: {end}.</p><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Сотрудник</th><th>Начислено</th><th>Расходы</th><th>Выплачено</th><th>Долг / аванс (−)</th></tr></thead><tbody>{preview.employees.map(row => <tr key={row.employee}><td>{row.employee}</td><td>{row.accrued} BYN</td><td>{row.distributed} BYN</td><td>{row.paid} BYN</td><td>{row.balance} BYN</td></tr>)}</tbody></table></div><label className="payroll-confirmation"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} disabled={busy}/>Подтверждаю фактическую дату окончания и расчёт</label></>}
        <div className="crm-actions"><button className="repair-action" type="button" onClick={close} disabled={busy}>Отмена</button><button className="repair-action" disabled={busy || (mode === 'close' && (!preview || !confirmed))}>{busy ? 'Сохранение…' : mode === 'edit' ? 'Сохранить изменения' : 'Подтвердить закрытие'}</button></div>
      </form>
    </div>
  </div>, document.body)
}
