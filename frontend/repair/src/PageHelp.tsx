import {useId, useRef, useState, type ReactNode} from 'react'
import {ChevronDown, CircleHelp} from 'lucide-react'

function readFlag(key: string) {
  try { return localStorage.getItem(key) === '1' } catch { return false }
}

function writeFlag(key: string, value: boolean) {
  try {
    if (value) localStorage.setItem(key, '1')
    else localStorage.removeItem(key)
  } catch { /* The controls still work for the current visit. */ }
}

export default function PageHelp({topic, children}: {topic: string; children: ReactNode}) {
  const account = document.getElementById('root')?.dataset.helpAccount
  const prefix = `tehsfera:repair:help:${account}`
  const disabledKey = `${prefix}:disabled`
  const seenKey = `${prefix}:seen:${topic}`
  const [disabled, setDisabled] = useState(() => Boolean(account && readFlag(disabledKey)))
  const [open, setOpen] = useState(() => !disabled && !(account && readFlag(seenKey)))
  const toggle = useRef<HTMLButtonElement>(null)
  const id = useId()

  function dismiss() {
    if (account) writeFlag(seenKey, true)
    setOpen(false)
    toggle.current?.focus()
  }

  function changeAutomaticHelp() {
    if (account) writeFlag(disabledKey, !disabled)
    setDisabled(!disabled)
    if (disabled) {
      if (account) writeFlag(seenKey, false)
    } else {
      setOpen(false)
      toggle.current?.focus()
    }
  }

  return <aside className="repair-page-help" aria-label="Подсказка по разделу">
    <button ref={toggle} type="button" className="repair-help-toggle" aria-expanded={open}
      aria-controls={id} onClick={() => open ? dismiss() : setOpen(true)}>
      <CircleHelp size={16} aria-hidden="true"/> Как это работает? <ChevronDown size={14} aria-hidden="true"/>
    </button>
    <div id={id} hidden={!open} className="repair-help-body">
      {children}
      <div className="repair-help-actions">
        <button type="button" onClick={dismiss}>Понятно</button>
        <button type="button" onClick={changeAutomaticHelp}>
          {disabled ? 'Включить автопоказ подсказок' : 'Отключить автопоказ подсказок'}
        </button>
      </div>
    </div>
  </aside>
}
