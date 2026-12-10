import {useState} from 'react'
import {Clock3} from 'lucide-react'
import type {RepairOrderDetail} from './api'

type Event = RepairOrderDetail['history'][number]
type Filter = 'all' | 'status' | 'actions'

function isStatusEvent(event: Event) {
  return event.type === 'status' || event.type === 'issue'
}

function eventTone(event: Event) {
  if (event.type === 'issue' || (event.type === 'status' && event.new_value === 'Готово к выдаче')) return 'is-success'
  if (event.type === 'status' && /^(Отменено|Отказ \/ отмена)$/.test(event.new_value)) return 'is-warning'
  return 'is-regular'
}

function dateTime(value: string, zone: string) {
  return new Intl.DateTimeFormat('ru-RU', {
    timeZone: zone, day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  }).format(new Date(value))
}

function eventCount(count: number) {
  const lastTwo = count % 100
  const last = count % 10
  const word = lastTwo >= 11 && lastTwo <= 14 ? 'событий' : last === 1 ? 'событие' : last >= 2 && last <= 4 ? 'события' : 'событий'
  return `${count} ${word}`
}

export default function RepairActivityPanel({history, timezone}: {history: Event[]; timezone: string}) {
  const [filter, setFilter] = useState<Filter>('all')
  const [expanded, setExpanded] = useState(false)
  const visible = history.filter(event => filter === 'all' || (filter === 'status') === isStatusEvent(event))
  const shown = expanded ? visible : visible.slice(0, 8)

  return <section className="repair-panel repair-activity-panel" aria-label="Ход ремонта">
    <div className="repair-activity-heading"><span className="repair-heading-icon"><Clock3 size={18}/></span><div><h2>Ход ремонта</h2><small>{eventCount(history.length)}</small></div></div>
    <div className="repair-activity-filters" role="group" aria-label="Фильтр событий">
      {([['all', 'Все'], ['status', 'Статусы'], ['actions', 'Действия']] as const).map(([value, label]) =>
        <button key={value} type="button" className={filter === value ? 'is-active' : ''} aria-pressed={filter === value}
          onClick={() => {setFilter(value); setExpanded(false)}}>{label}</button>)}
    </div>
    {shown.length ? <ol className="repair-activity-list">{shown.map((event, index) =>
      <li className={eventTone(event)} key={`${event.created_at}-${event.type}-${index}`}>
        <strong>{event.description}</strong>
        {(event.old_value || event.new_value) && <span>{[event.workflow_from_name || event.old_value, event.workflow_to_name || event.new_value].filter(Boolean).join(' → ')}</span>}
        <time dateTime={event.created_at}>{dateTime(event.created_at, timezone)}{event.author ? ` · ${event.author}` : ''}</time>
      </li>)}</ol> : <p className="repair-activity-empty">{history.length ? 'Нет событий этого типа.' : 'Событий ремонта пока нет.'}</p>}
    {visible.length > 8 && <button type="button" className="repair-activity-more" onClick={() => setExpanded(value => !value)}>
      {expanded ? 'Свернуть' : `Показать ещё ${visible.length - 8}`}
    </button>}
  </section>
}
