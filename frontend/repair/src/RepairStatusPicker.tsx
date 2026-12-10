import {useEffect, useRef, useState, type CSSProperties} from 'react'
import {createPortal} from 'react-dom'
import {Check, ChevronDown, X} from 'lucide-react'
import {repairStatusColor, type StatusRow} from './useRepairStatusColor'

type Choice = {value: string; label: string; workflow_status_id?: string}

const fallbackColors: Record<string, string> = {
  accepted: '#5379bf', diagnostic: '#6373bf', approval: '#8c67b7',
  waiting_part: '#b9802c', repair: '#2979ad', ready: '#27865c',
  issued: '#58788b', canceled: '#b8525b',
}

export default function RepairStatusPicker({status, label, choices, statuses, pending, onChoose}: {
  status: string; label: string; choices: Choice[]; statuses: StatusRow[];
  pending: boolean; onChoose: (value: string) => void
}) {
  const [position, setPosition] = useState<{top: number; left: number; width: number} | null>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const currentColor = repairStatusColor(statuses, status, label) || fallbackColors[status] || '#64748b'

  useEffect(() => {
    if (!position) return
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()
    const close = () => setPosition(null)
    window.addEventListener('scroll', close, true)
    window.addEventListener('resize', close)
    return () => {window.removeEventListener('scroll', close, true); window.removeEventListener('resize', close)}
  }, [position])

  function toggle() {
    if (pending || !choices.length) return
    if (position) {setPosition(null); return}
    const rect = triggerRef.current?.getBoundingClientRect()
    if (!rect) return
    const width = Math.min(292, window.innerWidth - 24)
    const height = Math.min(390, choices.length * 48 + 75)
    setPosition({
      width,
      left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)),
      top: rect.bottom + height + 12 <= window.innerHeight ? rect.bottom + 7 : Math.max(12, rect.top - height - 7),
    })
  }

  function close(restoreFocus = true) {
    setPosition(null)
    if (restoreFocus) triggerRef.current?.focus()
  }

  function handleMenuKey(event: React.KeyboardEvent<HTMLDivElement>) {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') || [])
    const index = items.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'Escape') {event.preventDefault(); close(); return}
    if (event.key === 'Tab') {close(false); return}
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
        : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
      items[next]?.focus()
    }
  }

  return <>
    <button ref={triggerRef} id="repair-status-trigger" type="button"
      className={`repair-status-picker-trigger repair-status-control${pending ? ' is-saving' : ''}`}
      style={{'--repair-status-color': currentColor} as CSSProperties}
      aria-haspopup={choices.length ? 'menu' : undefined} aria-expanded={Boolean(position)}
      aria-controls={position ? 'repair-status-picker-menu' : undefined}
      aria-label={`Статус: ${label}${choices.length ? '. Выбрать следующий статус' : ''}`}
      disabled={pending || !choices.length} onClick={toggle}>
      <i className="repair-status-control-dot" aria-hidden="true"/>
      <span>{label}</span>{pending && <small>Сохраняем…</small>}
      {choices.length > 0 && <ChevronDown size={15} aria-hidden="true"/>}
    </button>
    {position && createPortal(<>
      <div className="repair-status-picker-backdrop" onPointerDown={() => close(false)}/>
      <div ref={menuRef} id="repair-status-picker-menu" className="repair-status-picker-menu" role="menu"
        aria-label="Доступные статусы ремонта" style={position} onKeyDown={handleMenuKey}>
        <div className="repair-status-picker-heading">Сейчас <span>{label}</span></div>
        {choices.map(choice => {
          const color = repairStatusColor(statuses, choice.value, choice.label, choice.workflow_status_id)
            || fallbackColors[choice.value] || '#64748b'
          const isCancel = choice.value === 'canceled'
          return <button type="button" role="menuitem" key={choice.workflow_status_id || choice.value}
            className={isCancel ? 'is-cancel' : undefined}
            aria-label={isCancel ? 'Отменить ремонт. Потребуется подтверждение' : undefined}
            style={{'--repair-status-color': color} as CSSProperties}
            onClick={() => {close(false); onChoose(choice.workflow_status_id || choice.value)}}>
            <i aria-hidden="true"/><span>{isCancel ? 'Отменить ремонт' : choice.label}</span>
            {isCancel ? <X size={15} aria-hidden="true"/> : <Check size={15} aria-hidden="true"/>}
          </button>
        })}
      </div>
    </>, document.body)}
  </>
}
