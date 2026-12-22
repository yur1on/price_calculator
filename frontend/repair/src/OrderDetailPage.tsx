import {useEffect, useRef, useState} from 'react'
import {ArrowLeft, ArrowRight, ClipboardList} from 'lucide-react'
import {loadOrderDetail, postOrderAction, postOrderWork, WorkValidationError, type RepairOrderDetail, type WorkInput} from './api'
import OrderPartsPanel from './OrderPartsPanel'
import OrderFinancePanel from './OrderFinancePanel'
import OrderIssuePanel from './OrderIssuePanel'
import OrderWorkLogPanel from './OrderWorkLogPanel'
import OrderTasksPanel from './OrderTasksPanel'
import OrderStatusDialog from './OrderStatusDialog'

type Props = {apiUrl: string; reactOrdersUrl: string; csrfToken: string}

function dateTime(value: string | null, zone: string) {
  if (!value) return 'Не указана'
  return new Intl.DateTimeFormat('ru-RU', {
    timeZone: zone, day: '2-digit', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit',
  }).format(new Date(value))
}

function backToList(reactOrdersUrl: string) {
  const raw = new URLSearchParams(window.location.search).get('back')
  if (!raw) return reactOrdersUrl
  try {
    const parsed = new URL(raw, window.location.origin)
    if (parsed.origin === window.location.origin && parsed.pathname === reactOrdersUrl) return parsed.pathname + parsed.search
  } catch { /* Ignore an invalid navigation hint. */ }
  return reactOrdersUrl
}

const emptyWork: WorkInput = {template_id: '', name: '', quantity: '1', unit_price: '', comment: '', token: ''}
function money(value: string, currency: string) { return `${value.replace('.', ',')} ${currency}` }

export default function OrderDetailPage({apiUrl, reactOrdersUrl, csrfToken}: Props) {
  const [order, setOrder] = useState<RepairOrderDetail | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [statusChoice, setStatusChoice] = useState('')
  const [statusDialogChoice, setStatusDialogChoice] = useState<RepairOrderDetail['actions']['status']['allowed'][number] | null>(null)
  const [requestedReady, setRequestedReady] = useState<string | null>(null)
  const [assigneeChoice, setAssigneeChoice] = useState('')
  const [pending, setPending] = useState<'status' | 'assignment' | 'work' | null>(null)
  const [workOpen, setWorkOpen] = useState(false)
  const [workInput, setWorkInput] = useState<WorkInput>(emptyWork)
  const [workErrors, setWorkErrors] = useState<Record<string, string[]>>({})
  const [editingWorkId, setEditingWorkId] = useState<number | null>(null)
  const [editingWork, setEditingWork] = useState<Omit<WorkInput, 'template_id'>>({name: '', quantity: '1', unit_price: '', comment: '', token: ''})
  const [deletingWorkId, setDeletingWorkId] = useState<number | null>(null)
  const saveLock = useRef(false)
  const statusAttempt = useRef<{value: string; revision: number; signature: string; key: string} | null>(null)
  const [actionError, setActionError] = useState('')
  const [actionSuccess, setActionSuccess] = useState('')
  const [historyExpanded, setHistoryExpanded] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    if (!retry) setOrder(null)
    setError('')
    loadOrderDetail(apiUrl, controller.signal).then(data => {
      setOrder(data)
      setStatusChoice('')
      const requested = new URLSearchParams(window.location.search).get('status_action')
      const special = data.actions.status.allowed.find(option => option.value === requested && (requested === 'ready' || requested === 'canceled'))
      if (special) {
        if (special.value === 'ready') setRequestedReady(special.workflow_status_id || special.value)
        else setStatusDialogChoice(special)
        const current = new URL(window.location.href)
        current.searchParams.delete('status_action')
        window.history.replaceState(window.history.state, '', current.pathname + current.search)
      }
      setAssigneeChoice(data.actions.assignment.current_employee_id?.toString() || '')
      setWorkInput(current => ({...current, token: data.actions.work_add.token || ''}))
    }).catch(reason => {
      if (controller.signal.aborted) return
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить заказ.')
    })
    return () => controller.abort()
  }, [apiUrl, retry])

  async function saveAction(kind: 'status' | 'assignment', choice: string, details?: Record<string, string>) {
    if (!order || saveLock.current) return
    const selectedStatus = kind === 'status' ? order.actions.status.allowed.find(option => (option.workflow_status_id || option.value) === choice) : undefined
    const value = kind === 'status' ? selectedStatus?.value || '' : choice
    if (!value) return
    if (kind === 'assignment' && choice === String(order.actions.assignment.current_employee_id || '')) return
    if (kind === 'status' && value === 'ready' && !details) {
      saveLock.current = true
      setPending('status'); setActionError(''); setActionSuccess('')
      try {
        const fresh = await loadOrderDetail(apiUrl, new AbortController().signal)
        setOrder(fresh)
        const target = fresh.actions.status.allowed.find(option => (option.workflow_status_id || option.value) === choice)
        if (!target && fresh.status === 'ready') {
          statusAttempt.current = null
          setActionSuccess('Ремонт уже готов к выдаче.')
          return
        }
        if (!target) throw new Error('Переход статуса больше недоступен. Обновите карточку.')
        if (!fresh.actions.status.completion.can_direct) {
          setStatusDialogChoice(target)
          return
        }
        if (statusAttempt.current?.value !== choice || statusAttempt.current.revision !== fresh.workflow_revision || statusAttempt.current.signature !== '{}') {
          statusAttempt.current = {value: choice, revision: fresh.workflow_revision, signature: '{}', key: crypto.randomUUID()}
        }
        await postOrderAction(fresh.actions.status.url, 'status', 'ready', csrfToken, {
          workflow_revision: String(statusAttempt.current.revision), operation_key: statusAttempt.current.key,
          ...(target.workflow_status_id ? {workflow_status_id: target.workflow_status_id} : {}),
        })
        statusAttempt.current = null
        setActionSuccess('Ремонт готов к выдаче.')
        setRetry(current => current + 1)
      } catch (reason) {
        setStatusChoice('')
        setActionError(reason instanceof Error ? reason.message : 'Не удалось завершить ремонт.')
      } finally {
        saveLock.current = false
        setPending(null)
      }
      return
    }
    if (kind === 'status' && value === 'canceled' && !details) {
      setStatusDialogChoice(selectedStatus || null)
      setActionError('')
      return
    }
    saveLock.current = true
    setPending(kind)
    setActionError('')
    setActionSuccess('')
    try {
      const target = kind === 'status' ? order.actions.status.url : order.actions.assignment.url
      let extra: Record<string, string> = {}
      if (kind === 'status') {
        const signature = JSON.stringify(details || {})
        if (statusAttempt.current?.value !== choice || statusAttempt.current.revision !== order.workflow_revision || statusAttempt.current.signature !== signature) {
          statusAttempt.current = {value: choice, revision: order.workflow_revision, signature, key: crypto.randomUUID()}
        }
        extra = {workflow_revision: String(statusAttempt.current.revision), operation_key: statusAttempt.current.key,
          ...(selectedStatus?.workflow_status_id ? {workflow_status_id: selectedStatus.workflow_status_id} : {}), ...details}
      }
      const result = await postOrderAction(target, kind === 'status' ? 'status' : 'employee_id', value, csrfToken, extra)
      if (kind === 'status') statusAttempt.current = null
      setStatusDialogChoice(null)
      setActionSuccess(result.changed ? kind === 'status' ? 'Статус сохранён.' : 'Мастер назначен.' : 'Изменение уже сохранено.')
      setRetry(current => current + 1)
    } catch (reason) {
      setStatusChoice('')
      setAssigneeChoice(order.actions.assignment.current_employee_id?.toString() || '')
      setActionError(reason instanceof Error ? reason.message : 'Не удалось сохранить изменение.')
    } finally {
      saveLock.current = false
      setPending(null)
    }
  }

  useEffect(() => {
    if (!requestedReady || !order) return
    setRequestedReady(null)
    void saveAction('status', requestedReady)
  }, [requestedReady, order])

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
      setRetry(current => current + 1)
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
      setRetry(value => value + 1)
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
      setRetry(value => value + 1)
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

  const cancelChoice = order?.actions.status.allowed.find(option => option.value === 'canceled')
  const normalChoices = order?.actions.status.allowed.filter(option => option.value !== 'canceled') || []

  return <>
    <div className="repair-detail-actions"><a className="repair-action" href={backToList(reactOrdersUrl)}><ArrowLeft size={15}/> Назад к заказам</a>{order?.django_url && <a className="repair-action" href={order.django_url}>Редактировать ремонт <ArrowRight size={15}/></a>}</div>
    {order?.annulled && <p role="status">Заказ аннулирован. История и платежи сохранены; возврат денег оформляется отдельно.</p>}
    {order?.annul_url && <a className="repair-action" href={order.annul_url}>Удалить заказ</a>}
    {!order && !error && <section className="repair-panel" role="status"><p>Загружаем карточку заказа…</p></section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось открыть заказ</h2><p>{error}</p><button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></section>}
    {order && <>
      <header className="repair-panel repair-detail-hero" aria-label="Заказ и рабочие действия">
        <div className="repair-detail-hero-main">
          <span className="repair-eyebrow">CRM РЕМОНТА ТЕХНИКИ · ЗАКАЗ</span>
          <h1>Заказ № {order.number}</h1>
          <strong className="repair-detail-device-name">{order.device.name || 'Устройство не указано'}</strong>
          <p className="repair-detail-issue"><span>Неисправность</span>{order.issue_description || 'Не указана'}</p>
        </div>
        <div className="repair-detail-quick" aria-label="Быстрое управление">
          <div className="repair-detail-quick-field"><label htmlFor="repair-next-status">Статус</label>
            {normalChoices.length ? <select id="repair-next-status" value={statusChoice} disabled={pending !== null}
              onChange={event => {const choice = event.target.value; setStatusChoice(choice); if (choice) void saveAction('status', choice)}}>
              <option value="">{order.status_label}</option>{normalChoices.map(option => <option key={option.workflow_status_id || option.value} value={option.workflow_status_id || option.value}>{option.label}</option>)}
            </select> : <span className={`repair-status repair-status-${order.status}`}>{order.status_label}</span>}
          </div>
          <div className="repair-detail-quick-field"><label htmlFor="repair-assignee">Мастер</label>
            {order.actions.assignment.can_change ? <select id="repair-assignee" value={assigneeChoice} disabled={pending !== null}
              onChange={event => {const choice = event.target.value; setAssigneeChoice(choice); if (choice) void saveAction('assignment', choice)}}>
              <option value="" disabled={Boolean(order.actions.assignment.current_employee_id)}>Не назначен</option>{order.actions.assignment.options.map(option => <option key={option.employee_id} value={option.employee_id}>{option.label}</option>)}
            </select> : <strong>{order.assignee || 'Не назначен'}</strong>}
          </div>
          {cancelChoice && <button type="button" className="repair-detail-cancel" disabled={pending !== null}
            onClick={() => void saveAction('status', cancelChoice.workflow_status_id || cancelChoice.value)}>Отменить ремонт</button>}
          {pending && <span className="repair-detail-saving" role="status">Сохраняем…</span>}
        </div>
        {(actionError || actionSuccess) && <p className={`repair-action-feedback${actionError ? ' is-error' : ''}`} role={actionError ? 'alert' : 'status'}>{actionError || actionSuccess}</p>}
        {statusDialogChoice && <OrderStatusDialog order={order} choice={statusDialogChoice} pending={pending === 'status'} error={actionError}
          csrfToken={csrfToken} apiUrl={apiUrl} onPartialChange={() => setRetry(value => value + 1)}
          onWorkChanged={async () => {const fresh = await loadOrderDetail(apiUrl, new AbortController().signal); setOrder(fresh); return fresh}}
          onCompleted={() => {setStatusDialogChoice(null); setActionSuccess('Ремонт завершён. Работа и итоговая стоимость сохранены.'); setRetry(value => value + 1)}}
          onClose={() => {setStatusDialogChoice(null); setStatusChoice(''); setActionError('')}}
          onSubmit={fields => void saveAction('status', statusDialogChoice.workflow_status_id || statusDialogChoice.value, fields)}/>}
        {(order.actions.issue.can_open || order.status === 'issued') && <OrderIssuePanel order={order} apiUrl={apiUrl} csrfToken={csrfToken} onChanged={() => setRetry(value => value + 1)}/>}
      </header>
      <section className="repair-panel repair-detail-document-panel" aria-label="Документы">
        <h2>Документы</h2>
        <div className="repair-detail-documents">
          {order.document_urls?.receipt ? <a href={order.document_urls.receipt} target="_blank" rel="noopener noreferrer">Квитанция</a> : <span aria-disabled="true">Квитанция <small>{order.document_unavailable_reason || 'Нет права печати'}</small></span>}
          {order.document_urls?.act ? <a href={order.document_urls.act} target="_blank" rel="noopener noreferrer">Акт выполненных работ</a> : <span aria-disabled="true">Акт выполненных работ <small>{order.document_unavailable_reason || 'Нет права печати'}</small></span>}
          {order.warranty_url ? <a href={order.warranty_url} target="_blank" rel="noopener noreferrer">Гарантийный талон</a> : <span aria-disabled="true">Гарантийный талон <small>{order.status === 'issued' ? (order.warranty_unavailable_reason || 'Нет права печати') : 'Доступен после выдачи'}</small></span>}
        </div>
      </section>
      <div className="repair-detail-grid">
        <main className="repair-detail-main">
          <section className="repair-panel repair-detail-identity"><div className="repair-detail-section-title"><span className="repair-panel-kicker">ЗАКАЗ</span><h2>Устройство и клиент</h2></div>
            <div className="repair-detail-identity-grid"><dl className="repair-detail-facts"><div><dt>Тип</dt><dd>{order.device.type || '—'}</dd></div><div><dt>Бренд и модель</dt><dd>{[order.device.brand, order.device.model].filter(Boolean).join(' ') || '—'}</dd></div><div><dt>Серийный номер</dt><dd>{order.device.serial_number || '—'}</dd></div><div><dt>IMEI</dt><dd>{order.device.imei || '—'}</dd></div></dl>
              <div className="repair-detail-client"><span className="repair-panel-kicker">КЛИЕНТ</span><strong>{order.client.name || 'Не указан'}</strong>{order.client.phone ? <a className="repair-detail-client-phone" href={`tel:${order.client.phone.replace(/[^+\d]/g, '')}`}>{order.client.phone}</a> : <span>Телефон не указан</span>}{order.client.react_url && <a href={order.client.react_url}>Карточка клиента <ArrowRight size={14}/></a>}</div></div>
          </section>
        <section className={`repair-panel repair-work-panel${order.actions.work_log.can_view ? ' has-work-log' : ''}`}><div className="repair-work-heading"><span className="repair-panel-kicker">РЕМОНТ</span><h2>Работы по ремонту</h2></div>
          {order.completion_result && !order.work_log.some(item => item.description === order.completion_result?.description
            && item.author === order.completion_result.author
            && new Date(item.created_at) <= new Date(order.completion_result.created_at)) && <div className="repair-work-subsection repair-completion-result"><h3>Результат ремонта</h3><p>{order.completion_result.description}</p><small>{order.completion_result.author || 'Сотрудник'} · {dateTime(order.completion_result.created_at, order.timezone)}</small></div>}
          {order.work_policy_version === 2 && (order.task_can_manage ? <OrderTasksPanel order={order} csrfToken={csrfToken} onChanged={() => setRetry(value => value + 1)}/> : <p className="repair-work-blocked">Управление задачами этого ремонта недоступно.</p>)}
          {order.actions.work_log.can_view && <OrderWorkLogPanel order={order} csrfToken={csrfToken} onChanged={() => setRetry(value => value + 1)}/>}
          <div className="repair-priced-work-section"><div className="repair-work-subhead"><h3>Стоимость работ</h3>{order.actions.work_add.can_add && <button type="button" className="repair-work-add-button" onClick={() => setWorkOpen(value => !value)} aria-expanded={workOpen}>{workOpen ? 'Свернуть' : '+ Добавить работу'}</button>}</div>
          {order.works.length ? <><div className="repair-work-table-wrap"><table className="repair-work-table"><thead><tr><th>Работа</th>{order.work_details_visible && <><th>Кол-во</th><th>Цена</th><th>Стоимость</th></>}</tr></thead><tbody>{order.works.map((work, index) => <tr key={`${work.name}-${index}`}><td><strong>{work.name}</strong>{workActions(work)}{work.comment && <small>{work.comment}</small>}{order.work_log.filter(item => item.price_item_id === work.id).map(item => <small key={item.id}>{item.description !== work.name ? `Результат: ${item.description} · ` : 'Выполнено · '}{item.author} · {dateTime(item.created_at, order.timezone)}</small>)}</td>{order.work_details_visible && <><td>{work.quantity}</td><td>{work.unit_price && money(work.unit_price, order.pricing.currency)}</td><td>{work.total && money(work.total, order.pricing.currency)}</td></>}</tr>)}</tbody></table></div><div className="repair-work-mobile-list">{order.works.map((work, index) => <div className="repair-work-mobile-card" key={`${work.name}-${index}`}><strong>{work.name}</strong>{workActions(work)}{work.comment && <small>{work.comment}</small>}{order.work_log.filter(item => item.price_item_id === work.id).map(item => <small key={item.id}>{item.description !== work.name ? `Результат: ${item.description} · ` : 'Выполнено · '}{item.author} · {dateTime(item.created_at, order.timezone)}</small>)}{order.work_details_visible && <span>{work.quantity} × {work.unit_price && money(work.unit_price, order.pricing.currency)} <b>{work.total && money(work.total, order.pricing.currency)}</b></span>}</div>)}</div></> : <p className="repair-work-empty">Ценовые позиции пока не добавлены.</p>}
          {order.works.length > 0 && order.pricing.works_total !== null && <div className="repair-work-total"><span>Стоимость работ</span><strong>{money(order.pricing.works_total, order.pricing.currency)}</strong></div>}
          {order.actions.work_add.blocked_reason && <p className="repair-work-blocked" role="status">{order.actions.work_add.blocked_reason}</p>}
          {editingWorkId !== null && <form className="repair-work-form" onSubmit={event => {event.preventDefault(); void saveEdit()}} noValidate><h3>Изменить работу</h3><label>Название работы<input value={editingWork.name} maxLength={180} onChange={event => setEditingWork(current => ({...current, name: event.target.value}))} disabled={pending !== null}/>{workErrors.name && <small role="alert">{workErrors.name.join(' ')}</small>}</label><div className="repair-work-fields"><label>Количество<input type="number" min="0.01" step="0.01" value={editingWork.quantity} onChange={event => setEditingWork(current => ({...current, quantity: event.target.value}))} disabled={pending !== null}/>{workErrors.quantity && <small role="alert">{workErrors.quantity.join(' ')}</small>}</label><label>Цена за единицу, BYN<input type="number" min="0" step="0.01" value={editingWork.unit_price} onChange={event => setEditingWork(current => ({...current, unit_price: event.target.value}))} disabled={pending !== null}/>{workErrors.unit_price && <small role="alert">{workErrors.unit_price.join(' ')}</small>}</label></div><label>Комментарий<input value={editingWork.comment} maxLength={255} onChange={event => setEditingWork(current => ({...current, comment: event.target.value}))} disabled={pending !== null}/>{workErrors.comment && <small role="alert">{workErrors.comment.join(' ')}</small>}</label>{workErrors.token && <small role="alert">{workErrors.token.join(' ')}</small>}{workErrors.__all__ && <small role="alert">{workErrors.__all__.join(' ')}</small>}<div className="repair-work-form-actions"><button type="button" disabled={pending !== null} onClick={() => setEditingWorkId(null)}>Отмена</button><button type="submit" disabled={pending !== null}>{pending === 'work' ? 'Сохраняем…' : 'Сохранить работу'}</button></div></form>}
          {deletingWorkId !== null && <div className="repair-work-confirm" role="alertdialog" aria-label="Подтвердите удаление работы"><p>Удалить работу «{order.works.find(work => work.id === deletingWorkId)?.name}»? Это действие будет записано в историю ремонта.</p><div><button type="button" disabled={pending !== null} onClick={() => setDeletingWorkId(null)}>Отмена</button><button type="button" disabled={pending !== null} onClick={() => void confirmDelete()}>{pending === 'work' ? 'Удаляем…' : 'Удалить работу'}</button></div></div>}
          {workOpen && order.actions.work_add.can_add && <form className="repair-work-form" onSubmit={event => {event.preventDefault(); void saveWork()}} noValidate><h3>Добавить работу</h3><label>Работа из справочника<select id="repair-work-template" value={workInput.template_id} onChange={event => updateWork('template_id', event.target.value)} disabled={pending !== null}><option value="">Без шаблона</option>{order.actions.work_add.templates.map(item => <option key={item.id} value={item.id}>{item.name} · {money(item.default_price, order.pricing.currency)}</option>)}</select></label>{workErrors.template_id && <small role="alert">{workErrors.template_id.join(' ')}</small>}<label>Название работы<input id="repair-work-name" value={workInput.name} onChange={event => updateWork('name', event.target.value)} maxLength={180} disabled={pending !== null} placeholder="Или укажите свою работу"/></label>{workErrors.name && <small role="alert">{workErrors.name.join(' ')}</small>}<div className="repair-work-fields"><label>Количество<input id="repair-work-quantity" type="number" min="0.01" step="0.01" value={workInput.quantity} onChange={event => updateWork('quantity', event.target.value)} disabled={pending !== null}/>{workErrors.quantity && <small role="alert">{workErrors.quantity.join(' ')}</small>}</label><label>Цена за единицу, BYN<input id="repair-work-price" type="number" min="0" step="0.01" value={workInput.unit_price} onChange={event => updateWork('unit_price', event.target.value)} disabled={pending !== null} placeholder="Из шаблона"/>{workErrors.unit_price && <small role="alert">{workErrors.unit_price.join(' ')}</small>}</label></div><label>Комментарий<input id="repair-work-comment" value={workInput.comment} onChange={event => updateWork('comment', event.target.value)} maxLength={255} disabled={pending !== null}/></label>{workErrors.comment && <small role="alert">{workErrors.comment.join(' ')}</small>}{workErrors.token && <small role="alert">{workErrors.token.join(' ')}</small>}{workErrors.__all__ && <small role="alert">{workErrors.__all__.join(' ')}</small>}<button type="submit" disabled={pending !== null}>{pending === 'work' ? 'Сохраняем…' : 'Добавить работу'}</button></form>}
          </div>
        </section>
        {order.parts_api_url ? <OrderPartsPanel apiUrl={order.parts_api_url} csrfToken={csrfToken} onChanged={() => setRetry(value => value + 1)}/> : <section className="repair-panel"><span className="repair-panel-kicker">КОМПЛЕКТУЮЩИЕ</span><h2>Запчасти</h2><p>Нет доступа к сведениям о запчастях.</p></section>}
        </main>
        <aside className="repair-detail-side" aria-label="Расчёты и история">
          {(order.payment || order.actions.agreed_price.can_change || order.actions.final_price.can_confirm) && <OrderFinancePanel order={order} csrfToken={csrfToken} onChanged={() => {setOrder(null); setRetry(value => value + 1)}}/>}
          <section className="repair-panel repair-detail-dates"><span className="repair-panel-kicker">СРОКИ</span><h2>Даты ремонта</h2><dl className="repair-detail-facts"><div><dt>Принят</dt><dd>{dateTime(order.accepted_at, order.timezone)}</dd></div><div><dt>Готов</dt><dd>{dateTime(order.ready_at, order.timezone)}</dd></div><div><dt>Выдан</dt><dd>{dateTime(order.issued_at, order.timezone)}</dd></div></dl></section>
          <section className="repair-panel repair-detail-history"><div className="repair-detail-section-title"><span className="repair-panel-kicker">ХОД РЕМОНТА</span><h2>История</h2></div>{order.history.length ? <><ol className="repair-timeline">{order.history.slice(0, historyExpanded ? undefined : 6).map((event, index) => <li key={`${event.created_at}-${index}`}><time>{dateTime(event.created_at, order.timezone)}{event.author && <span className="repair-history-author"> · {event.author}</span>}</time><strong>{event.description}</strong>{(event.old_value || event.new_value) && <span>{[event.workflow_from_name || event.old_value, event.workflow_to_name || event.new_value].filter(Boolean).join(' → ')}</span>}</li>)}</ol>{order.history.length > 6 && <button type="button" className="repair-history-toggle" onClick={() => setHistoryExpanded(value => !value)}>{historyExpanded ? 'Свернуть историю' : `Показать все события (${order.history.length})`}</button>}</> : <div className="repair-detail-empty"><ClipboardList size={19}/><p>Событий ремонта пока нет.</p></div>}</section>
        </aside>
      </div>
    </>}
  </>
}
