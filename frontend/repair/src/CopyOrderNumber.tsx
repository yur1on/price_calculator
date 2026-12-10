import {useEffect, useRef, useState} from 'react'
import {Check, Copy} from 'lucide-react'

export default function CopyOrderNumber({number}: {number: string}) {
  const [state, setState] = useState<'idle' | 'copied' | 'error'>('idle')
  const timer = useRef<number | null>(null)

  useEffect(() => () => {if (timer.current !== null) window.clearTimeout(timer.current)}, [])

  async function copy() {
    try {
      await navigator.clipboard.writeText(number)
      setState('copied')
    } catch {
      setState('error')
    }
    if (timer.current !== null) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setState('idle'), 2500)
  }

  const label = state === 'copied' ? 'Номер скопирован' : state === 'error' ? 'Не удалось скопировать номер' : 'Скопировать номер ремонта'
  return <button type="button" className={`repair-order-copy${state === 'copied' ? ' is-copied' : ''}`} aria-label={label} title={label} onClick={() => void copy()}>
    {state === 'copied' ? <Check size={14}/> : <Copy size={14}/>}
  </button>
}
