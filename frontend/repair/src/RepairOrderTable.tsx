import {type CSSProperties, type MouseEvent} from 'react'
import {ArrowRight, UserRound} from 'lucide-react'
import {type RepairDashboard, type RepairOrderRow} from './api'
import OrderStatusCell from './OrderStatusCell'

type TableOrder = (RepairOrderRow | RepairDashboard['recent_orders'][number]) & {is_quick?:boolean}

function isActionRow(order: TableOrder): order is RepairOrderRow {
  return 'allowed_statuses' in order
}

function acceptedDate(value: string, zone: string) {
  return new Intl.DateTimeFormat('ru-RU', {
    timeZone: zone, day: '2-digit', month: 'short', year: 'numeric',
  }).format(new Date(value))
}

function openOrderFromRow(event: MouseEvent<HTMLTableRowElement>, url: string) {
  if (event.defaultPrevented || event.button !== 0 || event.altKey || event.shiftKey) return
  const target = event.target
  if (target instanceof Element && target.closest('a, button, input, select, textarea, label, summary, [role="button"], [role="link"], [contenteditable="true"], .repair-order-status-cell')) return
  const selection = window.getSelection()
  if (selection && !selection.isCollapsed && (
    event.currentTarget.contains(selection.anchorNode) || event.currentTarget.contains(selection.focusNode)
  )) return
  if (event.ctrlKey || event.metaKey) window.open(url, '_blank', 'noopener,noreferrer')
  else window.location.assign(url)
}

export default function RepairOrderTable({orders, timezone, csrfToken, onChanged, back}: {
  orders: TableOrder[]; timezone: string; csrfToken?: string
  onChanged?: () => Promise<void>; back?: string
}) {
  return <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr>
    <th>Устройство / заказ</th><th>Клиент</th><th>Исполнитель</th><th>Статус</th><th>Принят</th>
    <th><span className="repair-visually-hidden">Открыть</span></th>
  </tr></thead><tbody>{orders.map(order => {
    const detailUrl = `${order.react_url}${back ? `?back=${encodeURIComponent(back)}` : ''}`
    const colorStyle = {'--repair-status-color': order.status_color || '#64748b'} as CSSProperties
    return <tr key={order.id} className="repair-order-clickable-row" style={colorStyle} onClick={event => openOrderFromRow(event, detailUrl)}>
      <td data-label="Устройство"><div className="repair-order-device-head">
        <strong className="repair-order-device" title={order.device || undefined}>{order.device || 'Устройство не указано'}</strong>{order.is_quick && <span className="quick-repair-mark">⚡ Быстрый</span>}
        <a className="repair-order-number" href={detailUrl}>№ {order.number}</a>
      </div><span className="repair-issue" title={order.issue_description || undefined}>{order.issue_description || 'Неисправность не указана'}</span></td>
      <td data-label="Клиент" className="repair-order-client">{order.client || (order.is_quick ? '—' : 'Клиент не указан')}</td>
      <td data-label="Исполнитель" className="repair-order-assignee"><span className="repair-order-assignee-wrap"><UserRound size={14} aria-hidden="true"/>{order.assignee || 'Не назначен'}</span></td>
      <td data-label="Статус">{isActionRow(order) && csrfToken && onChanged
        ? <OrderStatusCell order={order} csrfToken={csrfToken} onChanged={onChanged}/>
        : <span className="repair-order-status-cell" style={colorStyle}><span className="repair-order-status-chip is-static"><i aria-hidden="true"/><span>{order.status_label}</span></span></span>}</td>
      <td data-label="Принят" className="repair-order-date">{acceptedDate(order.accepted_at, timezone)}</td>
      <td className="repair-row-go"><a href={detailUrl} aria-label={`Открыть заказ № ${order.number}`}><ArrowRight size={16}/></a></td>
    </tr>
  })}</tbody></table></div>
}
