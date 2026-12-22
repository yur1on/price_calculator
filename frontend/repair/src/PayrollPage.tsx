import {createPortal} from 'react-dom'
import PayrollPeriodModal from './PayrollPeriodModal'
import {useEffect, useRef, useState, type FormEvent} from 'react'
import {ChevronLeft, ChevronRight, CreditCard, LockKeyhole, Plus, Search} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import PageHelp from './PageHelp'
import SalaryPaymentModal from './SalaryPaymentModal'
import {
  loadPayrollEmployee, loadPayrollPeriod, loadPayrollPeriods, loadPayrollCreationToken,
  postPayrollPeriod,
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
  const [quickView, setQuickView] = useState<'payments' | 'corrections' | null>(null)
  const [ledgerPage, setLedgerPage] = useState(1)
  const [showArchive, setShowArchive] = useState(false)
  const [detailTab, setDetailTab] = useState('summary')
  const [paymentScope, setPaymentScope] = useState('period')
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
  const [periodModal, setPeriodModal] = useState<'edit' | 'close' | null>(null)
  const [periodNotice, setPeriodNotice] = useState('')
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
    const params = new URLSearchParams({q: query, page: String(employeePage), history_page: String(ledgerPage)})
    loadPayrollPeriod(`${apiUrl}${selectedPeriod}/?${params}`, controller.signal)
      .then(setPeriod).catch(reason => {if (!controller.signal.aborted) setPeriodError(reason instanceof Error ? reason.message : 'Не удалось загрузить период.')})
    return () => controller.abort()
  }, [apiUrl, selectedPeriod, query, employeePage, ledgerPage, retry])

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
    setPaymentScope('period'); setDetailTab('summary'); setSelectedEmployee(id); setRepairsPage(1); setPaymentsPage(1); setHistoryPage(1)
  }
  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setEmployeePage(1); setSelectedEmployee(null); setEmployee(null); setQuery(search.trim())
  }

  const firstPeriod = status === 'all' && list?.pagination.total === 0
  const createAction = list?.can_manage && (
    <button ref={createButton} type="button" className="repair-payroll-action payroll-create" onClick={openCreate}>
      <Plus size={16} aria-hidden="true"/> Новый период
    </button>
  )

  useEffect(() => {if (list?.periods.length && selectedPeriod === null) choosePeriod(list.periods[0].id)}, [list, selectedPeriod])
  useEffect(() => {
    if (showPayment || (selectedEmployee === null && !showArchive && !quickView)) return
    const onKey = (event: KeyboardEvent) => {if (event.key === 'Escape') {setSelectedEmployee(null); setShowArchive(false); setQuickView(null)}}
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [selectedEmployee, showArchive, quickView, showPayment])
  const balanceLabel = (row: {settlement?: {kind: string; amount: string}; current_debt: string}) => row.settlement?.kind === 'advance' ? `Аванс ${amount(row.settlement.amount)}` : row.settlement?.kind === 'debt' ? `Долг ${amount(row.settlement.amount)}` : row.current_debt === '0.00' ? 'Нет задолженности' : amount(row.current_debt)
  const closeDetail = () => {setSelectedEmployee(null); setEmployee(null)}
  const selectedPeriodData = period?.period || list?.periods.find(row => row.id === selectedPeriod)
  const summary = period?.summary
  return <div className="repair-payroll-page payroll-workspace payroll-compact">
    <WorkspaceHeader icon={CreditCard} title="Зарплаты" description="Расчёт периода и текущие балансы сотрудников">
      <div className="workspace-header-actions">{createAction}{list?.can_pay && <button ref={paymentButton} className="repair-payroll-action payroll-pay" onClick={event => {paymentOpener.current = event.currentTarget; setShowPayment(true)}}>Выплатить зарплату</button>}</div>
    </WorkspaceHeader>
    <section className="repair-panel payroll-toolbar">
      <label>Расчётный период<select value={selectedPeriod ?? ''} onChange={event => choosePeriod(Number(event.target.value))}>
        {!list?.periods.length && <option value="">Нет расчётных периодов</option>}
        {period && !list?.periods.some(row => row.id === period.period.id) && <option value={period.period.id}>{dateLabel(period.period.start_date)} — {dateLabel(period.period.end_date)}</option>}
        {list?.periods.map(row => <option value={row.id} key={row.id}>{dateLabel(row.start_date)} — {dateLabel(row.end_date)} · {row.status_label}</option>)}
      </select></label>
      <div className="payroll-toolbar-actions">{period && <span className={`payroll-period-state payroll-period-state--${period.period.status}`}>{period.period.status_label}</span>}
      {list?.can_adjust && selectedPeriodData?.status === 'open' && <><button className="repair-payroll-action" onClick={() => setPeriodModal('edit')}>Редактировать период</button><button className="repair-payroll-action" onClick={() => setPeriodModal('close')}>Закрыть период</button></>}
      <button className="repair-action" onClick={() => setShowArchive(true)}>Архив периодов</button></div>
    </section>
    <nav className="repair-payroll-tabs" aria-label="Разделы зарплат">{distributionsUrl && <a href={distributionsUrl}>Распределяемые расходы</a>}<button className="repair-action" onClick={() => setQuickView('payments')}>История выплат</button><button className="repair-action" onClick={() => setQuickView('corrections')}>Финансовые корректировки</button></nav>
    <PageHelp topic="payroll-periods"><p>Начисления, выплаты, расходы и корректировки показаны за выбранный период. Долг и аванс — текущий баланс по всей истории. Закрытие периода фиксирует расчёт и не выполняет выплату.</p></PageHelp>
    {Boolean(list?.conflicting_open_periods?.length) && <div role="alert" className="repair-payroll-error">
      Несколько открытых периодов: {list?.conflicting_open_periods?.map(row => `${dateLabel(row.start_date)}–${dateLabel(row.end_date)}`).join(', ')}.
      Итоговая задолженность и выплаты заблокированы до сверки. Подтверждённые закрытые начисления: {amount(list?.confirmed_accrued || '0.00')}; фактические выплаты: {amount(list?.actual_paid || '0.00')}.
      Предварительные суммы показаны отдельно по периодам. Закройте или исправьте конфликтующие периоды через управление периодами.
    </div>}
    {(listError || periodError || actionError) && <p role="alert" className="repair-payroll-error">{listError || periodError || actionError}</p>}
    {(periodNotice || paymentSuccess) && <p role="status">{periodNotice || paymentSuccess}</p>}
    {summary && <div className="payroll-summary-cards">{[
      ['Начислено за период', summary.accrued], ['Выплачено за период', summary.paid],
      ['Текущая задолженность', summary.debt], ['Текущие авансы', summary.advance],
      ['Расходы за период', summary.distributed], ['Корректировки за период', summary.adjustments],
    ].map(([label, value]) => <div className="repair-panel" key={label}><small>{label}</small><strong>{amount(value)}</strong></div>)}</div>}
    <section className="repair-panel payroll-staff-panel"><div className="repair-section-head"><h2>Сотрудники</h2><form className="payroll-compact-search" onSubmit={submitSearch}><input aria-label="Поиск сотрудника" placeholder="Поиск сотрудника" value={search} onChange={event => setSearch(event.target.value)}/><button className="repair-action"><Search size={16}/>Найти</button></form></div>
      {!period && <p role="status">{firstPeriod ? 'Создайте первый расчётный период.' : 'Загружаем расчёт…'}</p>}
      {period && <div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Сотрудник</th><th>Ремонты</th><th>Начислено за период</th><th>Выплачено за период</th><th>Баланс по всей истории</th><th>Действия</th></tr></thead><tbody>
        {period.employees.map(row => <tr key={row.id}><td><button className="payroll-name" onClick={() => chooseEmployee(row.id)}>{row.name}</button></td><td>{row.repairs_count}</td><td>{amount(row.accrued)}</td><td>{amount(row.paid_in_dates)}</td><td><span className={`payroll-balance payroll-balance--${row.settlement?.kind || 'neutral'}`}>{balanceLabel(row)}</span></td><td><button className="repair-action" onClick={() => chooseEmployee(row.id)}>Подробнее</button></td></tr>)}
        {!period.employees.length && <tr><td colSpan={6}>Сотрудники не найдены.</td></tr>}
      </tbody></table></div>}
      {period && <Pages value={period.pagination} onChange={page => {setEmployeePage(page); closeDetail()}}/>}
    </section>
    {periodModal && selectedPeriodData && <PayrollPeriodModal period={selectedPeriodData} mode={periodModal} apiUrl={apiUrl} csrfToken={csrfToken} onClose={() => setPeriodModal(null)} onSaved={() => {setPeriodNotice(periodModal === 'edit' ? 'Период изменён.' : 'Период закрыт. Выплата не выполнялась.'); setPeriodModal(null); setRetry(value => value + 1)}}/>}
    {quickView && createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) setQuickView(null)}}><section className="repair-finance-dialog payroll-detail-modal" role="dialog" aria-modal="true" aria-label={quickView === 'payments' ? 'История выплат' : 'Финансовые корректировки'}><div className="repair-intake-modal-header"><h2>{quickView === 'payments' ? 'История выплат — все сотрудники' : 'Корректировки выбранного периода'}</h2><button className="repair-intake-close" aria-label="Закрыть" onClick={() => setQuickView(null)}>×</button></div><div className="payroll-detail-body"><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Дата</th><th>Сотрудник</th><th>{quickView === 'payments' ? 'Комментарий' : 'Заказ / причина'}</th><th>Сумма</th></tr></thead><tbody>{quickView === 'payments' ? period?.payment_history.items.map(row => <tr key={row.id}><td>{dateLabel(row.date)}</td><td>{row.employee}</td><td>{row.comment || '—'}</td><td>{amount(row.amount)}</td></tr>) : period?.corrections.map(row => <tr key={row.id}><td>{dateLabel(row.date)}</td><td>{row.employee}</td><td>{row.order} · {row.reason}</td><td>{amount(row.amount)}</td></tr>)}</tbody></table></div>{quickView === 'payments' && period && <Pages value={period.payment_history.pagination} onChange={setLedgerPage}/>}</div></section></div>, document.body)}
    {showArchive && createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) setShowArchive(false)}}><section className="repair-finance-dialog payroll-detail-modal" role="dialog" aria-modal="true" aria-label="Архив расчётных периодов"><div className="repair-intake-modal-header"><h2>Архив периодов</h2><button className="repair-intake-close" aria-label="Закрыть" onClick={() => setShowArchive(false)}>×</button></div><div className="repair-finance-form"><label>Статус<select value={status} onChange={event => {setStatus(event.target.value as typeof status); setListPage(1)}}><option value="all">Все</option><option value="open">Открытые</option><option value="closed">Закрытые</option></select></label><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Период</th><th>Статус</th><th>Начислено</th><th>Выплачено</th></tr></thead><tbody>{list?.periods.map(row => <tr key={row.id}><td><button className="payroll-name" onClick={() => {choosePeriod(row.id); setShowArchive(false)}}>{dateLabel(row.start_date)} — {dateLabel(row.end_date)}</button></td><td>{row.status_label}</td><td>{amount(row.accrued)}</td><td>{amount(row.paid_in_dates)}</td></tr>)}</tbody></table></div>{list && <Pages value={list.pagination} onChange={setListPage}/>}</div></section></div>, document.body)}
    {selectedEmployee !== null && createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) closeDetail()}}><section className="repair-finance-dialog payroll-detail-modal" role="dialog" aria-modal="true" aria-label="Детализация зарплаты сотрудника"><div className="repair-intake-modal-header"><div><h2>{employee?.employee.name || 'Сотрудник'}</h2>{period && <small>{dateLabel(period.period.start_date)} — {dateLabel(period.period.end_date)}</small>}</div><button className="repair-intake-close" aria-label="Закрыть" onClick={closeDetail}>×</button></div>
      <div className="payroll-detail-body">{employee && <div className="payroll-key-totals">
        <div><small>Заработал за период · после расходов</small><strong>{amount(employee.accrued)}</strong></div>
        <div><small>Выплачено за период</small><strong>{amount(employee.breakdown.paid_in_period)}</strong></div>
        <div className="payroll-payable"><small>Осталось выплатить · общий долг</small><strong>{amount(employee.breakdown.payable)}</strong>{employee.breakdown.advance !== '0.00' && <span>Уже выплачен аванс: {amount(employee.breakdown.advance)}</span>}</div>
      </div>}<nav className="repair-payroll-tabs" aria-label="Детализация сотрудника">{[['summary','Сводка'],['repairs','Ремонты'],['payments','Выплаты'],['expenses','Распределяемые расходы'],['corrections','Финансовые корректировки']].map(([value,label]) => <button className="repair-action" aria-pressed={detailTab === value} onClick={() => setDetailTab(value)} key={value}>{label}</button>)}</nav>
      {employeeError && <p role="alert">{employeeError}</p>}{!employee && !employeeError && <p role="status">Загрузка…</p>}
      {employee && <>
        {detailTab === 'summary' && <div className="payroll-calculation">
          <h3>Как рассчитана зарплата за период</h3>
          <dl>
            <div><dt>Заработано до учёта расходов</dt><dd>{amount(employee.breakdown.before_expenses)}</dd></div>
            <div><dt>Распределяемые расходы <small>Уменьшают базу зарплаты до применения {employee.breakdown.percent}%</small></dt><dd>{amount(employee.distributed_costs)}</dd></div>
            <div><dt>Уменьшение зарплаты из-за расходов</dt><dd>− {amount(employee.breakdown.expense_effect)}</dd></div>
            <div><dt>Финансовые корректировки</dt><dd>{amount(employee.breakdown.adjustments)}</dd></div>
            <div className="payroll-calculation-total"><dt>Итого начислено после расходов</dt><dd>{amount(employee.accrued)}</dd></div>
          </dl>
          <h3>Общий расчёт с сотрудником · вся история</h3>
          <dl><div><dt>Всего заработал с учётом расходов и корректировок</dt><dd>{amount(employee.total_accrued)}</dd></div>
            <div><dt>Всего уже выплачено</dt><dd>{amount(employee.total_paid)}</dd></div>
            <div className="payroll-calculation-total"><dt>{employee.breakdown.advance !== '0.00' ? 'Аванс в счёт следующих начислений' : 'Осталось выплатить'}</dt><dd>{amount(employee.breakdown.advance !== '0.00' ? employee.breakdown.advance : employee.breakdown.payable)}</dd></div></dl>
          <p className="payroll-detail-note">Расходы уже учтены в начислении и повторно не вычитаются. Выплаты показаны по дате, а остаток к выплате учитывает всю историю сотрудника, включая предыдущие долги и авансы.</p>
        </div>}
        {detailTab === 'repairs' && <><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Дата / ремонт</th><th>Сумма</th><th>Запчасти</th><th>База</th><th>%</th><th>Начислено</th></tr></thead><tbody>{employee.repairs.items.map((row,index) => <tr key={index}><td>{dateLabel(row.date)} · {row.description}</td><td>{amount(row.revenue)}</td><td>{amount(row.parts_cost)}</td><td>{amount(row.salary_base)}</td><td>{row.percent}%</td><td>{amount(row.salary_amount)}</td></tr>)}</tbody></table></div><Pages value={employee.repairs.pagination} onChange={setRepairsPage}/></>}
        {detailTab === 'payments' && <><label>Показать<select value={paymentScope} onChange={event => setPaymentScope(event.target.value)}><option value="period">Выплаты за выбранный период</option><option value="history">Полная история выплат</option></select></label><div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Дата</th><th>Комментарий</th><th>Выплачено</th></tr></thead><tbody>{(paymentScope === 'period' ? employee.payments : employee.payment_history).items.map((row,index) => <tr key={index}><td>{dateLabel(row.date)}</td><td>{row.comment || '—'}</td><td>{amount(row.amount)}</td></tr>)}</tbody></table></div><Pages value={(paymentScope === 'period' ? employee.payments : employee.payment_history).pagination} onChange={paymentScope === 'period' ? setPaymentsPage : setHistoryPage}/></>}
        {detailTab === 'expenses' && <div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Расход</th><th>Часть</th><th>Сумма</th></tr></thead><tbody>{employee.distributions.map((row,index) => <tr key={index}><td>{row.name}</td><td>{row.part_number} / {row.parts_count}</td><td>{amount(row.amount)}</td></tr>)}</tbody></table></div>}
        {detailTab === 'corrections' && <div className="payroll-table-wrap"><table className="payroll-table"><thead><tr><th>Дата</th><th>Заказ</th><th>Причина</th><th>Поправка зарплаты</th></tr></thead><tbody>{employee.corrections.map(row => <tr key={row.id}><td>{dateLabel(row.date)}</td><td>{row.order}</td><td>{row.reason}</td><td>{amount(row.amount)}</td></tr>)}</tbody></table></div>}
        {list?.can_pay && <button className="repair-payroll-action payroll-pay" onClick={event => {paymentOpener.current = event.currentTarget; setShowPayment(true)}}>Выплатить сотруднику</button>}
      </>}
      </div></section></div>, document.body)}
    {showCreate && <div className="repair-payroll-backdrop" onMouseDown={event => {if (event.target === event.currentTarget) dismissCreate()}}><div className="repair-payroll-modal payroll-create-dialog" role="dialog" aria-modal="true" aria-labelledby="payroll-create-title"><h2 id="payroll-create-title">Новый расчётный период</h2><form onSubmit={submitCreate}><label>Дата начала<input ref={startInput} name="start_date" type="date" required value={startDate} onChange={event => setStartDate(event.target.value)}/></label><label>Дата окончания<input name="end_date" type="date" required value={endDate} onChange={event => setEndDate(event.target.value)}/></label><label>Комментарий<textarea name="comment" value={comment} onChange={event => setComment(event.target.value)}/></label>{actionError && <p role="alert">{actionError}</p>}<div className="repair-payroll-modal-actions"><button type="button" onClick={dismissCreate} disabled={saving}>Отмена</button><button disabled={saving}>{saving ? 'Сохранение…' : 'Создать период'}</button></div></form></div></div>}
    {showPayment && <SalaryPaymentModal apiUrl={apiUrl.replace(/periods\/$/, 'payments/')} csrfToken={csrfToken} initialEmployee={selectedEmployee} onClose={() => {setShowPayment(false); paymentOpener.current?.focus()}} onSaved={() => {setShowPayment(false); setPaymentSuccess('Выплата проведена. Баланс обновлён.'); setRetry(value => value + 1)}}/>}
    <p className="repair-payroll-footer"><LockKeyhole size={14}/> Начисления фиксируются при закрытии периода.</p>
  </div>
}
