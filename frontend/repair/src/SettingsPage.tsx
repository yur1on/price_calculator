import {useEffect, useState, type FormEvent} from 'react'
import {Building2, FileText, Globe2, BellRing, FileSpreadsheet, MonitorSmartphone, Settings, Workflow} from 'lucide-react'
import WorkspaceHeader from './WorkspaceHeader'
import {LogoSettings, WarningSettings} from './ExtraSettings'
import DocumentSettingsTab from './DocumentSettingsTab'
import DeviceCatalogTab from './DeviceCatalogTab'
import RepairStatusesTab from './RepairStatusesTab'
import ClientTransferTab from './ClientTransferTab'
import BookingSettingsTab from './BookingSettingsTab'

const settingsTabs = [
  {id: 'booking', title: 'Онлайн-запись', Icon: Globe2},
  {id: 'main', title: 'Основные данные', Icon: Building2},
  {id: 'documents', title: 'Документы и гарантия', Icon: FileText},
  {id: 'catalog', title: 'Устройства и модели', Icon: MonitorSmartphone},
  {id: 'statuses', title: 'Статусы ремонтов', Icon: Workflow},
  {id: 'warnings', title: 'Сроки и предупреждения', Icon: BellRing},
  {id: 'client-transfer', title: 'Перенос и экспорт данных', Icon: FileSpreadsheet},
] as const

type SettingsTab = typeof settingsTabs[number]['id']

type Values = {name: string; city: string; contact_phone: string; address: string;
  time_zone: string; currency: string; logo_url: string | null; repair_tasks_enabled: boolean; repair_tasks_available: boolean; new_repair_enabled: boolean; new_repair_available: boolean}
type Payload = {settings: Values; editable_fields: string[]}
type Editable = Pick<Values, 'name' | 'city' | 'contact_phone' | 'address' | 'time_zone'>

const editable = (value: Values): Editable => ({name: value.name, city: value.city,
  contact_phone: value.contact_phone, address: value.address, time_zone: value.time_zone})

export default function SettingsPage({apiUrl, csrfToken, canTransferClients, onLogoSaved}: {apiUrl: string; csrfToken: string; canTransferClients: boolean; onLogoSaved: (url: string | null) => void}) {
  const [original, setOriginal] = useState<Values | null>(null)
  const [fields, setFields] = useState<Editable | null>(null)
  const [error, setError] = useState('')
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState(false)
  const [systemPending, setSystemPending] = useState(false)
  const [systemEnabled, setSystemEnabled] = useState(false)
  const [policyPending, setPolicyPending] = useState(false)
  const [policy, setPolicy] = useState(false)
  const [tab, setTab] = useState<SettingsTab>('main')
  const [logoDirty, setLogoDirty] = useState(false)
  const [bookingDirty,setBookingDirty]=useState(false)
  const [warningDirty, setWarningDirty] = useState(false)
  const [documentDirty, setDocumentDirty] = useState(false)
  const [catalogDirty, setCatalogDirty] = useState(false)
  const [statusesDirty, setStatusesDirty] = useState(false)
  const dirty = original !== null && fields !== null && JSON.stringify(fields) !== JSON.stringify(editable(original))
  const systemDirty = original !== null && systemEnabled !== original.new_repair_enabled
  const policyDirty = original !== null && policy !== original.repair_tasks_enabled

  useEffect(() => {
    const controller = new AbortController()
    fetch(apiUrl, {credentials: 'same-origin', signal: controller.signal, headers: {'Accept': 'application/json'}})
      .then(async response => {if (!response.ok) throw new Error('Не удалось загрузить настройки.'); return response.json() as Promise<Payload>})
      .then(result => {setOriginal(result.settings); setFields(editable(result.settings)); setPolicy(result.settings.repair_tasks_enabled); setSystemEnabled(result.settings.new_repair_enabled)})
      .catch(reason => {if (!controller.signal.aborted) setError(reason.message)})
    return () => controller.abort()
  }, [apiUrl])
  useEffect(() => {
    const onUnload = (event: BeforeUnloadEvent) => {if (dirty || policyDirty || systemDirty || documentDirty || catalogDirty || statusesDirty || logoDirty || warningDirty || bookingDirty) {event.preventDefault(); event.returnValue = ''}}
    const onLink = (event: MouseEvent) => {
      if (!(dirty || policyDirty || systemDirty || documentDirty || catalogDirty || statusesDirty || logoDirty || warningDirty || bookingDirty) || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      const anchor = (event.target as Element | null)?.closest<HTMLAnchorElement>('a[href]')
      if (anchor && anchor.href !== window.location.href && !window.confirm('Закрыть настройки? Несохранённые изменения будут потеряны.')) {
        event.preventDefault(); event.stopPropagation()
      }
    }
    window.addEventListener('beforeunload', onUnload)
    document.addEventListener('click', onLink, true)
    return () => {window.removeEventListener('beforeunload', onUnload); document.removeEventListener('click', onLink, true)}
  }, [dirty, policyDirty, systemDirty, documentDirty, catalogDirty, statusesDirty, logoDirty, warningDirty, bookingDirty])

  function switchTab(next: SettingsTab) {
    if (next === tab) return
    if ((dirty || policyDirty || systemDirty || documentDirty || catalogDirty || statusesDirty || logoDirty || warningDirty || bookingDirty) && !window.confirm('Несохранённые изменения будут потеряны. Продолжить?')) return
    if (dirty && original) setFields(editable(original))
    if (policyDirty && original) setPolicy(original.repair_tasks_enabled)
    if (systemDirty && original) setSystemEnabled(original.new_repair_enabled)
    setLogoDirty(false); setWarningDirty(false); setBookingDirty(false)
    setTab(next)
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!fields || pending) return
    if (original && fields.time_zone !== original.time_zone && !window.confirm('Изменить часовой пояс? Изменятся отображение времени и границы дней в отчётах. Исторические записи не пересчитываются.')) return
    setPending(true); setErrors({}); setError(''); setNotice('')
    try {
      const response = await fetch(`${apiUrl}update/`, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, 'Accept': 'application/json'},
        body: new URLSearchParams(fields).toString()})
      const result = await response.json()
      if (!response.ok) {
        setErrors(result.errors || {})
        setError(result.error || 'Проверьте поля формы.')
        return
      }
      setOriginal(result.settings); setFields(editable(result.settings)); setNotice('Настройки мастерской сохранены.')
    } catch {setError('Не удалось получить ответ. Проверьте настройки перед повтором.')}
    finally {setPending(false)}
  }

  async function savePolicy() {
    if (!original || !original.repair_tasks_available || !policyDirty || policyPending) return
    setPolicyPending(true); setError(''); setNotice('')
    try {
      const response = await fetch(`${apiUrl}work-policy/`, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, Accept: 'application/json'},
        body: new URLSearchParams({enabled: policy ? '1' : '0'})})
      const result = await response.json() as {repair_tasks_enabled?: boolean; error?: string}
      if (!response.ok || typeof result.repair_tasks_enabled !== 'boolean') throw new Error(result.error || 'Не удалось изменить режим работ.')
      setOriginal(current => current && {...current, repair_tasks_enabled: result.repair_tasks_enabled!})
      setPolicy(result.repair_tasks_enabled)
      setNotice('Режим работ для будущих заказов сохранён.')
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось изменить режим работ.')}
    finally {setPolicyPending(false)}
  }

  async function saveSystem() {
    if (!original || !original.new_repair_available || !systemDirty || systemPending) return
    setSystemPending(true); setError(''); setNotice('')
    try {
      const response = await fetch(`${apiUrl}repair-system/`, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrfToken, Accept: 'application/json'}, body: new URLSearchParams({enabled: systemEnabled ? '1' : '0'})})
      const result = await response.json() as {new_repair_enabled?: boolean; error?: string}
      if (!response.ok || typeof result.new_repair_enabled !== 'boolean') throw new Error(result.error || 'Не удалось изменить режим.')
      setOriginal(current => current && {...current, new_repair_enabled: result.new_repair_enabled!})
      setSystemEnabled(result.new_repair_enabled); setNotice('Режим для будущих заказов сохранён.')
    } catch (reason) {setError(reason instanceof Error ? reason.message : 'Не удалось изменить режим.')}
    finally {setSystemPending(false)}
  }

  return <div className="repair-payroll-page repair-settings-page">
    <WorkspaceHeader icon={Settings} title="Настройки мастерской"/>
    <div className="repair-settings-tabs" role="tablist" aria-label="Разделы настроек">
      {settingsTabs.filter(({id}) => id !== 'client-transfer' || canTransferClients).map(({id, title, Icon}) =>
        <button key={id} type="button" role="tab" data-section={id} aria-selected={tab === id}
          aria-controls="repair-settings-content" id={`repair-settings-tab-${id}`} onClick={() => switchTab(id)}>
          <span className="repair-settings-tab-icon"><Icon size={16} aria-hidden="true"/></span>
          <span className="repair-settings-tab-title">{title}</span>
        </button>)}
    </div>
    <div className="repair-settings-content" id="repair-settings-content" role="tabpanel" aria-labelledby={`repair-settings-tab-${tab}`}>
    {tab === 'booking' ? <BookingSettingsTab url={`${apiUrl}booking/`} csrfToken={csrfToken} onDirty={setBookingDirty}/> : tab === 'documents' ? <DocumentSettingsTab apiUrl={`${apiUrl}documents/`} csrfToken={csrfToken} onDirty={setDocumentDirty}/> :
    tab === 'catalog' ? <DeviceCatalogTab apiUrl={`${apiUrl}catalog/`} csrfToken={csrfToken} onDirty={setCatalogDirty}/> :
    tab === 'warnings' ? <WarningSettings apiUrl={`${apiUrl}warnings/`} csrfToken={csrfToken} onDirty={setWarningDirty}/> :
    tab === 'statuses' ? <RepairStatusesTab apiUrl={apiUrl.replace(/settings\/$/, 'statuses/')} csrfToken={csrfToken} onDirty={setStatusesDirty}/> :
    tab === 'client-transfer' && canTransferClients ? <ClientTransferTab apiUrl={`${apiUrl}client-transfer/`} csrfToken={csrfToken}/> :
    !fields || !original ? <section className="repair-panel" role="status">{error || 'Загружаем настройки…'}</section> :
      <form className="repair-settings-form" onSubmit={save}>
        <div className="settings-profile-layout">
        <section className="repair-panel settings-profile"><div className="settings-profile-title">
            <span className="settings-section-icon"><Building2 size={21} aria-hidden="true"/></span>
            <div><h2>{original.name}</h2><p>Контактные данные мастерской</p></div>
          </div>
          <div className="repair-settings-grid">
            <label>Название мастерской<input required maxLength={160} value={fields.name} onChange={event => setFields({...fields, name: event.target.value})}/>{errors.name?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
            <label>Город<input maxLength={120} value={fields.city} onChange={event => setFields({...fields, city: event.target.value})}/>{errors.city?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
            <label>Телефон<input type="tel" maxLength={40} value={fields.contact_phone} onChange={event => setFields({...fields, contact_phone: event.target.value})}/>{errors.contact_phone?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
            <label>Адрес<input maxLength={255} value={fields.address} onChange={event => setFields({...fields, address: event.target.value})}/>{errors.address?.map(message => <small role="alert" key={message}>{message}</small>)}</label>
          </div>
          <LogoSettings apiUrl={`${apiUrl}logo/`} csrfToken={csrfToken} url={original.logo_url} onSaved={url => {setOriginal(current => current && {...current, logo_url: url}); onLogoSaved(url)}} onDirty={setLogoDirty}/>
          <div className="repair-settings-actions">
            {dirty && <span>Есть несохранённые изменения</span>}
            <button type="submit" disabled={!dirty || pending}>{pending ? 'Сохраняем…' : 'Сохранить изменения'}</button>
          </div>
        </section>
        <section className="repair-panel settings-region">
          <h2><Globe2 size={17} aria-hidden="true"/> Региональные параметры</h2>
          <dl><div><dt>Валюта</dt><dd>{original.currency}</dd></div>
            </dl>
          <label className="settings-timezone">Часовой пояс<input required maxLength={64} list="repair-timezones" value={fields.time_zone} onChange={event => setFields({...fields, time_zone: event.target.value})}/></label>
          <datalist id="repair-timezones">{['Europe/Minsk', 'Europe/Moscow', 'Europe/Warsaw', 'Asia/Almaty', 'UTC'].map(zone => <option key={zone} value={zone}/>)}</datalist>
          {errors.time_zone?.map(message => <small role="alert" key={message}>{message}</small>)}
          <p>Определяет отображение времени и границы дней в отчётах. Исторические операции и закрытые расчёты не пересчитываются.</p>
        </section>
        </div>
        <h2 className="settings-group-heading">Настройки новых заказов</h2>
        <div className="settings-modes">
        <section className="repair-panel settings-mode"><h2>Новая система ремонта</h2>
          <p className="repair-payroll-note">Определяет, в какой системе будет создан следующий ремонт. У существующих заказов режим сохраняется.</p>
          <label><input type="checkbox" checked={systemEnabled} disabled={systemPending || !original.new_repair_available} onChange={event => setSystemEnabled(event.target.checked)}/> Включить для новых заказов</label>
          {!original.new_repair_available && <p>Режим станет доступен после применения необходимых миграций.</p>}
          <button type="button" disabled={!original.new_repair_available || !systemDirty || systemPending} onClick={() => void saveSystem()}>{systemPending ? 'Применяем…' : 'Применить'}</button>
        </section>
        <section className="repair-panel settings-mode"><h2>Процесс ремонтных работ</h2>
          <p className="repair-payroll-note">Для новых заказов включает задачи, фиксацию результатов и согласование состава работ.</p>
          <label className="repair-work-policy-toggle"><input type="checkbox" checked={policy} disabled={policyPending || !original.repair_tasks_available} onChange={event => setPolicy(event.target.checked)}/> Включить для новых заказов</label>
          <p className="repair-payroll-note">Сейчас: {original.repair_tasks_enabled ? 'включено' : 'выключено'}</p>
          {!original.repair_tasks_available && <p className="repair-payroll-note">Режим станет доступен после применения миграции к этой базе.</p>}
          <button type="button" disabled={!original.repair_tasks_available || !policyDirty || policyPending} onClick={() => void savePolicy()}>{policyPending ? 'Применяем…' : 'Применить режим'}</button>
        </section>
        </div>
        {errors.__all__?.map(message => <p role="alert" key={message} className="repair-action-feedback is-error">{message}</p>)}
        {error && <p role="alert" className="repair-action-feedback is-error">{error}</p>}
        {notice && <p role="status" className="repair-action-feedback">{notice}</p>}

      </form>}
    </div>
  </div>
}
