import {useEffect, useState} from 'react'
import {ArrowLeft, ArrowRight, BookOpen, Pencil, Plus, Search, Wrench} from 'lucide-react'
import {loadServices, type RepairService, type RepairServices, type ServiceFields} from './api'
import ServiceFormModal from './ServiceFormModal'

type Props = {apiUrl: string; reactUrl: string; tokenUrl: string; csrfToken: string}

export default function ServicesPage({apiUrl, reactUrl, tokenUrl, csrfToken}: Props) {
  const [data, setData] = useState<RepairServices | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [search, setSearch] = useState(window.location.search)
  const [editing, setEditing] = useState<RepairService | 'new' | null>(null)
  const [saved, setSaved] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    url.search = search
    loadServices(url.toString(), controller.signal).then(result => {setData(result); setError('')}).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить услуги.')
    })
    return () => controller.abort()
  }, [apiUrl, search, retry])

  const pageUrl = (page: number) => {
    const next = new URLSearchParams(search)
    next.set('page', String(page))
    return `${reactUrl}?${next.toString()}`
  }
  const initial: ServiceFields | undefined = editing && editing !== 'new' ? {
    name: editing.name, default_price: editing.default_price, description: editing.description,
    is_active: editing.is_active, sort_order: String(editing.sort_order),
  } : undefined

  const emptyCatalog = data?.pagination.total === 0 && !data.query
  const addService = (
    <button className="repair-action repair-client-create service-add" type="button" onClick={() => setEditing('new')}>
      <Plus size={16} aria-hidden="true"/> Добавить услугу
    </button>
  )

  return <div className="service-directory">
    <header className="service-directory-head">
      <div className="service-directory-intro">
        <span className="service-directory-icon"><Wrench size={23} aria-hidden="true"/></span>
        <div className="repair-heading">
          <h1>Услуги</h1>
          <p>Каталог работ и базовых цен</p>
        </div>
      </div>
      {!emptyCatalog && addService}
    </header>
    {saved && <p className="repair-client-success" role="status">{saved}</p>}
    {!data && !error && <section className="repair-panel repair-dashboard-message" role="status"><p>Загружаем услуги…</p></section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось загрузить услуги</h2><p>{error}</p><button type="button" onClick={() => {setError(''); setData(null); setRetry(value => value + 1)}}>Повторить</button></section>}
    {data && <section className="repair-panel repair-recent repair-services-list" aria-labelledby="services-catalog-title">
      <div className="service-directory-tools">
        <h2 id="services-catalog-title">{data.query ? 'Найдено' : 'Каталог работ'} <span>{data.pagination.total}</span></h2>
        <form className="repair-order-filters repair-service-filters" action={reactUrl} method="get">
          <label className="repair-search-label">
            <span className="repair-visually-hidden">Поиск по названию</span>
            <span className="repair-search-control">
              <Search size={16} aria-hidden="true"/>
              <input name="q" type="search" maxLength={160} defaultValue={data.query} placeholder="Название услуги"/>
            </span>
          </label>
          <label>
            <span className="repair-visually-hidden">Сортировка</span>
            <select name="sort" defaultValue={data.sort}>
              <option value="default">Порядок каталога</option>
              <option value="name">По названию</option>
              <option value="price_asc">Цена: по возрастанию</option>
              <option value="price_desc">Цена: по убыванию</option>
              <option value="newest">Недавно добавленные</option>
            </select>
          </label>
          <button className="repair-filter-submit" type="submit">Показать</button>
        </form>
      </div>
      {data.services.length ? (
        <div className="repair-table-wrap">
          <table className="repair-data-table">
            <thead><tr><th>Название</th><th>Базовая цена</th><th>Порядок</th><th>Статус</th><th><span className="repair-visually-hidden">Действие</span></th></tr></thead>
            <tbody>{data.services.map(service => (
              <tr key={service.id}>
                <td data-label="Название">
                  <div className="service-directory-identity">
                    <span className="service-row-icon"><Wrench size={15} aria-hidden="true"/></span>
                    <div>
                      <strong>{service.name}</strong>
                      {service.description && <span className="repair-service-description">{service.description}</span>}
                    </div>
                  </div>
                </td>
                <td data-label="Базовая цена"><b className="service-price">{service.default_price} <small>BYN</small></b></td>
                <td data-label="Порядок"><span className="service-order">{service.sort_order}</span></td>
                <td data-label="Статус"><span className="repair-status service-status" data-active={service.is_active}>{service.is_active ? 'Активна' : 'Отключена'}</span></td>
                <td><button className="repair-service-edit" type="button" onClick={() => setEditing(service)} aria-label={`Изменить услугу «${service.name}»`}><Pencil size={13} aria-hidden="true"/> Изменить</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : (
        <div className="repair-empty service-empty">
          <span className="service-empty-icon" aria-hidden="true">{data.query ? <Search size={24}/> : <BookOpen size={25}/>}</span>
          <h3>{data.query ? 'Услуги не найдены' : 'Добавьте первую услугу'}</h3>
          <p>{data.query ? 'Попробуйте другое название.' : 'Сохраните название и базовую цену, чтобы выбирать работу при оформлении ремонта.'}</p>
          {data.query ? <a href={reactUrl}>Показать весь каталог</a> : addService}
        </div>
      )}
      {data.pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы услуг">{data.pagination.has_previous ? <a href={pageUrl(data.pagination.page - 1)}><ArrowLeft size={15}/> Назад</a> : <span aria-disabled="true">Назад</span>}<span>Страница {data.pagination.page} из {data.pagination.total_pages}</span>{data.pagination.has_next ? <a href={pageUrl(data.pagination.page + 1)}>Вперёд <ArrowRight size={15}/></a> : <span aria-disabled="true">Вперёд</span>}</nav>}
    </section>}
    {editing && <ServiceFormModal key={editing === 'new' ? 'new' : editing.id} mode={editing === 'new' ? 'create' : 'edit'} apiUrl={editing === 'new' ? apiUrl : `${apiUrl}${editing.id}/`} tokenUrl={tokenUrl} csrfToken={csrfToken} initial={initial} onClose={() => setEditing(null)} onSaved={service => {const created = editing === 'new'; setEditing(null); setSaved(created ? `Услуга «${service.name}» создана.` : `Услуга «${service.name}» сохранена.`); if (created) {const next = `${reactUrl}?sort=newest`; window.history.replaceState(window.history.state, '', next); setSearch('?sort=newest')} setData(null); setRetry(value => value + 1)}}/>}
  </div>
}
