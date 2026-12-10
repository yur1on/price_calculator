import {useEffect, useState} from 'react'
import {ArrowLeft, ArrowRight, ClipboardList, MonitorSmartphone, Pencil, Phone, Mail, MapPin, StickyNote, CheckCircle2} from 'lucide-react'
import {loadClientDetail, type RepairClientDetail} from './api'
import ClientFormModal from './ClientFormModal'

type Props = {apiUrl: string; reactClientsUrl: string; csrfToken: string; canWrite: boolean}

function dateTime(value: string, zone: string) {
  return new Intl.DateTimeFormat('ru-RU', {timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'}).format(new Date(value))
}

export default function ClientDetailPage({apiUrl, reactClientsUrl, csrfToken, canWrite}: Props) {
  const [data, setData] = useState<RepairClientDetail | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [showEdit, setShowEdit] = useState(false)
  const [saved, setSaved] = useState(false)
  const params = new URLSearchParams(window.location.search)
  const page = params.get('page') || '1'

  useEffect(() => {
    const controller = new AbortController()
    const url = new URL(apiUrl, window.location.origin)
    url.searchParams.set('page', page)
    loadClientDetail(url.toString(), controller.signal).then(result => {setData(result); setError('')}).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Не удалось загрузить карточку.')
    })
    return () => controller.abort()
  }, [apiUrl, page, retry])

  const pageUrl = (number: number) => `?page=${number}`
  return <div className="client-profile-page">
    <div className="repair-detail-actions"><a className="repair-action" href={reactClientsUrl}><ArrowLeft size={15}/> Назад к клиентам</a></div>
    {!data && !error && <section className="repair-panel repair-dashboard-message" role="status"><p>Загружаем карточку клиента…</p></section>}
    {error && <section className="repair-panel repair-error" role="alert"><h2>Не удалось открыть клиента</h2><p>{error}</p><button type="button" onClick={() => {setError(''); setData(null); setRetry(value => value + 1)}}>Повторить</button></section>}
    {data && <>
      <section className="repair-panel repair-client-summary client-profile-hero" aria-label="Контакты клиента">
        <div className="client-profile-top">
          <div className="client-profile-identity"><span className="client-profile-avatar" aria-hidden="true">{data.name.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join('').toLocaleUpperCase('ru-RU')}</span>
            <div><span className="client-profile-kicker">КАРТОЧКА КЛИЕНТА</span><h1>{data.name}</h1>
              <a className="client-profile-phone" href={`tel:${data.phone.replace(/[^\d+]/g, '')}`}><Phone size={16}/>{data.phone}</a>
            </div>
          </div>
          <div className="client-profile-tools">
            <div className="client-profile-stats"><span><ClipboardList size={16}/>Ремонтов <strong>{data.pagination.total}</strong></span><span><MonitorSmartphone size={16}/>Устройств <strong>{data.devices.length}</strong></span></div>
            {canWrite && <button className="repair-action repair-client-create client-profile-edit" type="button" onClick={() => setShowEdit(true)}><Pencil size={15}/> Редактировать клиента</button>}
          </div>
        </div>
        {(data.additional_phone || data.email || data.city || data.source) && <dl className="client-profile-contacts">
          {data.additional_phone && <div><dt><Phone size={14}/> Дополнительный телефон</dt><dd><a href={`tel:${data.additional_phone.replace(/[^\d+]/g, '')}`}>{data.additional_phone}</a></dd></div>}
          {data.email && <div><dt><Mail size={14}/> Email</dt><dd><a href={`mailto:${data.email}`}>{data.email}</a></dd></div>}
          {data.city && <div><dt><MapPin size={14}/> Город</dt><dd>{data.city}</dd></div>}
          {data.source && <div><dt>Откуда узнал</dt><dd>{data.source}</dd></div>}
        </dl>}
        {data.note && <div className="client-profile-note"><StickyNote size={16}/><div><strong>Заметка о клиенте</strong><p>{data.note}</p></div></div>}
      </section>
      {saved && <p className="repair-client-success" role="status"><CheckCircle2 size={16}/> Данные клиента сохранены.</p>}
      <div className="client-profile-content">
      <section className="repair-panel repair-recent repair-orders-list repair-client-history"><div className="repair-section-head"><div className="client-profile-section-title"><ClipboardList size={19}/><h2>История ремонтов <span>{data.pagination.total}</span></h2></div><span className="repair-page-size">По {data.pagination.page_size} на странице</span></div>
      {data.orders.length ? <div className="repair-table-wrap"><table className="repair-data-table"><thead><tr><th>Устройство / заказ</th><th>Статус</th><th>Принят</th><th><span className="repair-visually-hidden">Открыть</span></th></tr></thead><tbody>{data.orders.map(order => <tr key={order.id}>
        <td data-label="Устройство / заказ"><a className="client-history-order" href={order.react_url}><strong>{order.device}</strong><span className="repair-order-number">№ {order.number}</span></a><p className="client-history-issue">{order.issue_description || 'Неисправность не указана'}</p></td>
        <td data-label="Статус"><span className={`repair-status repair-status-${order.status}`}>{order.status_label}</span></td>
        <td data-label="Принят"><time dateTime={order.accepted_at}>{dateTime(order.accepted_at, data.timezone)}</time></td>
        <td className="repair-row-go"><a href={order.react_url} aria-label={`Открыть заказ № ${order.number}`}><ArrowRight size={16}/></a></td>
      </tr>)}</tbody></table></div> : <div className="repair-empty"><ClipboardList size={28}/><h3>История начинается с первого ремонта</h3><p>После приёма устройства заказ появится здесь.</p></div>}
      {data.pagination.total_pages > 1 && <nav className="repair-pagination" aria-label="Страницы истории ремонтов">{data.pagination.has_previous ? <a href={pageUrl(data.pagination.page - 1)}><ArrowLeft size={15}/> Назад</a> : <span aria-disabled="true">Назад</span>}<span>Страница {data.pagination.page} из {data.pagination.total_pages}</span>{data.pagination.has_next ? <a href={pageUrl(data.pagination.page + 1)}>Вперёд <ArrowRight size={15}/></a> : <span aria-disabled="true">Вперёд</span>}</nav>}
      </section>
      <aside className="repair-panel client-profile-devices"><div className="client-profile-section-title"><MonitorSmartphone size={19}/><h2>Устройства <span>{data.devices.length}</span></h2></div>
        {data.devices.length ? <ul className="repair-client-devices">{data.devices.map(device => <li key={device.id}><span className="client-device-icon"><MonitorSmartphone size={20}/></span><div><small className="client-device-type">{device.device_type || 'Устройство'}</small><strong>{device.name}</strong>{device.serial_number && <small className="client-device-serial">S/N · {device.serial_number}</small>}</div></li>)}</ul> : <div className="repair-empty"><MonitorSmartphone size={28}/><p>Устройств пока нет</p><small>Они появятся после приёма в ремонт.</small></div>}
      </aside>
      </div>
    </>}
    {showEdit && data && <ClientFormModal mode="edit" apiUrl={apiUrl} csrfToken={csrfToken} initial={{name: data.name, phone: data.phone, additional_phone: data.additional_phone, email: data.email, source: data.source, city: data.city, note: data.note}} onClose={() => setShowEdit(false)} onSaved={() => {setShowEdit(false); setSaved(true); setRetry(value => value + 1)}}/>}
  </div>
}
