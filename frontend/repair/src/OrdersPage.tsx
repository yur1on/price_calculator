import {useEffect, useState, type MouseEvent} from 'react'
import {
  Archive, ArrowLeft, ArrowRight, CircleCheck, ClipboardList, Inbox, PackageCheck, Plus, Search, Wrench, Zap,
} from 'lucide-react'
import {loadDashboard, loadOrders, type RepairDashboard, type RepairOrders} from './api'
import RepairOrderTable from './RepairOrderTable'
import QuickRepairModal from './QuickRepairModal'

type Props = {
  apiUrl: string
  dashboardUrl: string
  reactOrdersUrl: string
  orderCreateUrl: string
  legacyUrl: string
  csrfToken: string
  searchOverride?: string
  onCreate?: (event: MouseEvent<HTMLAnchorElement>) => void
}

const orderViews = [
  {view: 'all', label: 'Все', count: 'all', Icon: ClipboardList},
  {view: 'accepted', label: 'Принято', count: 'new', Icon: Inbox},
  {view: 'working', label: 'В работе', count: 'working', Icon: Wrench},
  {view: 'ready', label: 'Готово к выдаче', count: 'ready', Icon: PackageCheck},
  {view: 'issued', label: 'Выдано', count: 'issued', Icon: CircleCheck},
] as const

function orderCountLabel(count: number) {
  const mod100 = count % 100
  const mod10 = count % 10
  if (mod100 >= 11 && mod100 <= 14) return 'заказов'
  if (mod10 === 1) return 'заказ'
  if (mod10 >= 2 && mod10 <= 4) return 'заказа'
  return 'заказов'
}

export default function OrdersPage({apiUrl, dashboardUrl, reactOrdersUrl, orderCreateUrl, legacyUrl, csrfToken, searchOverride, onCreate}: Props) {
  const [showQuick,setShowQuick]=useState(false)
  const [quickNotice,setQuickNotice]=useState('')
  const [data, setData] = useState<RepairOrders | null>(null)
  const [dashboard, setDashboard] = useState<RepairDashboard | null>(null)
  const [dashboardError, setDashboardError] = useState('')
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [search, setSearch] = useState(searchOverride ?? window.location.search)
  const [moreFiltersOpen, setMoreFiltersOpen] = useState(() => {
    const initial = new URLSearchParams(searchOverride ?? window.location.search)
    return Boolean(initial.get('kind') || initial.get('status') || initial.get('assignee') || initial.get('sort') === 'oldest')
  })
  const params = new URLSearchParams(search)
  const summaryParams = new URLSearchParams()
  if (params.get('kind')) summaryParams.set('kind', params.get('kind') || '')
  if (params.get('q')) summaryParams.set('q', params.get('q') || '')
  if (params.get('assignee')) summaryParams.set('assignee', params.get('assignee') || '')
  const summarySearch = summaryParams.toString()
  const back = window.location.pathname + search
  const activeView = data?.filters.view || params.get('view') || 'all'

  useEffect(() => {
    const onPopState = () => setSearch(window.location.search)
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    url.search = search
    setData(null)
    setError('')
    loadOrders(url.toString(), controller.signal).then(setData).catch(reason => {
      if (controller.signal.aborted) return
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить заказы.')
    })
    return () => controller.abort()
  }, [apiUrl, search, retry])

  useEffect(() => {
    const controller = new AbortController()
    setDashboardError('')
    const url = new URL(dashboardUrl, window.location.origin)
    url.search = summarySearch
    loadDashboard(url.toString(), controller.signal).then(setDashboard).catch(reason => {
      if (!controller.signal.aborted) setDashboardError(reason instanceof Error ? reason.message : 'Не удалось загрузить показатели.')
    })
    return () => controller.abort()
  }, [dashboardUrl, summarySearch, retry])

  const pageUrl = (page: number) => {
    const next = new URLSearchParams(search)
    next.set('page', String(page))
    return `${reactOrdersUrl}?${next.toString()}`
  }
  const viewUrl = (view: RepairOrders['filters']['view']) => {
    const next = new URLSearchParams(search)
    next.delete('page')
    next.delete('status')
    if (view === 'all') next.delete('view')
    else next.set('view', view)
    return `${reactOrdersUrl}${next.size ? `?${next.toString()}` : ''}`
  }
  const selectView = (view: RepairOrders['filters']['view']) => {
    const destination = viewUrl(view)
    if (window.location.pathname + window.location.search === destination) return
    window.history.pushState(window.history.state, '', destination)
    setSearch(window.location.search)
  }

  const refreshOrders = async () => {
    const url = new URL(apiUrl, window.location.origin)
    url.search = search
    setData(await loadOrders(url.toString(), new AbortController().signal))
    try {
      const summaryUrl = new URL(dashboardUrl, window.location.origin)
      summaryUrl.search = summarySearch
      setDashboard(await loadDashboard(summaryUrl.toString(), new AbortController().signal))
      setDashboardError('')
    } catch (reason) {
      setDashboardError(reason instanceof Error ? reason.message : 'Не удалось обновить показатели.')
    }
  }

  return <>
    {quickNotice && <p className="planning-notice" role="status">{quickNotice}</p>}
    {showQuick && <QuickRepairModal url={apiUrl.replace(/orders\/$/, 'quick-repairs/')} csrfToken={csrfToken} onClose={()=>setShowQuick(false)} onSaved={number=>{setShowQuick(false);setQuickNotice(`Быстрый ремонт №${number} сохранён.`);setRetry(value=>value+1)}}/>}
    <header className="repair-orders-head">
      <div className="repair-orders-intro">
        <span className="repair-orders-title-icon"><ClipboardList size={23} aria-hidden="true"/></span>
        <div className="repair-heading">
          <h1>Ремонты</h1>{new URLSearchParams(window.location.search).get("notice") === "annulled" && <p role="status">Заказ аннулирован.</p>}
          <p>Заказы вашей мастерской <span aria-hidden="true">·</span> <a className="repair-orders-legacy-link" href={legacyUrl}>Личный кабинет</a></p>
        </div>
      </div>
      {data?.can_create && <div className="quick-repair-create-actions"><>{data.can_quick_create && <button className="repair-create-action" onClick={()=>setShowQuick(true)}><Zap size={17}/> Быстрый ремонт</button>}</><a className="repair-create-action" href={orderCreateUrl} onClick={onCreate}><Plus size={17} aria-hidden="true"/> Новый ремонт</a></div>}
    </header>
    <section className="repair-orders-status-panel" aria-label="Состояние заказов">
      <div className="repair-orders-status-meta">
        <span>За всё время · с учётом поиска и исполнителя</span>
        <div className="repair-orders-meta-actions"><button type="button" className="repair-orders-annulled-filter" aria-pressed={activeView === 'annulled'} onClick={() => selectView(activeView === 'annulled' ? 'all' : 'annulled')}><Archive size={14} aria-hidden="true"/> Аннулированные</button><span className="repair-orders-issued-today"><CircleCheck size={14} aria-hidden="true"/> Сегодня выдано <strong>{dashboard?.counts.issued_today ?? '—'}</strong></span></div>
      </div>
      {dashboardError && <p className="repair-orders-summary-error" role="alert">{dashboardError} <button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></p>}
      {!dashboard && !dashboardError && <span className="repair-visually-hidden" role="status">Загружаем показатели…</span>}
      <div className="repair-orders-status-track" role="group" aria-label="Быстрый фильтр статуса">
        {orderViews.map(({view, label, count, Icon}) => (
          <button key={view} type="button" data-view={view} className="repair-orders-status-segment"
            aria-pressed={activeView === view} onClick={() => selectView(view)}>
            <span className="repair-orders-status-label">{label}</span>
            <strong>{dashboard?.counts[count] ?? '—'}</strong>
            <span className="repair-orders-status-icon"><Icon size={16} aria-hidden="true"/></span>
          </button>
        ))}
      </div>
    </section>
    {!data && !error && <section className="repair-panel repair-dashboard-message" role="status"><p>Загружаем список заказов…</p></section>}
    {error && <section className="repair-panel repair-error repair-dashboard-message" role="alert"><h2>Не удалось загрузить заказы</h2><p>{error}</p><div className="repair-error-actions"><button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button><a className="repair-action" href={reactOrdersUrl}>Сбросить фильтры</a></div></section>}
    {data && <>
      <div className="repair-orders-toolbar repair-panel">
        <form key={search} className={`repair-order-filters${moreFiltersOpen ? ' is-expanded' : ''}`} action={reactOrdersUrl} method="get">
          {data.filters.view !== 'all' && <input type="hidden" name="view" value={data.filters.view}/>}
          <label className="repair-search-label"><span className="repair-visually-hidden">Поиск заказа, клиента или устройства</span><span className="repair-search-control"><Search size={16}/><input name="q" type="search" maxLength={160} defaultValue={data.filters.q} placeholder="Номер, клиент или устройство"/></span></label>
          <div className="repair-order-extra-filters"><label><span className="repair-visually-hidden">Тип ремонта</span><select name="kind" aria-label="Тип ремонта" defaultValue={params.get('kind') || 'all'} onChange={event=>event.currentTarget.form?.requestSubmit()}><option value="all">Все ремонты</option><option value="normal">Обычные</option><option value="quick">Быстрые</option></select></label>
            <label><span className="repair-visually-hidden">Статус</span><select name="status" aria-label="Статус" defaultValue={data.filters.status} onChange={event => event.currentTarget.form?.requestSubmit()}><option value="">Все статусы</option>{data.statuses.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
            <label><span className="repair-visually-hidden">Исполнитель</span><select name="assignee" aria-label="Исполнитель" defaultValue={data.filters.assignee} onChange={event => event.currentTarget.form?.requestSubmit()}><option value="">Все исполнители</option>{data.assignees.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label><span className="repair-visually-hidden">Порядок</span><select name="sort" aria-label="Порядок" defaultValue={data.filters.sort} onChange={event => event.currentTarget.form?.requestSubmit()}><option value="newest">Сначала новые</option><option value="oldest">Сначала старые</option></select></label>
          </div>
          <button className="repair-filter-submit" type="submit">Найти</button>
          <button className="repair-orders-filter-toggle" type="button" aria-expanded={moreFiltersOpen} onClick={() => setMoreFiltersOpen(value => !value)}>Фильтры{params.get('status') || params.get('assignee') ? ' •' : ''}</button>
        </form>
      </div>
      <section className="repair-panel repair-recent repair-orders-list">
        <div className="repair-section-head"><h2>{data.pagination.total} {orderCountLabel(data.pagination.total)}</h2><span className="repair-page-size">По {data.pagination.page_size} на странице</span></div>
        {data.orders.length ? <RepairOrderTable orders={data.orders} timezone={data.timezone} csrfToken={csrfToken} onChanged={refreshOrders} back={back}/> : <div className="repair-empty"><ClipboardList size={24}/><h3>Заказы не найдены</h3><p>{params.toString() ? 'Попробуйте изменить поиск или фильтр.' : 'Доступные вам заказы появятся здесь после приёма.'}</p></div>}
        {data.pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы заказов">
          {data.pagination.has_previous ? <a href={pageUrl(data.pagination.page - 1)}><ArrowLeft size={15}/> Назад</a> : <span aria-disabled="true"><ArrowLeft size={15}/> Назад</span>}
          <span>Страница {data.pagination.page} из {data.pagination.total_pages}</span>
          {data.pagination.has_next ? <a href={pageUrl(data.pagination.page + 1)}>Вперёд <ArrowRight size={15}/></a> : <span aria-disabled="true">Вперёд <ArrowRight size={15}/></span>}
        </nav>}
      </section>
    </>}
  </>
}
