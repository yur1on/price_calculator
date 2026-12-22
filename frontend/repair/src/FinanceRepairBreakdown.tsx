import {ArrowLeft, ArrowRight, ChevronDown, Wrench} from 'lucide-react'
import type {RepairFinanceOverview, RepairFinanceRow} from './api'

const money = (value: string) => `${value.replace('.', ',')} BYN`
const dateLabel = (value: string) => value.split('-').reverse().join('.')

function RepairDetails({row}: {row: RepairFinanceRow}) {
  const manualParts = row.manual_parts || []
  const toCents = (amount: string) => Math.round(Number(amount) * 100)
  const otherManualCents = toCents(row.manual_part_cost) - manualParts.reduce((sum, part) => sum + toCents(part.cost), 0)
  const hasManualCost = Number(row.manual_part_cost) > 0
  if (!row.works.length && !row.parts.length && !hasManualCost) return null
  return <details className="finance-repair-details">
    <summary><ChevronDown size={13} aria-hidden="true"/> Работы и детали</summary>
    <dl>
      {row.works.map((work, index) => <div key={`work-${index}`}><dt>{work.name}</dt><dd>{money(work.total)}</dd></div>)}
      {row.parts.map((part, index) => <div key={`part-${index}`}><dt>Закупка · {part.name}</dt><dd>{money(part.cost)}</dd></div>)}
      {manualParts.map((part, index) => <div key={`manual-${index}`}><dt>Без склада · {part.name}</dt><dd>{money(part.cost)}</dd></div>)}
      {otherManualCents > 0 && <div><dt>Дополнительная себестоимость</dt><dd>{money((otherManualCents / 100).toFixed(2))}</dd></div>}
    </dl>
  </details>
}

export default function FinanceRepairBreakdown({data, onPage}: {
  data: Pick<RepairFinanceOverview, 'repairs' | 'summary'>
  onPage: (page: number) => void
}) {
  const {items, pagination} = data.repairs
  const {summary} = data
  return <section className="repair-panel repair-finance-operations finance-repairs" aria-labelledby="finance-repairs-title">
    <div className="repair-section-head"><h2 id="finance-repairs-title"><span className="finance-metric-icon"><Wrench size={17} aria-hidden="true"/></span> Выручка по ремонтам</h2></div>
    <p className="repair-supplier-note">Из выручки по заказу вычитаются детали и расчётная зарплата до распределяемых расходов. Итоговое начисление мастеру смотрите в разделе «Зарплаты». Общие расходы мастерской учтены в чистой прибыли за период.</p>
    {items.length > 0 ? <div className="repair-table-wrap">
      <table className="repair-data-table finance-repairs-table" aria-labelledby="finance-repairs-title">
        <thead><tr><th scope="col">Ремонт</th><th scope="col">Выручка</th><th scope="col">Себестоимость деталей</th><th scope="col">До распределения</th><th scope="col">Осталось с ремонта</th></tr></thead>
        <tbody>{items.map(row => <tr key={row.id}>
          <td className="finance-repair-order">
            {row.order_url ? <a href={row.order_url}>{row.description}</a> : <strong>{row.description}</strong>}
            <small>{[row.order_number && `№ ${row.order_number}`, dateLabel(row.date), row.employee].filter(Boolean).join(' · ')}</small>
            <RepairDetails row={row}/>
          </td>
          <td data-label="Выручка" className="finance-repair-revenue"><div><strong>{money(row.revenue)}</strong>
            {row.paid !== null && row.paid !== row.revenue && <small>Оплачено {money(row.paid)}</small>}
          </div></td>
          <td data-label="Себестоимость деталей" className="finance-repair-cost"><strong>{money(row.part_cost)}</strong></td>
          <td data-label="До распределения" className="finance-repair-salary"><strong>{money(row.master_salary)}</strong></td>
          <td data-label="Осталось с ремонта"><strong className={Number(row.workshop_profit) < 0 ? 'finance-repair-net finance-repair-loss' : 'finance-repair-net finance-repair-profit'}>{money(row.workshop_profit)}</strong></td>
        </tr>)}</tbody>
        <tfoot><tr>
          <td>Итого за период</td>
          <td data-label="Выручка">{money(summary.revenue)}</td>
          <td data-label="Себестоимость деталей">{money(summary.parts)}</td>
          <td data-label="До распределения">{money(summary.salary)}</td>
          <td data-label="Осталось с ремонтов">{money(summary.repair_profit)}</td>
        </tr></tfoot>
      </table>
    </div> : <div className="repair-empty"><Wrench size={23}/><h3>За период нет ремонтов в учёте</h3></div>}
    {pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы выручки по ремонтам">
      <button type="button" disabled={!pagination.has_previous} onClick={() => onPage(pagination.page - 1)}><ArrowLeft size={15}/> Назад</button>
      <span>Страница {pagination.page} из {pagination.total_pages}</span>
      <button type="button" disabled={!pagination.has_next} onClick={() => onPage(pagination.page + 1)}>Вперёд <ArrowRight size={15}/></button>
    </nav>}
  </section>
}
