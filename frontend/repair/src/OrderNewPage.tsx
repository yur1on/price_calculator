import {useEffect, useRef, useState} from 'react'
import {createPortal} from 'react-dom'
import {ArrowRight, Search, X} from 'lucide-react'
import {
  createIntakeOrder, IntakeValidationError, loadIntakeDevices, loadIntakeOptions,
  searchIntakeClients, type IntakeClient, type IntakeDevice, type IntakeOptions,
} from './api'

type Props = {clientApiUrl?: string; createUrl?: string; apiUrl: string; reactOrdersUrl: string; legacyCreateUrl: string; csrfToken: string; onClose: () => void; onDirtyChange: (dirty: boolean) => void}
type Fields = Record<string, string>

const initial: Fields = {
  existing_client: '', client_name: '', phone: '', additional_phone: '', email: '', city: '',
  client_note: '', source: '', existing_device: '', device_type: '', brand: '', device_model: '',
  imei: '', serial_number: '', color: '', condition: '', included_items: '', unlock_code: '',
  issue_hint: '', issue_description: '', warranty_days: '', assignee: '', order_type: 'paid',
  agreed_price: '', estimated_work_minutes_snapshot: '60', accepted_at_0: '', accepted_at_1: '',
  internal_note: '', device_note: '', token: '',
}

function Field({name, label, value, error, onChange, type = 'text', maxLength, list, hint, disabled, primary = false, required = false}: {
  name: string; label: string; value: string; error?: string[]; onChange: (value: string) => void
  type?: string; maxLength?: number; list?: string; hint?: string; disabled?: boolean; primary?: boolean; required?: boolean
}) {
  return <label className={`repair-intake-field${primary ? ' is-primary' : ''}${error?.length ? ' is-invalid' : ''}`} data-primary-field={primary ? name : undefined} data-required={required || undefined}><span className="repair-intake-field-label">{label}{primary && <em>{required ? 'Обязательно' : 'Основное'}</em>}</span><input name={name} type={type} value={value} onChange={event => onChange(event.target.value)} maxLength={maxLength} list={list} disabled={disabled} autoComplete="off" aria-required={required || undefined} aria-invalid={Boolean(error?.length)}/>{hint && <small>{hint}</small>}{error?.length ? <small className="repair-intake-field-error" role="alert">{error.join(' ')}</small> : null}</label>
}

function TextArea({name, label, value, error, onChange, disabled, primary = false, required = false}: {
  name: string; label: string; value: string; error?: string[]; onChange: (value: string) => void; disabled?: boolean; primary?: boolean; required?: boolean
}) {
  return <label className={`repair-intake-field${primary ? ' is-primary' : ''}${error?.length ? ' is-invalid' : ''}`} data-primary-field={primary ? name : undefined} data-required={required || undefined}><span className="repair-intake-field-label">{label}{primary && <em>{required ? 'Обязательно' : 'Основное'}</em>}</span><textarea name={name} value={value} onChange={event => onChange(event.target.value)} rows={3} disabled={disabled} aria-required={required || undefined} aria-invalid={Boolean(error?.length)}/>{error?.length ? <small className="repair-intake-field-error" role="alert">{error.join(' ')}</small> : null}</label>
}

export default function OrderNewPage({apiUrl, reactOrdersUrl, legacyCreateUrl, csrfToken, onClose, onDirtyChange, createUrl, clientApiUrl}: Props) {
  const dialogRef = useRef<HTMLDivElement>(null)
  const dirtyRef = useRef(false)
  const [options, setOptions] = useState<IntakeOptions | null>(null)
  const [loadError, setLoadError] = useState('')
  const [retry, setRetry] = useState(0)
  const [fields, setFields] = useState<Fields>(initial)
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [submitError, setSubmitError] = useState('')
  const [pending, setPending] = useState(false)
  const submitLock = useRef(false)
  const [query, setQuery] = useState('')
  const [clients, setClients] = useState<IntakeClient[]>([])
  const [clientSearchError, setClientSearchError] = useState('')
  const [clientSearchPending, setClientSearchPending] = useState(false)
  const [selectedClient, setSelectedClient] = useState<IntakeClient | null>(null)
  const [devices, setDevices] = useState<IntakeDevice[]>([])
  const [devicePage, setDevicePage] = useState(1)
  const [hasMoreDevices, setHasMoreDevices] = useState(false)
  const [deviceError, setDeviceError] = useState('')

  useEffect(() => {
    const root = document.getElementById('root')
    const wasInert = root?.inert ?? false
    const previousOverflow = document.body.style.overflow
    if (root) root.inert = true
    document.body.style.overflow = 'hidden'
    dialogRef.current?.querySelector<HTMLButtonElement>('.repair-intake-close')?.focus()
    return () => {
      if (root) root.inert = wasInert
      document.body.style.overflow = previousOverflow
    }
  }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        requestClose()
      }
      if (event.key !== 'Tab') return
      const focusable = [...(dialogRef.current?.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])') ?? [])]
        .filter(element => element.getClientRects().length > 0)
      if (!focusable.length) {event.preventDefault(); dialogRef.current?.focus(); return}
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus()}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus()}
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  })

  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!dirtyRef.current) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [])

  function markDirty() {
    dirtyRef.current = true
    onDirtyChange(true)
  }

  function requestClose() {
    if (pending) return
    if (dirtyRef.current && !window.confirm('Закрыть форму? Введённые данные будут потеряны.')) return
    dirtyRef.current = false
    onDirtyChange(false)
    onClose()
  }

  useEffect(() => {
    const controller = new AbortController()
    setLoadError('')
    loadIntakeOptions(apiUrl, controller.signal).then(data => {
      setOptions(data)
      setFields(current => ({...current, ...data.prefill, token: data.token,
        warranty_days: current.warranty_days || (data.default_warranty_days === null ? '' : String(data.default_warranty_days))}))
    }).catch(reason => {
      if (!controller.signal.aborted) setLoadError(reason instanceof Error ? reason.message : 'Не удалось загрузить форму.')
    })
    return () => controller.abort()
  }, [apiUrl, retry])

  useEffect(() => {
    if (query.trim().length < 2) {setClients([]); setClientSearchError(''); setClientSearchPending(false); return}
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setClientSearchPending(true)
      setClientSearchError('')
      searchIntakeClients(clientApiUrl || apiUrl, query.trim(), controller.signal).then(setClients).catch(reason => {
        if (!controller.signal.aborted) setClientSearchError(reason instanceof Error ? reason.message : 'Поиск не удался.')
      }).finally(() => {if (!controller.signal.aborted) setClientSearchPending(false)})
    }, 250)
    return () => {window.clearTimeout(timer); controller.abort()}
  }, [apiUrl, query])

  useEffect(() => {
    if (!selectedClient) {setDevices([]); setHasMoreDevices(false); setDeviceError(''); return}
    const controller = new AbortController()
    setDeviceError('')
    loadIntakeDevices(clientApiUrl || apiUrl, selectedClient.id, devicePage, controller.signal).then(result => {
      setDevices(current => devicePage === 1 ? result.devices : [...current, ...result.devices])
      setHasMoreDevices(result.has_next)
    }).catch(reason => {
      if (!controller.signal.aborted) setDeviceError(reason instanceof Error ? reason.message : 'Не удалось загрузить устройства.')
    })
    return () => controller.abort()
  }, [apiUrl, selectedClient, devicePage])

  function update(name: string, value: string) {
    markDirty()
    setFields(current => ({...current, [name]: value}))
    setErrors(current => ({...current, [name]: []}))
  }

  function chooseClient(client: IntakeClient) {
    markDirty()
    setSelectedClient(client)
    setQuery('')
    setClients([])
    setDevicePage(1)
    setDevices([])
    setFields(current => ({...current, existing_client: String(client.id), existing_device: ''}))
    setErrors(current => ({...current, existing_client: [], phone: []}))
  }

  function clearClient() {
    markDirty()
    setSelectedClient(null)
    setDevicePage(1)
    setFields(current => ({...current, existing_client: '', existing_device: ''}))
  }

  async function submit() {
    if (!options || !fields.token || submitLock.current) return
    submitLock.current = true
    setPending(true)
    setErrors({})
    setSubmitError('')
    try {
      const result = await createIntakeOrder(apiUrl, fields, csrfToken, createUrl)
      dirtyRef.current = false
      onDirtyChange(false)
      window.location.replace(result.receipt_print_url || result.react_url)
    } catch (reason) {
      if (reason instanceof IntakeValidationError) setErrors(reason.fields)
      else setSubmitError(reason instanceof Error ? reason.message : 'Не удалось создать заказ.')
    } finally {
      submitLock.current = false
      setPending(false)
    }
  }

  const field = (name: string, label: string, props: Partial<Parameters<typeof Field>[0]> = {}) =>
    <Field name={name} label={label} value={fields[name] || ''} error={errors[name]} onChange={value => update(name, value)} disabled={pending} {...props}/>
  const text = (name: string, label: string, props: Partial<Parameters<typeof TextArea>[0]> = {}) =>
    <TextArea name={name} label={label} value={fields[name] || ''} error={errors[name]} onChange={value => update(name, value)} disabled={pending} {...props}/>
  const selectedBrand = options?.brands.find(item => item.name.toLocaleLowerCase() === fields.brand.trim().toLocaleLowerCase())
  const visibleModels = options?.device_models.filter(item => !fields.brand || item.brand_id === selectedBrand?.id) || []

  return createPortal(<div className="repair-intake-overlay" onMouseDown={event => {if (event.target === event.currentTarget) requestClose()}}>
    <div className="repair-intake-dialog repair-order-intake-dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="repair-intake-title" tabIndex={-1}>
    <header className="repair-intake-modal-header"><div><span className="repair-eyebrow">CRM РЕМОНТА ТЕХНИКИ · ПРИЁМ</span><h1 id="repair-intake-title">Новый заказ</h1><p>Клиент, устройство и условия ремонта</p></div><button className="repair-intake-close" type="button" aria-label="Закрыть форму" onClick={requestClose} disabled={pending}><X size={20}/></button></header>
    {!options && <div className="repair-intake-body">{!loadError && <section className="repair-panel" role="status">Загружаем форму приёма…</section>}{loadError && <section className="repair-panel repair-error" role="alert"><h2>Не удалось открыть форму</h2><p>{loadError}</p><button type="button" onClick={() => setRetry(value => value + 1)}>Повторить</button></section>}</div>}
    {options && <form className="repair-intake-form" onSubmit={event => {event.preventDefault(); void submit()}} noValidate>
      <div className="repair-intake-body">
      {(submitError || errors.__all__?.length || errors.token?.length) && <div className="repair-panel repair-intake-alert" role="alert">{submitError || errors.__all__?.join(' ') || errors.token?.join(' ')}{errors.token?.length && <button type="button" onClick={() => setRetry(value => value + 1)}>Обновить ключ формы</button>}</div>}
      <div className="repair-intake-grid">
        <section className="repair-panel repair-intake-section"><span className="repair-panel-kicker">01 · КЛИЕНТ</span><h2>Клиент</h2>
          <label className="repair-intake-field"><span>Поиск по имени или телефону</span><span className="repair-intake-search"><Search size={16}/><input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Введите не менее 2 символов" disabled={pending}/></span></label>
          {clientSearchPending && <small role="status">Ищем клиентов…</small>}{clientSearchError && <small role="alert">{clientSearchError}</small>}
          {query.trim().length >= 2 && !clientSearchPending && !clientSearchError && <div className="repair-intake-search-results">{clients.length ? clients.map(client => <button type="button" key={client.id} onClick={() => chooseClient(client)}>{client.name}<span>{client.phone}</span></button>) : <p>Клиент не найден. Можно заполнить данные нового клиента ниже.</p>}</div>}
          {selectedClient && <div className="repair-intake-selected"><span>Выбран: <strong>{selectedClient.name}</strong> · {selectedClient.phone}</span><button type="button" onClick={clearClient} disabled={pending}>Другой клиент</button></div>}
          {errors.existing_client && <small className="repair-intake-field-error" role="alert">{errors.existing_client.join(' ')}</small>}
          {!selectedClient && <><p className="repair-intake-hint">Если клиента нет в базе, заполните имя и телефон. Новый клиент создаётся только вместе с заказом после нажатия «Принять в ремонт».</p><div className="repair-intake-fields">{field('client_name', 'Имя клиента', {maxLength: 160, primary: true, required: true})}{field('phone', 'Телефон', {maxLength: 40, type: 'tel', primary: true, required: true})}{field('additional_phone', 'Дополнительный телефон', {maxLength: 40, type: 'tel'})}{field('email', 'Email', {type: 'email'})}{field('city', 'Город', {maxLength: 120})}{field('source', 'Откуда узнал', {maxLength: 120})}</div>{text('client_note', 'Заметка о клиенте')}</>}
        </section>
        <section className="repair-panel repair-intake-section"><span className="repair-panel-kicker">02 · УСТРОЙСТВО</span><h2>Устройство</h2>
          {selectedClient && <label className="repair-intake-field"><span>Существующее устройство клиента</span><select value={fields.existing_device} onChange={event => update('existing_device', event.target.value)} disabled={pending}><option value="">Новое устройство</option>{devices.map(device => <option key={device.id} value={device.id}>{device.label}{device.serial_number ? ` · ${device.serial_number}` : ''}</option>)}</select></label>}
          {deviceError && <small role="alert">{deviceError}</small>}{hasMoreDevices && <button className="repair-intake-secondary" type="button" onClick={() => setDevicePage(value => value + 1)}>Показать ещё устройства</button>}
          {errors.existing_device && <small className="repair-intake-field-error" role="alert">{errors.existing_device.join(' ')}</small>}
          {!fields.existing_device && <><p className="repair-intake-hint">Выберите тип устройства. Бренд и модель можно выбрать из справочника или указать текстом.</p><div className="repair-intake-fields">{field('device_type', 'Тип устройства', {maxLength: 80, list: 'repair-intake-types', primary: true, required: true})}{field('brand', 'Бренд', {maxLength: 100, list: 'repair-intake-brands', primary: true})}{field('device_model', 'Модель', {maxLength: 140, list: 'repair-intake-models', primary: true})}{field('imei', 'IMEI', {maxLength: 32})}{field('serial_number', 'Серийный номер', {maxLength: 120})}{field('color', 'Цвет', {maxLength: 80})}</div>{text('device_note', 'Заметка об устройстве')}</>}
          <datalist id="repair-intake-types">{options.device_types.map(item => <option key={item.name} value={item.name}/>)}</datalist><datalist id="repair-intake-brands">{options.brands.map(item => <option key={item.id} value={item.name}/>)}</datalist><datalist id="repair-intake-models">{visibleModels.map(item => <option key={`${item.brand_id}-${item.name}`} value={item.name}/>)}</datalist>
        </section>
        <section className="repair-panel repair-intake-section"><span className="repair-panel-kicker">03 · ОСМОТР</span><h2>Неисправность и состояние</h2>
          <label className={`repair-intake-field${errors.issue_hint?.length ? ' is-invalid' : ''}`}><span>Шаблон неисправности</span><select value={fields.issue_hint} onChange={event => update('issue_hint', event.target.value)} disabled={pending}><option value="">Без шаблона</option>{options.issue_hints.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>{errors.issue_hint && <small className="repair-intake-field-error" role="alert">{errors.issue_hint.join(' ')}</small>}</label>
          {text('issue_description', 'Причина обращения', {primary: true, required: !fields.issue_hint})}
          <div className="repair-intake-fields">{text('condition', 'Состояние при приёме')}{text('included_items', 'Комплектность')}</div>
        </section>
        <section className="repair-panel repair-intake-section"><span className="repair-panel-kicker">04 · УСЛОВИЯ</span><h2>Условия ремонта</h2>
          <div className="repair-intake-fields"><label className={`repair-intake-field is-primary${errors.assignee?.length ? ' is-invalid' : ''}`} data-primary-field="assignee"><span className="repair-intake-field-label">Мастер при приёмке<em>Основное</em></span><select value={fields.assignee} onChange={event => update('assignee', event.target.value)} disabled={pending}><option value="">Не назначен</option>{options.assignees.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select>{errors.assignee && <small className="repair-intake-field-error" role="alert">{errors.assignee.join(' ')}</small>}</label><label className="repair-intake-field"><span>Тип заказа</span><select value={fields.order_type} onChange={event => update('order_type', event.target.value)} disabled={pending}>{options.order_types.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select>{errors.order_type && <small className="repair-intake-field-error" role="alert">{errors.order_type.join(' ')}</small>}</label>{field('agreed_price', 'Стоимость при оформлении, BYN', {type: 'number', hint: 'Если неизвестна, оставьте поле пустым.', primary: true})}{field('estimated_work_minutes_snapshot', 'Плановое время, минут', {type: 'number'})}{field('warranty_days', 'Гарантия, дней', {type: 'number', list: 'repair-intake-warranty'})}</div>
          <datalist id="repair-intake-warranty">{options.warranty_terms.map(item => <option key={item.days} value={item.days} label={item.label}/>)}</datalist>
        </section>
        <section className="repair-panel repair-intake-section repair-intake-extra"><span className="repair-panel-kicker">05 · ДОПОЛНИТЕЛЬНО</span><h2>Дополнительные сведения</h2><div className="repair-intake-fields">{field('accepted_at_0', `Дата приёмки (${options.timezone})`, {type: 'date'})}{field('accepted_at_1', 'Время приёмки', {type: 'time'})}{field('unlock_code', 'Код устройства', {type: 'password', maxLength: 255, hint: 'Хранится защищённо и не печатается в документах.', primary: true})}{text('internal_note', 'Внутренняя заметка')}</div><p className="repair-intake-hint">Если дата и время не указаны, сервер сохранит момент создания заказа.</p></section>
      </div>
      </div>
      <div className="repair-intake-footer"><a href={reactOrdersUrl} onClick={event => {event.preventDefault(); requestClose()}}>Отмена</a>{legacyCreateUrl && <a href={legacyCreateUrl} onClick={event => {if (!dirtyRef.current) return; if (!window.confirm('Открыть прежнюю форму? Введённые данные будут потеряны.')) event.preventDefault(); else {dirtyRef.current = false; onDirtyChange(false)}}}>Открыть прежнюю форму</a>}<button type="submit" disabled={pending || !fields.token}>{pending ? 'Создаём заказ…' : 'Принять в ремонт'} <ArrowRight size={15}/></button></div>
    </form>}
    </div>
  </div>, document.body)
}
