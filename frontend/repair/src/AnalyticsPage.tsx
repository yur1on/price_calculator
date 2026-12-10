import {useEffect, useState, type FormEvent} from 'react'
import {
  ArrowDownToLine, ArrowRightLeft, CalendarCheck, CalendarDays, ChartNoAxesCombined,
  ChevronRight, CircleAlert, ExternalLink, ReceiptText, ShieldCheck, Timer, TrendingUp, Wallet, type LucideIcon,
} from 'lucide-react'
import {loadAnalytics, type RepairAnalytics} from './api'
import {FinanceTrend, StatusChart} from './AnalyticsCharts'
import AnalyticsDetails from './AnalyticsDetails'
import FinanceRepairBreakdown from './FinanceRepairBreakdown'
import './analytics.css'

const presets = [
  {value: 'today', label: 'Сегодня'},
  {value: '7days', label: 'Последние 7 дней'},
  {value: 'month', label: 'Этот месяц'},
  {value: 'last_month', label: 'Прошлый месяц'},
  {value: 'year', label: 'Этот год'},
]
const number = new Intl.NumberFormat('ru-RU')
const percent = new Intl.NumberFormat('ru-RU', {style: 'percent', maximumFractionDigits: 1})
const money = new Intl.NumberFormat('ru-RU', {style: 'currency', currency: 'BYN', currencyDisplay: 'code'})
const formatDate = (iso: string) => iso.split('-').reverse().join('.')

function RepairFlow({points, canceled}: {points: RepairAnalytics['flow']; canceled: number}) {
  const [selected, setSelected] = useState<number | null>(null)
  const peak = Math.max(1, ...points.flatMap(point => [point.accepted, point.issued]))
  const hasActivity = points.some(point => point.accepted || point.issued)
  const point = points[selected ?? points.length - 1]

  return <section className="repair-panel repair-analytics-panel">
    <h2><ArrowRightLeft aria-hidden="true"/> Динамика ремонтов</h2>
    <p>Отменено за период · {number.format(canceled)}</p>
    {!hasActivity ? <p>За выбранный период нет приёмок и выдач.</p> : <>
      <div className="repair-analytics-legend">
        <span>Принято</span><span>Выдано</span>
      </div>
      <div className="repair-analytics-chart">
        {points.map(({label, accepted, issued}, index) =>
          <button type="button" className="repair-analytics-bucket" key={label}
            aria-label={`${label} · принято ${accepted}, выдано ${issued}`}
            aria-pressed={index === (selected ?? points.length - 1)} onClick={() => setSelected(index)}>
            <span className="repair-analytics-bars" aria-hidden="true">
              <span style={{height: `${accepted / peak * 100}%`}}/>
              <span style={{height: `${issued / peak * 100}%`}}/>
            </span>
            <span>{label}</span>
          </button>)}
      </div>
      <p className="repair-analytics-chart-caption" aria-live="polite">
        <strong>{point.label}</strong> · Принято {number.format(point.accepted)} · Выдано {number.format(point.issued)}
      </p>
    </>}
  </section>
}

function Ranking({title, hint, rows}: {title: string; hint: string; rows: RepairAnalytics['devices']}) {
  return <section className="repair-panel repair-analytics-panel">
    <h2>{title}</h2>
    <p>{hint}</p>
    {rows.length > 0 ? <ul className="repair-analytics-list">
      {rows.map(({name, count}, index) =>
        <li key={index}><span>{name}</span><strong>{number.format(count)}</strong></li>)}
    </ul> : <p className="repair-analytics-empty">За выбранный период данных нет.</p>}
  </section>
}

function MetricsPanel({title, Icon, metrics}: {
  title: string; Icon: LucideIcon; metrics: Array<{label: string; value: string}>
}) {
  return <section className="repair-panel repair-analytics-panel">
    <h2><Icon aria-hidden="true"/> {title}</h2>
    <dl className="repair-analytics-breakdown">
      {metrics.map(({label, value}) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
  </section>
}

function Report({data, onPage}: {data: RepairAnalytics; onPage: (page: number) => void}) {
  const cards = [
    {label: 'Выручка', value: money.format(Number(data.finance.revenue)), tone: 'blue', Icon: Wallet},
    {label: 'Чистая прибыль', value: money.format(Number(data.finance.net_profit)), tone: 'green', Icon: TrendingUp},
    {label: 'Средний чек', value: data.average_check === null ? '—' : money.format(Number(data.average_check)),
      note: data.commercial_count > 0 ? `Платные ремонты · ${number.format(data.commercial_count)}` : 'Нет платных ремонтов в выборке',
      tone: 'violet', Icon: ReceiptText},
    {label: 'Принято / выдано', value: `${number.format(data.accepted)} / ${number.format(data.issued)}`,
      tone: 'amber', Icon: ArrowRightLeft},
    {label: 'Требуют внимания', value: number.format(data.attention_count), note: `Из ${number.format(data.active)} активных`,
      tone: 'red', Icon: CircleAlert, href: data.attention_count > 0 ? '#analytics-attention' : undefined},
    {label: 'Гарантийные обращения', value: number.format(data.warranty), tone: 'teal', Icon: ShieldCheck},
  ]
  const {speed, appointments} = data
  const time = (value: string) => value === 'Недостаточно данных' ? '—' : value.replace('.', ',')

  return <>
    <section className="repair-analytics-cards" aria-label="Ключевые показатели">
      {cards.map(({label, value, note, tone, Icon, href}) => <article className={`repair-analytics-card is-${tone}`} key={label}>
        <span className="repair-analytics-icon"><Icon size={19} aria-hidden="true"/></span>
        <div><h2>{href ? <a href={href}>{label} <ChevronRight size={13} aria-hidden="true"/></a> : label}</h2>
          <strong>{value}</strong>{note && <small>{note}</small>}</div>
      </article>)}
    </section>

    <div className="repair-analytics-grid repair-analytics-charts">
      <FinanceTrend points={data.trend}/>
      <StatusChart statuses={data.statuses} active={data.active}/>
    </div>

    <div className="repair-analytics-grid">
      <MetricsPanel title="Скорость работы" Icon={Timer} metrics={[
        {label: 'Среднее время до готовности', value: time(speed.ready_average)},
        {label: 'Медианное время до готовности', value: time(speed.ready_median)},
        {label: 'От приёма до выдачи в среднем', value: time(speed.issue_average)},
        {label: 'Заказов с датой готовности', value: number.format(speed.ready_count)},
      ]}/>
      <MetricsPanel title="Онлайн-записи" Icon={CalendarCheck} metrics={[
        {label: 'Создано', value: number.format(appointments.total)},
        {label: 'Стали ремонтами', value: number.format(appointments.converted)},
        {label: 'Конверсия в ремонт', value: percent.format(appointments.conversion / 100)},
        {label: 'Не пришли / отменили', value: `${number.format(appointments.no_show)} / ${number.format(appointments.canceled)}`},
      ]}/>
    </div>

    {data.attention.length > 0 && <section id="analytics-attention" className="repair-panel repair-analytics-panel">
      <h2><CircleAlert aria-hidden="true"/> Требуют внимания</h2>
      {data.attention_count > data.attention.length && <p>Показано {data.attention.length} из {data.attention_count}</p>}
      <ul className="repair-analytics-list repair-analytics-attention">
        {data.attention.map(order => <li key={order.url}>
          <a href={order.url}><span><strong>№ {order.number} · {order.device}</strong>
            <small>{order.status} · {order.age} в статусе</small></span><ChevronRight size={16} aria-hidden="true"/></a>
        </li>)}
      </ul>
    </section>}

    <AnalyticsDetails data={data}/>
    <RepairFlow points={data.flow} canceled={data.canceled}/>
    <div className="repair-analytics-grid">
      <Ranking title="Частые модели" hint="По принятым заказам за период" rows={data.devices}/>
      <Ranking title="Частые работы" hint="По позициям в выданных заказах за период" rows={data.works}/>
    </div>
    <FinanceRepairBreakdown data={{repairs: data.repairs, summary: data.finance}} onPage={onPage}/>
  </>
}

export default function AnalyticsPage({apiUrl}: {apiUrl: string}) {
  const [query, setQuery] = useState(window.location.search)
  const params = new URLSearchParams(query)
  const [customOpen, setCustomOpen] = useState(params.get('period') === 'custom')
  const [from, setFrom] = useState(params.get('from') || '')
  const [to, setTo] = useState(params.get('to') || '')
  const [data, setData] = useState<RepairAnalytics | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    loadAnalytics(apiUrl, query, controller.signal).then(report => {
      if (!controller.signal.aborted) setData(report)
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message)
    })
    return () => controller.abort()
  }, [apiUrl, query, retry])

  function filter(next: URLSearchParams) {
    const search = `?${next}`
    if (search === query) return
    window.history.replaceState(window.history.state, '', search)
    setData(null)
    setError('')
    setQuery(search)
  }

  function applyCustom(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    filter(new URLSearchParams({period: 'custom', from, to}))
  }

  function paginate(page: number) {
    const next = new URLSearchParams(query)
    next.set('repair_page', String(page))
    filter(next)
  }

  const active = data?.period.preset ?? params.get('period') ?? 'month'

  return <div className="repair-analytics">
    <header className="repair-analytics-header">
      <div className="repair-analytics-title">
        <span className="repair-analytics-icon"><ChartNoAxesCombined size={23} aria-hidden="true"/></span>
        <div><h1>Аналитика мастерской</h1><p>Финансы, ремонты и загрузка мастерской</p></div>
      </div>
      {data && <div className="repair-analytics-links">
        <a href={data.report_url}>Полный отчёт <ExternalLink size={15} aria-hidden="true"/></a>
        <a href={data.export_url}><ArrowDownToLine size={16} aria-hidden="true"/> Скачать Excel</a>
      </div>}
    </header>

    <section className="repair-panel repair-analytics-period" aria-label="Период отчёта">
      <div className="repair-analytics-period-row">
        <div role="group" aria-label="Быстрый выбор периода">
          {presets.map(({value, label}) => <button type="button" key={value} aria-pressed={active === value}
            onClick={() => {setCustomOpen(false); filter(new URLSearchParams({period: value}))}}>{label}</button>)}
          <button type="button" aria-expanded={customOpen} aria-controls="analytics-custom-period" aria-pressed={active === 'custom'}
            onClick={() => setCustomOpen(!customOpen)}><CalendarDays size={16} aria-hidden="true"/> Свой период</button>
        </div>
        {data && <p className="repair-analytics-dates">
          {data.period.from === data.period.to ? formatDate(data.period.from) :
            `${formatDate(data.period.from)} — ${formatDate(data.period.to)}`}
        </p>}
      </div>
      <form id="analytics-custom-period" hidden={!customOpen} onSubmit={applyCustom}>
        <label>С <input type="date" value={from} max={to || undefined} onChange={event => setFrom(event.target.value)} required/></label>
        <label>По <input type="date" value={to} min={from || undefined} onChange={event => setTo(event.target.value)} required/></label>
        <button type="submit" className="repair-filter-submit">Показать</button>
      </form>
    </section>

    {error ? <section className="repair-panel repair-error" role="alert">
      <h2>Не удалось загрузить отчёт</h2><p>{error}</p>
      <button type="button" onClick={() => {setError(''); setRetry(value => value + 1)}}>Повторить</button>
    </section> : data ? <Report data={data} onPage={paginate}/> : <p className="repair-analytics-loading" role="status">Загружаем отчёт…</p>}
  </div>
}
