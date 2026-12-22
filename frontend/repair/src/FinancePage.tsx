import {useEffect, useRef, useState, type FormEvent} from 'react'
import {
  ArrowDown, ArrowDownRight, ArrowLeft, ArrowRight, ArrowUpRight, CalendarDays, CalendarRange,
  ChartNoAxesCombined, ChevronDown, CirclePlus, ReceiptText, Wallet,
} from 'lucide-react'
import {loadFinanceOverview, type FinanceEntryKind, type RepairFinanceOverview} from './api'
import FinanceEntryModal from './FinanceEntryModal'
import FinanceRepairBreakdown from './FinanceRepairBreakdown'

type Props = {apiUrl: string; reactUrl: string; csrfToken: string}
type Period = RepairFinanceOverview['period']['preset']
const quickPeriods: Array<{value: Exclude<Period, 'custom'>; label: string}> = [
  {value: 'today', label: 'Сегодня'},
  {value: 'week', label: 'Неделя'},
  {value: 'month', label: 'Месяц'},
  {value: 'last_month', label: 'Прошлый месяц'},
]
const money = (value: string) => `${value.replace('.', ',')} BYN`
const dateLabel = (value: string) => value.split('-').reverse().join('.')

export default function FinancePage({apiUrl, reactUrl, csrfToken}: Props) {
  const initial = new URLSearchParams(window.location.search)
  const [customOpen, setCustomOpen] = useState(initial.get('period') === 'custom')
  const [from, setFrom] = useState(initial.get('from') || '')
  const [to, setTo] = useState(initial.get('to') || '')
  const [submitted, setSubmitted] = useState(window.location.search)
  const activePeriod = new URLSearchParams(submitted).get('period') ?? 'month'
  const [data, setData] = useState<RepairFinanceOverview | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [modal, setModal] = useState<{kind: FinanceEntryKind; id?: number} | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setError('')
    loadFinanceOverview(`${apiUrl}${submitted}`, controller.signal).then(report => {
      if (!controller.signal.aborted) setData(report)
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить финансовый обзор.')
    })
    return () => controller.abort()
  }, [apiUrl, submitted, retry])

  const chartRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const chart = chartRef.current
    if (chart) chart.scrollLeft = chart.scrollWidth
  }, [data])

  function updateQuery(params: URLSearchParams) {
    const query = `?${params}`
    if (query === submitted) return
    window.history.replaceState({}, '', `${reactUrl}${query}`)
    setSubmitted(query)
  }

  function selectPeriod(period: Exclude<Period, 'custom'>) {
    setCustomOpen(false)
    if (period === activePeriod) return
    updateQuery(new URLSearchParams({period}))
  }

  function applyCustom(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    updateQuery(new URLSearchParams({period: 'custom', from, to}))
    setCustomOpen(false)
  }

  function changePage(page: number, parameter = 'page') {
    const params = new URLSearchParams(submitted)
    params.set(parameter, String(page))
    updateQuery(params)
  }

  return <div className="repair-finance-page finance-overview">
    <header className="finance-overview-head repair-heading">
      <h1>Финансы мастерской</h1>
      {data?.can_manage_entries && (
        <div className="repair-finance-actions">
          <button type="button" className="finance-add-expense" onClick={() => setModal({kind: 'expense'})}><CirclePlus size={15}/> Добавить расход</button>
          <button type="button" className="finance-add-income" onClick={() => setModal({kind: 'income'})}><CirclePlus size={15}/> Добавить доход</button>
        </div>
      )}
    </header>
    <section className="repair-panel finance-period-panel" aria-label="Период отчёта">
      <div className="finance-period-toolbar">
        <div className="finance-period-options" role="group" aria-label="Выбор периода">
          <div className="finance-period-presets">
            {quickPeriods.map(({value, label}) => <button key={value} type="button" aria-pressed={activePeriod === value} onClick={() => selectPeriod(value)}>{label}</button>)}
          </div>
          <button type="button" className="finance-period-custom" aria-expanded={customOpen}
            aria-controls={customOpen ? 'finance-custom-dates' : undefined} data-active={activePeriod === 'custom'}
            onClick={() => setCustomOpen(open => !open)}>
            <CalendarRange size={15} aria-hidden="true"/> Свои даты <ChevronDown size={13} aria-hidden="true"/>
          </button>
        </div>
        {data && <p className="finance-period-date" title={data.period.timezone}>
          <CalendarDays size={16} aria-hidden="true"/>
          <span>{dateLabel(data.period.from)}{data.period.from !== data.period.to && ` — ${dateLabel(data.period.to)}`}</span>
        </p>}
      </div>
      {customOpen && <form id="finance-custom-dates" className="finance-period-form" onSubmit={applyCustom} aria-label="Диапазон дат">
        <label>С <input className="repair-filter" type="date" required value={from} max={to || undefined} onChange={event => setFrom(event.target.value)}/></label>
        <label>По <input className="repair-filter" type="date" required value={to} min={from || undefined} onChange={event => setTo(event.target.value)}/></label>
        <button type="submit">Применить</button>
      </form>}
    </section>
    {!data && !error && <section className="repair-panel" role="status">Загружаем финансовый обзор…</section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось загрузить финансы</h2><p>{error}</p><button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></section>}
    {data && <>
      <section className="finance-summary repair-finance-metrics" aria-label="Финансовые показатели">
        <div className="finance-result" data-loss={Number(data.summary.net_profit) < 0}>
          <h2><span className="finance-metric-icon"><Wallet size={18} aria-hidden="true"/></span> Чистая прибыль</h2>
          <strong className="finance-metric-amount">{money(data.summary.net_profit)}</strong>
          <a href="#finance-repairs-title">Разбивка по ремонтам <ArrowDown size={14} aria-hidden="true"/></a>
        </div>
        <div className="finance-breakdown finance-breakdown-income">
          <h2><span className="finance-metric-icon"><ArrowUpRight size={18} aria-hidden="true"/></span> Выручка по ремонтам</h2>
          <strong className="finance-metric-amount">{money(data.summary.revenue)}</strong>
          <dl><div><dt>Прочие доходы</dt><dd>{money(data.summary.other_income)}</dd></div></dl>
        </div>
        <div className="finance-breakdown finance-breakdown-costs">
          <h2><span className="finance-metric-icon"><ArrowDownRight size={18} aria-hidden="true"/></span> Расходы и начисления</h2>
          <dl>
            <div><dt>Себестоимость деталей</dt><dd>{money(data.summary.parts)}</dd></div>
            <div><dt>Зарплата по ремонтам до распределения</dt><dd>{money(data.summary.salary)}</dd></div>
            <div><dt>Общие расходы</dt><dd>{money(data.summary.expenses)}</dd></div>
          </dl>
        </div>
      </section>
      <FinanceRepairBreakdown data={data} onPage={page => changePage(page, 'repair_page')}/>
      <div className="repair-finance-panels">
        <section className="repair-panel repair-finance-chart"><div className="repair-section-head"><h2>Доходы и расходы в динамике</h2><ChartNoAxesCombined size={19}/></div><div className="repair-finance-legend"><span className="is-revenue">Выручка ремонтов</span><span className="is-other">Прочие доходы</span><span className="is-expense">Общие расходы</span></div>
          {data.chart_data.some(row => row.bar_percent.revenue || row.bar_percent.other_income || row.bar_percent.expenses) ? <div ref={chartRef} className="repair-finance-bars" tabIndex={0} role="img" aria-label="Динамика выручки ремонтов, прочих доходов и общих расходов">{data.chart_data.map(row => <div className="repair-finance-bucket" key={row.start} title={`${row.label}: выручка ${money(row.revenue)}, прочие доходы ${money(row.other_income)}, общие расходы ${money(row.expenses)}`}><div className="repair-finance-bar-group"><span className="is-revenue" style={{height: `${row.bar_percent.revenue}%`}}/><span className="is-other" style={{height: `${row.bar_percent.other_income}%`}}/><span className="is-expense" style={{height: `${row.bar_percent.expenses}%`}}/></div><small>{row.label}</small></div>)}</div> : <div className="repair-empty"><ChartNoAxesCombined size={23}/><h3>За период нет движений</h3><p>Выберите другой период, чтобы увидеть динамику.</p></div>}
        </section>
        <section className="repair-panel repair-finance-categories"><div className="repair-section-head"><h2>Общие расходы по категориям</h2></div>{data.expense_categories.length ? <div className="repair-finance-category-list">{data.expense_categories.map(row => <div key={row.name}><div><strong>{row.name}</strong><span>{money(row.total)}</span></div><span className="repair-finance-category-track"><i style={{width: `${row.percent}%`}}/></span></div>)}</div> : <div className="repair-empty"><ReceiptText size={23}/><h3>Общих расходов нет</h3><p>Себестоимость деталей по заказам показана в таблице ремонтов.</p></div>}</section>
      </div>
      <section className="repair-panel repair-finance-operations"><div className="repair-section-head"><h2>Журнал операций <span className="finance-count">{data.operations.pagination.total}</span></h2></div><p className="repair-supplier-note">Здесь собраны выручка, прочие доходы, общие расходы и выплаты.</p>{data.operations.items.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Дата</th><th>Операция</th><th>Категория</th><th>Описание</th><th>Сумма</th>{data.can_manage_entries && <th>Действие</th>}</tr></thead><tbody>{data.operations.items.map((row, index) => <tr key={`${row.date}-${row.type}-${index}`}><td data-label="Дата">{dateLabel(row.date)}</td><td data-label="Операция">{row.type}</td><td data-label="Категория">{row.category}</td><td data-label="Описание"><strong>{row.description}</strong>{(row.repair || row.employee) && <small>{[row.repair && `Заказ № ${row.repair}`, row.employee].filter(Boolean).join(' · ')}</small>}</td><td data-label="Сумма" className="finance-amount">{money(row.amount)}</td>{data.can_manage_entries && <td data-label="Действие">{row.entry_kind && row.entry_id ? <button className="repair-finance-edit" type="button" onClick={() => setModal({kind: row.entry_kind!, id: row.entry_id!})}>Редактировать</button> : null}</td>}</tr>)}</tbody></table></div> : <div className="repair-empty"><ReceiptText size={23}/><h3>Операций нет</h3><p>За выбранный период записей не найдено.</p></div>}
        {data.operations.pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы финансового журнала"><button type="button" disabled={!data.operations.pagination.has_previous} onClick={() => changePage(data.operations.pagination.page - 1)}><ArrowLeft size={15}/> Назад</button><span>Страница {data.operations.pagination.page} из {data.operations.pagination.total_pages}</span><button type="button" disabled={!data.operations.pagination.has_next} onClick={() => changePage(data.operations.pagination.page + 1)}>Вперёд <ArrowRight size={15}/></button></nav>}
      </section>
    </>}
    {modal && <FinanceEntryModal kind={modal.kind} entryId={modal.id} apiUrl={apiUrl} csrfToken={csrfToken} onClose={() => setModal(null)} onSaved={() => {setModal(null); setRetry(value => value + 1)}}/>}
  </div>
}
