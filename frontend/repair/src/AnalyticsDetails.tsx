import {Boxes, Clock3, Truck, Users} from 'lucide-react'
import type {RepairAnalytics} from './api'

const money = new Intl.NumberFormat('ru-RU', {style: 'currency', currency: 'BYN', currencyDisplay: 'code'})
const number = new Intl.NumberFormat('ru-RU')

export default function AnalyticsDetails({data}: {data: RepairAnalytics}) {
  const largestDuration = Math.max(1, ...data.status_durations.map(row => row.hours))
  return <>
    <section className="repair-panel repair-analytics-panel" aria-labelledby="analytics-status-time">
      <h2 id="analytics-status-time"><Clock3 aria-hidden="true"/> Где проходит время</h2>
      <p>По истории {number.format(data.history_sample)} заказов с готовностью за выбранный период</p>
      <ul className="analytics-duration-list">
        {data.status_durations.map(row => <li key={row.code}>
          <div><strong>{row.label}</strong><span>{row.samples ? row.duration.replace('.', ',') : 'Нет данных'}</span></div>
          <div className="analytics-duration-track" aria-hidden="true">
            <span style={{width: `${row.hours / largestDuration * 100}%`}}/>
          </div>
          <small>{number.format(row.samples)} завершённых интервалов</small>
        </li>)}
      </ul>
    </section>

    <section className="repair-panel repair-analytics-panel" aria-labelledby="analytics-masters">
      <h2 id="analytics-masters"><Users aria-hidden="true"/> Эффективность мастеров</h2>
      <p>Выданные заказы и начисления за выбранный период</p>
      {data.masters.length ? <div className="repair-table-wrap">
        <table className="repair-data-table analytics-details-table" aria-labelledby="analytics-masters">
          <thead><tr><th scope="col">Мастер</th><th scope="col">Выдано</th><th scope="col">Плановая нагрузка</th>
            <th scope="col">До готовности в среднем</th><th scope="col">Гарантийные</th><th scope="col">По ремонтам до распределения</th></tr></thead>
          <tbody>{data.masters.map(row => <tr key={row.id}>
            <td data-label="Мастер"><strong>{row.name}</strong></td>
            <td data-label="Выдано">{number.format(row.issued)}</td>
            <td data-label="Плановая нагрузка">{number.format(row.planned_minutes)} мин.</td>
            <td data-label="До готовности в среднем">{row.ready_average.replace('.', ',')}</td>
            <td data-label="Гарантийные">{number.format(row.warranty)}</td>
            <td data-label="По ремонтам до распределения"><strong>{money.format(Number(row.salary))}</strong></td>
          </tr>)}</tbody>
        </table>
      </div> : <p className="repair-analytics-empty">За выбранный период данных по мастерам нет.</p>}
    </section>

    <div className="repair-analytics-grid">
      <section className="repair-panel repair-analytics-panel" aria-labelledby="analytics-purchases">
        <h2 id="analytics-purchases"><Truck aria-hidden="true"/> Поставщики и закупки</h2>
        <p>Поступления за выбранный период</p>
        {data.suppliers.length ? <ul className="repair-analytics-list analytics-purchase-list">
          {data.suppliers.map((row, index) => <li key={index}>
            <span><strong>{row.name || 'Поставщик не указан'}</strong>
              <small>Поступлений · {number.format(row.receipts)} · Деталей · {number.format(row.parts)}</small>
              <small>Гарантийных обращений · {number.format(row.warranties)}</small>
            </span>
            <strong>{money.format(Number(row.purchased))}</strong>
          </li>)}
        </ul> : <p className="repair-analytics-empty">За выбранный период поступлений нет.</p>}
      </section>
      <section className="repair-panel repair-analytics-panel" aria-labelledby="analytics-stock">
        <h2 id="analytics-stock"><Boxes aria-hidden="true"/> Склад сейчас</h2>
        <dl className="repair-analytics-breakdown">
          <div><dt>Деталей в наличии</dt><dd>{number.format(data.stock.stock_count)}</dd></div>
          <div><dt>Себестоимость остатка</dt><dd>{money.format(Number(data.stock.stock_value))}</dd></div>
          <div><dt>Закуплено за период</dt><dd>{money.format(Number(data.stock.purchased))}</dd></div>
          <div><dt>Открытые гарантии поставщиков</dt><dd>{number.format(data.stock.open_warranties)}</dd></div>
        </dl>
      </section>
    </div>
  </>
}
