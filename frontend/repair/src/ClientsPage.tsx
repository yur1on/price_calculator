import {useEffect, useState} from 'react'
import {ArrowLeft, ArrowRight, Phone, Plus, Search, Users} from 'lucide-react'
import {loadClients, type RepairClients} from './api'
import ClientFormModal from './ClientFormModal'

type Props = {apiUrl: string; reactClientsUrl: string; tokenUrl: string; csrfToken: string; canWrite: boolean}

function dateTime(value: string | null, zone: string) {
  return value ? new Intl.DateTimeFormat('ru-RU', {timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric'}).format(new Date(value)) : '—'
}

function clientInitial(name: string) {
  return Array.from(name.trim())[0]?.toLocaleUpperCase('ru-RU') || 'К'
}

export default function ClientsPage({apiUrl, reactClientsUrl, tokenUrl, csrfToken, canWrite}: Props) {
  const [data, setData] = useState<RepairClients | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [search, setSearch] = useState(window.location.search)
  const [showCreate, setShowCreate] = useState(false)
  const [created, setCreated] = useState<{name: string; react_url: string} | null>(null)
  const params = new URLSearchParams(search)

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    url.search = search
    loadClients(url.toString(), controller.signal).then(result => {setData(result); setError('')}).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить клиентов.')
    })
    return () => controller.abort()
  }, [apiUrl, search, retry])

  const pageUrl = (page: number) => {
    const next = new URLSearchParams(search)
    next.set('page', String(page))
    return `${reactClientsUrl}?${next.toString()}`
  }

  return <div className="repair-clients-page">
    <header className="repair-clients-head">
      <div className="repair-clients-intro">
        <span className="repair-clients-title-icon"><Users size={23} aria-hidden="true"/></span>
        <div className="repair-heading">
          <h1>Клиенты</h1>
          <p>Контакты и история обращений</p>
        </div>
      </div>
      {canWrite && <button className="repair-action repair-client-create" type="button" onClick={() => setShowCreate(true)}><Plus size={17} aria-hidden="true"/> Добавить клиента</button>}
    </header>
    {created && <p className="repair-client-success" role="status">Клиент создан. <a href={created.react_url}>Открыть карточку {created.name}</a></p>}
    {!data && !error && <section className="repair-panel repair-dashboard-message" role="status"><p>Загружаем клиентов…</p></section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось загрузить клиентов</h2><p>{error}</p><button type="button" onClick={() => {setError(''); setData(null); setRetry(value => value + 1)}}>Повторить</button></section>}
    {data && <>
      <section className="repair-panel repair-recent repair-orders-list repair-clients-list">
        <div className="repair-clients-toolbar">
          <div className="repair-clients-summary"><h2>{data.query ? 'Найдено' : 'Всего клиентов'} <strong>{data.pagination.total}</strong></h2><small>По {data.pagination.page_size} на странице</small></div>
          <form className="repair-clients-search" action={reactClientsUrl} method="get"><label className="repair-search-label"><span className="repair-visually-hidden">Поиск клиента</span><span className="repair-search-control"><Search size={17}/><input name="q" type="search" maxLength={160} defaultValue={data.query} placeholder="Поиск по имени или телефону"/></span></label><button className="repair-filter-submit" type="submit">Найти</button>{data.query && <a className="repair-clients-reset" href={reactClientsUrl}>Сбросить</a>}</form>
        </div>
          {data.clients.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Клиент</th><th>Телефон</th><th>Ремонтов</th><th>Последнее обращение</th><th><span className="repair-visually-hidden">Открыть</span></th></tr></thead><tbody>{data.clients.map(client => <tr key={client.id}><td data-label="Клиент"><a className="repair-client-identity" href={client.react_url}><span className="repair-client-avatar" data-tone={client.id % 4} aria-hidden="true">{clientInitial(client.name)}</span><span className="repair-client-name">{client.name}</span></a></td><td data-label="Телефон"><a className="repair-client-phone" href={`tel:${client.phone.replace(/[^\d+]/g, '')}`}><Phone size={13} aria-hidden="true"/><span>{client.phone}</span></a></td><td data-label="Ремонтов"><span className="repair-client-count" data-has-repairs={client.repairs_count > 0}>{client.repairs_count}</span></td><td data-label="Последнее обращение"><span className="repair-client-date">{dateTime(client.last_visit, data.timezone)}</span></td><td className="repair-row-go"><a href={client.react_url} aria-label={`Открыть клиента ${client.name}`}><ArrowRight size={16}/></a></td></tr>)}</tbody></table></div> : <div className="repair-empty repair-clients-empty"><Users size={22} aria-hidden="true"/><h3>Клиенты не найдены</h3><p>{params.has('q') ? 'Попробуйте изменить поисковый запрос.' : 'Клиенты появятся здесь после приёма заказа.'}</p></div>}
        {data.pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы клиентов">{data.pagination.has_previous ? <a href={pageUrl(data.pagination.page - 1)}><ArrowLeft size={15}/> Назад</a> : <span aria-disabled="true">Назад</span>}<span>Страница {data.pagination.page} из {data.pagination.total_pages}</span>{data.pagination.has_next ? <a href={pageUrl(data.pagination.page + 1)}>Вперёд <ArrowRight size={15}/></a> : <span aria-disabled="true">Вперёд</span>}</nav>}
      </section>
    </>}
    {showCreate && <ClientFormModal mode="create" apiUrl={apiUrl} tokenUrl={tokenUrl} csrfToken={csrfToken} onClose={() => setShowCreate(false)} onSaved={result => {setShowCreate(false); setCreated({name: result.name, react_url: result.react_url}); window.history.replaceState(window.history.state, '', reactClientsUrl); setSearch(''); setData(null); setRetry(value => value + 1)}}/>}
  </div>
}
