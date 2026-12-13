import {Zap,ArrowLeft} from 'lucide-react'
import type {RepairOrderDetail} from './api'
import OrderEditActions from './OrderEditActions'
import OrderFinancePanel from './OrderFinancePanel'
export default function QuickRepairCard({order,csrfToken,listUrl,onChanged}:{order:RepairOrderDetail;csrfToken:string;listUrl:string;onChanged:()=>void}) {
  return <div className="quick-repair-card"><div className="repair-detail-actions"><a className="repair-action" href={listUrl}><ArrowLeft size={15}/> К ремонтам</a><OrderEditActions order={order} csrfToken={csrfToken} listUrl={listUrl} onChanged={onChanged}/></div>
    <header className="repair-panel"><span className="quick-repair-mark"><Zap size={14}/> Быстрый ремонт</span><h1>Заказ №{order.number}</h1><p>{order.status_label}{order.annulled?' · Аннулирован':''}</p></header>
    <div className="planning-detail-grid"><section><h3>Выполненная работа</h3><p>{order.issue_description}</p>{order.quick_service_name && <p>Сервис: <strong>{order.quick_service_name}</strong></p>}<p>Исполнитель: <strong>{order.assignee || '—'}</strong></p><p>Выполнен: {order.issued_at ? new Date(order.issued_at).toLocaleDateString('ru-BY',{timeZone:order.timezone}) : '—'}</p>{order.internal_note && <p>{order.internal_note}</p>}{order.manual_parts.length>0 && <><h3>Ручные затраты</h3>{order.manual_parts.map((row,index)=><p key={index}>{row.name}: {row.cost} BYN</p>)}</>}</section><section><OrderFinancePanel order={order} csrfToken={csrfToken} onChanged={onChanged}/></section></div>
    <section className="repair-panel"><h2>История ремонта</h2>{order.history.map((row,index)=><div className="quick-repair-history" key={index}><small>{new Date(row.created_at).toLocaleString('ru-BY',{timeZone:order.timezone})} · {row.author || 'Система'}</small><p>{row.description}</p></div>)}</section>
  </div>
}
