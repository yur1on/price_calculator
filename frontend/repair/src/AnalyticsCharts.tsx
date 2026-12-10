import {useState, type PointerEvent} from 'react'
import {ChartNoAxesCombined, ChevronLeft, ChevronRight, CircleDot} from 'lucide-react'
import type {RepairAnalytics} from './api'

const compact = new Intl.NumberFormat('ru-RU', {notation: 'compact', maximumFractionDigits: 1})
const money = new Intl.NumberFormat('ru-RU', {minimumFractionDigits: 2, maximumFractionDigits: 2})

function chartTicks(points: RepairAnalytics['trend']) {
  let low = 0
  let high = 0
  for (const {revenue, result} of points) {
    low = Math.min(low, revenue, result)
    high = Math.max(high, revenue, result)
  }
  const roughStep = (high - low || 1) / 4
  const magnitude = 10 ** Math.floor(Math.log10(roughStep))
  const step = ([1, 2, 5, 10].find(unit => unit * magnitude >= roughStep) ?? 10) * magnitude
  const first = Math.floor(low / step)
  const last = Math.ceil((high || (low === 0 ? 1 : 0)) / step)
  return Array.from({length: last - first + 1}, (_, index) => (first + index) * step)
}

export function FinanceTrend({points}: {points: RepairAnalytics['trend']}) {
  const [selection, select] = useState<number | null>(null)
  const index = selection ?? points.length - 1
  const current = points[index]

  function inspect(event: PointerEvent<HTMLDivElement>) {
    const target = event.currentTarget.getBoundingClientRect()
    const ratio = (event.clientX - target.left) / target.width
    select(Math.min(points.length - 1, Math.max(0, Math.round(ratio * (points.length - 1)))))
  }

  const ticks = chartTicks(points)
  const low = ticks[0]
  const high = ticks[ticks.length - 1]
  const x = (position: number) => points.length === 1 ? 50 : position / (points.length - 1) * 100
  const y = (value: number) => (high - value) / (high - low) * 100
  const series = (key: 'revenue' | 'result') => points.map((point, position) => `${x(position) * 10},${y(point[key]) * 2.4}`).join(' ')
  const tickEvery = Math.max(1, Math.ceil((points.length - 1) / 4))

  return <section className="repair-panel repair-analytics-panel repair-analytics-trend">
    <h2><ChartNoAxesCombined aria-hidden="true"/> Динамика финансов</h2>
    {current ? <>
      <div className="repair-analytics-chart-legend"><span>Выручка</span><span>Чистая прибыль</span><small>BYN</small></div>
      <div className="repair-analytics-chart-frame" aria-hidden="true">
        <div className="repair-analytics-chart-axis">
          {ticks.map(tick => <span key={tick} style={{top: `${y(tick)}%`}}>{compact.format(tick)}</span>)}
        </div>
        <div className="repair-analytics-plot" onPointerDown={inspect}
          onPointerMove={event => {if (event.pointerType === 'mouse') inspect(event)}}>
          {ticks.map(tick => <span key={tick} className="repair-analytics-gridline" style={{top: `${y(tick)}%`}}/>)}
          {points.length > 1 && <svg viewBox="0 0 1000 240" preserveAspectRatio="none">
            <polygon className="repair-analytics-revenue-area"
              points={`0,${y(0) * 2.4} ${series('revenue')} 1000,${y(0) * 2.4}`}/>
            <polyline className="repair-analytics-result-line" points={series('result')}/>
            <polyline className="repair-analytics-revenue-line" points={series('revenue')}/>
          </svg>}
          <span className="repair-analytics-crosshair" style={{left: `${x(index)}%`}}/>
          <span className="repair-analytics-trend-dot is-result" style={{left: `${x(index)}%`, top: `${y(current.result)}%`}}/>
          <span className="repair-analytics-trend-dot" style={{left: `${x(index)}%`, top: `${y(current.revenue)}%`}}/>
        </div>
        <div className="repair-analytics-chart-labels">
          {points.map(({label}, position) => (position === points.length - 1 || (position % tickEvery === 0 && points.length - 1 - position >= tickEvery)) &&
            <span key={label} style={{left: `${x(position)}%`}}>{label}</span>)}
        </div>
      </div>
      <div className="repair-analytics-trend-detail">
        <div className="repair-analytics-chart-step">
          <button type="button" aria-label="Предыдущая точка графика" disabled={index === 0} onClick={() => select(index - 1)}><ChevronLeft size={15}/></button>
          <strong>{current.label}</strong>
          <button type="button" aria-label="Следующая точка графика" disabled={index === points.length - 1} onClick={() => select(index + 1)}><ChevronRight size={15}/></button>
        </div>
        <dl aria-live="polite">
          <div><dt>Выручка</dt><dd>{money.format(current.revenue)} BYN</dd></div>
          <div><dt>Чистая прибыль</dt><dd>{money.format(current.result)} BYN</dd></div>
        </dl>
      </div>
    </> : <div className="repair-analytics-chart-empty"><ChartNoAxesCombined size={24} aria-hidden="true"/><p>За выбранный период финансовых операций нет.</p></div>}
  </section>
}

const statusColors: Record<string, string> = {
  accepted: '#3b65d0',
  diagnostic: '#7856c6',
  approval: '#aa681b',
  waiting_part: '#1685a1',
  repair: '#148365',
  ready: '#677b96',
}

export function StatusChart({statuses, active}: Pick<RepairAnalytics, 'statuses' | 'active'>) {
  const [selected, select] = useState<string | null>(null)
  const total = statuses.reduce((sum, {count}) => sum + count, 0)
  let start = 0
  const stops = statuses.filter(({count}) => count > 0).map(({value, count}) => {
    const end = start + count / total * 100
    const stop = `${statusColors[value] || '#677b96'} ${start}% ${end}%`
    start = end
    return stop
  })
  const status = statuses.find(({value}) => value === selected)

  return <section className="repair-panel repair-analytics-panel repair-analytics-status">
    <h2><CircleDot aria-hidden="true"/> Заказы по статусам</h2>
    <p>Текущие заказы независимо от периода</p>
    <div className="repair-analytics-donut" style={{background: stops.length ? `conic-gradient(${stops.join(', ')})` : undefined}}>
      <div aria-live="polite"><strong>{status?.count ?? active}</strong><span>{status?.label ?? 'Активные заказы'}</span></div>
    </div>
    <ul className="repair-analytics-status-list">
      {statuses.map(({value, label, count}) => <li key={value}>
        <button type="button" aria-pressed={selected === value} onClick={() => select(selected === value ? null : value)}>
          <span className="repair-analytics-status-dot" style={{background: statusColors[value]}} aria-hidden="true"/>
          <span>{label}</span><strong>{count}</strong>
        </button>
      </li>)}
    </ul>
  </section>
}
