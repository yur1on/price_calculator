import {useEffect, useRef, useState, type FormEvent} from 'react'
import PageHelp from './PageHelp'
import {ChevronLeft, ChevronRight, Layers, Plus, Search} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import {createDistributedExpense, loadDistributedExpense, loadDistributedExpenseOptions,
  loadDistributedExpenses, type DistributedExpenseDetail, type DistributedExpenseList,
  type DistributedExpenseOptions} from './api'

const money = (value: string) => `${value.replace('.', ',')} BYN`
const dateLabel = (value: string) => value.split('-').reverse().join('.')

type Props = {apiUrl: string; csrfToken: string; payrollUrl: string; fullPayroll: boolean}

export default function DistributedExpensePage({apiUrl, csrfToken, payrollUrl, fullPayroll}: Props) {
  const [list, setList] = useState<DistributedExpenseList | null>(null)
  const [listError, setListError] = useState('')
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('all')
  const [page, setPage] = useState(1)
  const [retry, setRetry] = useState(0)
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<DistributedExpenseDetail | null>(null)
  const [detailError, setDetailError] = useState('')
  const [options, setOptions] = useState<DistributedExpenseOptions | null>(null)
  const [modal, setModal] = useState(false)
  const [name, setName] = useState('')
  const [category, setCategory] = useState('')
  const [source, setSource] = useState('')
  const [employeeIds, setEmployeeIds] = useState<string[]>([])
  const [startDate, setStartDate] = useState('')
  const [totalCost, setTotalCost] = useState('')
  const [periodsCount, setPeriodsCount] = useState('')
  const [comment, setComment] = useState('')
  const [active, setActive] = useState(true)
  const [saving, setSaving] = useState(false)
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')
  const createButton = useRef<HTMLButtonElement>(null)
  const firstInput = useRef<HTMLInputElement>(null)
  const dialog = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    setListError('')
    loadDistributedExpenses(`${apiUrl}?${new URLSearchParams({q: query, status, page: String(page)})}`, controller.signal)
      .then(setList).catch(reason => {if (!controller.signal.aborted) setListError(reason instanceof Error ? reason.message : 'Не удалось загрузить расходы.')})
    return () => controller.abort()
  }, [apiUrl, query, status, page, retry])
  useEffect(() => {
    if (selected === null) return
    const controller = new AbortController()
    setDetail(null); setDetailError('')
    loadDistributedExpense(`${apiUrl}${selected}/`, controller.signal)
      .then(setDetail).catch(reason => {if (!controller.signal.aborted) setDetailError(reason instanceof Error ? reason.message : 'Не удалось загрузить детализацию.')})
    return () => controller.abort()
  }, [apiUrl, selected, retry])
  useEffect(() => {if (modal) firstInput.current?.focus()}, [modal])
  useEffect(() => {
    if (!modal) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {event.preventDefault(); dismiss(); return}
      if (event.key !== 'Tab' || !dialog.current) return
      const items = Array.from(dialog.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])'))
      if (event.shiftKey && document.activeElement === items[0]) {event.preventDefault(); items[items.length - 1].focus()}
      else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {event.preventDefault(); items[0].focus()}
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  function dismiss() {
    if (saving) return
    if ((name || source || employeeIds.length || totalCost || periodsCount || comment || !active || (options && (startDate !== options.today || category !== String(options.categories[0]?.id || '')))) &&
      !window.confirm('Закрыть форму? Несохранённые данные будут потеряны.')) return
    setModal(false); setOptions(null); setActionError(''); createButton.current?.focus()
  }
  async function openModal() {
    setActionError(''); setNotice('')
    try {
      const loaded = await loadDistributedExpenseOptions(`${apiUrl}options/`)
      setOptions(loaded); setName(''); setCategory(String(loaded.categories[0]?.id || ''))
      setSource(''); setEmployeeIds([]); setStartDate(loaded.today); setTotalCost('')
      setPeriodsCount(''); setComment(''); setActive(true); setModal(true)
    } catch (reason) {setActionError(reason instanceof Error ? reason.message : 'Не удалось открыть форму.')}
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!options || saving) return
    const form = new FormData(event.currentTarget)
    const fields = {name: String(form.get('name') || ''), category: String(form.get('category') || ''),
      source_expense: String(form.get('source_expense') || ''), employees: form.getAll('employees').map(String),
      start_date: String(form.get('start_date') || ''), total_cost: String(form.get('total_cost') || ''),
      periods_count: String(form.get('periods_count') || ''), comment: String(form.get('comment') || ''),
      is_active: form.has('is_active')}
    setSaving(true); setActionError('')
    try {
      const created = await createDistributedExpense(`${apiUrl}create/`, fields, options.token, csrfToken)
      setModal(false); setOptions(null); setNotice('Распределяемый расход сохранён.')
      setStatus('all'); setQuery(''); setSearch(''); setPage(1); setSelected(created.id); setRetry(value => value + 1)
      requestAnimationFrame(() => createButton.current?.focus())
    } catch (reason) {setActionError(reason instanceof Error ? reason.message : 'Не удалось создать расход.')}
    finally {setSaving(false)}
  }

  const emptyRegister = list?.pagination.total === 0 && !list.query && list.status === 'all'
  const addExpense = list?.can_create && (
    <button ref={createButton} type="button" className="repair-payroll-action payroll-create" onClick={openModal}>
      <Plus size={16} aria-hidden="true"/> Добавить расход
    </button>
  )

  return <div className="repair-payroll-page payroll-workspace distribution-workspace">
    <WorkspaceHeader icon={Layers} title="Распределяемые расходы">
      {!emptyRegister && addExpense}
    </WorkspaceHeader>
    <nav className="repair-payroll-tabs" aria-label="Разделы зарплат">{fullPayroll && <a href={payrollUrl}>Расчётные периоды</a>}<span aria-current="page">Распределяемые расходы</span></nav>
    <PageHelp topic="distributed-expenses">
      <p>Когда выдаёте мастеру расходный материал, укажите, кто его получил и за сколько расчётных периодов нужно учесть стоимость.</p>
      <p><strong>Например, мастеру выдали банку флюса за 30 BYN.</strong> Выберите этого мастера и укажите 3 периода. В каждом периоде за ним будет учтено по 10 BYN за флюс.</p>
    </PageHelp>
    <section className="repair-panel repair-payroll-panel payroll-register">
      {actionError && <p role="alert" className="repair-payroll-error">{actionError}</p>}
      {notice && <p role="status" className="repair-payroll-note">{notice}</p>}
      <div className="repair-section-head distribution-tools">
        <h2>{query || status !== 'all' ? 'Найдено' : 'Список расходов'} {list && <span className="payroll-count">{list.pagination.total}</span>}</h2>
        {!emptyRegister && <form onSubmit={event => {event.preventDefault(); setQuery(search.trim()); setPage(1)}}>
          <label className="repair-search-control">
            <span className="repair-visually-hidden">Название расхода</span>
            <Search size={16} aria-hidden="true"/>
            <input id="distribution-search" type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Поиск по названию"/>
          </label>
          <label>
            <span className="repair-visually-hidden">Статус</span>
            <select id="distribution-status" value={status} onChange={event => {setStatus(event.target.value); setPage(1)}}>
              <option value="all">Все статусы</option><option value="active">Активные</option><option value="finished">Завершённые</option>
            </select>
          </label>
          <button className="repair-filter-submit" type="submit">Найти</button>
        </form>}
      </div>
      {listError && <p role="alert" className="repair-payroll-error">{listError}</p>}
      {!list && !listError && <p role="status">Загружаем расходы…</p>}
      {list && (!list.items.length ? <div className="payroll-register-empty">
        <span className="payroll-calendar"><Layers size={23} aria-hidden="true"/></span>
        <h3>{emptyRegister ? 'Пока нет распределяемых расходов' : 'Расходы не найдены'}</h3>
        {emptyRegister ? <>
          {list.can_create && <p>Укажите стоимость материала, кто его получил и количество периодов.</p>}
          {addExpense}
        </> : <button className="payroll-reset" type="button" onClick={() => {setSearch(''); setQuery(''); setStatus('all'); setPage(1)}}>Сбросить фильтры</button>}
      </div> : <div className="repair-payroll-periods">
        {list.items.map(row => <button key={row.id} type="button" className={`repair-payroll-period${selected === row.id ? ' is-selected' : ''}`} aria-pressed={selected === row.id} onClick={() => setSelected(row.id)}>
          <span className="distribution-name">
            <strong>{row.name}</strong>
            <small>{row.category} · с {dateLabel(row.start_date)}</small>
            <small className="payroll-period-meta"><em data-status={row.is_active ? 'open' : 'closed'}>{row.is_active ? 'Активен' : 'Завершён'}</em></small>
          </span>
          <span className="distribution-progress">
            <small>Периодов учтено</small><b>{row.used_periods} из {row.periods_count}</b>
            <progress aria-label="Учтено периодов" value={row.used_periods} max={row.periods_count}/>
          </span>
          <span className="distribution-cost"><small>Полная стоимость</small><b>{money(row.total_cost)}</b></span>
          <span className="distribution-balance"><small>Осталось учесть</small><b>{money(row.remaining_amount)}</b></span>
          <ChevronRight size={17} aria-hidden="true"/>
        </button>)}
      </div>)}
      {list && list.pagination.total_pages > 1 && <div className="repair-pagination repair-payroll-pagination"><button type="button" disabled={!list.pagination.has_previous} onClick={() => setPage(page - 1)}><ChevronLeft size={15}/> Назад</button><span>{list.pagination.page} / {list.pagination.total_pages}</span><button type="button" disabled={!list.pagination.has_next} onClick={() => setPage(page + 1)}>Далее <ChevronRight size={15}/></button></div>}
    </section>
    {selected !== null && <section className="repair-panel repair-payroll-panel">
      {detailError && <p role="alert" className="repair-payroll-error">{detailError}</p>}
      {!detail && !detailError && <p role="status">Загружаем детализацию…</p>}
      {detail && <><div className="repair-section-head"><div><span className="repair-eyebrow">ДЕТАЛИЗАЦИЯ</span><h2>{detail.expense.name}</h2></div></div>
        <div className="repair-payroll-metrics"><div><small>Полная стоимость</small><strong>{money(detail.expense.total_cost)}</strong></div><div><small>На период</small><strong>{money(detail.expense.per_period_amount)}</strong></div><div><small>Учтено</small><strong>{money(detail.expense.distributed_amount)}</strong></div><div><small>Осталось</small><strong>{money(detail.expense.remaining_amount)}</strong></div></div>
        <p className="repair-payroll-note">Использовано периодов: {detail.expense.used_periods} из {detail.expense.periods_count}. {detail.expense.source_expense ? `Исходный расход: ${detail.expense.source_expense.description}.` : 'Без связанного обычного расхода.'}</p>
        {detail.expense.comment && <p>{detail.expense.comment}</p>}
        {detail.expense.employees && <p className="repair-payroll-note">Мастера: {detail.expense.employees.map(row => row.name).join(', ') || 'не выбраны'}</p>}
        {detail.allocations && <div className="repair-payroll-distributions"><h3>Распределение по закрытым периодам</h3>{detail.allocations.length ? <ul>{detail.allocations.map((row, index) => <li key={index}><span>{row.period} · {row.employee} · часть {row.part_number} из {row.parts_count}</span><strong>{money(row.amount)}</strong></li>)}</ul> : <p className="repair-payroll-empty">Распределений пока нет.</p>}</div>}
      </>}
    </section>}
    {modal && options && <div className="repair-payroll-backdrop" onMouseDown={event => {if (event.target === event.currentTarget) dismiss()}}><div ref={dialog} className="repair-payroll-modal" role="dialog" aria-modal="true" aria-labelledby="distribution-create-title"><h2 id="distribution-create-title">Новый распределяемый расход</h2><form onSubmit={submit}>
      <label>Название<input ref={firstInput} name="name" required maxLength={200} value={name} onChange={event => setName(event.target.value)}/></label>
      <label>Категория<select name="category" required value={category} onChange={event => setCategory(event.target.value)}>{options.categories.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <label>Связанный реальный расход<select name="source_expense" value={source} onChange={event => setSource(event.target.value)}><option value="">Нет</option>{options.sources.map(row => <option key={row.id} value={row.id}>{row.description} · {money(row.amount)}</option>)}</select></label>
      <label>Мастера<select name="employees" multiple size={Math.min(Math.max(options.employees.length, 2), 6)} value={employeeIds} onChange={event => setEmployeeIds(Array.from(event.target.selectedOptions, option => option.value))}>{options.employees.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <label>Дата начала<input name="start_date" type="date" required value={startDate} onChange={event => setStartDate(event.target.value)}/></label>
      <label>Общая стоимость<input name="total_cost" type="number" min="0.01" step="0.01" required value={totalCost} onChange={event => setTotalCost(event.target.value)}/></label>
      <label>Количество периодов<input name="periods_count" type="number" min="1" step="1" required value={periodsCount} onChange={event => setPeriodsCount(event.target.value)}/></label>
      <label>Комментарий<textarea name="comment" rows={3} value={comment} onChange={event => setComment(event.target.value)}/></label>
      <label className="repair-payroll-checkbox"><input name="is_active" type="checkbox" checked={active} onChange={event => setActive(event.target.checked)}/> Активен</label>
      {actionError && <p role="alert" className="repair-payroll-error">{actionError}</p>}
      <div className="repair-payroll-modal-actions"><button type="button" onClick={dismiss} disabled={saving}>Отмена</button><button type="submit" disabled={saving}>{saving ? 'Сохраняем…' : 'Создать расход'}</button></div>
    </form></div></div>}
  </div>
}
