import {type RepairOrderDetail} from './api'
import {Box, Wrench} from 'lucide-react'

export default function RepairSummary({order}: {order: RepairOrderDetail}) {
  const completed = order.status === 'ready' || order.status === 'issued'
  const manualParts = order.manual_parts || []
  const logs = order.work_log.filter(log => !log.price_item_id)
  return <section className="repair-panel repair-summary" aria-label={completed ? 'Выполненный ремонт' : 'Работы и запчасти'}>
    <div className="repair-summary-header repair-detail-section-title"><span className="repair-heading-icon"><Wrench size={19}/></span><h2>{completed ? 'Выполненный ремонт' : 'Работы и запчасти'}</h2></div>
    <div className="repair-summary-section"><h3><Wrench size={15}/>Работы</h3>
      {order.works.length > 0 && order.work_details_visible && <div className="repair-work-columns" aria-hidden="true"><span>Работа</span><span>Количество × цена</span><span>Сумма</span></div>}
      {order.works.length ? <ul className="repair-summary-list repair-work-lines">{order.works.map((work, index) => <li className="repair-work-row" key={work.id ?? index}>
        <div><strong>{work.name}</strong>{work.comment && <small>{work.comment}</small>}{order.work_log.filter(log => work.id && log.price_item_id === work.id).map(log => <small key={log.id}>{log.description} · {log.author}</small>)}</div>
        {order.work_details_visible && <><span className="repair-work-quantity">{work.quantity} × {work.unit_price}</span><strong className="repair-work-amount">{work.total} {order.pricing.currency}</strong></>}
      </li>)}</ul> : <p>Работы пока не добавлены.</p>}
      {logs.length > 0 && <ul className="repair-summary-results">{logs.map(log => <li key={log.id}>{log.description}<small>{log.author} · {new Intl.DateTimeFormat('ru-RU', {timeZone: order.timezone, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'}).format(new Date(log.created_at))}</small></li>)}</ul>}
      {order.completion_result && !order.work_log.some(log => log.description === order.completion_result?.description && log.author === order.completion_result.author) && <p>{order.completion_result.description}</p>}
    </div>
    <div className="repair-summary-section"><h3><Box size={15}/>Использованные запчасти</h3>
      {!order.parts_visible ? <p>Сведения о запчастях недоступны.</p> : order.parts.length || manualParts.length ? <ul className="repair-summary-list">{order.parts.map((part, index) => <li key={`${part.name}-${index}`}><strong>{part.name}</strong><span>{part.quantity} шт.</span></li>)}{manualParts.map((part, index) => <li key={`manual-${index}`}><strong>{part.name}</strong><span>Без склада · {part.cost.replace('.', ',')} {order.pricing.currency}</span></li>)}</ul> : <p>Запчасти не устанавливались.</p>}
    </div>
    {completed && order.pricing.final_price_visible && <div className="repair-summary-total"><span>Итоговая стоимость</span><strong>{order.pricing.final_price === null ? 'Не подтверждена' : `${order.pricing.final_price} ${order.pricing.currency}`}</strong></div>}
  </section>
}
