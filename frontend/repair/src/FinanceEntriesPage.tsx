import {useEffect, useState, type FormEvent} from 'react'
import {ArrowLeft, ArrowRight, Search} from 'lucide-react'
import {loadFinanceEntries, type FinanceEntryKind, type FinanceEntryList} from './api'
import FinanceEntryModal from './FinanceEntryModal'

type Props = {apiUrl: string; csrfToken: string}
const money = (value: string) => `${value.replace('.', ',')} BYN`
const dateLabel = (value: string) => value.split('-').reverse().join('.')

export default function FinanceEntriesPage({apiUrl, csrfToken}: Props) {
  const [kind, setKind] = useState<FinanceEntryKind>('expense')
  const [query, setQuery] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [filters, setFilters] = useState({q: '', from: '', to: '', page: 1})
  const [data, setData] = useState<FinanceEntryList | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [modal, setModal] = useState<{kind: FinanceEntryKind; id?: number} | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams({kind, q: filters.q, from: filters.from, to: filters.to, page: String(filters.page)})
    setData(null); setError('')
    loadFinanceEntries(`${apiUrl}entries/?${params}`, controller.signal).then(setData).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить записи.')
    })
    return () => controller.abort()
  }, [apiUrl, kind, filters, retry])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setFilters({q: query.trim(), from, to, page: 1})
  }
  function selectKind(value: FinanceEntryKind) {
    setKind(value); setFilters(current => ({...current, page: 1}))
  }
  const heading = kind === 'expense' ? 'Расходы' : 'Прочие доходы'
  return <div className="repair-finance-page repair-finance-entries-page">
    <div className="repair-heading"><span className="repair-eyebrow">CRM РЕМОНТА ТЕХНИКИ · УЧЁТ</span><h1>Доходы и расходы</h1><p>Операции мастерской, доступные для управления.</p></div>
    <div className="repair-finance-entry-tabs" role="tablist" aria-label="Тип записей">
      <button type="button" role="tab" aria-selected={kind === 'expense'} className={kind === 'expense' ? 'is-active' : ''} onClick={() => selectKind('expense')}>Расходы</button>
      <button type="button" role="tab" aria-selected={kind === 'income'} className={kind === 'income' ? 'is-active' : ''} onClick={() => selectKind('income')}>Прочие доходы</button>
    </div>
    <form className="repair-panel repair-finance-entry-filters" onSubmit={submit} aria-label="Поиск записей">
      <label>Поиск<input type="search" value={query} maxLength={120} placeholder="Описание или комментарий" onChange={event => setQuery(event.target.value)}/></label>
      <label>С<input type="date" value={from} onChange={event => setFrom(event.target.value)}/></label>
      <label>По<input type="date" value={to} min={from || undefined} onChange={event => setTo(event.target.value)}/></label>
      <button type="submit"><Search size={15}/> Найти</button>
    </form>
    {data?.can_create && <div className="repair-finance-actions"><button type="button" onClick={() => setModal({kind})}>Добавить {kind === 'expense' ? 'расход' : 'доход'}</button></div>}
    {!data && !error && <section className="repair-panel" role="status">Загружаем записи…</section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось загрузить записи</h2><p>{error}</p><button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></section>}
    {data && <section className="repair-panel repair-finance-operations"><div className="repair-section-head"><div><span className="repair-panel-kicker">УЧЁТНЫЕ ЗАПИСИ</span><h2>{heading}: {data.pagination.total}</h2></div></div>
      {data.entries.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Дата</th><th>Описание</th><th>Категория</th><th>Сумма</th><th>Действие</th></tr></thead><tbody>{data.entries.map(row => <tr key={`${row.kind}-${row.id}`}><td data-label="Дата">{dateLabel(row.date)}</td><td data-label="Описание"><strong>{row.description}</strong>{row.comment && <small>{row.comment}</small>}</td><td data-label="Категория">{row.category_name}</td><td data-label="Сумма">{money(row.amount)}</td><td data-label="Действие"><button className="repair-finance-edit" type="button" onClick={() => setModal({kind: row.kind, id: row.id})}>Редактировать</button></td></tr>)}</tbody></table></div> : <div className="repair-empty"><h3>Записей нет</h3><p>Измените фильтры или добавьте новую запись.</p></div>}
      {data.pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы записей"><button type="button" disabled={!data.pagination.has_previous} onClick={() => setFilters(current => ({...current, page: current.page - 1}))}><ArrowLeft size={15}/> Назад</button><span>Страница {data.pagination.page} из {data.pagination.total_pages}</span><button type="button" disabled={!data.pagination.has_next} onClick={() => setFilters(current => ({...current, page: current.page + 1}))}>Вперёд <ArrowRight size={15}/></button></nav>}
    </section>}
    {modal && <FinanceEntryModal kind={modal.kind} entryId={modal.id} apiUrl={apiUrl} csrfToken={csrfToken} onClose={() => setModal(null)} onSaved={() => {setModal(null); setRetry(value => value + 1)}}/>}
  </div>
}
