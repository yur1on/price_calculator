import OrderEditActions from './OrderEditActions'
import {useCallback, useEffect, useRef, useState, type CSSProperties} from 'react'
import {createPortal} from 'react-dom'
import {loadOrderDetail, postOrderAction, type RepairOrderDetail} from './api'
import ManualPartCosts, {validManualPartCosts, type ManualPartDraft} from './ManualPartCosts'
import OrderIssuePanel from './OrderIssuePanel'
import RepairActivityPanel from './RepairActivityPanel'
import CopyOrderNumber from './CopyOrderNumber'
import useRepairStatusColor from './useRepairStatusColor'
import {ArrowRight, Box, Layers, Pencil, Plus, Trash2, Wrench, X, Tablet, Smartphone, Laptop, Monitor, FileText, ClipboardList, ShieldCheck, ContactRound, Clock3, Wallet, CreditCard} from 'lucide-react'

type Work = {id: number; name: string; quantity: string; unit_price: string; total: string; result: string; revision: number}
type Input = {name: string; quantity: string; unit_price: string; result: string}
type Part = {id: number; name: string; code: string; available_quantity: number}
const empty: Input = {name: '', quantity: '1', unit_price: '', result: ''}
type Props = {worksUrl: string; detailUrl: string; availableUrl: string; finishUrl: string; advanceUrl: string; csrfToken: string}

export default function ExperimentalRepairWorkspace({worksUrl, detailUrl, availableUrl, finishUrl, advanceUrl, csrfToken}: Props) {
  const [canManage, setCanManage] = useState(false)
  const [canAdvance, setCanAdvance] = useState(false)
  const [works, setWorks] = useState<Work[]>([])
  const [order, setOrder] = useState<RepairOrderDetail | null>(null)
  const [input, setInput] = useState<Input>(empty)
  const [editing, setEditing] = useState<Work | null>(null)
  const [workEditorOpen, setWorkEditorOpen] = useState(false)
  const [partPickerOpen, setPartPickerOpen] = useState(false)
  const [completionConfirmed, setCompletionConfirmed] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState<Work | null>(null)
  const [open, setOpen] = useState(false)
  const [advanceOpen, setAdvanceOpen] = useState(false)
  const [advanceAgreed, setAdvanceAgreed] = useState('')
  const [advanceAmount, setAdvanceAmount] = useState('')
  const [advanceMethod, setAdvanceMethod] = useState('cash')
  const [advanceNote, setAdvanceNote] = useState('')
  const [advanceConfirmed, setAdvanceConfirmed] = useState(false)
  const [freeConfirmed, setFreeConfirmed] = useState(false)
  const [query, setQuery] = useState('')
  const [available, setAvailable] = useState<Part[]>([])
  const [manualParts, setManualParts] = useState<ManualPartDraft[]>([])
  const [selected, setSelected] = useState<Part[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const statusColor = useRepairStatusColor(detailUrl, order?.status, order?.status_label)
  const statusStyle = statusColor ? {'--repair-status-color': statusColor} as CSSProperties : undefined
  const attempt = useRef<{signature: string; key: string} | null>(null)
  const statusAttempt = useRef<{signature: string; key: string} | null>(null)
  const lock = useRef(false)
  const refresh = useCallback(async () => {
    const [response, detail] = await Promise.all([
      fetch(worksUrl, {credentials: 'same-origin', headers: {Accept: 'application/json'}}),
      loadOrderDetail(detailUrl, new AbortController().signal),
    ])
    if (!response.ok) throw new Error('Не удалось загрузить работы.')
    const data = await response.json() as {items: Work[]; can_manage: boolean; can_advance: boolean}
    setWorks(data.items); setCanManage(data.can_manage); setCanAdvance(data.can_advance); setOrder(detail)
  }, [worksUrl, detailUrl])
  useEffect(() => {void refresh().catch(reason => setError(reason.message))}, [refresh])
  useEffect(() => {
    if (!open || !partPickerOpen) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      const url = new URL(availableUrl, window.location.origin); url.searchParams.set('q', query)
      fetch(url, {credentials: 'same-origin', signal: controller.signal, headers: {Accept: 'application/json'}})
        .then(async response => {if (!response.ok) throw new Error('Нет доступа к складу.'); return response.json() as Promise<{items: Part[]}>})
        .then(data => setAvailable(data.items)).catch(cause => {if (!controller.signal.aborted) setError(cause.message)})
    }, 200)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [open, partPickerOpen, query, availableUrl])
  async function send(url: string, fields: Record<string, string>) {
    if (lock.current) return false
    const signature = JSON.stringify([url, fields])
    if (attempt.current && attempt.current.signature !== signature) {setError('Предыдущий запрос ещё не подтверждён. Повторите с теми же данными.'); return false}
    const key = attempt.current?.key || crypto.randomUUID()
    attempt.current = {signature, key}; lock.current = true; setBusy(true); setError('')
    try {
      const response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json', 'X-CSRFToken': csrfToken}, body: new URLSearchParams({...fields, operation_key: key})})
      const data = await response.json().catch(() => null) as {error?: string} | null
      if (!response.ok) {if (response.status < 500) attempt.current = null; throw new Error(data?.error || 'Операция не выполнена.')}
      if (!data) throw new TypeError('Ответ сервера не получен. Повторите запрос с теми же данными.')
      await refresh(); attempt.current = null; return true
    } catch (cause) {setError(cause instanceof TypeError ? 'Ответ сервера не получен. Повторите запрос с теми же данными.' : cause instanceof Error ? cause.message : 'Операция не выполнена.'); return false}
    finally {lock.current = false; setBusy(false)}
  }
  async function saveWork(kind: 'create' | 'update' | 'void', target: Work | null) {
    const fields: Record<string, string> = kind === 'void' ? {action: 'void', revision: String(target!.revision)} : {...input, ...(kind === 'update' ? {action: 'update', revision: String(target!.revision)} : {})}
    if (await send(target ? `${worksUrl}${target.id}/` : worksUrl, fields)) {setEditing(null); setConfirmDelete(null); setInput(empty); setWorkEditorOpen(false)}
  }
  async function setStatus(value: string) {
    if (!order || lock.current) return
    const choice = order.actions.status.allowed.find(item => item.value === value)
    if (!choice) return
    const signature = JSON.stringify([value, order.workflow_revision, choice.workflow_status_id])
    if (statusAttempt.current && statusAttempt.current.signature !== signature) {setError('Обновите карточку после незавершённого изменения статуса.'); return}
    const key = statusAttempt.current?.key || crypto.randomUUID()
    statusAttempt.current = {signature, key}; lock.current = true; setBusy(true); setError('')
    try {
      await postOrderAction(order.actions.status.url, 'status', value, csrfToken, {operation_key: key,
        workflow_revision: String(order.workflow_revision), ...(choice.workflow_status_id ? {workflow_status_id: choice.workflow_status_id} : {})})
      await refresh(); statusAttempt.current = null
    } catch (cause) {setError(cause instanceof Error ? cause.message : 'Статус не изменён.')}
    finally {lock.current = false; setBusy(false)}
  }
  function close() {
    if (busy || attempt.current) return
    if ((input.name || input.unit_price || input.result || selected.length || manualParts.length) && !window.confirm('Закрыть окно и потерять несохранённые данные?')) return
    setOpen(false); setError(''); setWorkEditorOpen(false); setPartPickerOpen(false); setCompletionConfirmed(false)
    setInput(empty); setEditing(null); setConfirmDelete(null); setSelected([]); setManualParts([]); setQuery(''); setFreeConfirmed(false)
  }
  const currency = order?.pricing.currency || 'BYN'
  const agreedPrice = order?.actions.final_price.advance_agreed ?? null
  const amount = agreedPrice ?? order?.pricing.works_total ?? null
  const freeRepair = works.length > 0 && amount !== null && Number(amount) === 0
  async function finishRepair() {
    if (amount === null || !validManualPartCosts(manualParts)) return
    const result = works.map(work => work.name).join('; ').slice(0, 200)
    const priceFields: Record<string, string> = agreedPrice == null ? {expected_works_total: amount} : {amount}
    const fields: Record<string, string> = {
      ...priceFields,
      reason: '',
      result,
      ...(manualParts.length ? {manual_parts: JSON.stringify(manualParts.map(({name, cost}) => ({name, cost})))} : {}),
      part_ids: JSON.stringify(selected.map(part => part.id)),
      free_confirmed: freeConfirmed ? '1' : '0',
    }
    if (await send(finishUrl, fields)) {
      setOpen(false)
      setCompletionConfirmed(false)
      setFreeConfirmed(false)
      setSelected([])
      setManualParts([])
    }
  }

  return <main className="repair-experiment">
    <div className="repair-detail-actions">{order && <OrderEditActions order={order} csrfToken={csrfToken} listUrl={new URL("../", window.location.href).pathname} onChanged={refresh}/>}</div>
    {!order ? <p role="status">Загрузка ремонта…</p> : <>
      <header className={`repair-panel repair-experiment-header repair-experiment-state-${order.status}${order.status === 'issued' ? ' is-issued' : ''}`}><div className="repair-experiment-identity"><span className="repair-experiment-device-icon" aria-hidden="true">{(order.device.type || '').toLowerCase().includes('планшет') ? <Tablet size={32}/> : (order.device.type || '').toLowerCase().includes('ноутбук') ? <Laptop size={32}/> : (order.device.type || '').toLowerCase().includes('компьютер') ? <Monitor size={32}/> : <Smartphone size={32}/>}</span><div><span>Ремонт № {order.number}<CopyOrderNumber number={order.number}/></span><h1>{order.device.name || 'Устройство'}</h1><p>Неисправность: {order.issue_description || 'Не указана'}</p></div></div><div className="repair-experiment-client"><span><ContactRound size={15}/> Клиент</span><strong>{order.client.name}</strong>{order.client.phone && <a href={`tel:${order.client.phone.replace(/[^+\d]/g, '')}`}>{order.client.phone}</a>}{order.client.react_url && <a className="repair-experiment-client-link" href={order.client.react_url}>Карточка клиента →</a>}</div><div className="repair-experiment-status" style={statusStyle}><span>Статус</span><div className="repair-status-control is-static"><i className="repair-status-control-dot" aria-hidden="true"/><strong className={`repair-status repair-status-${order.status}`} title={order.status_label}>{order.status_label}</strong></div><small>Мастер: {order.assignee || 'Не назначен'}</small>
        {order.actions.status.allowed.some(item => item.value !== 'ready' && item.value !== 'canceled') && <div className="repair-status-transitions" aria-label="Доступные переходы"><span>Следующий этап</span>{order.actions.status.allowed.filter(item => item.value !== 'ready' && item.value !== 'canceled').map(item => <button type="button" key={item.workflow_status_id || item.value} disabled={busy} onClick={() => void setStatus(item.value)}>{item.label}<ArrowRight size={13}/></button>)}</div>}
      </div></header>
      <section className="repair-panel repair-experiment-documents"><strong>Документы</strong>{order.document_urls.receipt ? <a href={order.document_urls.receipt} target="_blank" rel="noreferrer"><FileText size={16}/>Квитанция</a> : <span title={order.document_unavailable_reason || 'Недоступна'}><FileText size={16}/>Квитанция недоступна</span>}{order.document_urls.act ? <a href={order.document_urls.act} target="_blank" rel="noreferrer" aria-label="Акт выполненных работ"><ClipboardList size={16}/>Акт</a> : <span title={order.document_unavailable_reason || 'Недоступен'}><ClipboardList size={16}/>Акт недоступен</span>}{order.warranty_url ? <a href={order.warranty_url} target="_blank" rel="noreferrer" aria-label="Гарантийный талон"><ShieldCheck size={16}/>Гарантия</a> : <span title={order.warranty_unavailable_reason || 'Доступен после выдачи'}><ShieldCheck size={16}/>Гарантия после выдачи</span>}</section>
      <div className="repair-experiment-grid repair-order-layout"><div className="repair-experiment-main"><section className="repair-panel repair-experiment-work"><h2><span className="repair-heading-icon"><Wrench size={19}/></span>{order.status === 'issued' || order.status === 'ready' ? 'Выполненный ремонт' : 'Работы и запчасти'}</h2><h3><Wrench size={15}/>Работы</h3>{works.length > 0 && <div className="repair-work-columns" aria-hidden="true"><span>Работа</span><span>Количество × цена</span><span>Сумма</span></div>}{works.length ? <ul className="repair-work-lines">{works.map(work => <li className="repair-work-row" key={work.id}><div><strong>{work.name}</strong>{work.result && <small>{work.result}</small>}</div><span className="repair-work-quantity">{work.quantity} × {work.unit_price}</span><strong className="repair-work-amount">{work.total} {currency}</strong></li>)}</ul> : <p>Работ пока нет.</p>}<h3><Box size={15}/>Использованные запчасти</h3>{order.parts_visible ? order.parts.length || order.manual_parts?.length ? <ul>{order.parts.map((part, index) => <li key={`${part.name}-${index}`}><strong>{part.name}</strong><span>{part.quantity} шт.</span></li>)}{order.manual_parts?.map((part, index) => <li key={`manual-${index}`}><strong>{part.name}</strong><span>Без склада · {part.cost.replace('.', ',')} {currency}</span></li>)}</ul> : <p>Запчасти не устанавливались.</p> : <p>Сведения о запчастях недоступны.</p>}{order.pricing.final_price_visible && <div className="repair-experiment-total"><span>Итоговая стоимость</span><strong>{order.pricing.final_price ?? 'Не подтверждена'} {order.pricing.final_price !== null && currency}</strong></div>}</section><RepairActivityPanel history={order.history} timezone={order.timezone}/></div>
      <aside className="repair-experiment-side">
        {canManage && order.status === 'repair' && <section className="repair-experiment-next"><span>СЛЕДУЮЩИЙ ШАГ</span><strong>Завершение ремонта</strong><button type="button" className="repair-experiment-finish" onClick={() => {setOpen(true); setError('')}}>Завершить ремонт</button></section>}
        {canAdvance && order.status !== 'issued' && order.status !== 'canceled' && order.pricing.final_price === null && <section className="repair-panel"><h2>Предоплата</h2><button type="button" onClick={() => {setAdvanceAgreed(order.pricing.agreed_price || ''); setAdvanceOpen(true); setError('')}}>Принять предоплату</button></section>}
        {(order.actions.issue.can_open || order.status === 'issued') && <OrderIssuePanel order={order} apiUrl={detailUrl} csrfToken={csrfToken} onChanged={() => void refresh()}/>}
        {order.payment && <section className="repair-panel repair-experiment-finance"><h2><span className="repair-heading-icon"><Wallet size={19}/></span>Стоимость и оплата</h2><div><span>Стоимость при оформлении</span><strong>{order.pricing.initial_price === null ? 'Не указана' : `${order.pricing.initial_price} ${currency}`}</strong></div><div className="is-total"><span>Итоговая стоимость</span><strong>{order.pricing.final_price === null ? 'Не подтверждена' : `${order.pricing.final_price} ${currency}`}</strong></div><div className={Number(order.payment.paid) > 0 ? 'is-received' : ''}><span>Получено</span><strong>{order.payment.paid} {currency}</strong></div><div className={Number(order.payment.remaining) > 0 ? 'is-remaining is-due' : order.pricing.final_price !== null && order.payment.reconciled ? 'is-remaining is-paid' : 'is-remaining is-pending'}><span>К оплате</span><strong>{order.payment.remaining} {currency}</strong></div>{order.payment.history && <div className="repair-experiment-payment-history"><h3>История оплат</h3>{order.payment.history.length ? <ul>{order.payment.history.map(row => <li key={row.id}><CreditCard size={15} aria-hidden="true"/><span>{new Intl.DateTimeFormat('ru-RU', {timeZone:order.timezone,day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(row.received_at))}<small>{row.method}</small></span><strong>{row.amount} {currency}</strong></li>)}</ul> : <p>Оплат пока нет.</p>}</div>}</section>}
        <section className="repair-panel repair-experiment-device"><h2><span className="repair-heading-icon"><Smartphone size={19}/></span>Устройство</h2><dl className="repair-detail-facts"><div><dt>Тип</dt><dd>{order.device.type || '—'}</dd></div><div><dt>Бренд и модель</dt><dd>{[order.device.brand,order.device.model].filter(Boolean).join(' ') || '—'}</dd></div><div><dt>Серийный номер</dt><dd>{order.device.serial_number || '—'}</dd></div><div><dt>IMEI</dt><dd>{order.device.imei || '—'}</dd></div></dl></section>
        <section className="repair-panel repair-experiment-dates"><h2><span className="repair-heading-icon"><Clock3 size={19}/></span>Даты ремонта</h2><dl className="repair-detail-facts"><div><dt>Принят</dt><dd>{new Intl.DateTimeFormat('ru-RU',{timeZone:order.timezone,day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(order.accepted_at))}</dd></div>{order.ready_at && <div><dt>Готов</dt><dd>{new Intl.DateTimeFormat('ru-RU',{timeZone:order.timezone,day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(order.ready_at))}</dd></div>}{order.issued_at && <div><dt>Выдан</dt><dd>{new Intl.DateTimeFormat('ru-RU',{timeZone:order.timezone,day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(order.issued_at))}</dd></div>}</dl></section>
      </aside></div>
    </>}
    {!open && !advanceOpen && error && <p role="alert">{error}</p>}
    {advanceOpen && createPortal(<div className="repair-intake-overlay"><div className="repair-finance-dialog repair-experiment-dialog" role="dialog" aria-modal="true" aria-label="Предоплата">
      <div className="repair-intake-modal-header"><h2>Предоплата</h2><button type="button" disabled={busy || Boolean(attempt.current)} onClick={() => {if ((advanceAmount || advanceNote) && !window.confirm('Закрыть окно и потерять несохранённые данные?')) return; setAdvanceOpen(false); setError('')}} aria-label="Закрыть">×</button></div>
      <form className="repair-finance-form" onSubmit={event => {event.preventDefault(); void send(advanceUrl, {agreed_amount: advanceAgreed, amount: advanceAmount, payment_method: advanceMethod, note: advanceNote, confirmed: advanceConfirmed ? '1' : '0'}).then(ok => {if (ok) {setAdvanceOpen(false); setAdvanceAmount(''); setAdvanceNote(''); setAdvanceConfirmed(false)}})}}>
        {error && <p role="alert">{error}</p>}
        <label>Согласованная стоимость, {currency}<input type="number" min="0.01" step="0.01" value={advanceAgreed} onChange={event => setAdvanceAgreed(event.target.value)} disabled={busy || Boolean(attempt.current)} required/></label>
        <label>Предоплата, {currency}<input type="number" min="0.01" step="0.01" value={advanceAmount} onChange={event => setAdvanceAmount(event.target.value)} disabled={busy || Boolean(attempt.current)} required/></label>
        <label>Способ оплаты<select value={advanceMethod} onChange={event => setAdvanceMethod(event.target.value)} disabled={busy || Boolean(attempt.current)}>{order?.actions.payment.methods.map(method => <option key={method.value} value={method.value}>{method.label}</option>)}</select></label>
        <label>Основание согласования<input value={advanceNote} onChange={event => setAdvanceNote(event.target.value)} disabled={busy || Boolean(attempt.current)} required maxLength={450}/></label>
        <label><input type="checkbox" checked={advanceConfirmed} onChange={event => setAdvanceConfirmed(event.target.checked)} disabled={busy || Boolean(attempt.current)} required/> Стоимость согласована с клиентом</label>
        <button type="submit" disabled={busy}>{busy ? 'Сохраняем…' : 'Принять предоплату'}</button>
      </form></div></div>, document.body)}
    {open && createPortal(<div className="repair-intake-overlay repair-completion-overlay"><div className="repair-completion-dialog" role="dialog" aria-modal="true" aria-labelledby="repair-completion-title">
      <header className="repair-completion-header"><div><h2 id="repair-completion-title">Завершить ремонт</h2><p>Заказ № {order?.number}</p></div><button type="button" className="repair-completion-close" disabled={busy} onClick={close} aria-label="Закрыть"><X size={18}/></button></header>
      <div className="repair-completion-body">{error && <p role="alert" className="repair-completion-error">{error}</p>}
        <section className="repair-completion-section"><h3><span className="repair-completion-icon"><Wrench size={19}/></span>Работы</h3>
          {works.length > 0 && <div className="repair-completion-columns"><span>Название</span><span>Кол-во</span><span>Цена</span><span className="repair-completion-actions-label">Действия</span></div>}
          {works.length ? <ul className="repair-completion-list">{works.map(work => <li className="repair-completion-row" key={work.id}>
            <div className="repair-completion-name"><strong>{work.name}</strong>{work.result && <small>{work.result}</small>}</div><span className="repair-completion-qty">{work.quantity}</span><span className="repair-completion-price">{work.unit_price} {currency}{Number(work.quantity) !== 1 && <small>Сумма {work.total} {currency}</small>}</span>
            <div className="repair-completion-row-actions"><button type="button" className="repair-completion-icon-button" aria-label={`Изменить ${work.name}`} title="Изменить" disabled={busy || Boolean(attempt.current)} onClick={() => {setConfirmDelete(null); setEditing(work); setInput({name: work.name, quantity: work.quantity, unit_price: work.unit_price, result: work.result}); setWorkEditorOpen(true)}}><Pencil size={17}/></button><button type="button" className="repair-completion-icon-button is-danger" aria-label={`Удалить ${work.name}`} title="Удалить" disabled={busy || Boolean(attempt.current)} onClick={() => setConfirmDelete(work)}><Trash2 size={17}/></button></div>
          </li>)}</ul> : <p className="repair-completion-empty">Работы пока не добавлены</p>}
          {confirmDelete && <div className="repair-completion-confirm" role="alertdialog" aria-label="Подтвердите удаление"><p>Удалить «{confirmDelete.name}»?</p><button type="button" disabled={busy} onClick={() => void saveWork('void', confirmDelete)}>Удалить</button><button type="button" disabled={busy || Boolean(attempt.current)} onClick={() => setConfirmDelete(null)}>Отмена</button></div>}
          {!workEditorOpen && <button type="button" className="repair-completion-add" disabled={busy || Boolean(attempt.current)} onClick={() => {setEditing(null); setInput(empty); setWorkEditorOpen(true)}}><Plus size={17}/>Добавить работу</button>}
          {workEditorOpen && <form className="repair-completion-editor" onSubmit={event => {event.preventDefault(); void saveWork(editing ? 'update' : 'create', editing)}}>
            <div className="repair-completion-editor-fields"><label>Название<input value={input.name} onChange={event => setInput({...input, name: event.target.value})} disabled={busy || Boolean(attempt.current)} required autoFocus/></label><label>Количество<input type="number" min="0.01" step="0.01" value={input.quantity} onChange={event => setInput({...input, quantity: event.target.value})} disabled={busy || Boolean(attempt.current)} required/></label><label>Цена, {currency}<input type="number" min="0" step="0.01" value={input.unit_price} onChange={event => setInput({...input, unit_price: event.target.value})} disabled={busy || Boolean(attempt.current)} required/></label></div>
            <details open={Boolean(input.result)}><summary>Комментарий к работе</summary><textarea value={input.result} maxLength={255} onChange={event => setInput({...input, result: event.target.value})} disabled={busy || Boolean(attempt.current)}/></details>
            <div className="repair-completion-editor-actions"><button type="submit" className="repair-completion-primary" disabled={busy}>{busy ? 'Сохраняем…' : editing ? 'Сохранить' : 'Добавить'}</button><button type="button" disabled={busy || Boolean(attempt.current)} onClick={() => {setEditing(null); setInput(empty); setWorkEditorOpen(false)}}>Отмена</button></div>
          </form>}
        </section>
        <section className="repair-completion-section"><h3><span className="repair-completion-icon"><Box size={19}/></span>Запчасти</h3>
          {order?.parts_visible && order.parts.length > 0 && <ul className="repair-completion-list">{order.parts.map((part, index) => <li className="repair-completion-part" key={`${part.name}-${index}`}><strong>{part.name}</strong><span>{part.quantity} шт.</span><small>Установлена</small></li>)}</ul>}
          {selected.length > 0 && <ul className="repair-completion-list">{selected.map(part => <li className="repair-completion-part" key={part.id}><strong>{part.name}</strong><span>1 шт.</span><button type="button" className="repair-completion-icon-button is-danger" aria-label={`Убрать ${part.name}`} title="Убрать" disabled={busy || Boolean(attempt.current)} onClick={() => setSelected(items => items.filter(item => item.id !== part.id))}><Trash2 size={17}/></button></li>)}</ul>}
          {!selected.length && !order?.parts.length && !manualParts.length && <p className="repair-completion-empty">Запчасти не выбраны</p>}
          {!partPickerOpen ? <button type="button" className="repair-completion-add" disabled={busy || Boolean(attempt.current)} onClick={() => setPartPickerOpen(true)}><Plus size={17}/>Добавить со склада</button> : <div className="repair-completion-picker"><label>Поиск по складу<input type="search" value={query} onChange={event => setQuery(event.target.value)} disabled={busy || Boolean(attempt.current)} placeholder="Название запчасти" autoFocus/></label><ul>{available.filter(part => !selected.some(item => item.id === part.id)).map(part => <li key={part.id}><span><strong>{part.name}</strong><small>На складе: {part.available_quantity} · № {part.code}</small></span><button type="button" className="repair-completion-add" disabled={busy || Boolean(attempt.current)} onClick={() => {setSelected(items => [...items, part]); setPartPickerOpen(false); setQuery('')}}><Plus size={15}/>Выбрать</button></li>)}</ul><button type="button" className="repair-completion-link" disabled={busy || Boolean(attempt.current)} onClick={() => setPartPickerOpen(false)}>Закрыть поиск</button></div>}
          {order?.can_record_manual_parts && <ManualPartCosts rows={manualParts} onChange={rows => {setManualParts(rows); setError('')}}
            disabled={busy || Boolean(attempt.current)} currency={currency}/>}
        </section>
        <section className="repair-completion-section repair-completion-total"><h3><span className="repair-completion-icon"><Layers size={19}/></span>Итог</h3>
          <p className="repair-completion-intake-price">Стоимость при оформлении: <strong>{order?.pricing.initial_price == null ? 'Не указана' : `${order.pricing.initial_price} ${currency}`}</strong></p>
          {amount !== null && <p>{agreedPrice == null ? 'По работам' : 'Согласовано с клиентом'}: <strong>{amount} {currency}</strong></p>}
          {order?.pricing.initial_price != null && amount !== null && <p className="repair-completion-price-difference">Разница со стоимостью при оформлении: {Number(amount) - Number(order.pricing.initial_price) > 0 ? '+' : ''}{(Number(amount) - Number(order.pricing.initial_price)).toFixed(2)} {currency}</p>}
          {freeRepair && <label className="repair-completion-check"><input type="checkbox" checked={freeConfirmed} onChange={event => setFreeConfirmed(event.target.checked)} disabled={busy || Boolean(attempt.current)}/> Подтверждаю бесплатный ремонт</label>}
          <label className="repair-completion-check"><input type="checkbox" checked={completionConfirmed} onChange={event => setCompletionConfirmed(event.target.checked)} disabled={busy || Boolean(attempt.current)}/> Подтверждаю завершение ремонта</label>
        </section>
      </div><footer className="repair-completion-footer"><button type="button" className="repair-completion-cancel" disabled={busy || Boolean(attempt.current)} onClick={close}>Отмена</button><button type="button" className="repair-completion-primary" disabled={busy || !completionConfirmed || workEditorOpen || confirmDelete !== null || !works.length || !validManualPartCosts(manualParts) || amount === null || (freeRepair && !freeConfirmed)} onClick={() => void finishRepair()}>{busy ? 'Сохраняем…' : 'Завершить ремонт'}</button></footer>
    </div></div>, document.body)}
  </main>
}
