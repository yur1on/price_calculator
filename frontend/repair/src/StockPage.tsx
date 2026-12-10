import {useEffect, useState} from 'react'
import {ArrowLeft, ArrowRight, Boxes, History, Package, PackageCheck, PackageMinus, Plus, Search, Truck, Undo2} from 'lucide-react'
import {loadStock, loadStockHistory, loadStockSuppliers,
  type RepairStock, type RepairStockHistory, type RepairStockSuppliers, type StockPagination} from './api'
import ReceiptFormModal from './ReceiptFormModal'
import ReceiptEditModal from './ReceiptEditModal'
import SupplierReturnModal from './SupplierReturnModal'

type Props = {apiUrl: string; suppliersApiUrl: string; historyApiUrl: string; reactUrl: string; reactSuppliersUrl: string; receiptOptionsUrl: string; receiptCreateUrl: string; receiptEnabled: boolean; returnAvailableUrl: string; returnEnabled: boolean; csrfToken: string}
type View = 'items' | 'suppliers' | 'history'

function dateLabel(value: string) {
  const date = value.slice(0, 10)
  return /^\d{4}-\d{2}-\d{2}$/.test(date) ? date.split('-').reverse().join('.') : value
}

function Pagination({pagination, reactUrl}: {pagination: StockPagination; reactUrl: string}) {
  if (pagination.total_pages < 2) return null
  const pageUrl = (page: number) => {
    const next = new URLSearchParams(window.location.search)
    next.set('page', String(page))
    return `${reactUrl}?${next}`
  }
  return <nav className="repair-pagination" aria-label="Страницы склада">
    {pagination.has_previous ? <a href={pageUrl(pagination.page - 1)}><ArrowLeft size={15}/> Назад</a> : <span aria-disabled="true">Назад</span>}
    <span>Страница {pagination.page} из {pagination.total_pages}</span>
    {pagination.has_next ? <a href={pageUrl(pagination.page + 1)}>Вперёд <ArrowRight size={15}/></a> : <span aria-disabled="true">Вперёд</span>}
  </nav>
}

export default function StockPage({apiUrl, suppliersApiUrl, historyApiUrl, reactUrl, reactSuppliersUrl, receiptOptionsUrl, receiptCreateUrl, receiptEnabled, returnAvailableUrl, returnEnabled, csrfToken}: Props) {
  const params = new URLSearchParams(window.location.search)
  const requested = params.get('view')
  const view: View = requested === 'suppliers' || requested === 'history' ? requested : 'items'
  const [stock, setStock] = useState<RepairStock | null>(null)
  const [suppliers, setSuppliers] = useState<RepairStockSuppliers | null>(null)
  const [history, setHistory] = useState<RepairStockHistory | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [showReceipt, setShowReceipt] = useState(false)
  const [editReceiptId, setEditReceiptId] = useState<number | null>(null)
  const [showReturn, setShowReturn] = useState(false)
  const [savedMessage, setSavedMessage] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    if (view === 'items') {
      for (const key of ['q', 'availability', 'sort', 'page']) {
        if (params.has(key)) url.searchParams.set(key, params.get(key) || '')
      }
    }
    loadStock(url.toString(), controller.signal).then(result => {setStock(result); setError('')}).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить склад.')
    })
    return () => controller.abort()
  // Native GET navigation changes the page; retry is the only in-place reload.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiUrl, view, retry])

  useEffect(() => {
    if (!stock || view === 'items' || (view === 'suppliers' && !stock.can_view_suppliers)) return
    const controller = new AbortController()
    const url = new URL(view === 'suppliers' ? suppliersApiUrl : historyApiUrl, window.location.origin)
    for (const key of ['q', 'page']) {
      if (params.has(key)) url.searchParams.set(key, params.get(key) || '')
    }
    if (view === 'history' && params.has('kind')) url.searchParams.set('kind', params.get('kind') || '')
    const task = view === 'suppliers'
      ? loadStockSuppliers(url.toString(), controller.signal).then(setSuppliers)
      : loadStockHistory(url.toString(), controller.signal).then(setHistory)
    task.catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить раздел склада.')
    })
    return () => controller.abort()
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stock, view, suppliersApiUrl, historyApiUrl, retry])

  const current = view === 'items' ? stock : view === 'suppliers' ? suppliers : history
  const query = params.get('q') || ''
  return <div className="repair-stock-page">
    <header className="repair-stock-head">
      <div className="repair-stock-intro">
        <span className="repair-stock-title-icon"><Boxes size={23} aria-hidden="true"/></span>
        <div className="repair-heading">
          <h1>Склад</h1>
          <p>Запчасти, остатки и движения</p>
        </div>
      </div>
      <div className="repair-stock-actions">
        {returnEnabled && stock?.can_return_to_supplier && <button className="repair-action repair-return-open" type="button" onClick={() => setShowReturn(true)}><Undo2 size={16} aria-hidden="true"/> Вернуть поставщику</button>}
        {receiptEnabled && stock?.can_receive_stock && <button className="repair-action repair-filter-submit repair-stock-receive" type="button" onClick={() => setShowReceipt(true)}><Plus size={17} aria-hidden="true"/> Новое поступление</button>}
      </div>
    </header>
    {savedMessage && <p className="repair-action-feedback" role="status">{savedMessage}</p>}
    {stock && <section className="repair-stock-summary" aria-label="Остатки склада">
      <div className="repair-stock-summary-item">
        <span className="repair-stock-summary-icon"><PackageCheck size={19} aria-hidden="true"/></span>
        <span className="repair-stock-summary-label">В наличии</span>
        <strong>{stock.counts.available} <small>шт.</small></strong>
      </div>
      <div className="repair-stock-summary-item">
        <span className="repair-stock-summary-icon"><PackageMinus size={19} aria-hidden="true"/></span>
        <span className="repair-stock-summary-label">В других статусах</span>
        <strong>{stock.counts.unavailable} <small>шт.</small></strong>
      </div>
    </section>}
    <nav className="repair-stock-tabs" aria-label="Разделы склада">
      <a href={reactUrl} className={view === 'items' ? 'is-active' : ''} aria-current={view === 'items' ? 'page' : undefined}><Package size={15} aria-hidden="true"/> Запчасти</a>
      <a href={`${reactUrl}?view=history`} className={view === 'history' ? 'is-active' : ''} aria-current={view === 'history' ? 'page' : undefined}><History size={15} aria-hidden="true"/> История движения</a>
      {stock?.can_view_suppliers && <a href={reactSuppliersUrl} className={view === 'suppliers' ? 'is-active' : ''} aria-current={view === 'suppliers' ? 'page' : undefined}><Truck size={15} aria-hidden="true"/> Поставщики</a>}
    </nav>
    {view === 'suppliers' && stock && !stock.can_view_suppliers ? <section className="repair-panel repair-error" role="alert"><h2>Недостаточно прав</h2><p>Список поставщиков доступен только пользователям с правом закупок.</p></section> : <>
      <form className="repair-order-filters repair-panel repair-stock-filters" action={reactUrl} method="get">
        {view !== 'items' && <input type="hidden" name="view" value={view}/>}
        <label className="repair-search-label"><span>{view === 'suppliers' ? 'Поиск поставщика' : 'Поиск запчасти'}</span><span className="repair-search-control"><Search size={16}/><input name="q" type="search" maxLength={120} defaultValue={query} placeholder={view === 'suppliers' ? 'Название, контакт, телефон' : 'Название, бренд, модель'}/></span></label>
        {view === 'items' && <><label><span>Наличие</span><select name="availability" defaultValue={params.get('availability') || 'available'}><option value="available">В наличии</option><option value="unavailable">Нет в наличии</option><option value="all">Все статусы</option></select></label><label><span>Сортировка</span><select name="sort" defaultValue={params.get('sort') || 'newest'}><option value="newest">Сначала новые</option><option value="oldest">Сначала старые</option><option value="name">По названию</option><option value="received">По дате поступления</option></select></label></>}
        {view === 'history' && <label><span>Тип движения</span><select name="kind" defaultValue={params.get('kind') || 'receipts'}><option value="receipts">Поступления</option><option value="usages">Установка и возврат из ремонта</option><option value="returns">Возвраты поставщикам</option></select></label>}
        <button className="repair-filter-submit" type="submit">Показать</button>
      </form>
      {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось загрузить склад</h2><p>{error}</p><button type="button" onClick={() => {setError(''); setStock(null); setSuppliers(null); setHistory(null); setRetry(value => value + 1)}}>Повторить</button></section>}
      {!current && !error && <section className="repair-panel repair-dashboard-message" role="status"><p>Загружаем данные склада…</p></section>}
      {view === 'items' && stock && <section className="repair-panel repair-recent repair-stock-list"><div className="repair-section-head"><div><h2>Запчасти <span>{stock.pagination.total}</span></h2></div><span className="repair-page-size">По {stock.pagination.page_size} на странице</span></div>
        {stock.items.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Код и запчасть</th><th>Поставщик</th><th>Поступила</th><th>Статус</th>{stock.can_see_cost && <th>Закупка</th>}<th>Ремонт</th>{stock.can_receive_stock && <th>Действия</th>}</tr></thead><tbody>{stock.items.map(item => <tr key={item.id}><td data-label="Запчасть"><strong>{item.part}</strong><small>{item.code}{item.brand || item.device_model ? ` · ${[item.brand, item.device_model].filter(Boolean).join(' ')}` : ''}</small></td><td data-label="Поставщик">{item.supplier}</td><td data-label="Поступила">{dateLabel(item.received_at)}</td><td data-label="Статус"><span className="repair-status repair-stock-status" data-status={item.status}>{item.status_label}</span></td>{stock.can_see_cost && <td data-label="Закупка"><span className="repair-stock-cost">{item.unit_cost} BYN</span></td>}<td data-label="Ремонт">{item.order ? <a className="repair-order-number" href={item.order.react_url}>№ {item.order.number}</a> : '—'}</td>{stock.can_receive_stock && <td data-label="Действия"><button className="repair-stock-edit-button" type="button" onClick={() => setEditReceiptId(item.receipt_id)}>Исправить</button></td>}</tr>)}</tbody></table></div> : <div className="repair-empty"><span className="repair-stock-empty-icon"><Boxes size={23}/></span><h3>{query ? 'Ничего не найдено' : 'В наличии пока нет деталей'}</h3><p>{query ? 'Попробуйте другой запрос или сбросьте фильтры.' : stock.counts.unavailable ? 'Детали есть в других статусах.' : 'Детали появятся после первого поступления.'}</p>{(query || stock.counts.unavailable > 0) && <a href={query ? reactUrl : `${reactUrl}?availability=unavailable`}>{query ? 'Сбросить фильтры' : 'Показать другие статусы'} <ArrowRight size={15}/></a>}</div>}
        <Pagination pagination={stock.pagination} reactUrl={reactUrl}/></section>}
      {view === 'suppliers' && suppliers && <section className="repair-panel repair-recent repair-stock-list"><div className="repair-section-head"><div><h2>Поставщики <span>{suppliers.pagination.total}</span></h2></div></div>{suppliers.suppliers.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Название</th><th>Контакт</th><th>Телефон</th><th>Статус</th></tr></thead><tbody>{suppliers.suppliers.map(row => <tr key={row.id}><td data-label="Название"><a className="repair-order-number" href={row.react_url}>{row.name}</a></td><td data-label="Контакт">{row.contact_person || '—'}</td><td data-label="Телефон">{row.phone || '—'}</td><td data-label="Статус"><span className="repair-status repair-stock-status" data-active={row.is_active}>{row.is_active ? 'Активен' : 'Неактивен'}</span></td></tr>)}</tbody></table></div> : <div className="repair-empty"><Boxes size={24}/><h3>Поставщики не найдены</h3></div>}<Pagination pagination={suppliers.pagination} reactUrl={reactUrl}/></section>}
      {view === 'history' && history && <section className="repair-panel repair-recent repair-stock-list">
        <div className="repair-section-head"><div><h2>{history.kind === 'receipts' ? 'Поступления' : history.kind === 'usages' ? 'Установка и возврат из ремонта' : 'Возвраты поставщикам'} <span>{history.pagination.total}</span></h2></div></div>
        {history.entries.length ? <div className="repair-table-wrap"><table className="repair-data-table">
          <thead><tr><th>Дата</th><th>Запчасть</th><th>Движение</th>{history.kind === 'receipts' && history.can_see_cost && <th>Цена за шт.</th>}<th>Связь</th>{history.kind === 'receipts' && stock?.can_receive_stock && <th>Действия</th>}</tr></thead>
          <tbody>{history.entries.map((row, index) => <tr key={`${row.date}-${row.code || row.part}-${index}`}>
            <td data-label="Дата">{dateLabel(row.date)}</td>
            <td data-label="Запчасть"><strong>{row.part}</strong>{row.code && <small>{row.code}</small>}</td>
            <td data-label="Движение">{history.kind === 'receipts'
              ? `${row.correction_kind === 'original' ? 'Исходное поступление · исправлено' : row.correction_kind === 'replacement' ? 'Исправленная партия' : 'Поступление'} +${row.quantity}`
              : history.kind === 'usages' ? row.removed_at ? `Установка −1; возврат +1 (${dateLabel(row.removed_at)})` : 'Установка −1' : row.status_label}</td>
            {history.kind === 'receipts' && history.can_see_cost && <td data-label="Цена за шт."><span className="repair-stock-cost">{row.unit_cost} BYN</span></td>}
            <td data-label="Связь">{row.order ? <a className="repair-order-number" href={row.order.react_url}>№ {row.order.number}</a> : row.supplier || '—'}</td>
            {history.kind === 'receipts' && stock?.can_receive_stock && <td data-label="Действия">{row.correction_kind === 'original' ? 'Исправлено' : <button className="repair-stock-edit-button" type="button" onClick={() => row.id && setEditReceiptId(row.id)}>Исправить</button>}</td>}
          </tr>)}</tbody>
        </table></div> : <div className="repair-empty"><Boxes size={24}/><h3>Движений не найдено</h3><p>Для этого типа и поиска операций пока нет.</p></div>}
        <Pagination pagination={history.pagination} reactUrl={reactUrl}/>
      </section>}
    </>}
    {showReceipt && <ReceiptFormModal optionsUrl={receiptOptionsUrl} createUrl={receiptCreateUrl} csrfToken={csrfToken} onClose={() => setShowReceipt(false)} onSaved={(part, quantity) => {setShowReceipt(false); setSavedMessage(`Поступление сохранено: ${part} · ${quantity} шт.`); setStock(null); setSuppliers(null); setHistory(null); setRetry(value => value + 1)}}/>}
    {editReceiptId !== null && <ReceiptEditModal url={`${receiptCreateUrl}${editReceiptId}/`} optionsUrl={receiptOptionsUrl} csrfToken={csrfToken} onClose={() => setEditReceiptId(null)} onSaved={part => {setEditReceiptId(null); setSavedMessage(`Сведения о поступлении «${part}» сохранены.`); setStock(null); setHistory(null); setRetry(value => value + 1)}}/>}
    {showReturn && <SupplierReturnModal availableUrl={returnAvailableUrl} csrfToken={csrfToken} onClose={() => setShowReturn(false)} onSaved={(part, code) => {setShowReturn(false); setSavedMessage(`Деталь возвращена поставщику: ${part} · ${code}. Денежный зачёт не оформлен.`); setStock(null); setSuppliers(null); setHistory(null); setRetry(value => value + 1)}}/>}
  </div>
}
