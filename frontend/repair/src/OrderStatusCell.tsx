import {useEffect, useRef, useState, type CSSProperties} from 'react'
import {createPortal} from 'react-dom'
import {ChevronDown} from 'lucide-react'
import {postOrderAction, type RepairOrderRow} from './api'

type Choice = RepairOrderRow['allowed_statuses'][number]
type Attempt = {target: string; revision: number; key: string}

export default function OrderStatusCell({order, csrfToken, onChanged}: {
  order: RepairOrderRow; csrfToken: string; onChanged: () => Promise<void>
}) {
  const [menu, setMenu] = useState<{left: number; top: number} | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<Choice | null>(null)
  const busy = useRef(false)
  const attempt = useRef<Attempt | null>(null)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menu) return
    menuRef.current?.querySelector<HTMLButtonElement>('button')?.focus()
    const close = () => setMenu(null)
    window.addEventListener('scroll', close, true)
    window.addEventListener('resize', close)
    return () => {window.removeEventListener('scroll', close, true); window.removeEventListener('resize', close)}
  }, [menu])

  function openMenu(button: HTMLButtonElement) {
    if (pending || !order.allowed_statuses.length) return
    if (menu) {setMenu(null); return}
    const rect = button.getBoundingClientRect()
    const estimatedHeight = Math.min(420, order.allowed_statuses.length * 40 + 12)
    setMenu({left: Math.max(12, Math.min(rect.left, window.innerWidth - 268)),
      top: rect.bottom + estimatedHeight + 12 <= window.innerHeight ? rect.bottom + 6 : Math.max(12, rect.top - estimatedHeight - 6)})
  }

  async function select(choice: Choice) {
    if (busy.current) return
    if (choice.value === 'ready' || choice.value === 'canceled') {
      const target = new URL(order.react_url, window.location.origin)
      target.searchParams.set('status_action', choice.value)
      target.searchParams.set('back', window.location.pathname + window.location.search)
      window.location.assign(target.pathname + target.search)
      return
    }
    busy.current = true
    setPending(true)
    setMenu(null)
    setError('')
    const target = choice.workflow_status_id || choice.value
    if (!attempt.current || attempt.current.target !== target || attempt.current.revision !== order.workflow_revision) {
      attempt.current = {target, revision: order.workflow_revision, key: crypto.randomUUID()}
    }
    try {
      await postOrderAction(order.status_action_url, 'status', choice.value, csrfToken, {
        operation_key: attempt.current.key,
        workflow_revision: String(attempt.current.revision),
        ...(choice.workflow_status_id ? {workflow_status_id: choice.workflow_status_id} : {}),
      })
      attempt.current = null
      setPreview(choice)
      try {
        await onChanged()
        setPreview(null)
      } catch {
        setError('Статус сохранён, но список не обновился. Обновите его для актуальных данных.')
      }
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'Не удалось изменить статус.'
      if (!message.startsWith('Нет соединения с сервером')) attempt.current = null
      setPreview(null)
      setError(message)
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  const color = preview?.color || order.status_color || '#64748b'
  const label = preview?.label || order.status_label
  const colorStyle = {'--repair-status-color': color} as CSSProperties
  const chip = <><i aria-hidden="true"/><span>{label}</span>{pending && <span className="repair-status-saving">Сохраняем…</span>}{!pending && order.allowed_statuses.length > 0 && <ChevronDown size={13} aria-hidden="true"/>}</>
  return <div className="repair-order-status-cell" style={colorStyle}>
    {order.allowed_statuses.length ? <button type="button" className="repair-order-status-chip" aria-haspopup="menu" aria-expanded={!!menu}
      aria-label={`Статус заказа № ${order.number}: ${label}. Выбрать следующий статус`} title={label} disabled={pending}
      onClick={event => openMenu(event.currentTarget)}>{chip}</button> : <span className="repair-order-status-chip is-static">{chip}</span>}
    {order.status === 'ready' && <a className="repair-order-issue-link" href={order.react_url}>Выдача в карточке</a>}
    {error && <p className="repair-order-status-error" role="alert">{error}</p>}
    {menu && createPortal(<><div className="repair-order-status-backdrop" onMouseDown={() => setMenu(null)}/>
      <div ref={menuRef} className="repair-order-status-menu" role="menu" aria-label={`Следующий статус заказа № ${order.number}`}
        style={{left: menu.left, top: menu.top}} onKeyDown={event => {if (event.key === 'Escape') setMenu(null)}}>
        {order.allowed_statuses.map(choice => <button type="button" role="menuitem" key={choice.workflow_status_id || choice.value}
          className={choice.value === 'canceled' ? 'is-cancel' : undefined}
          style={{'--repair-status-color': choice.color || '#64748b'} as CSSProperties}
          onClick={() => void select(choice)}><i aria-hidden="true"/>{choice.value === 'canceled' ? 'Отменить ремонт' : choice.label}</button>)}
      </div></>, document.body)}
  </div>
}
