import OrderEditActions from './OrderEditActions'
import QuickRepairCard from './QuickRepairCard'
import {useEffect, useRef, useState} from 'react'
import {ArrowLeft, ArrowRight, ClipboardList, FileText, ShieldCheck, Smartphone, Tablet, Laptop, Monitor, Clock3, ContactRound} from 'lucide-react'
import {loadOrderDetail, postOrderAction, type RepairOrderDetail} from './api'
import RepairSummary from './RepairSummary'
import OrderAttachments from './OrderAttachments'
import OrderTasksPanel from './OrderTasksPanel'
import OrderFinancePanel from './OrderFinancePanel'
import OrderIssuePanel from './OrderIssuePanel'
import OrderStatusDialog from './OrderStatusDialog'
import RepairActivityPanel from './RepairActivityPanel'
import CopyOrderNumber from './CopyOrderNumber'
import {useRepairStatusPalette} from './useRepairStatusColor'
import RepairStatusPicker from './RepairStatusPicker'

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

function deviceIcon(type: string) {
  const label = type.toLowerCase()
  if (label.includes('планшет')) return <Tablet size={32}/>
  if (label.includes('ноутбук')) return <Laptop size={32}/>
  if (label.includes('компьютер') || label.includes('моноблок')) return <Monitor size={32}/>
  return <Smartphone size={32}/>
}

export default function RepairOrderWorkspace({apiUrl, reactOrdersUrl, csrfToken}: Props) {
  const [order, setOrder] = useState<RepairOrderDetail | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [statusChoice, setStatusChoice] = useState('')
  const [statusDialogChoice, setStatusDialogChoice] = useState<RepairOrderDetail['actions']['status']['allowed'][number] | null>(null)
  const [requestedReady, setRequestedReady] = useState<string | null>(null)
  const [assigneeChoice, setAssigneeChoice] = useState('')
  const [pending, setPending] = useState<'status' | 'assignment' | 'work' | null>(null)
  const saveLock = useRef(false)
  const statusAttempt = useRef<{value: string; revision: number; signature: string; key: string} | null>(null)
  const [actionError, setActionError] = useState('')
  const [actionSuccess, setActionSuccess] = useState('')
  const statusPalette = useRepairStatusPalette(apiUrl)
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
        setStatusDialogChoice(target)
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

  const cancelChoice = order?.actions.status.allowed.find(option => option.value === 'canceled')
  const normalChoices = order?.actions.status.allowed.filter(option => option.value !== 'canceled') || []
  const statusChoices = cancelChoice ? [...normalChoices, cancelChoice] : normalChoices
  const readyChoice = normalChoices.find(option => option.value === 'ready')

  if(order?.is_quick) return <QuickRepairCard order={order} csrfToken={csrfToken} listUrl={backToList(reactOrdersUrl)} onChanged={()=>setRetry(value=>value+1)}/>
  return <>
    <div className="repair-detail-actions"><a className="repair-action" href={backToList(reactOrdersUrl)}><ArrowLeft size={15}/> Назад к заказам</a>{order && <OrderEditActions order={order} csrfToken={csrfToken} listUrl={reactOrdersUrl} onChanged={() => {setRetry(value => value + 1)}}/>}</div>
    {order?.annulled && <p role="status">Заказ аннулирован. История и платежи сохранены.</p>}
    {!order && !error && <section className="repair-panel" role="status"><p>Загружаем карточку заказа…</p></section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось открыть заказ</h2><p>{error}</p><button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></section>}
    {order && <>
      <header className={`repair-detail-hero repair-workspace-hero repair-workspace-state-${order.status}`} aria-label="Заказ и рабочие действия">
        <div className="repair-detail-hero-main">
          <span className="repair-workspace-device-icon" aria-hidden="true">{deviceIcon(order.device.type || '')}</span>
          <div><span className="repair-workspace-number">Ремонт № {order.number}<CopyOrderNumber number={order.number}/></span>
            <h1>{order.device.name || 'Устройство не указано'}</h1>
            <p className="repair-detail-issue"><span>Неисправность:</span>{order.issue_description || 'Не указана'}</p></div>
        </div>
        <div className="repair-workspace-contact"><span><ContactRound size={15}/> Клиент</span><strong>{order.client.name || 'Не указан'}</strong>{order.client.phone ? <a href={`tel:${order.client.phone.replace(/[^+\d]/g, '')}`}>{order.client.phone}</a> : <small>Телефон не указан</small>}{order.client.react_url && <a className="repair-workspace-client-link" href={order.client.react_url}>Карточка клиента <ArrowRight size={13}/></a>}</div>
        <div className="repair-detail-quick" aria-label="Быстрое управление">
          <div className="repair-detail-quick-field repair-workspace-status-field"><label htmlFor="repair-status-trigger">Статус</label>
            <RepairStatusPicker status={order.status} label={order.status_label} choices={statusChoices}
              statuses={statusPalette} pending={pending !== null}
              onChoose={choice => {setStatusChoice(choice); void saveAction('status', choice)}}/>
            {/* Keep the existing status control contract for older integrations; the visible control is the picker. */}
            {statusChoices.length > 0 && <select id="repair-next-status" className="repair-status-native-bridge" value={statusChoice}
              tabIndex={-1} aria-hidden="true" disabled={pending !== null}
              onChange={event => {const choice = event.target.value; setStatusChoice(choice); if (choice) void saveAction('status', choice)}}>
              <option value="">{order.status_label}</option>{statusChoices.map(option => <option key={option.workflow_status_id || option.value} value={option.workflow_status_id || option.value}>{option.label}</option>)}
            </select>}
            {statusChoices.length === 0 && <small className="repair-status-block-reason">{order.annulled ? 'Заказ аннулирован; изменение статуса недоступно.' : order.status === 'issued' ? 'Устройство выдано; статус закрыт для изменений.' : order.status === 'canceled' ? 'Ремонт отменён; статус закрыт для изменений.' : order.status === 'ready' ? 'Выдача выполняется отдельной кнопкой после проверки оплаты и условий выдачи.' : 'Нет разрешённых переходов статуса. Проверьте настройки процесса ремонта.'}</small>}
          </div>
          <div className="repair-detail-quick-field"><label htmlFor="repair-assignee">Мастер</label>
            {order.actions.assignment.can_change ? <select id="repair-assignee" value={assigneeChoice} disabled={pending !== null}
              onChange={event => {const choice = event.target.value; setAssigneeChoice(choice); if (choice) void saveAction('assignment', choice)}}>
              <option value="" disabled={Boolean(order.actions.assignment.current_employee_id)}>Не назначен</option>{order.actions.assignment.options.map(option => <option key={option.employee_id} value={option.employee_id}>{option.label}</option>)}
            </select> : <strong>{order.assignee || 'Не назначен'}</strong>}
          </div>
          {pending && <span className="repair-detail-saving" role="status">Сохраняем…</span>}
        </div>
        {(actionError || actionSuccess) && <p className={`repair-action-feedback${actionError ? ' is-error' : ''}`} role={actionError ? 'alert' : 'status'}>{actionError || actionSuccess}</p>}
        {statusDialogChoice && <OrderStatusDialog order={order} choice={statusDialogChoice} pending={pending === 'status'} error={actionError}
          csrfToken={csrfToken} apiUrl={apiUrl} onPartialChange={() => setRetry(value => value + 1)}
          onWorkChanged={async () => {const fresh = await loadOrderDetail(apiUrl, new AbortController().signal); setOrder(fresh); return fresh}}
          onCompleted={() => {setStatusDialogChoice(null); setActionSuccess('Ремонт завершён. Работа и итоговая стоимость сохранены.'); setRetry(value => value + 1)}}
          onClose={() => {setStatusDialogChoice(null); setStatusChoice(''); setActionError('')}}
          onSubmit={fields => void saveAction('status', statusDialogChoice.workflow_status_id || statusDialogChoice.value, fields)}/>}
      </header>
      <section className="repair-detail-document-panel repair-workspace-documents" aria-label="Документы">
        <h2>Документы</h2>
        <div className="repair-detail-documents">
          {order.document_urls?.receipt ? <a href={order.document_urls.receipt} target="_blank" rel="noopener noreferrer"><FileText size={16}/>Квитанция</a> : <span aria-disabled="true" title={order.document_unavailable_reason || 'Нет права печати'}><FileText size={16}/>Квитанция <small>{order.document_unavailable_reason || 'Нет права печати'}</small></span>}
          {order.document_urls?.act ? <a href={order.document_urls.act} target="_blank" rel="noopener noreferrer"><ClipboardList size={16}/>Акт выполненных работ</a> : <span aria-disabled="true" title={order.document_unavailable_reason || 'Нет права печати'}><ClipboardList size={16}/>Акт выполненных работ <small>{order.document_unavailable_reason || 'Нет права печати'}</small></span>}
          {order.warranty_url ? <a href={order.warranty_url} target="_blank" rel="noopener noreferrer"><ShieldCheck size={16}/>Гарантийный талон</a> : <span aria-disabled="true" title={order.status === 'issued' ? (order.warranty_unavailable_reason || 'Нет права печати') : 'Доступен после выдачи'}><ShieldCheck size={16}/>Гарантийный талон <small>{order.status === 'issued' ? (order.warranty_unavailable_reason || 'Нет права печати') : 'Доступен после выдачи'}</small></span>}
        </div>
      </section>
      <div className="repair-detail-grid repair-order-layout">
        <main className="repair-detail-main">
        <RepairSummary order={order}/>
        {order.work_policy_version === 2 && order.task_can_manage && !['ready', 'issued', 'canceled'].includes(order.status) && <details className="repair-panel repair-agreement-details"><summary>Задачи ремонта</summary><OrderTasksPanel order={order} csrfToken={csrfToken} onChanged={() => setRetry(value => value + 1)}/></details>}
        <RepairActivityPanel history={order.history} timezone={order.timezone}/>
        </main>
        <aside className="repair-detail-side" aria-label="Расчёты и устройство">
          {readyChoice && <section className="repair-workspace-next"><span>СЛЕДУЮЩИЙ ШАГ</span><strong>Завершение ремонта</strong><button type="button" disabled={pending !== null} onClick={() => {setActionError(''); setStatusDialogChoice(readyChoice)}}>Завершить ремонт</button></section>}
          {(order.actions.issue.can_open || order.status === 'issued') && <OrderIssuePanel order={order} apiUrl={apiUrl} csrfToken={csrfToken} onChanged={() => setRetry(value => value + 1)}/>}
          {(order.payment || order.actions.agreed_price.can_change || order.actions.final_price.can_confirm) && <OrderFinancePanel order={order} csrfToken={csrfToken} completionOwnsFinal={order.status === 'repair'} onChanged={() => {setOrder(null); setRetry(value => value + 1)}}/>}
          <section className="repair-panel repair-workspace-device"><div className="repair-detail-section-title"><span className="repair-heading-icon"><Smartphone size={19}/></span><h2>Устройство</h2></div><dl className="repair-detail-facts"><div><dt>Тип</dt><dd>{order.device.type || '—'}</dd></div><div><dt>Бренд и модель</dt><dd>{[order.device.brand, order.device.model].filter(Boolean).join(' ') || '—'}</dd></div><div><dt>Серийный номер</dt><dd>{order.device.serial_number || '—'}</dd></div><div><dt>IMEI</dt><dd>{order.device.imei || '—'}</dd></div></dl></section>
          <section className="repair-panel repair-detail-dates"><div className="repair-detail-section-title"><span className="repair-heading-icon"><Clock3 size={19}/></span><h2>Даты ремонта</h2></div><dl className="repair-detail-facts"><div><dt>Принят</dt><dd>{dateTime(order.accepted_at, order.timezone)}</dd></div>{order.ready_at && <div><dt>Готов</dt><dd>{dateTime(order.ready_at, order.timezone)}</dd></div>}{order.issued_at && <div><dt>Выдан</dt><dd>{dateTime(order.issued_at, order.timezone)}</dd></div>}</dl></section>
          <OrderAttachments apiUrl={apiUrl} csrfToken={csrfToken}/>
        </aside>
      </div>
    </>}
  </>
}
