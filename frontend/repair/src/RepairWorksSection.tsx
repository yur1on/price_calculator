import {useEffect, useRef, useState} from 'react'
import {postOrderWork, WorkValidationError, type RepairOrderDetail, type WorkInput} from './api'
import OrderWorkLogPanel from './OrderWorkLogPanel'
import OrderTasksPanel from './OrderTasksPanel'

const emptyWork: WorkInput = {template_id: '', name: '', quantity: '1', unit_price: '', comment: '', token: ''}
function money(value: string, currency: string) { return `${value.replace('.', ',')} ${currency}` }
function dateTime(value: string, zone: string) { return new Intl.DateTimeFormat('ru-RU', {timeZone: zone, day: '2-digit', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit'}).format(new Date(value)) }

export default function RepairWorksSection({order, csrfToken, onChanged, onFeedback}: {order: RepairOrderDetail; csrfToken: string; onChanged: () => void; onFeedback: (error: string, success: string) => void}) {
  const [workOpen, setWorkOpen] = useState(false)
  const [workInput, setWorkInput] = useState<WorkInput>(emptyWork)
  const [workErrors, setWorkErrors] = useState<Record<string, string[]>>({})
  const [editingWorkId, setEditingWorkId] = useState<number | null>(null)
  const [editingWork, setEditingWork] = useState<Omit<WorkInput, 'template_id'>>({name: '', quantity: '1', unit_price: '', comment: '', token: ''})
  const [deletingWorkId, setDeletingWorkId] = useState<number | null>(null)
  const saveLock = useRef(false)
  const [pending, setPending] = useState<'work' | null>(null)
  const [actionError, setActionError] = useState('')
  const [actionSuccess, setActionSuccess] = useState('')
  useEffect(() => {onFeedback(actionError, actionSuccess)}, [actionError, actionSuccess])
  useEffect(() => {setWorkInput(current => ({...current, token: order.actions.work_add.token || ''}))}, [order.actions.work_add.token])
  async function saveWork() {
    if (!order?.actions.work_add.can_add || !workInput.token || saveLock.current) return
    saveLock.current = true
    setPending('work')
    setWorkErrors({})
    setActionError('')
    setActionSuccess('')
    try {
      const result = await postOrderWork(order.actions.work_add.url, workInput, csrfToken)
      setActionSuccess(result.changed ? 'Работа добавлена.' : 'Эта работа уже добавлена.')
      setWorkInput(emptyWork)
      setWorkOpen(false)
      onChanged()
    } catch (reason) {
      if (reason instanceof WorkValidationError) setWorkErrors(reason.fields)
      else setActionError(reason instanceof Error ? reason.message : 'Не удалось добавить работу.')
    } finally {
      saveLock.current = false
      setPending(null)
    }
  }

  function updateWork(field: keyof WorkInput, value: string) {
    setWorkInput(current => ({...current, [field]: value}))
    setWorkErrors(current => ({...current, [field]: []}))
  }

  function startEdit(work: RepairOrderDetail['works'][number]) {
    if (!work.id || !work.actions || saveLock.current) return
    setEditingWorkId(work.id)
    setDeletingWorkId(null)
    setWorkOpen(false)
    setWorkErrors({})
    setActionError('')
    setEditingWork({name: work.name, quantity: work.quantity || '1', unit_price: work.unit_price || '', comment: work.comment || '', token: work.actions.update.token})
  }

  async function saveEdit() {
    const work = order?.works.find(item => item.id === editingWorkId)
    if (!work?.actions || saveLock.current) return
    saveLock.current = true
    setPending('work')
    setWorkErrors({})
    setActionError('')
    try {
      const result = await postOrderWork(work.actions.update.url, editingWork, csrfToken)
      setActionSuccess(result.changed ? 'Работа изменена.' : 'Изменение уже сохранено.')
      setEditingWorkId(null)
      onChanged()
    } catch (reason) {
      if (reason instanceof WorkValidationError) setWorkErrors(reason.fields)
      else setActionError(reason instanceof Error ? reason.message : 'Не удалось изменить работу.')
    } finally {
      saveLock.current = false
      setPending(null)
    }
  }

  async function confirmDelete() {
    const work = order?.works.find(item => item.id === deletingWorkId)
    if (!work?.actions || saveLock.current) return
    saveLock.current = true
    setPending('work')
    setActionError('')
    try {
      const result = await postOrderWork(work.actions.delete.url, {token: work.actions.delete.token}, csrfToken)
      setActionSuccess(result.changed ? 'Работа удалена.' : 'Удаление уже сохранено.')
      setDeletingWorkId(null)
      onChanged()
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : 'Не удалось удалить работу.')
    } finally {
      saveLock.current = false
      setPending(null)
    }
  }

  const workActions = (work: RepairOrderDetail['works'][number]) => work.actions
    ? <div className="repair-work-action-row repair-work-inline-actions"><button type="button" disabled={pending !== null} onClick={() => startEdit(work)} aria-label={`Изменить работу ${work.name}`}>Изменить</button><button type="button" disabled={pending !== null || Boolean(work.actions.delete.blocked_reason)} onClick={() => {setEditingWorkId(null); setDeletingWorkId(work.id || null); setActionError('')}} aria-label={`Удалить работу ${work.name}`}>Удалить</button>{work.actions.delete.blocked_reason && <small>{work.actions.delete.blocked_reason}</small>}</div>
    : order?.work_details_visible ? <small className="repair-work-item-blocked">{order.actions.work_add.blocked_reason || 'Изменение недоступно по вашим правам.'}</small> : null

  return <>
        <section className={`repair-panel repair-work-panel${order.actions.work_log.can_view ? ' has-work-log' : ''}`}><div className="repair-work-heading"><span className="repair-panel-kicker">РЕМОНТ</span><h2>Работы по ремонту</h2></div>
          {order.completion_result && !order.work_log.some(item => item.description === order.completion_result?.description
            && item.author === order.completion_result.author
            && new Date(item.created_at) <= new Date(order.completion_result.created_at)) && <div className="repair-work-subsection repair-completion-result"><h3>Результат ремонта</h3><p>{order.completion_result.description}</p><small>{order.completion_result.author || 'Сотрудник'} · {dateTime(order.completion_result.created_at, order.timezone)}</small></div>}
          {order.work_policy_version === 2 && (order.task_can_manage ? <OrderTasksPanel order={order} csrfToken={csrfToken} onChanged={() => onChanged()}/> : <p className="repair-work-blocked">Управление задачами этого ремонта недоступно.</p>)}
          {order.actions.work_log.can_view && <OrderWorkLogPanel order={order} csrfToken={csrfToken} onChanged={() => onChanged()}/>}
          <div className="repair-priced-work-section"><div className="repair-work-subhead"><h3>Стоимость работ</h3>{order.actions.work_add.can_add && <button type="button" className="repair-work-add-button" onClick={() => setWorkOpen(value => !value)} aria-expanded={workOpen}>{workOpen ? 'Свернуть' : '+ Добавить работу'}</button>}</div>
          {order.works.length ? <><div className="repair-work-table-wrap"><table className="repair-work-table"><thead><tr><th>Работа</th>{order.work_details_visible && <><th>Кол-во</th><th>Цена</th><th>Стоимость</th></>}</tr></thead><tbody>{order.works.map((work, index) => <tr key={`${work.name}-${index}`}><td><strong>{work.name}</strong>{workActions(work)}{work.comment && <small>{work.comment}</small>}{order.work_log.filter(item => item.price_item_id === work.id).map(item => <small key={item.id}>{item.description !== work.name ? `Результат: ${item.description} · ` : 'Выполнено · '}{item.author} · {dateTime(item.created_at, order.timezone)}</small>)}</td>{order.work_details_visible && <><td>{work.quantity}</td><td>{work.unit_price && money(work.unit_price, order.pricing.currency)}</td><td>{work.total && money(work.total, order.pricing.currency)}</td></>}</tr>)}</tbody></table></div><div className="repair-work-mobile-list">{order.works.map((work, index) => <div className="repair-work-mobile-card" key={`${work.name}-${index}`}><strong>{work.name}</strong>{workActions(work)}{work.comment && <small>{work.comment}</small>}{order.work_log.filter(item => item.price_item_id === work.id).map(item => <small key={item.id}>{item.description !== work.name ? `Результат: ${item.description} · ` : 'Выполнено · '}{item.author} · {dateTime(item.created_at, order.timezone)}</small>)}{order.work_details_visible && <span>{work.quantity} × {work.unit_price && money(work.unit_price, order.pricing.currency)} <b>{work.total && money(work.total, order.pricing.currency)}</b></span>}</div>)}</div></> : <p className="repair-work-empty">Ценовые позиции пока не добавлены.</p>}
          {order.works.length > 0 && order.pricing.works_total !== null && <div className="repair-work-total"><span>Стоимость работ</span><strong>{money(order.pricing.works_total, order.pricing.currency)}</strong></div>}
          {order.actions.work_add.blocked_reason && <p className="repair-work-blocked" role="status">{order.actions.work_add.blocked_reason}</p>}
          {editingWorkId !== null && <form className="repair-work-form" onSubmit={event => {event.preventDefault(); void saveEdit()}} noValidate><h3>Изменить работу</h3><label>Название работы<input value={editingWork.name} maxLength={180} onChange={event => setEditingWork(current => ({...current, name: event.target.value}))} disabled={pending !== null}/>{workErrors.name && <small role="alert">{workErrors.name.join(' ')}</small>}</label><div className="repair-work-fields"><label>Количество<input type="number" min="0.01" step="0.01" value={editingWork.quantity} onChange={event => setEditingWork(current => ({...current, quantity: event.target.value}))} disabled={pending !== null}/>{workErrors.quantity && <small role="alert">{workErrors.quantity.join(' ')}</small>}</label><label>Цена за единицу, BYN<input type="number" min="0" step="0.01" value={editingWork.unit_price} onChange={event => setEditingWork(current => ({...current, unit_price: event.target.value}))} disabled={pending !== null}/>{workErrors.unit_price && <small role="alert">{workErrors.unit_price.join(' ')}</small>}</label></div><label>Комментарий<input value={editingWork.comment} maxLength={255} onChange={event => setEditingWork(current => ({...current, comment: event.target.value}))} disabled={pending !== null}/>{workErrors.comment && <small role="alert">{workErrors.comment.join(' ')}</small>}</label>{workErrors.token && <small role="alert">{workErrors.token.join(' ')}</small>}{workErrors.__all__ && <small role="alert">{workErrors.__all__.join(' ')}</small>}<div className="repair-work-form-actions"><button type="button" disabled={pending !== null} onClick={() => setEditingWorkId(null)}>Отмена</button><button type="submit" disabled={pending !== null}>{pending === 'work' ? 'Сохраняем…' : 'Сохранить работу'}</button></div></form>}
          {deletingWorkId !== null && <div className="repair-work-confirm" role="alertdialog" aria-label="Подтвердите удаление работы"><p>Удалить работу «{order.works.find(work => work.id === deletingWorkId)?.name}»? Это действие будет записано в историю ремонта.</p><div><button type="button" disabled={pending !== null} onClick={() => setDeletingWorkId(null)}>Отмена</button><button type="button" disabled={pending !== null} onClick={() => void confirmDelete()}>{pending === 'work' ? 'Удаляем…' : 'Удалить работу'}</button></div></div>}
          {workOpen && order.actions.work_add.can_add && <form className="repair-work-form" onSubmit={event => {event.preventDefault(); void saveWork()}} noValidate><h3>Добавить работу</h3><label>Работа из справочника<select id="repair-work-template" value={workInput.template_id} onChange={event => updateWork('template_id', event.target.value)} disabled={pending !== null}><option value="">Без шаблона</option>{order.actions.work_add.templates.map(item => <option key={item.id} value={item.id}>{item.name} · {money(item.default_price, order.pricing.currency)}</option>)}</select></label>{workErrors.template_id && <small role="alert">{workErrors.template_id.join(' ')}</small>}<label>Название работы<input id="repair-work-name" value={workInput.name} onChange={event => updateWork('name', event.target.value)} maxLength={180} disabled={pending !== null} placeholder="Или укажите свою работу"/></label>{workErrors.name && <small role="alert">{workErrors.name.join(' ')}</small>}<div className="repair-work-fields"><label>Количество<input id="repair-work-quantity" type="number" min="0.01" step="0.01" value={workInput.quantity} onChange={event => updateWork('quantity', event.target.value)} disabled={pending !== null}/>{workErrors.quantity && <small role="alert">{workErrors.quantity.join(' ')}</small>}</label><label>Цена за единицу, BYN<input id="repair-work-price" type="number" min="0" step="0.01" value={workInput.unit_price} onChange={event => updateWork('unit_price', event.target.value)} disabled={pending !== null} placeholder="Из шаблона"/>{workErrors.unit_price && <small role="alert">{workErrors.unit_price.join(' ')}</small>}</label></div><label>Комментарий<input id="repair-work-comment" value={workInput.comment} onChange={event => updateWork('comment', event.target.value)} maxLength={255} disabled={pending !== null}/></label>{workErrors.comment && <small role="alert">{workErrors.comment.join(' ')}</small>}{workErrors.token && <small role="alert">{workErrors.token.join(' ')}</small>}{workErrors.__all__ && <small role="alert">{workErrors.__all__.join(' ')}</small>}<button type="submit" disabled={pending !== null}>{pending === 'work' ? 'Сохраняем…' : 'Добавить работу'}</button></form>}
          </div>
        </section>
  </>
}
