import {useEffect, useRef, useState} from 'react'
import {loadRepairAgreement, loadRepairTasks, postRepairTask, type RepairOrderDetail, type RepairTaskList, type RepairTaskRow, type RepairWorkAgreement} from './api'

type Props = {order: RepairOrderDetail; csrfToken: string; onChanged: () => void; showAgreement?: boolean}
const stateNames: Record<RepairTaskRow['state'], string> = {planned: 'Запланирована', in_progress: 'Выполняется', done: 'Выполнена', canceled: 'Отменена'}

export default function OrderTasksPanel({order, csrfToken, onChanged, showAgreement = false}: Props) {
  const [tasks, setTasks] = useState<RepairTaskList | null>(null)
  const [agreement, setAgreement] = useState<RepairWorkAgreement | null>(null)
  const [error, setError] = useState('')
  const [agreementError, setAgreementError] = useState('')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const attempts = useRef(new Map<string, string>())
  const [createOpen, setCreateOpen] = useState(false)
  const [title, setTitle] = useState('')
  const [plan, setPlan] = useState('')
  const [required, setRequired] = useState(true)
  const [executor, setExecutor] = useState('')
  const [priceItem, setPriceItem] = useState('')
  const [results, setResults] = useState<Record<number, string>>({})
  const resultTimers = useRef<Record<number, number>>({})
  const [resultKinds, setResultKinds] = useState<Record<number, string>>({})
  const [amount, setAmount] = useState('')
  const [note, setNote] = useState('')

  async function reload() {
    const controller = new AbortController()
    const [taskResult, agreementResult] = await Promise.allSettled([
      loadRepairTasks(order.task_api_url, controller.signal),
      loadRepairAgreement(order.agreement_api_url, controller.signal),
    ])
    if (taskResult.status === 'fulfilled') { setTasks(taskResult.value); setError('') }
    else setError(taskResult.reason instanceof Error ? taskResult.reason.message : 'Не удалось загрузить задачи.')
    if (agreementResult.status === 'fulfilled') {
      setAgreement(agreementResult.value)
      setAgreementError('')
      setAmount(current => current || agreementResult.value.current_agreed_price)
    } else {
      setAgreement(null)
      setAgreementError(agreementResult.reason instanceof Error ? agreementResult.reason.message : 'Согласование недоступно.')
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void Promise.allSettled([
      loadRepairTasks(order.task_api_url, controller.signal),
      loadRepairAgreement(order.agreement_api_url, controller.signal),
    ]).then(([taskResult, agreementResult]) => {
      if (controller.signal.aborted) return
      if (taskResult.status === 'fulfilled') setTasks(taskResult.value)
      else setError(taskResult.reason instanceof Error ? taskResult.reason.message : 'Не удалось загрузить задачи.')
      if (agreementResult.status === 'fulfilled') {
        setAgreement(agreementResult.value)
        setAmount(agreementResult.value.current_agreed_price)
      } else setAgreementError(agreementResult.reason instanceof Error ? agreementResult.reason.message : 'Согласование недоступно.')
    })
    return () => controller.abort()
  }, [order.id, order.task_api_url, order.agreement_api_url, order.works])

  useEffect(() => () => {Object.values(resultTimers.current).forEach(window.clearTimeout)}, [])

  function queueResult(task: RepairTaskRow, value: string) {
    setResults(current => ({...current, [task.id]: value}))
    window.clearTimeout(resultTimers.current[task.id])
    const description = value.trim()
    if (description) resultTimers.current[task.id] = window.setTimeout(() => {
      void send(task.action_url, {action: 'result', expected_revision: String(task.revision), description},
        'Результат записан.', () => setResults(current => ({...current, [task.id]: ''})))
    }, 900)
  }

  async function send(url: string, fields: Record<string, string>, message: string, after?: () => void) {
    if (lock.current) return
    const signature = JSON.stringify([url, fields])
    let key = attempts.current.get(signature)
    if (!key) {key = crypto.randomUUID(); attempts.current.set(signature, key)}
    lock.current = true
    setBusy(true)
    setError('')
    setFeedback('')
    try {
      await postRepairTask(url, {...fields, operation_key: key}, csrfToken)
      attempts.current.delete(signature)
      setFeedback(message)
      after?.()
      await reload()
      onChanged()
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : 'Не удалось выполнить действие.'
      // A lost response can mean that the operation succeeded. Keep the key for a retry.
      await reload()
      setError(message)
    } finally { lock.current = false; setBusy(false) }
  }

  function action(task: RepairTaskRow, name: string, extra: Record<string, string> = {}, message = 'Изменение сохранено.') {
    void send(task.action_url, {action: name, expected_revision: String(task.revision), ...extra}, message)
  }

  const usedPrices = new Set(tasks?.items.filter(item => item.state !== 'canceled').map(item => item.price_item_id) || [])
  const readOnly = order.status === 'issued' || order.status === 'canceled'
  const canAgree = Boolean(!readOnly && agreement && agreement.scope_hash && agreement.state !== 'approved' && order.actions.agreed_price.url)
  return <div className="repair-tasks" aria-label="Задачи ремонта">
    <div className="repair-work-subhead"><h3>Задачи и результат</h3>{!readOnly && <button type="button" className="repair-work-add-button" disabled={busy} onClick={() => setCreateOpen(value => !value)}>{createOpen ? 'Свернуть' : '+ Задача'}</button>}</div>
    {error && <p className="repair-action-feedback is-error" role="alert">{error}</p>}
    {feedback && <p className="repair-action-feedback" role="status">{feedback}</p>}
    {createOpen && !readOnly && <form className="repair-task-create" onSubmit={event => {
      event.preventDefault()
      void send(order.task_api_url, {title, plan_description: plan, is_required: required ? '1' : '0', executor_id: executor, price_item_id: priceItem}, 'Задача добавлена.', () => {setCreateOpen(false); setTitle(''); setPlan(''); setPriceItem('')})
    }}>
      <label>Название<input required maxLength={180} value={title} onChange={event => setTitle(event.target.value)} disabled={busy}/></label>
      <label>План работы<textarea maxLength={2000} value={plan} onChange={event => setPlan(event.target.value)} disabled={busy}/></label>
      <div className="repair-task-fields"><label>Исполнитель<select value={executor} onChange={event => setExecutor(event.target.value)} disabled={busy}><option value="">Не назначен</option>{tasks?.executors.map(item => <option key={item.employee_id} value={item.employee_id}>{item.name}</option>)}</select></label>
        <label>Ценовая позиция<select value={priceItem} onChange={event => {setPriceItem(event.target.value); if (event.target.value) setRequired(true)}} disabled={busy}><option value="">Бесплатная / включена в цену</option>{tasks?.price_items.filter(item => !usedPrices.has(item.id)).map(item => <option key={item.id} value={item.id}>{item.name} · {item.total} {order.pricing.currency}</option>)}</select></label></div>
      <label className="repair-task-check"><input type="checkbox" checked={required} disabled={busy || Boolean(priceItem)} onChange={event => setRequired(event.target.checked)}/> Обязательная работа</label>
      <button type="submit" disabled={busy || !title.trim()}>Добавить задачу</button>
    </form>}
    {!tasks && !error && <p role="status">Загружаем задачи…</p>}
    {tasks && !tasks.items.length && <p className="repair-work-empty">Задач пока нет. Добавьте диагностику или работу.</p>}
    {tasks?.items.map(task => {
      const priced = tasks.price_items.find(item => item.id === task.price_item_id)
      const active = task.state === 'planned' || task.state === 'in_progress'
      return <article className="repair-task-row" key={task.id}>
        <div className="repair-task-row-head"><div><strong>{task.title}</strong><span className="repair-task-meta">{task.is_required ? 'Обязательная' : 'Необязательная'} · {stateNames[task.state]}{priced ? ` · ${priced.total} ${order.pricing.currency}` : ' · без отдельной цены'}</span></div></div>
        {task.plan_description && <p>{task.plan_description}</p>}
        <div className="repair-task-controls">{readOnly ? <span>Исполнитель: {tasks.executors.find(item => item.employee_id === task.executor_id)?.name || 'Не назначен'}</span> : <><label>Исполнитель<select aria-label={`Исполнитель задачи ${task.title}`} value={task.executor_id ?? ''} disabled={busy || !active} onChange={event => action(task, 'assign', {executor_id: event.target.value}, 'Исполнитель назначен.')}><option value="">Не назначен</option>{tasks.executors.map(item => <option key={item.employee_id} value={item.employee_id}>{item.name}</option>)}</select></label>
          {task.state === 'planned' && <button type="button" disabled={busy} onClick={() => action(task, 'start', {}, 'Работа начата.')}>Начать</button>}
          {task.state === 'in_progress' && <><select aria-label={`Итог задачи ${task.title}`} value={resultKinds[task.id] || 'work_done'} onChange={event => setResultKinds(current => ({...current, [task.id]: event.target.value}))} disabled={busy}><option value="work_done">Работа выполнена</option><option value="no_repair_needed">Ремонт не требуется</option></select><button type="button" disabled={busy || !task.results.length} onClick={() => action(task, 'complete', {result_kind: resultKinds[task.id] || 'work_done'}, 'Работа завершена.')}>Завершить</button></>}
          {active && <button type="button" disabled={busy} onClick={() => {if (window.confirm(`Отменить задачу «${task.title}»?`)) action(task, 'cancel', {}, 'Задача отменена.')}}>Отменить</button>}</>}</div>
        {task.state !== 'canceled' && !readOnly && <label className="repair-task-result">Фактический результат<textarea value={results[task.id] || ''} maxLength={2000} placeholder="Запись сохранится после паузы ввода" disabled={busy} onChange={event => queueResult(task, event.target.value)}/></label>}
        {task.results.length > 0 && <ul className="repair-task-results">{task.results.map(result => <li key={result.id}>{result.description}<small>{result.author} · {new Intl.DateTimeFormat('ru-RU', {timeZone: order.timezone, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'}).format(new Date(result.created_at))}</small></li>)}</ul>}
        {tasks.installed_parts.length > 0 && task.state !== 'canceled' && <div className="repair-task-parts"><span>Детали: {task.part_usage_ids.length ? task.part_usage_ids.map(id => tasks.installed_parts.find(item => item.id === id)?.name || `#${id}`).join(', ') : 'нет связей'}</span>{!readOnly && <select aria-label={`Связать деталь с задачей ${task.title}`} value="" disabled={busy} onChange={event => {if (event.target.value) action(task, 'link_part', {part_usage_id: event.target.value}, 'Деталь связана с задачей.')}}><option value="">Связать установленную деталь…</option>{tasks.installed_parts.filter(item => !task.part_usage_ids.includes(item.id)).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}</div>}
      </article>
    })}
    {showAgreement && <div className="repair-task-agreement"><div className="repair-work-subhead"><h3>Согласование состава и стоимости</h3><strong>{agreement?.state === 'approved' ? 'Согласовано' : agreement?.state === 'pending' ? 'Ожидает повторного согласования' : 'Не согласовано'}</strong></div>
      {agreementError && <p className="repair-work-blocked">{agreementError}</p>}
      {agreement?.scope_error && <p className="repair-work-blocked">{agreement.scope_error}</p>}
      {agreement?.approved_version && <><p>Согласованная версия {agreement.approved_version} · сумма {agreement.approved_amount} {order.pricing.currency}{agreement.approved_at ? ` · ${new Intl.DateTimeFormat('ru-RU', {timeZone: order.timezone, day: '2-digit', month: '2-digit', year: 'numeric'}).format(new Date(agreement.approved_at))}` : ''}</p><ul aria-label="Согласованный состав">{agreement.approved_scope.map(item => <li key={item.task_id}>{item.title}{item.plan_description ? ` — ${item.plan_description}` : ''}{item.price_name ? ` · ${item.price_name}: ${item.line_total} ${order.pricing.currency}` : ' · без отдельной цены'}</li>)}</ul></>}
      {agreement?.state !== 'approved' && agreement?.scope.length ? <><p>Текущее предложение</p><ul aria-label="Текущее предложение">{agreement.scope.map(item => <li key={item.task_id}>{item.title}{item.plan_description ? ` — ${item.plan_description}` : ''}{item.price_name ? ` · ${item.price_name}: ${item.line_total} ${order.pricing.currency}` : ' · без отдельной цены'}</li>)}</ul></> : null}
      {canAgree && <form className="repair-task-agreement-form" onSubmit={event => {event.preventDefault(); if (!agreement) return; void send(order.agreement_api_url, {expected_scope_hash: agreement.scope_hash, amount, note}, 'Состав и стоимость согласованы.', () => setNote(''))}}><label>Согласованная сумма, {order.pricing.currency}<input type="number" min="0" step="0.01" required value={amount} disabled={busy} onChange={event => setAmount(event.target.value)}/></label><label>Основание согласования<input required maxLength={500} value={note} disabled={busy} onChange={event => setNote(event.target.value)}/></label><button type="submit" disabled={busy || !note.trim() || !amount}>Зафиксировать согласование</button></form>}
    </div>}
    {tasks?.ready_warnings.length ? <div className="repair-task-readiness" role="status"><strong>При завершении проверьте</strong><ul>{tasks.ready_warnings.map((reason, index) => <li key={index}>{reason}</li>)}</ul></div> : <p className="repair-task-ready">Состояние задач не блокирует завершение. Результат и подтверждение будут запрошены при переходе.</p>}
  </div>
}
