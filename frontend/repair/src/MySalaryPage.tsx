import {useEffect, useState} from 'react'
import {Wallet} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import PageHelp from './PageHelp'

type Pagination = {page: number; total_pages: number; total: number; has_next: boolean; has_previous: boolean}
type Period = {id: number; start_date: string; end_date: string; status: string; status_label: string}
type Payment = {date: string; amount: string; comment: string}
type Summary = {
  employee_name: string; period_filter: {start: string; end: string};
  period_accrued: string; period_paid: string; total_accrued: string; total_paid: string; current_debt: string; settlement?: {label: string; amount: string};
  periods: {items: Period[]; pagination: Pagination}; payments: {items: Payment[]; pagination: Pagination};
  payment_note: string
}
type Detail = {period: Period; source: 'preview' | 'snapshot'; accrued: string;
  repairs: {items: {date: string; description: string; salary_amount: string}[]; pagination: Pagination}}

const money = (value: string) => `${Number(value).toLocaleString('ru-RU', {minimumFractionDigits: 2, maximumFractionDigits: 2})} BYN`
const date = (value: string) => new Date(`${value}T12:00:00`).toLocaleDateString('ru-RU')

async function getJson<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {credentials: 'same-origin', signal, headers: {'Accept': 'application/json'}})
  if (!response.ok) {
    const detail = await response.json().catch(() => null) as {error?: string} | null
    throw new Error(detail?.error || (response.status === 403 ? 'Доступ к зарплате запрещён.' : 'Не удалось загрузить данные зарплаты.'))
  }
  return response.json() as Promise<T>
}

function Pager({value, onChange}: {value: Pagination; onChange: (page: number) => void}) {
  return value.total_pages > 1 ? <div className="repair-pagination repair-payroll-pagination">
    <button type="button" disabled={!value.has_previous} onClick={() => onChange(value.page - 1)}>Назад</button>
    <span>{value.page} / {value.total_pages}</span>
    <button type="button" disabled={!value.has_next} onClick={() => onChange(value.page + 1)}>Далее</button>
  </div> : null
}

export default function MySalaryPage({apiUrl}: {apiUrl: string}) {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [error, setError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [periodPage, setPeriodPage] = useState(1)
  const [paymentPage, setPaymentPage] = useState(1)
  const [repairPage, setRepairPage] = useState(1)
  const [selected, setSelected] = useState<number | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    url.searchParams.set('periods_page', String(periodPage))
    url.searchParams.set('payments_page', String(paymentPage))
    getJson<Summary>(url.toString(), controller.signal).then(data => {setSummary(data); setError('')})
      .catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [apiUrl, periodPage, paymentPage])

  useEffect(() => {
    if (selected === null) return
    const controller = new AbortController()
    const url = new URL(`periods/${selected}/`, new URL(apiUrl, window.location.origin))
    url.searchParams.set('repairs_page', String(repairPage))
    getJson<Detail>(url.toString(), controller.signal).then(data => {setDetail(data); setDetailError('')})
      .catch(reason => {if (!controller.signal.aborted) setDetailError(reason.message)})
    return () => controller.abort()
  }, [apiUrl, selected, repairPage])

  return <div className="repair-payroll-page payroll-workspace personal-payroll">
    <WorkspaceHeader icon={Wallet} title="Моя зарплата" description="Личные начисления и выплаты"/>
    {error && <section className="repair-panel repair-error" role="alert">{error}</section>}
    {!summary && !error && <section className="repair-panel" role="status">Загружаем зарплату…</section>}
    {summary && <>
      <PageHelp topic="my-salary">
        <p><strong>По ремонтам до распределения</strong> — сумма по выданным ремонтам без учёта распределяемых расходов. Итоговое начисление показано в расчётном периоде. <strong>Выплачено за текущий месяц</strong> — сколько вам выплатили за это время, в том числе за прошлые периоды.</p>
        <p><strong>Текущий долг за всё время</strong> — сколько мастерской осталось вам выплатить с учётом всех начислений и выплат.</p>
        <p>Например, если на начало месяца долга не было, а за месяц вам начислили 300 BYN и выплатили 200 BYN, осталось получить <strong>100 BYN</strong>.</p>
      </PageHelp>
      <div className="repair-payroll-metrics" aria-label="Показатели моей зарплаты">
        <div><small>По ремонтам до распределения</small><strong>{money(summary.period_accrued)}</strong></div>
        <div><small>Выплачено за текущий месяц</small><strong>{money(summary.period_paid)}</strong></div>
        <div><small>{summary.settlement?.label || "Текущий баланс"}</small><strong>{money(summary.settlement?.amount || summary.current_debt)}</strong></div>
      </div>
      <section className="repair-panel repair-payroll-panel"><div className="repair-payroll-head"><div><span className="repair-eyebrow">ПЕРИОДЫ</span><h2>Расчётные периоды</h2></div></div>
        {summary.periods.items.length ? <div className="repair-payroll-periods">{summary.periods.items.map(period =>
          <button key={period.id} type="button" className={`repair-payroll-period${selected === period.id ? ' is-selected' : ''}`}
            onClick={() => {setSelected(period.id); setRepairPage(1); setDetail(null)}}>
            <strong>{date(period.start_date)} — {date(period.end_date)}</strong><span>{period.status_label}</span>
          </button>)}</div> : <p className="repair-payroll-empty">Расчётных периодов пока нет.</p>}
        <Pager value={summary.periods.pagination} onChange={setPeriodPage}/>
      </section>
      {selected !== null && <section className="repair-panel repair-payroll-panel">
        {detailError && <p role="alert" className="repair-payroll-error">{detailError}</p>}
        {!detail && !detailError && <p role="status">Загружаем детализацию…</p>}
        {detail && <><h2>Ремонты за {date(detail.period.start_date)} — {date(detail.period.end_date)}</h2>
          <p className="repair-payroll-note">{detail.source === 'snapshot' ? 'Закрытый период: сохранённые снимки начислений.' : 'Открытый период: предварительный расчёт.'} Начислено: {money(detail.accrued)}</p>
          {detail.repairs.items.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Дата</th><th>Ремонт</th><th>Начислено</th></tr></thead><tbody>
            {detail.repairs.items.map((row, index) => <tr key={`${row.date}-${index}`}><td data-label="Дата">{date(row.date)}</td><td data-label="Ремонт">{row.description}</td><td data-label="Начислено">{money(row.salary_amount)}</td></tr>)}
          </tbody></table></div> : <p className="repair-payroll-empty">Ремонтов в этом периоде нет.</p>}
          <Pager value={detail.repairs.pagination} onChange={setRepairPage}/></>}
      </section>}
      <section className="repair-panel repair-payroll-panel"><h2>История выплат</h2>
        {summary.payments.items.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Дата</th><th>Сумма</th><th>Комментарий</th></tr></thead><tbody>
          {summary.payments.items.map((row, index) => <tr key={`${row.date}-${index}`}><td data-label="Дата">{date(row.date)}</td><td data-label="Сумма">{money(row.amount)}</td><td data-label="Комментарий">{row.comment || '—'}</td></tr>)}
        </tbody></table></div> : <p className="repair-payroll-empty">Выплат пока нет.</p>}
        <Pager value={summary.payments.pagination} onChange={setPaymentPage}/>
      </section>
    </>}
  </div>
}
