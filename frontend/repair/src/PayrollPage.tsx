import {useEffect, useRef, useState, type FormEvent} from 'react'
import {CalendarDays, ChevronLeft, ChevronRight, CreditCard, LockKeyhole, Plus, Search} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import PageHelp from './PageHelp'
import SalaryPaymentModal from './SalaryPaymentModal'
import {
  loadPayrollEmployee, loadPayrollPeriod, loadPayrollPeriods, loadPayrollCreationToken,
  postPayrollPeriod, postPayrollClose,
  type PayrollEmployeeDetail, type PayrollPagination, type PayrollPeriodDetail,
  type PayrollPeriodList,
} from './api'

const dateLabel = (value: string) => value.split('-').reverse().join('.')
const amount = (value: string) => `${value.replace('.', ',')} BYN`

type Props = {apiUrl: string; csrfToken: string; distributionsUrl: string}

function Pages({value, onChange}: {value: PayrollPagination; onChange: (page: number) => void}) {
  if (value.total_pages <= 1) return null
  return <div className="repair-pagination repair-payroll-pagination">
    <button type="button" disabled={!value.has_previous} onClick={() => onChange(value.page - 1)}><ChevronLeft size={15}/> Назад</button>
    <span>{value.page} / {value.total_pages}</span>
    <button type="button" disabled={!value.has_next} onClick={() => onChange(value.page + 1)}>Далее <ChevronRight size={15}/></button>
  </div>
}

export default function PayrollPage({apiUrl, csrfToken, distributionsUrl}: Props) {
  const [status, setStatus] = useState<'all' | 'open' | 'closed'>('all')
  const [listPage, setListPage] = useState(1)
  const [list, setList] = useState<PayrollPeriodList | null>(null)
  const [listError, setListError] = useState('')
  const [selectedPeriod, setSelectedPeriod] = useState<number | null>(null)
  const [period, setPeriod] = useState<PayrollPeriodDetail | null>(null)
  const [periodError, setPeriodError] = useState('')
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [employeePage, setEmployeePage] = useState(1)
  const [selectedEmployee, setSelectedEmployee] = useState<number | null>(null)
  const [employee, setEmployee] = useState<PayrollEmployeeDetail | null>(null)
  const [employeeError, setEmployeeError] = useState('')
  const [repairsPage, setRepairsPage] = useState(1)
  const [paymentsPage, setPaymentsPage] = useState(1)
  const [historyPage, setHistoryPage] = useState(1)
  const [retry, setRetry] = useState(0)
  const [showCreate, setShowCreate] = useState(false)
  const [showPayment, setShowPayment] = useState(false)
  const [paymentSuccess, setPaymentSuccess] = useState('')
  const [token, setToken] = useState('')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [comment, setComment] = useState('')
  const [actionError, setActionError] = useState('')
  const [saving, setSaving] = useState(false)
  const [closing, setClosing] = useState(false)
  const [confirmClose, setConfirmClose] = useState(false)
  const createButton = useRef<HTMLButtonElement>(null)
  const paymentButton = useRef<HTMLButtonElement>(null)
  const paymentOpener = useRef<HTMLButtonElement | null>(null)
  const focusAfterPayment = useRef(false)
  const startInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!showCreate) return
    startInput.current?.focus()
  }, [showCreate])
  useEffect(() => {
    if (!showCreate) return
    const onKey = (event: KeyboardEvent) => {if (event.key === 'Escape') {event.preventDefault(); dismissCreate()}}
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [showCreate, startDate, endDate, comment, saving])

  function dismissCreate() {
    if (saving) return
    if ((startDate || endDate || comment) && !window.confirm('Закрыть форму? Несохранённые данные будут потеряны.')) return
    setShowCreate(false); setActionError(''); setToken(''); setStartDate(''); setEndDate(''); setComment('')
    createButton.current?.focus()
  }
  async function openCreate() {
    setActionError('')
    try {setToken(await loadPayrollCreationToken(`${apiUrl}options/`)); setShowCreate(true)}
    catch (reason) {setActionError(reason instanceof Error ? reason.message : 'Не удалось открыть форму.')}
  }
  async function submitCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (saving || !token) return
    const fields = new FormData(event.currentTarget)
    const dates = {start_date: String(fields.get('start_date') || ''), end_date: String(fields.get('end_date') || ''), comment: String(fields.get('comment') || '')}
    setSaving(true); setActionError('')
    try {
      const created = await postPayrollPeriod(`${apiUrl}create/`, dates, token, csrfToken)
      setStartDate(''); setEndDate(''); setComment(''); setToken(''); setShowCreate(false); setStatus('all'); setListPage(1); choosePeriod(created.id); setRetry(value => value + 1)
      createButton.current?.focus()
    } catch (reason) {setActionError(reason instanceof Error ? reason.message : 'Не удалось создать период.')}
    finally {setSaving(false)}
  }
  async function submitClose() {
    if (closing || selectedPeriod === null) return
    setClosing(true); setActionError('')
    try {await postPayrollClose(`${apiUrl}${selectedPeriod}/close/`, csrfToken); setConfirmClose(false); setRetry(value => value + 1)}
    catch (reason) {setActionError(reason instanceof Error ? reason.message : 'Не удалось закрыть период.')}
    finally {setClosing(false)}
  }

  useEffect(() => {
    const controller = new AbortController()
    setList(null); setListError('')
    loadPayrollPeriods(`${apiUrl}?${new URLSearchParams({status, page: String(listPage)})}`, controller.signal)
      .then(rows => {setList(rows); if (focusAfterPayment.current) {focusAfterPayment.current = false; requestAnimationFrame(() => paymentButton.current?.focus())}})
      .catch(reason => {if (!controller.signal.aborted) setListError(reason instanceof Error ? reason.message : 'Не удалось загрузить периоды.')})
    return () => controller.abort()
  }, [apiUrl, status, listPage, retry])

  useEffect(() => {
    if (selectedPeriod === null) return
    const controller = new AbortController()
    setPeriod(null); setPeriodError('')
    const params = new URLSearchParams({q: query, page: String(employeePage)})
    loadPayrollPeriod(`${apiUrl}${selectedPeriod}/?${params}`, controller.signal)
      .then(setPeriod).catch(reason => {if (!controller.signal.aborted) setPeriodError(reason instanceof Error ? reason.message : 'Не удалось загрузить период.')})
    return () => controller.abort()
  }, [apiUrl, selectedPeriod, query, employeePage, retry])

  useEffect(() => {
    if (selectedPeriod === null || selectedEmployee === null) return
    const controller = new AbortController()
    setEmployee(null); setEmployeeError('')
    const params = new URLSearchParams({repairs_page: String(repairsPage), payments_page: String(paymentsPage), history_page: String(historyPage)})
    loadPayrollEmployee(`${apiUrl}${selectedPeriod}/employees/${selectedEmployee}/?${params}`, controller.signal)
      .then(setEmployee).catch(reason => {if (!controller.signal.aborted) setEmployeeError(reason instanceof Error ? reason.message : 'Не удалось загрузить сотрудника.')})
    return () => controller.abort()
  }, [apiUrl, selectedPeriod, selectedEmployee, repairsPage, paymentsPage, historyPage, retry])

  function choosePeriod(id: number) {
    setSelectedPeriod(id); setSelectedEmployee(null); setEmployee(null); setQuery(''); setSearch(''); setEmployeePage(1)
  }
  function chooseEmployee(id: number) {
    setSelectedEmployee(id); setRepairsPage(1); setPaymentsPage(1); setHistoryPage(1)
  }
  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setEmployeePage(1); setSelectedEmployee(null); setEmployee(null); setQuery(search.trim())
  }

  const firstPeriod = status === 'all' && list?.pagination.total === 0
  const periodReminder = (
    <p className="payroll-period-reminder">
      <strong>Важно!</strong> Для расчёта зарплаты мастера за нужные даты обязательно создайте расчётный период.
    </p>
  )
  const createAction = list?.can_manage && (
    <button ref={createButton} type="button" className="repair-payroll-action payroll-create" onClick={openCreate}>
      <Plus size={16} aria-hidden="true"/> Новый период
    </button>
  )

  return <div className="repair-payroll-page payroll-workspace">
    <WorkspaceHeader icon={CreditCard} title="Зарплаты мастеров" description="Начисления и выплаты по расчётным периодам">
      <div className="workspace-header-actions">
        {list?.can_pay && (
          <button ref={paymentButton} type="button" className="repair-payroll-action payroll-pay"
            onClick={event => {paymentOpener.current = event.currentTarget; setPaymentSuccess(''); setShowPayment(true)}}>
            <CreditCard size={16} aria-hidden="true"/> Выплатить зарплату
          </button>
        )}
        {!firstPeriod && createAction}
      </div>
    </WorkspaceHeader>
    {distributionsUrl && <nav className="repair-payroll-tabs" aria-label="Разделы зарплат"><span aria-current="page">Расчётные периоды</span><a href={distributionsUrl}>Распределяемые расходы</a></nav>}
    <PageHelp topic="payroll-periods">
      <p>Выберите даты, за которые рассчитываете зарплату мастера. Если платите раз в две недели, укажите две недели, например с 1 по 14 ноября. Если раз в месяц — весь месяц, например с 1 по 30 ноября.</p>
      <p>Когда период закончится, выберите мастера, проверьте его ремонты и начисленную сумму. Закройте период, чтобы зафиксировать расчёт.</p>
      <p>Когда выдадите мастеру деньги, нажмите «Выплатить зарплату» и укажите фактическую дату выплаты.</p>
      {list && !firstPeriod && list.can_manage && periodReminder}
    </PageHelp>
    <section className="repair-panel repair-payroll-panel payroll-register">
      <div className="repair-section-head">
        <h2>Расчётные периоды {list && <span className="payroll-count">{list.pagination.total}</span>}</h2>
        <label className="repair-payroll-status">Статус <select value={status} onChange={event => {setStatus(event.target.value as typeof status); setListPage(1); setSelectedPeriod(null); setSelectedEmployee(null)}}>
          <option value="all">Все</option><option value="open">Открытые</option><option value="closed">Закрытые</option>
        </select></label>
      </div>
      {actionError && !selectedPeriod && !showCreate && <p className="repair-payroll-error" role="alert">{actionError}</p>}
      {listError && <p className="repair-payroll-error" role="alert">{listError} <button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p>}
      {paymentSuccess && <p role="status" className="repair-payroll-note">{paymentSuccess}</p>}
      {!list && !listError && <p role="status">Загружаем периоды…</p>}
      {list && (!list.periods.length ? <div className="payroll-register-empty">
        <span className="payroll-calendar"><CalendarDays size={24} aria-hidden="true"/></span>
        <h3>{firstPeriod ? 'Первый расчётный период' : 'Нет периодов с таким статусом'}</h3>
        {firstPeriod ? <>
          {list.can_manage ? periodReminder : (
            <p className="payroll-period-reminder"><strong>Важно!</strong> Для расчёта зарплаты за нужные даты попросите сотрудника с правом управления зарплатами создать период.</p>
          )}
          {createAction}
        </> : <button type="button" className="payroll-reset" onClick={() => {setListPage(1); setStatus('all')}}>Показать все периоды</button>}
      </div> : <div className="repair-payroll-periods">
        {list.periods.map(row => <button className={`repair-payroll-period${selectedPeriod === row.id ? ' is-selected' : ''}`} type="button" key={row.id} aria-pressed={selectedPeriod === row.id} onClick={() => choosePeriod(row.id)}>
          <span><strong>{dateLabel(row.start_date)} — {dateLabel(row.end_date)}</strong><small className="payroll-period-meta"><em data-status={row.status}>{row.status_label}</em> Сотрудников: {row.employee_count}</small></span>
          <span><small>Начислено</small><b>{amount(row.accrued)}</b></span><span><small>Выплаты по датам</small><b>{amount(row.paid_in_dates)}</b></span>
          <ChevronRight size={18}/>
        </button>)}
      </div>)}
      {list && <Pages value={list.pagination} onChange={setListPage}/>}
    </section>
    {selectedPeriod !== null && <section className="repair-panel repair-payroll-panel">
      {periodError && <p className="repair-payroll-error" role="alert">{periodError} <button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p>}
      {!period && !periodError && <p role="status">Загружаем сотрудников…</p>}
      {period && <><div className="repair-section-head"><div><span className="repair-eyebrow">{period.period.status_label.toUpperCase()} ПЕРИОД</span>
        <h2>{dateLabel(period.period.start_date)} — {dateLabel(period.period.end_date)}</h2></div>
        {list?.can_manage && period.period.status === 'open' && <button type="button" className="repair-payroll-action" onClick={() => {setActionError(''); setConfirmClose(true)}}>Закрыть период</button>}
        </div>
        {confirmClose && <div className="repair-payroll-confirm" role="dialog" aria-modal="true" aria-label="Подтверждение закрытия периода"><p>Закрыть период? Начисления будут сохранены в исторических снимках.</p><button type="button" onClick={() => setConfirmClose(false)} disabled={closing}>Отмена</button><button type="button" onClick={submitClose} disabled={closing}>{closing ? 'Закрываем…' : 'Подтвердить закрытие'}</button></div>}
        {actionError && <p role="alert" className="repair-payroll-error">{actionError}</p>}
        <p className="repair-payroll-note">{period.payment_note}</p>
        <form className="repair-payroll-search" onSubmit={submitSearch}><label htmlFor="payroll-employee-search">Сотрудник</label><input id="payroll-employee-search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Поиск по имени"/><button type="submit"><Search size={15}/> Найти</button></form>
        {!period.employees.length ? <p className="repair-payroll-empty">Сотрудники не найдены.</p> : <div className="repair-payroll-employees">
          {period.employees.map(row => <button className={`repair-payroll-employee${selectedEmployee === row.id ? ' is-selected' : ''}`} type="button" key={row.id} onClick={() => chooseEmployee(row.id)}>
            <span><strong>{row.name}</strong><small>Ремонтов: {row.repairs_count}</small></span><span><small>Начислено</small><b>{amount(row.accrued)}</b></span><span><small>{row.settlement?.label || "Текущий баланс"}</small><b>{amount(row.settlement?.amount || row.current_debt)}</b></span><ChevronRight size={18}/>
          </button>)}
        </div>}
        <Pages value={period.pagination} onChange={page => {setEmployeePage(page); setSelectedEmployee(null); setEmployee(null)}}/>
      </>}
    </section>}
    {selectedEmployee !== null && <section className="repair-panel repair-payroll-panel">
      {employeeError && <p className="repair-payroll-error" role="alert">{employeeError} <button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p>}
      {!employee && !employeeError && <p role="status">Загружаем детализацию…</p>}
      {employee && <><div className="repair-section-head"><div><span className="repair-eyebrow">ДЕТАЛИЗАЦИЯ</span><h2>{employee.employee.name}</h2></div>
        {list?.can_pay && <button type="button" className="repair-payroll-action" onClick={event => {paymentOpener.current = event.currentTarget; setPaymentSuccess(''); setShowPayment(true)}}>Выплатить</button>}</div>
        <div className="repair-payroll-metrics"><div><small>Начислено за период</small><strong>{amount(employee.accrued)}</strong></div><div><small>Распределяемые расходы</small><strong>{amount(employee.distributed_costs)}</strong></div><div><small>{employee.settlement?.label || "Текущий баланс"}</small><strong>{amount(employee.settlement?.amount || employee.current_debt)}</strong></div></div>
        <p className="repair-payroll-note">{employee.payment_note}</p>
        <div className="repair-payroll-detail-grid"><div><h3>Ремонты</h3>{employee.repairs.items.length ? <ul>{employee.repairs.items.map((row, index) => <li key={`${row.date}-${index}`}><span>{dateLabel(row.date)} · {row.description}</span><strong>{amount(row.salary_amount)}</strong></li>)}</ul> : <p className="repair-payroll-empty">Ремонтов нет.</p>}<Pages value={employee.repairs.pagination} onChange={setRepairsPage}/></div>
          <div><h3>Выплаты по датам периода</h3>{employee.payments.items.length ? <ul>{employee.payments.items.map((row, index) => <li key={`${row.date}-${index}`}><span>{dateLabel(row.date)}{row.comment ? ` · ${row.comment}` : ''}</span><strong>{amount(row.amount)}</strong></li>)}</ul> : <p className="repair-payroll-empty">Выплат нет.</p>}<Pages value={employee.payments.pagination} onChange={setPaymentsPage}/></div></div>
        <div className="repair-payroll-distributions"><h3>История выплат сотруднику</h3>{employee.payment_history.items.length ? <ul>{employee.payment_history.items.map(row => <li key={row.id}><span>{dateLabel(row.date)}{row.comment ? ` · ${row.comment}` : ''}</span><strong>{amount(row.amount)}</strong></li>)}</ul> : <p className="repair-payroll-empty">Выплат нет.</p>}<Pages value={employee.payment_history.pagination} onChange={setHistoryPage}/></div>
        {employee.distributions.length > 0 && <div className="repair-payroll-distributions"><h3>Распределяемые расходы</h3><ul>{employee.distributions.map((row, index) => <li key={index}><span>{row.name} · часть {row.part_number} из {row.parts_count}</span><strong>{amount(row.amount)}</strong></li>)}</ul></div>}
      </>}
    </section>}
    {showCreate && <div className="repair-payroll-backdrop" onMouseDown={event => {if (event.target === event.currentTarget) dismissCreate()}}><div className="repair-payroll-modal" role="dialog" aria-modal="true" aria-labelledby="payroll-create-title"><h2 id="payroll-create-title">Новый расчётный период</h2><form onSubmit={submitCreate}><label>Дата начала<input ref={startInput} name="start_date" type="date" required value={startDate} onChange={event => setStartDate(event.target.value)}/></label><label>Дата окончания<input name="end_date" type="date" required value={endDate} onChange={event => setEndDate(event.target.value)}/></label><label>Комментарий<textarea name="comment" value={comment} onChange={event => setComment(event.target.value)} rows={3}/></label>{actionError && <p role="alert" className="repair-payroll-error">{actionError}</p>}<div className="repair-payroll-modal-actions"><button type="button" onClick={dismissCreate} disabled={saving}>Отмена</button><button type="submit" disabled={saving}>{saving ? 'Сохраняем…' : 'Создать период'}</button></div></form></div></div>}
    {showPayment && <SalaryPaymentModal apiUrl={apiUrl.replace(/periods\/$/, 'payments/')} csrfToken={csrfToken}
      initialEmployee={selectedEmployee} onClose={() => {setShowPayment(false); (paymentOpener.current?.isConnected ? paymentOpener.current : paymentButton.current)?.focus()}}
      onSaved={() => {focusAfterPayment.current = true; setShowPayment(false); setPaymentSuccess('Выплата проведена. Баланс и история обновлены.'); setHistoryPage(1); setRetry(value => value + 1)}}/>}
    <p className="repair-payroll-footer"><LockKeyhole size={14} aria-hidden="true"/> Начисления фиксируются при закрытии периода.</p>
  </div>
}
