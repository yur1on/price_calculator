import {useEffect, useState} from 'react'
import {ArrowLeft, ArrowRight, Pencil, Phone, Plus, Search, Truck, Wallet} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import {loadStockSuppliers, loadSupplierDetail, loadSupplierHistory,
  type RepairStockSuppliers, type RepairSupplierDetail, type RepairSupplierHistory,
  type StockPagination} from './api'
import SupplierFormModal from './SupplierFormModal'
import SupplierPaymentModal from './SupplierPaymentModal'
import SupplierPaymentCorrectionModal from './SupplierPaymentCorrectionModal'

type Props = {
  page: 'suppliers' | 'supplier_detail'; listApiUrl: string; detailApiUrl: string
  historyApiUrl: string; paymentOptionsUrl: string; paymentCreateUrl: string; paymentEnabled: boolean
  correctionEnabled: boolean
  tokenUrl: string; createApiUrl: string; updateApiUrl: string
  csrfToken: string; creationEnabled: boolean; reactUrl: string; stockUrl: string
}

function dateLabel(value: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value.split('-').reverse().join('.') : value
}

function money(value: string) { return `${value} BYN` }
const supplierMoney = new Intl.NumberFormat('ru-RU', {style: 'currency', currency: 'BYN', currencyDisplay: 'code'})
const listMoney = (value: string) => supplierMoney.format(Number(value))

function Pagination({data, base}: {data: StockPagination; base: string}) {
  if (data.total_pages < 2) return null
  const pageUrl = (number: number) => {
    const params = new URLSearchParams(window.location.search)
    params.set('page', String(number))
    return `${base}?${params}`
  }
  return <nav className="repair-pagination" aria-label="Страницы поставщиков">
    {data.has_previous ? <a href={pageUrl(data.page - 1)}><ArrowLeft size={15}/> Назад</a> : <span aria-disabled="true">Назад</span>}
    <span>Страница {data.page} из {data.total_pages}</span>
    {data.has_next ? <a href={pageUrl(data.page + 1)}>Вперёд <ArrowRight size={15}/></a> : <span aria-disabled="true">Вперёд</span>}
  </nav>
}

export default function SuppliersPage({page, listApiUrl, detailApiUrl, historyApiUrl, paymentOptionsUrl, paymentCreateUrl, paymentEnabled, correctionEnabled, tokenUrl, createApiUrl, updateApiUrl, csrfToken, creationEnabled, reactUrl, stockUrl}: Props) {
  const [list, setList] = useState<RepairStockSuppliers | null>(null)
  const [detail, setDetail] = useState<RepairSupplierDetail | null>(null)
  const [history, setHistory] = useState<RepairSupplierHistory | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [editing, setEditing] = useState(false)
  const [paying, setPaying] = useState(false)
  const [correctingPaymentId, setCorrectingPaymentId] = useState<number | null>(null)
  const [saved, setSaved] = useState('')
  const params = new URLSearchParams(window.location.search)

  useEffect(() => {
    const controller = new AbortController()
    setError('')
    if (page === 'suppliers') {
      const url = new URL(listApiUrl, window.location.origin)
      url.searchParams.set('balances', '1')
      for (const key of ['q', 'page']) if (params.has(key)) url.searchParams.set(key, params.get(key) || '')
      loadStockSuppliers(url.toString(), controller.signal).then(setList).catch(reason => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить поставщиков.')
      })
    } else {
      const url = new URL(historyApiUrl, window.location.origin)
      for (const key of ['q', 'type', 'from', 'to', 'page']) {
        if (params.has(key)) url.searchParams.set(key, params.get(key) || '')
      }
      Promise.all([
        loadSupplierDetail(detailApiUrl, controller.signal),
        loadSupplierHistory(url.toString(), controller.signal),
      ]).then(([supplier, rows]) => {setDetail(supplier); setHistory(rows)}).catch(reason => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить сверку.')
      })
    }
    return () => controller.abort()
  // Native GET navigation changes the page; retry is the only in-place reload.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, listApiUrl, detailApiUrl, historyApiUrl, retry])

  const ready = page === 'suppliers' ? list !== null : detail !== null && history !== null
  const retryLoad = () => {setList(null); setDetail(null); setHistory(null); setError(''); setRetry(value => value + 1)}
  return <div className="supplier-workspace">
    {page === 'supplier_detail' && <a className="repair-supplier-back" href={reactUrl}><ArrowLeft size={15} aria-hidden="true"/> Все поставщики</a>}
    <WorkspaceHeader icon={Truck} title={page === 'suppliers' ? 'Поставщики' : detail?.supplier.name || 'Поставщик'}
      description={page === 'suppliers' ? 'Контакты и взаиморасчёты' : 'Поступления и история взаиморасчётов'}>
      {page === 'suppliers' && creationEnabled && <button className="repair-action repair-client-create workspace-header-primary" type="button" onClick={() => setEditing(true)}><Plus size={16} aria-hidden="true"/> Добавить поставщика</button>}
      {page === 'supplier_detail' && detail && <div className="workspace-header-actions">
        <button className="repair-action repair-client-create workspace-header-secondary" type="button" onClick={() => setEditing(true)}><Pencil size={15} aria-hidden="true"/> Редактировать</button>
        {paymentEnabled && <button className="repair-action repair-client-create repair-supplier-pay-button workspace-header-primary" type="button" onClick={() => setPaying(true)}><Wallet size={16} aria-hidden="true"/> Оплатить</button>}
      </div>}
    </WorkspaceHeader>
    {saved && <p className="repair-client-success" role="status">{saved}</p>}
    {page === 'suppliers' && <form className="repair-panel repair-order-filters repair-supplier-filters" action={reactUrl} method="get">
      <label className="repair-search-label"><span>Поиск поставщика</span><span className="repair-search-control"><Search size={16}/><input name="q" type="search" maxLength={120} defaultValue={params.get('q') || ''} placeholder="Название, контакт или телефон"/></span></label>
      <button className="repair-filter-submit" type="submit">Найти</button>
    </form>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось открыть поставщиков</h2><p>{error}</p><button type="button" onClick={retryLoad}>Повторить</button></section>}
    {!ready && !error && <section className="repair-panel repair-dashboard-message" role="status"><p>Загружаем данные поставщиков…</p></section>}
    {page === 'suppliers' && list && !error && <section className="repair-panel repair-recent repair-stock-list repair-suppliers-list">
      <div className="repair-section-head"><div><h2>{params.get('q') ? 'Найдено' : 'Поставщики'} <span className="workspace-count">{list.pagination.total}</span></h2><p className="supplier-list-period">За всё время · возвраты и корректировки учтены в балансе</p></div></div>
      {list.suppliers.length ? <div className="repair-table-wrap"><table className="repair-data-table supplier-settlement-table"><colgroup><col className="supplier-col-name"/><col className="supplier-col-contact"/><col className="supplier-col-money"/><col className="supplier-col-money"/><col className="supplier-col-balance"/><col className="supplier-col-action"/></colgroup><thead><tr><th>Поставщик</th><th>Контакты</th><th className="supplier-money-heading">Поступления</th><th className="supplier-money-heading">Оплаты</th><th className="supplier-money-heading">Расчёты</th><th><span className="supplier-sr-only">Карточка</span></th></tr></thead><tbody>{list.suppliers.map(row => <tr key={row.id}>
        <td data-label="Поставщик"><div className="supplier-name-cell"><span className="supplier-row-icon"><Truck size={16} aria-hidden="true"/></span><div className="supplier-name-info"><a className="repair-order-number supplier-identity" href={row.react_url}>{row.name}</a><span className="repair-status supplier-status" data-active={row.is_active}>{row.is_active ? 'Активен' : 'Неактивен'}</span></div></div></td>
        <td data-label="Контакты"><div className="supplier-contact-cell">{row.contact_person && <span>{row.contact_person}</span>}{row.phone ? <a className="supplier-phone" href={`tel:${row.phone.replace(/[^\d+]/g, '')}`}><Phone size={13} aria-hidden="true"/> {row.phone}</a> : !row.contact_person && <span className="supplier-muted">Не указаны</span>}</div></td>
        <td data-label="Поступления"><div className="supplier-amount-cell is-received"><strong>{row.settlement ? listMoney(row.settlement.summary.received) : '—'}</strong>{row.settlement && row.settlement.summary.adjustments !== '0.00' && <small>Исправления: {listMoney(row.settlement.summary.adjustments)}</small>}</div></td>
        <td data-label="Оплаты"><div className="supplier-amount-cell is-paid"><strong>{row.settlement ? listMoney(row.settlement.summary.paid) : '—'}</strong></div></td>
        <td data-label="Расчёты"><div className="supplier-amount-cell">{row.settlement ? <>
          {row.settlement.balance.kind !== 'settled' && <strong className="supplier-balance-amount" data-kind={row.settlement.balance.kind}>{listMoney(row.settlement.balance.amount)}</strong>}
          <span className="supplier-balance-label" data-kind={row.settlement.has_activity ? row.settlement.balance.kind : 'empty'}>{!row.settlement.has_activity ? 'Нет операций' : row.settlement.balance.kind === 'debt' ? 'Долг поставщику' : row.settlement.balance.kind === 'advance' ? 'Аванс поставщику' : 'Расчёты закрыты'}</span>
          {row.settlement.summary.credits_total !== '0.00' && <small>Возвраты и зачёты: {listMoney(row.settlement.summary.credits_total)}</small>}
        </> : <span>Данные недоступны</span>}</div></td>
        <td data-label="Карточка"><a className="repair-order-number supplier-open-link" href={row.react_url} aria-label={`Открыть поставщика ${row.name}`} title={`Открыть поставщика ${row.name}`}><ArrowRight size={16} aria-hidden="true"/></a></td>
      </tr>)}</tbody></table></div> : <div className="repair-empty"><Truck size={24}/><h3>Поставщики не найдены</h3><p>{params.get('q') ? 'Измените поиск.' : 'В этой мастерской пока нет поставщиков.'}</p></div>}
      <Pagination data={list.pagination} base={reactUrl}/>
    </section>}
    {page === 'supplier_detail' && detail && history && !error && <>
      <div className="repair-supplier-contact repair-panel">
        <div><span>Контакт</span><strong>{detail.supplier.contact_person || '—'}</strong></div>
        <div><span>Телефон</span><strong>{detail.supplier.phone || '—'}</strong></div>
        <div><span>Другой контакт</span><strong>{detail.supplier.messenger || '—'}</strong></div>
        <div><span>Статус</span><strong>{detail.supplier.is_active ? 'Активен' : 'Неактивен'}</strong></div>
        {detail.supplier.comment && <p>{detail.supplier.comment}</p>}
      </div>
      <div className="repair-supplier-metrics">
        <section className="repair-panel" data-balance={detail.balance.kind}><span>{detail.balance.kind === 'debt' ? 'Долг поставщику' : detail.balance.kind === 'advance' ? 'Аванс поставщику' : 'Расчёты закрыты'}</span><strong>{money(detail.balance.amount)}</strong><small>Сальдо за всё время: {money(detail.summary.current)}</small></section>
        <section className="repair-panel"><span>Поступления</span><strong>{money(detail.summary.received)}</strong></section>
        <section className="repair-panel"><span>Оплаты</span><strong>{money(detail.summary.paid)}</strong></section>
        <section className="repair-panel"><span>Возвраты и гарантийные корректировки</span><strong>{money(detail.summary.credits_total)}</strong></section>
      </div>
      <form className="repair-panel repair-order-filters repair-supplier-history-filters" action={window.location.pathname} method="get">
        <label><span>Поиск в истории</span><input name="q" type="search" maxLength={120} defaultValue={params.get('q') || ''} placeholder="Документ, деталь, комментарий"/></label>
        <label><span>Тип операции</span><select name="type" defaultValue={params.get('type') || 'all'}><option value="all">Все операции</option><option value="receipt">Поступления</option><option value="payment">Оплаты</option><option value="payment_correction">Учётные корректировки оплат</option><option value="return">Возвраты деталей</option><option value="adjustment">Денежные возвраты и зачёты</option><option value="warranty">Гарантийные случаи</option><option value="replacement">Замены</option></select></label>
        <label><span>С даты</span><input name="from" type="date" defaultValue={params.get('from') || ''}/></label>
        <label><span>По дату</span><input name="to" type="date" defaultValue={params.get('to') || ''}/></label>
        <button className="repair-filter-submit" type="submit">Показать</button>
      </form>
      <section className="repair-panel repair-recent repair-supplier-history">
        <div className="repair-section-head"><div><h2>История взаиморасчётов <span className="workspace-count">{history.pagination.total}</span></h2></div><span className="repair-page-size">По {history.pagination.page_size} на странице</span></div>
        {history.entries.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Дата</th><th>Операция</th><th>Описание</th><th>Поставка</th><th>Оплата / учётная Δ</th><th>Возврат / зачёт</th><th>Другие корректировки</th><th>Сальдо</th></tr></thead><tbody>{history.entries.map((row, index) => <tr key={`${row.date}-${row.type}-${index}`}>
          <td data-label="Дата">{dateLabel(row.date)}</td>
          <td data-label="Операция"><strong>{row.label}</strong>{row.document && <small>{row.document}</small>}{row.type === 'payment_correction' && row.source_payment_id && <small>К оплате № {row.source_payment_id} · без движения денег</small>}</td>
          <td data-label="Описание"><strong>{row.description || '—'}</strong>{row.device_model && <small>{row.device_model}</small>}{row.quantity !== null && <small>{row.quantity} шт.{row.unit_price ? ` · ${money(row.unit_price)} за шт.` : ''}</small>}{row.comment && <small>{row.comment}</small>}</td>
          <td data-label="Поставка" data-zero={row.debit === '0.00'}>{row.debit === '0.00' ? '—' : money(row.debit)}</td>
          <td data-label="Оплата / учётная Δ" data-zero={row.payment === '0.00'}>{row.payment === '0.00' ? '—' : money(row.payment)}{row.effective_amount !== null && <small>Действующая учтённая сумма: {money(row.effective_amount)}</small>}{row.type === 'payment' && correctionEnabled && detail.can_correct_payments && row.source_payment_id !== null && <button className="repair-supplier-correct-button" type="button" onClick={() => setCorrectingPaymentId(row.source_payment_id)}>Исправить</button>}</td>
          <td data-label="Возврат / зачёт" data-zero={row.return_amount === '0.00'}>{row.return_amount === '0.00' ? '—' : money(row.return_amount)}</td>
          <td data-label="Корректировка" data-zero={row.adjustment === '0.00'}>{row.adjustment === '0.00' ? '—' : money(row.adjustment)}</td>
          <td data-label="Сальдо"><strong>{money(row.balance)}</strong></td>
        </tr>)}</tbody></table></div> : <div className="repair-empty"><Truck size={24}/><h3>Операций не найдено</h3><p>Измените фильтры или период.</p></div>}
        <Pagination data={history.pagination} base={window.location.pathname}/>
      </section>
      <p className="repair-supplier-note">Сальдо рассчитано сервером. Положительное значение — задолженность мастерской, отрицательное — аванс.</p>
    </>}
    {page === 'suppliers' && <p className="repair-supplier-note"><a href={stockUrl}>Открыть склад</a></p>}
    {editing && <SupplierFormModal mode={page === 'suppliers' ? 'create' : 'edit'} apiUrl={page === 'suppliers' ? createApiUrl : updateApiUrl} tokenUrl={tokenUrl} csrfToken={csrfToken} initial={detail ? {...detail.supplier} : undefined} onClose={() => setEditing(false)} onSaved={supplier => {
      setEditing(false)
      if (page === 'suppliers') {
        setList(null)
        setRetry(value => value + 1)
        window.location.assign(supplier.react_url)
      } else {
        setSaved(`Поставщик «${supplier.name}» сохранён.`)
        setDetail(null)
        setHistory(null)
        setRetry(value => value + 1)
      }
    }}/>}
    {paying && detail && <SupplierPaymentModal supplier={detail} optionsUrl={paymentOptionsUrl} createUrl={paymentCreateUrl} csrfToken={csrfToken} onClose={() => setPaying(false)} onPaid={created => {
      setPaying(false)
      setSaved(created ? 'Оплата поставщику проведена.' : 'Оплата уже проведена; повторная запись не создана.')
      setDetail(null)
      setHistory(null)
      setRetry(value => value + 1)
    }}/>} 
    {correctingPaymentId !== null && detail && <SupplierPaymentCorrectionModal supplierName={detail.supplier.name} optionsUrl={`${paymentCreateUrl}${correctingPaymentId}/correction-options/`} createUrl={`${paymentCreateUrl}${correctingPaymentId}/corrections/`} csrfToken={csrfToken} onClose={() => setCorrectingPaymentId(null)} onCorrected={created => {
      setCorrectingPaymentId(null)
      setSaved(created ? 'Учтённая оплата исправлена.' : 'Исправление уже было сохранено; повторная запись не создана.')
      setDetail(null)
      setHistory(null)
      setRetry(value => value + 1)
    }}/>} 
  </div>
}
